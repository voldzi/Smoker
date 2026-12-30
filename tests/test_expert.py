"""Cross-client action contract and independent measurements."""
import pytest
from udirna.monitor import monitor_snapshot
from udirna.thermal import metrics, effect
from test_advice import cool, web


def test_depart_and_limit_are_independent(rig):
    rig.engine.set_config(rig.engine.revision, rig.settings.model_copy(update={"walk_min": 12}))
    rig.warm()
    a = cool(rig, initial=88)
    assert a["limit_min"] == 18 and a["action"] == "check"
    for i in range(12):
        rig.tick(83 - (i+1)/12, 6)
    assert rig.engine.alarms["REFUEL"]["phase"] == "ACTIVE"
    assert len([e for e in rig.db.events(rig.engine.session["id"]) if e["event"] == "alarm_active" and e["alarm"]["kind"] == "REFUEL"]) == 1
    rig.clock.step(31)
    assert rig.engine.status()["fuel_advice"]["action"] == "unavailable"


def test_slow_decline_and_alarm_priority(rig):
    rig.warm()
    a = cool(rig, rate=.1, initial=66)
    assert a["action"] == "check" and a["limit_min"] == 5
    html = monitor_snapshot(rig.engine.status())
    assert "Zkontroluj palivo teď" in html and "neukazuje pokles" not in html
    rig.tick(97)
    assert rig.engine.status()["fuel_advice"]["action"] == "unavailable"


def test_weighted_band_gaps_and_first_rise():
    m = metrics([(0,60),(60,80),(120,100),(130,None),(150,80)],0,150,65,95,30*2)
    assert (m["below_s"], m["within_s"], m["above_s"], m["missing_s"]) == (15,90,15,30)
    assert (m["degree_minutes"],m["coverage_pct"],m["within_pct"]) == (1.25,80,75)
    x = effect([(0,74), (60,72), (120,72.65), (900,72.65)],0,900,65,95,80,800)
    assert x["drop_c"] == 2 and x["rise_s"] and x["return_s"] is None and x["goal_s"] is None
    assert x["always_in_band"] and x["overshoot_c"] == 0


def test_journal_and_conflicts(rig):
    identifier = rig.warm()
    cool(rig)
    engine = rig.engine
    engine.mutate("enough","ok",lambda: engine.intervene(identifier,"enough"))
    assert not engine.session["protection_until"]
    for _ in range(2):
        engine.intervene(identifier,"refuel")
    for n in range(1,182):
        rig.tick(74-min(n,12)/12+max(0,n-12)/12)
    http = web(rig)
    data = http.get("/expert/"+identifier).raise_for_status().json()
    assert [a["kind"] for a in data["actions"]] == ["enough","refuel"]
    assert data["metrics"]["observed_s"] >= 1200
    wood = data["actions"][-1]
    assert wood["effect"]["return_s"] == 120
    body = {"revision":0,"entry":{"event":wood["seq"], "amount":"small","at":wood["at"]-60}}
    http.post("/journal/"+identifier,json=body).raise_for_status()
    assert http.post("/journal/"+identifier,json=body).status_code == 409
    updated = http.get("/expert/"+identifier).json()
    assert updated["actions"][0]["recorded"] - updated["actions"][0]["at"] == 60
    assert updated["actions"][0]["amount"] == "small"
    assert updated["actions"][0]["effect"]["truncated"] is False
    engine.finish(identifier)
    engine._save()
    http.post("/journal/"+identifier,json={"revision":updated["revision"],"result":{"repeat":True,"juice":4}}).raise_for_status()
    assert http.get("/expert/"+identifier).json()["result"]["juice"] == 4


