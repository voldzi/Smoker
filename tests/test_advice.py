"""Regression cases for the 14 h audit, local predictions and scoped viewing."""

from math import sin
from fastapi.testclient import TestClient
import pytest
from udirna.advice import power_state
from udirna.web import service_app, password_hash


def web(rig):
    origin = "https://192.168.1.31:9080"
    app = service_app(rig.engine, origin, None, "01" * 16, password_hash("example", "01" * 16), None)
    client = TestClient(app, base_url=origin, headers={"origin": origin})
    client.post("/login", json={"password": "example"}).raise_for_status()
    return client


def test_power_states():
    assert [power_state(i) for i in [None, 0x50005, 0x50000, 0, 4]] == [
        "unknown", "low", "previous", "normal", "limited"]


def test_observer_grant_is_read_only_scoped_and_revocable(rig):
    identifier = rig.warm()
    client = web(rig)
    client.post("/monitor/view", json={"enable": True}).raise_for_status()
    rig.clock.step(1800)
    assert 'data-write="0"' in client.get("/monitor/snapshot").text
    assert client.post("/profile", json={"profile": "sauna"}).status_code == 401
    assert client.get("/monitor/series/" + identifier).status_code == 401
    client.post("/monitor/view", json={"enable": False}).raise_for_status()
    assert client.get("/monitor/snapshot").status_code == 401
    client = web(rig)
    client.post("/monitor/view", json={"enable": True}).raise_for_status()
    rig.clock.step(1900)
    rig.engine.finish(identifier)
    rig.tick()
    rig.engine.start()
    assert client.get("/monitor/snapshot").status_code == 401


def test_whole_shift_web_and_both_clients(rig):
    rig.tick()
    identifier = rig.engine.start()["id"]
    for i in range(1, 10081):
        rig.tick(80 + 3 * sin(i / 127), 10 + sin(i / 716))
        if i in (150, 4250, 9860, 10020):
            rig.engine.intervene(identifier, "refuel")
    rig.engine.finish(identifier)
    rig.engine._save()
    client = web(rig)
    readings, events, cursor, audit = [], [], 0, 0
    while cursor is not None or audit is not None:
        data = client.get("/monitor/series/" + identifier, params={
            "after": cursor or 0, "event_after": audit or 0, "samples": cursor is not None,
            "events": audit is not None}).raise_for_status().json()
        readings.extend(data["values"])
        events.extend((data["events"] or {}).get("items", []))
        cursor, audit = data["after"], (data["events"] or {}).get("next_after")
    assert len(readings) == 20160
    assert (readings[0][0], readings[-1][0]) == (5, 50400)
    assert [e["session_elapsed_s"] for e in events if e["reason"] == "refuel"] == [750, 21250, 49300, 50100]
    assert round(min(x[2] for x in readings if x[1]), 1) == 9
    assert round(max(x[2] for x in readings if not x[1]), 1) == 83


def cool(rig, rate=1, initial=79):
    for i in range(61):
        rig.tick(initial - rate * i / 12, 6)
    return rig.engine.status()["fuel_advice"]


def test_learning_requires_observed_recovery_and_persists(rig):
    for step in range(3):
        identifier = rig.warm()
        advice = cool(rig)
        assert not advice["learned"] and advice["examples"] == step
        assert advice["limit_min"] == 9
        rig.engine.intervene(identifier, "refuel")
        assert rig.engine.status()["fuel_advice"]["state"] == "protected"
        for i in range(1, 181):
            rig.tick(74 - min(i, 12) / 12 + max(0, i - 12) / 12, 6)
        rig.engine.finish(identifier)
        rig.engine._save()
    rig.reopen("second-boot")
    rig.warm()
    learned = cool(rig)
    assert learned["learned"] and learned["examples"] == 3
    assert learned["response_min"] == 1.5
    assert learned["early_min"] > advice["early_min"]
    assert rig.engine.alarms["REFUEL"]["phase"] == "ACTIVE"


