"""ASGI kontrakt, autentizace, idempotence a omezení servisního webu."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

from udirna.run import api_app
from udirna.web import password_hash, service_app

TOKEN = "token-owned-by-test-runtime"
ORIGIN = "http://127.0.0.1:8080"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def client(rig, shutdown=None):
    """Vystaví API přes ASGI transport bez povolení síťových socketů."""
    return TestClient(api_app(rig.engine, TOKEN, shutdown), headers=AUTH)


def act(http, path, key, data=None):
    """Odešle příkaz s idempotentním klíčem."""
    return http.post("/api/v1/" + path, headers={"Idempotency-Key": key}, json=data)


def test_internal_api_interlocks(rig):
    http = client(rig)
    assert http.get("/health/ready").status_code == 503
    assert http.get("/health/live").json() == {"live": True}
    assert http.get("/api/v1/status").json()["sensors"]["chamber"]["value_c"] is None
    assert http.post("/api/v1/sessions", headers={"Authorization": "Bearer invalid", "Idempotency-Key": "blocked"}).status_code == 401
    assert http.post("/api/v1/sessions").status_code == 422
    assert act(http, "sessions", "start-missing-measurement").status_code == 409
    rig.tick(85, 12)
    assert http.get("/health/ready").status_code == 200
    assert http.get("/api/v1/status").json()["delta_c"] == 73
    assert act(http, "device/shutdown", "fake-shutdown", {"confirmed": True, "command": "no"}).status_code == 422
    assert act(http, "device/shutdown", "disabled", {"confirmed": True}).status_code == 409


def test_parallel_start_and_retry_consistency(rig):
    http = client(rig)
    rig.tick()
    with ThreadPoolExecutor(max_workers=4) as pool:
        sessions = list(pool.map(lambda i: act(http, "sessions", f"click-{i}").json()["id"], range(8)))
    assert len(set(sessions)) == 1
    assert len([event for event in rig.db.events(sessions[0]) if event["event"] == "session_started"]) == 1
    assert act(http, f"sessions/{sessions[0]}/finish", "click-0").status_code == 409


def test_profiles_keep_separate_history_and_processor_temperature(rig):
    http = client(rig)
    assert http.get("/api/v1/status").json()["profile"] == "smoker"
    rig.tick()
    smoker = act(http, "sessions", "start-smoker").json()
    assert act(http, "profile", "active-profile", {"profile": "sauna"}).status_code == 409
    rig.tick()
    assert act(http, f"sessions/{smoker['id']}/finish", "finish-smoker").status_code == 200
    assert act(http, "profile", "select-sauna", {"profile": "sauna"}).json() == {"profile": "sauna"}
    status = http.get("/api/v1/status").json()
    assert status["session"]["state"] == "IDLE" and status["session"]["id"] is None
    assert rig.db.session(smoker["id"])["state"] == "FINISHED"
    assert act(http, "profile", "invalid-profile", {"profile": "other"}).status_code == 422
    rig.engine.simulated = False
    sauna = act(http, "sessions", "start-sauna").json()
    assert sauna["state"] == "MONITORING"
    assert sauna["started"]["time_quality"] == "unverified"
    rig.engine.ingest({}, {"power_status": 0, "cpu_temperature_c": 42.5})
    rig.tick(chamber=105, ambient=80)
    snapshot = http.get("/api/v1/status").json()
    assert snapshot["profile"] == "sauna"
    assert snapshot["health"]["cpu_temperature_c"] == 42.5
    assert all(snapshot["alarms"][kind]["phase"] != "ACTIVE" for kind in ("REFUEL", "OVERHEAT"))
    assert {row["profile"] for row in rig.db.samples(smoker["id"], 0, 20)} == {"smoker"}
    assert {row["profile"] for row in rig.db.samples(sauna["id"], 0, 20)} == {"sauna"}
    rig.reopen("new-boot")
    assert rig.engine.profile == "sauna"
    assert rig.engine.session["profile"] == "sauna"
    assert rig.engine.session["state"] == "RECOVERY"
    assert rig.engine.session["unknown_gap"]
    rig.tick()
    resumed = act(client(rig), f"sessions/{sauna['id']}/resume", "resume-sauna").json()
    assert resumed["state"] == "MONITORING"
    assert resumed["elapsed_s"] == snapshot["session"]["elapsed_s"]


def test_config_idempotency_and_conflict(rig):
    http = client(rig)
    payload = {"revision": 1, "minimum_c": 65, "target_c": 79, "maximum_c": 94, "horizon_min": 8,
               "intervention_s": 300, "chamber_name": "V udírně", "ambient_name": "Venku", "confirmed": True}
    first = act(http, "config/limits", "limits", payload)
    assert first.json()["config_revision"] == 2
    assert act(http, "config/limits", "limits", payload).json() == first.json()
    assert act(http, "config/limits", "different", payload).status_code == 409
    payload.update(revision=2, maximum_c=60)
    assert act(http, "config/limits", "invalid", payload).status_code == 422


def test_delayed_action_never_changes_new_session(rig):
    old = rig.warm()
    http = client(rig)
    rig.tick(110)
    hot = rig.engine.alarms["OVERHEAT"]["id"]
    assert act(http, f"sessions/{old}/finish", "finish").status_code == 200
    assert act(http, "sessions", "second").status_code == 200
    assert act(http, f"sessions/{old}/refuel", "old-refuel", {"reason": "refuel"}).status_code == 409
    assert act(http, f"alarms/{hot}/acknowledge", "old-ack", {"session_id": old}).status_code == 409


def test_handoff_and_actual_ack_are_separate(rig):
    http = client(rig)
    queued = act(http, "notifications/test", "request-test").json()["id"]
    assert act(http, f"notifications/{queued}/confirm-test", "early").status_code == 409
    claimed = act(http, "notifications/claim", "claim-test").json()["notification"]
    assert claimed["title"].startswith("TEST")
    assert act(http, "notifications/claim", "empty").json()["notification"] is None
    assert act(http, f"notifications/{queued}/dispatch-result", "sent",
               {"handed_off": True, "attempt": claimed["attempt"]}).json()["status"] == "handed_off"
    assert http.get("/api/v1/status").json()["health"]["test_notice"]["acknowledged"] is False
    assert act(http, f"notifications/{queued}/confirm-test", "human").json()["status"] == "user_confirmed"


def test_scoped_export_and_monotonic_service_login(rig):
    identifier = rig.warm()
    rig.tick()
    app = service_app(rig.engine, ORIGIN, "http://127.0.0.1:8123", "a0" * 16,
                      password_hash("service-test", "a0" * 16), None)
    http = TestClient(app, base_url=ORIGIN)
    assert http.get("/").status_code == 200
    assert http.get("/api/v1/status").status_code == 404
    assert http.get(f"/export/{identifier}/csv").status_code == 401
    assert http.post("/login", json={"password": "service-test"}).status_code == 403
    assert http.post("/login", headers={"Origin": "http://outside.invalid"}, json={"password": "service-test"}).status_code == 403
    assert http.get("/", headers={"Host": "outside.invalid"}).status_code == 403
    signed = http.post("/login", headers={"Origin": ORIGIN}, json={"password": "service-test"})
    assert signed.status_code == 200
    assert "httponly" in signed.headers["set-cookie"].lower()
    rig.clock.wall -= 3600
    assert "Stáhnout CSV" in http.get("/history").text
    export = http.get(f"/export/{identifier}/json")
    assert export.json()["session"]["id"] == identifier
    assert export.json()["samples"] and export.json()["events"]
    assert export.headers["content-disposition"].startswith("attachment;")
    assert "raw_c" in http.get(f"/export/{identifier}/csv").text
    rig.clock.step(1801)
    assert http.get(f"/export/{identifier}/json").status_code == 401


def test_clock_requires_trusted_origin_auth_and_integer(rig):
    epochs = []
    app = service_app(rig.engine, ORIGIN, "http://127.0.0.1:8123", "b0" * 16,
                      password_hash("service-test", "b0" * 16), epochs.append)
    http = TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
    assert http.post("/clock", json={"epoch": 1795842000}).status_code == 401
    assert http.post("/login", json={"password": "service-test"}).status_code == 200
    assert http.post("/clock", json={"epoch": "1795842000"}).status_code == 422
    assert http.post("/clock", json={"epoch": 1795842000}).status_code == 200
    assert epochs == [1795842000]


def test_fake_shutdown_requires_expected_session_and_finished_stored(rig):
    identifier = rig.warm()
    call = []
    http = client(rig, shutdown=lambda: call.append(rig.db.session(identifier)["state"]))
    assert act(http, "device/shutdown", "wrong-session", {"confirmed": True}).status_code == 409
    assert act(http, "device/shutdown", "shutdown", {"confirmed": True, "session_id": identifier}).status_code == 200
    assert call == ["FINISHED"]
    assert act(http, "sessions", "second-start").status_code == 409
    assert act(http, "device/shutdown", "shutdown", {"confirmed": True, "session_id": identifier}).status_code == 200
    assert call == ["FINISHED"]
    rig.reopen("fresh-boot")
    http = client(rig, shutdown=lambda: call.append("unexpected"))
    assert act(http, "device/shutdown", "shutdown", {"confirmed": True, "session_id": identifier}).status_code == 409
    assert call == ["FINISHED"]


def test_live_json_export_is_paged_and_frozen_when_recording_continues(rig):
    import json
    from udirna.api import json_pages

    identifier = rig.warm()
    for _ in range(120):
        rig.engine.record("diagnostic_test")
        rig.tick()
    samples = rig.db.samples(identifier, 0, 1000)
    events = rig.db.events(identifier)
    assert len(samples) > 240 and len(events) > 80
    chunks = json_pages(rig.engine, identifier, rig.engine.status()["session"],
                        rig.engine.sample_seq, rig.db.last_event_sequence(identifier))
    first = next(chunks)
    rig.engine.record("after_cutoff")
    rig.tick(72, 12)
    remaining = list(chunks)
    assert len(remaining) >= 9
    payload = json.loads(first + "".join(remaining))
    assert payload["samples"] == samples
    assert payload["events"] == events


def test_switching_profile_clears_live_batch_but_keeps_fuel_record(rig):
    identifier = rig.warm()
    rig.engine.intervene(identifier, "refuel", None)
    rig.engine.finish(identifier)
    rig.tick()
    rig.engine.mutate("switch-test", "sauna", lambda: rig.engine.set_profile("sauna"))
    rig.reopen("new-boot")
    status = rig.engine.status()
    assert status["profile"] == "sauna" and status["session"]["id"] is None
    assert not status["session"].get("last_refuel")
    assert rig.db.session(identifier)["last_refuel"]