def test_versioned_phases_idempotent_cross_client(rig):
    from test_mobile import client, API, action
    mobile = client(rig)
    browser = web(rig)
    phase = dict(name="Fáze jedna", minutes=1, lower=70, upper=90, condition="both")
    plan = dict(enabled=True, revision=0, phases=[phase, phase | {"name":"Fáze dvě"}])
    saved = action(mobile, "/guide", "mobile-configuration", plan).raise_for_status().json()
    assert action(mobile, "/guide", "mobile-configuration", plan).json() == saved
    assert saved["revision"] == 1 and browser.get("/guide").json() == saved
    assert browser.post("/guide",json=plan).status_code == 409
    ident = rig.warm()
    assert rig.engine.status()["session"]["stage"]["ready"]
    assert browser.post("/guide",json=saved).status_code == 409
    path = "/sessions/" + ident
    response = action(mobile, path+"/advance", "mobile-continue", {"phase":0})
    assert response.raise_for_status().json()["stage"]["index"] == 1
    assert browser.post("/advance/"+ident,json={"phase":0}).status_code == 409
    assert rig.engine.settings == rig.settings
    assert action(mobile, path+"/advance", "mobile-continue", {"phase":0}).json() == response.json()
    assert mobile.get(API+path+"/expert").json()["guide"] == saved
    rig.engine.finish(ident)
    rig.engine._save()
    assert browser.post("/guide",json=saved | {"name":"V2"}).json()["revision"] == 2
    rig.reopen("new-boot")
    assert rig.engine.guide.revision == 2
    assert web(rig).get("/expert/"+ident).json()["guide"] == saved


def test_private_endpoints_require_login(rig):
    from test_mobile import client, API
    ident = rig.warm()
    native = client(rig)
    native.headers.pop("authorization")
    assert native.get(API+"/sessions/"+ident+"/expert").status_code == 401
    assert native.get(API+"/guide").status_code == 401
    browser = web(rig)
    browser.cookies.clear()
    assert browser.get("/expert/"+ident,follow_redirects=False).status_code in (401,403)
    assert browser.get("/guide",follow_redirects=False).status_code in (401,403)


def test_paired_model_excludes_current_other_rigs_and_duplicates():
    from udirna.procedure import personal, evaluation
    ctx = dict(session_id="now", product_id="belly", initial_c=74, ambient_c=8, target_c=80,
               rig=2, wood="beech", phase=1)
    history = [ctx | {"session_id":str(i),"delay_s":240+i} for i in range(6)]
    assert personal(history*2,ctx)["batches"] == 6
    assert personal(history[:5]*10+[ctx | {"delay_s":200}],ctx) is None
    for field in ("rig", "phase", "wood", "product_id", "ambient_c"):
        assert personal(history,ctx | {field:99}) is None
    scores = evaluation([(1,{"event":"fuel_forecast_result","actual_min":7,"case":{"baseline_min":30}}),
                         (2,{"event":"fuel_forecast_result","actual_min":5,"case":{"baseline_min":7,"cooling_min":6}}),
                         (3,{"event":"fuel_response","delay_s":240,"predicted_delay_min":5,"personal":{"delay_s":270}})])
    assert (scores["pairs"],scores["baseline_mae"],scores["cooling_mae"]) == (1,2,1)
    assert (scores["personal_pairs"],scores["response_mae"],scores["personal_mae"]) == (1,1,.5)


def test_optional_sensor_file_and_debounce(tmp_path, monkeypatch):
    from udirna import auxiliary as a
    path = tmp_path/"input"
    monkeypatch.setattr(a,"PATH",path)
    monkeypatch.setattr(a.time,"time",lambda:100)
    for payload in ('{}','{"timestamp":79}', '{"timestamp":101}', '{"timestamp":99,"timestamp":98}',
                    '{"timestamp":98,"power_w":NaN}'," "*4097):
        path.write_text(payload)
        assert a.read_sensors() is None
    path.write_text('{"timestamp":98,"humidity_pct":155,"power_w":4,"door_open":true,"core_c":false}')
    assert a.read_sensors() == (98,{"power_w":4,"door_open":True})
    link = tmp_path/"link"
    link.symlink_to(path)
    monkeypatch.setattr(a,"PATH",link)
    assert a.read_sensors() is None
    d = a.DoorDebounce()
    assert [d.update(t,state) for t,state in [(1,False),(2,False),(3,True),(3,True),(1,True),
        (4,True),(5,True),(6,False),(7,False),(45,True),(46,True)]] == [False]*5+[True]+[False]*5