@pytest.mark.parametrize("reason", ["door", "gap", "config", "error", "reboot"])
def test_censored_response_never_becomes_a_lesson(rig, reason):
    identifier = rig.warm()
    cool(rig)
    rig.engine.intervene(identifier, "refuel")
    rig.tick(74)
    if reason == "door":
        rig.engine.intervene(identifier, "door")
    elif reason == "gap":
        rig.tick(72, seconds=100)
    elif reason == "config":
        rig.engine.set_config(rig.engine.revision, rig.settings.model_copy(update={"minimum_c": 66}))
    elif reason == "error":
        rig.tick(None)
    else:
        rig.reopen("next-boot")
    assert rig.engine.response is None and not rig.engine.responses


def test_slow_cooling_reversal_and_missing_probe(rig):
    rig.warm()
    assert cool(rig, 0.1, 66)["state"] == "check"
    for _ in range(14):
        rig.tick(68)
    assert rig.engine.status()["fuel_advice"]["state"] not in ("check", "estimate")
    rig.tick(None)
    assert rig.engine.status()["fuel_advice"]["state"] == "unavailable"

def test_paired_errors_compare_the_same_instant_and_weight_each_batch_once():
    from udirna.fuel_study import adaptive_summary

    def result(identifier, actual):
        return {"session_id": identifier, "actual_min": actual, "case": {
            "comparison": {"offset_min": 2, "baseline_min": 10, "limit_min": 8}}}

    scores = adaptive_summary(
        [result("a", 9), result("a", 11), result("b", 12), result("c", 1), {"case": {}}],
        [{"session_id": "a", "predicted_delay_min": 3, "delay_s": 180},
         {"session_id": "b", "predicted_delay_min": None, "delay_s": 90},
         {"session_id": "c", "predicted_delay_min": 2, "delay_s": None}])
    assert scores["limit"] == {"sessions": 2, "baseline_mae": 1.0, "model_mae": 1.5}
    assert scores["response"] == {"sessions": 1, "baseline_mae": 2.0, "model_mae": 0.0}


def test_paired_limit_visible_after_finish_even_without_weather(rig):
    identifier = rig.warm()
    cool(rig)
    for i in range(1, 110):
        rig.tick(74 - i / 12, 6)
    client = web(rig)
    assert "Čekáme na souvislý pokles" in client.get("/service").text
    rig.engine.finish(identifier)
    rig.engine._save()
    assert "Počet dávek pro porovnání je 1." in client.get("/service").text
    assert "Batches compared: 1." in client.get("/service?lang=en").text
    rig.engine.session["history_incomplete"] = True
    rig.engine._save()
    assert not rig.db.fuel_results("")


def test_learned_response_is_scored_only_on_subsequent_observations(rig):
    from udirna.fuel_study import adaptive_summary

    for _ in range(4):
        identifier = rig.warm()
        cool(rig)
        rig.engine.intervene(identifier, "refuel")
        for i in range(1, 181):
            rig.tick(74 - min(i, 12) / 12 + max(0, i - 12) / 12, 6)
        rig.engine.finish(identifier)
        rig.engine._save()
    assert adaptive_summary([], rig.db.fuel_responses())["response"] == {
        "sessions": 1, "baseline_mae": 3.5, "model_mae": 0.0}

def test_walk_time_survives_legacy_settings_rewrite_and_failed_write(rig):
    import json

    rig.engine.set_config(rig.engine.revision, rig.settings.model_copy(update={"walk_min": 7}))
    rig.engine._save()
    raw = json.loads(rig.db.db.execute("SELECT payload FROM equipment WHERE id=1").fetchone()[0])
    assert "walk_min" not in raw["settings"]
    raw["settings"]["target_c"] = 81
    with rig.db.transaction():
        rig.db.db.execute("UPDATE equipment SET payload=? WHERE id=1", (json.dumps(raw),))
    rig.reopen("upgraded-again")
    assert rig.engine.settings.target_c == 81 and rig.engine.settings.walk_min == 7
    state = rig.db.restore()
    state["settings"]["walk_min"] = 15
    with pytest.raises(RuntimeError):
        with rig.db.transaction():
            rig.db.save(state, None, [], [])
            raise RuntimeError("interrupted write")
    assert rig.db.restore()["settings"]["walk_min"] == 7