def test_sauna_extra_telemetry_and_return_after_door(rig):
    from udirna.models import Reading
    from udirna.procedure import Guide
    rig.engine.plan(Guide(extras=True,sauna_goal=78))
    rig.engine.set_profile("sauna")
    rig.engine.time_quality = lambda:"trusted"
    def tick(c, door=False):
        rig.clock.step(5)
        rig.engine.ingest({"chamber":Reading(c),"ambient":Reading(55)},
             extra=(rig.clock.epoch(),dict(door_open=door,core_c=55,humidity_pct=39)))
    tick(70)
    ident = rig.engine.start()["id"]
    for _ in range(14): tick(80)
    for _ in range(3): tick(80,True)
    tick(72)
    for _ in range(14): tick(80)
    status = rig.engine.status()
    assert "core_c" not in status["extras"] and status["extras"]["humidity_pct"] == 39
    sauna = rig.engine.session["sauna"]
    assert sauna["doors"] == 1 and sauna["loss"] == 8 and sauna["return_s"] >= 10
    assert sauna["reached_s"] == 5
    assert rig.engine.alarms["REFUEL"]["phase"] == "NORMAL"
    rig.clock.step(21)
    assert not rig.engine.status()["extras"]
    rig.engine.finish(ident)
    rig.engine.set_profile("smoker")
    assert not rig.engine.status()["extras"] and not rig.engine.responses


def test_correction_suppresses_stale_training_across_restart(rig):
    from udirna.expert import report
    ident = rig.warm()
    rig.engine.intervene(ident,"refuel")
    rig.engine.record("fuel_response",delay_s=260)
    rig.engine.record("fuel_forecast_result",case={"baseline_min":8,"cooling_min":9},actual_min=10)
    rig.engine.finish(ident)
    rig.engine._save()
    rig.reopen("again")
    assert len(rig.engine.responses) == len(rig.db.fuel_results("another")) == 1
    http = web(rig)
    entry = report(rig.path,ident)["actions"][0]
    for at, void in [(entry["at"]-5,False),(entry["at"],False),(entry["at"],True)]:
        data = report(rig.path,ident)
        http.post("/journal/"+ident,json={"revision":data["revision"],
            "entry":{"event":entry["seq"],"at":at,"void":void}}).raise_for_status()
        assert not rig.engine.responses and not rig.db.fuel_results("another")
    rig.reopen("boot3")
    result = report(rig.path,ident)
    assert result["study"]["excluded"] and result["actions"][0]["void"]
    assert not rig.engine.responses and not rig.db.fuel_results("another")
    assert len([e for e in rig.db.events(ident) if e["event"]=="journal"]) == 3


def test_time_planning_uses_only_endorsed_comparable_sessions():
    from udirna.procedure import schedule
    target = dict(id="next", guide={"revision":1}, profile="smoker", batch={"product_id":"belly", "mass_kg":2})
    examples = [(target|dict(id=str(n),elapsed_s=n*3600,state="FINISHED"),{"repeat":True},False) for n in (10,12,14)]
    assert schedule(target,examples[:2]*2) is None
    assert schedule(target|{"profile":"sauna"},examples) is None
    assert schedule(target|{"guide":{"revision":2}},examples) is None
    assert schedule(target|{"batch":{"product_id":"belly","mass_kg":3}},examples) is None
    for changes in ({"state":"MONITORING"},{"unknown_gap":True},{"history_incomplete":True}):
        assert schedule(target, examples[:2]+[(examples[2][0]|changes,{"repeat":True},False)]) is None
    assert schedule(target,examples[:2]+[(examples[2][0],{"repeat":False},False)]) is None
    assert schedule(target,examples[:2]+[(examples[2][0],{"repeat":True},True)]) is None
    assert schedule(target,examples)["median_s"] == 12*3600
