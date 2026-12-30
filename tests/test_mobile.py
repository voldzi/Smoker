"""Ověření hranice nativního API, místních oznámení a záložního přehledu."""

import base64
import hashlib
import hmac
import ssl

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from udirna.run import MobileRuntime, Runtime, api_app, mobile_app
from udirna.web import password_hash, service_app

TOKEN = "test-mobile-token-different-from-internal"
PORT = 8443
ORIGIN = f"https://192.168.50.20:{PORT}"
API = "/api/v1"


def mobile_config(**overrides):
    """Staré testovací klíče lze ověřit na ASGI bez certifikátu pro párování."""
    values = {"ip": "192.168.50.20", "port": PORT, "token": TOKEN,
              "certificate": "/tmp/certificate.pem", "private_key": "/tmp/server.pem"}
    return MobileRuntime(**(values | overrides))


def client(rig, clock=None):
    """Vytvoří nativního klienta s pravým hostitelem a partnerovým tokenem."""
    return TestClient(mobile_app(rig.engine, mobile_config(), clock), base_url=ORIGIN,
                      headers={"Authorization": f"Bearer {TOKEN}"})


def action(http, path, key, data=None):
    """Odešle mutaci s opakovatelnou identitou."""
    return http.post(API + path, headers={"Idempotency-Key": key}, json=data)


def test_pairing_proof_authenticates_public_leaf_without_exposing_secrets(rig, tmp_path):
    """Stejný veřejný doklad lze načíst opakovaně bez přístupu k měřením."""
    password = base64.urlsafe_b64encode(bytes(range(32))).decode().rstrip("=")
    leaf_der = b"listovy certifikat pro test formatu dokladu"
    certificate = tmp_path / "chain.pem"
    certificate.write_text(ssl.DER_cert_to_PEM_cert(leaf_der) + ssl.DER_cert_to_PEM_cert(b"dalsi cast retezce"))
    app = mobile_app(rig.engine, mobile_config(token=password, certificate=certificate))
    http = TestClient(app, base_url=ORIGIN)
    path = API + "/pairing-proof"
    response = http.get(path).raise_for_status()
    fingerprint = hashlib.sha256(leaf_der).hexdigest()
    mac = hmac.new(password.encode(), ("udirna:pairing:v1:" + fingerprint).encode(), "sha256").hexdigest()
    assert response.json() == {"certificate_sha256": fingerprint, "mac": mac}
    assert response.headers["cache-control"] == "no-store"
    assert password not in response.text
    assert http.get(path, headers={"Host": "outside.invalid"}).status_code == 403
    assert TestClient(app, base_url=ORIGIN.replace("https:", "http:")).get(path).status_code == 403
    assert http.post(path).status_code == 405
    assert http.get(API + "/status").status_code == 401
    assert action(http, "/notifications/claim", "unauthorized-claim").status_code == 401
    assert TestClient(api_app(rig.engine, password), base_url=ORIGIN).get(path).status_code == 404
    assert "security" not in app.openapi()["paths"][path]["get"]
    certificate.unlink()
    assert http.get(path).json() == response.json()


@pytest.mark.parametrize("password", ["short-manual-pairing-password", "A" * 42 + "B"])
def test_pairing_proof_requires_canonical_256_bit_generated_key(rig, password):
    """Pro starý nebo nekanonický formát se certifikát k párování vůbec neotevírá."""
    http = TestClient(mobile_app(rig.engine, mobile_config(token=password)), base_url=ORIGIN)
    assert http.get(API + "/pairing-proof").status_code == 404
    assert http.get(API + "/status", headers={"Authorization": f"Bearer {password}"}).status_code == 200


def test_native_boundary_exposes_only_mobile_actions(rig):
    rig.tick(80, 14)
    http = client(rig)
    assert http.get(API + "/status").json()["sensors"]["ambient"]["value_c"] == 14
    paired = http.get(API + "/status")
    assert paired.headers["cache-control"] == "no-store"
    assert TOKEN not in paired.text
    assert http.get(API + "/status", headers={"Authorization": "Bearer internal-secret"}).status_code == 401
    assert http.get(API + "/status", headers={"Host": "outside.invalid"}).status_code == 403
    assert http.get(API + "/config").status_code == 404
    assert http.put(API + "/config").status_code == 404
    assert action(http, "/device/shutdown", "should-not-exist").status_code == 404
    assert http.get("/openapi.json").status_code == 404
    assert http.post(API + "/config/limits", content=b"x" * 4097).status_code == 413


def test_mobile_runtime_requires_separate_local_credentials_and_listener():
    values = {"source": "simulator", "database": "db.sqlite", "salt": "00" * 16, "verifier": "00" * 64,
              "token": "internal-token-does-not-match-mobile"}
    assert Runtime(**values, mobile=mobile_config()).mobile.port == PORT
    with pytest.raises(ValidationError, match="rozdílné přístupové"):
        Runtime(**(values | {"token": TOKEN}), mobile=mobile_config())
    with pytest.raises(ValidationError, match="port musí být rozdílné"):
        Runtime(**values, mobile=mobile_config(port=8765))
    with pytest.raises(ValidationError, match="privátní IPv4"):
        mobile_config(ip="0.0.0.0")
    with pytest.raises(ValidationError, match="absolutní cestu"):
        mobile_config(certificate="certificate.pem")


def test_mobile_alarm_lifecycle_and_durable_testing(rig):
    http = client(rig)
    queued = action(http, "/notifications/test", "mobile-queue").json()
    assert action(http, "/notifications/test", "mobile-queue").json() == queued
    notice = action(http, "/notifications/claim", "mobile-claim").json()["notification"]
    assert notice["id"] == queued["id"] and notice["kind"] == "TEST"
    assert action(http, f"/notifications/{notice['id']}/confirm-test", "before-delivery").status_code == 409
    handed_off = action(http, f"/notifications/{notice['id']}/dispatch-result", "mobile-delivery",
                        {"attempt": notice["attempt"], "handed_off": True})
    assert handed_off.json()["status"] == "handed_off"
    assert action(http, "/notifications/claim", "no-new-alarm").json()["notification"] is None
    assert action(http, f"/notifications/{notice['id']}/confirm-test", "physical-user").json()["status"] == "user_confirmed"


def test_mobile_history_and_idempotent_operator_actions(rig):
    http = client(rig)
    assert http.get(API + "/sessions").json() == {"items": []}
    rig.tick()
    start = action(http, "/sessions", "mobile-session-start").json()
    assert action(http, "/sessions", "mobile-session-start").json() == start
    identifier = start["id"]
    rig.tick(80, 10)
    assert http.get(API + "/sessions").json()["items"][0]["id"] == identifier
    history = http.get(f"{API}/sessions/{identifier}/samples?limit=1").json()
    assert len(history["items"]) == 1 and history["next_after"] == history["items"][0]["seq"]
    assert http.get(f"{API}/sessions/{identifier}/export?format=json").json()["session"]["id"] == identifier
    assert action(http, f"/sessions/{identifier}/finish", "mobile-finish").json()["state"] == "FINISHED"


def test_mobile_history_events_page_scopes_and_projects_audit(rig):
    """Kurzorem projde i skrytou událost a nevrátí audit jiné seance."""
    http = client(rig)
    rig.tick()
    first_id = action(http, "/sessions", "events-first-session").json()["id"]
    notice_id = action(http, "/notifications/test", "events-internal-notice").json()["id"]
    action(http, f"/sessions/{first_id}/refuel", "events-refuel", {"reason": "refuel"}).raise_for_status()
    rig.tick(110, 12)
    alarm_id = rig.engine.alarms["OVERHEAT"]["id"]
    action(http, f"/alarms/{alarm_id}/acknowledge", "events-ack", {"session_id": first_id}).raise_for_status()
    action(http, f"/sessions/{first_id}/finish", "events-finish").raise_for_status()
    rig.tick(None, 12)
    rig.tick(80, 12)
    # Current devices separate idle errors. Also exercise the 0.3.2 database
    # shape, where a late reading error was tied to the last finished batch.
    assert rig.db.events(first_id)[-1]["event"] == "session_finished"
    with rig.db.transaction():
        copied = rig.db.db.execute(
            "INSERT INTO events(session_id,payload) SELECT ?, json_set(payload,'$.session_id',?) "
            "FROM events WHERE session_id IS NULL AND json_extract(payload,'$.event')='sensor_read_error' LIMIT 1",
            (first_id, first_id),
        )
        assert copied.rowcount == 1
    assert any(event["event"] == "sensor_read_error" for event in rig.db.events(first_id))
    second_id = action(http, "/sessions", "events-second-session").json()["id"]
    action(http, f"/sessions/{second_id}/refuel", "events-door", {"reason": "door"}).raise_for_status()

    path = f"{API}/sessions/{first_id}/events"
    first_page = http.get(path, params={"limit": 1}).raise_for_status().json()
    assert [item["kind"] for item in first_page["items"]] == ["session_started"]
    hidden_page = http.get(path, params={"after": first_page["next_after"], "limit": 1}).json()
    assert hidden_page["items"] == [] and hidden_page["next_after"] > first_page["next_after"]
    response = http.get(path, params={"after": hidden_page["next_after"], "limit": 5}).raise_for_status()
    page = response.json()
    assert response.headers["cache-control"] == "no-store"
    assert page["next_after"] is None
    items = page["items"]
    assert [item["kind"] for item in items] == ["intervention", "alarm_active", "alarm_acknowledged", "session_finished"]
    assert [item["seq"] for item in items] == sorted({item["seq"] for item in items})
    assert (items[0]["reason"], items[1]["alarm_kind"], items[1]["alarm_id"]) == ("refuel", "OVERHEAT", alarm_id)
    assert items[2]["alarm_id"] == alarm_id
    assert items[0]["utc"] and items[0]["boot_id"] == "test-boot" and items[0]["monotonic_s"] is not None
    assert set(items[1]) == {
        "seq", "utc", "kind", "reason", "alarm_kind", "alarm_id", "time_quality", "boot_id", "monotonic_s",
        "session_elapsed_s",
    }
    assert http.get(path, params={"after": items[-1]["seq"]}).json() == {"items": [], "next_after": None}
    assert notice_id not in response.text and TOKEN not in response.text
    second = http.get(f"{API}/sessions/{second_id}/events").raise_for_status().json()
    assert [item["reason"] for item in second["items"] if item["kind"] == "intervention"] == ["door"]
    assert http.get(path, headers={"Authorization": "Bearer internal-secret"}).status_code == 401
    assert http.get(f"{API}/sessions/{'0' * 32}/events").status_code == 404
    assert http.get(path, params={"limit": 251}).status_code == 422
    assert http.get(path, params={"after": 2**63}).status_code == 422


def test_mobile_clock_validation_and_retry(rig):
    epochs = []

    def synchronize(epoch):
        epochs.append(epoch)
        rig.engine.time_quality = lambda: "user_synced"

    http = client(rig, synchronize)
    assert action(http, "/device/clock", "not-int", {"epoch": "1795842000"}).status_code == 422
    assert action(http, "/device/clock", "outside-bounds", {"epoch": 1200}).status_code == 422
    assert action(http, "/device/clock", "set", {"epoch": 1795842000}).json() == {"ok": True}
    assert action(http, "/device/clock", "set", {"epoch": 1795842000}).json() == {"ok": True}
    assert action(http, "/device/clock", "extra", {"epoch": 1795843000}).status_code == 409
    assert epochs == [1795842000]


def test_safari_monitor_requires_service_login_and_shows_freshness(rig):
    web_origin = "http://192.168.50.20:8080"
    salt = "a0" * 16
    password = "safari-service-test"
    app = service_app(rig.engine, web_origin, None, salt, password_hash(password, salt), None)
    http = TestClient(app, base_url=web_origin, follow_redirects=False)
    assert http.get("/monitor").status_code == 303
    assert http.get("/monitor/snapshot").status_code == 401
    assert http.get(API + "/status").status_code == 404
    assert http.post("/login", json={"password": password}, headers={"Origin": web_origin}).status_code == 200
    assert 'href="/monitor"' in http.get("/").text
    assert "Otevřít Home Assistant" not in http.get("/").text
    rig.tick(83.2, 11.1)
    result = http.get("/monitor")
    assert "83,2" in result.text and "11,1" in result.text
    assert "Aktuální" in result.text and "Pracovní teploty" in result.text
    assert "Orientačně k dolní mezi" not in result.text
    assert "Interval snímání" in result.text
    assert password not in result.text and TOKEN not in result.text
    assert result.headers["cache-control"] == "no-store"
    rig.clock.step(rig.engine.settings.stale_s + 1)
    fragment = http.get("/monitor/snapshot").text
    assert "Zastaralý údaj" in fragment and "Poslední známá hodnota 83,2 °C" in fragment
    rig.clock.step(1801)
    assert http.get("/monitor/snapshot").status_code == 401


def test_measurement_change_is_scoped_validated_and_durable(rig):
    from udirna.run import api_app

    http = client(rig)
    path = "/config/measurement"
    assert http.get(API + "/status").json()["health"]["measurement_interval_write"] is True
    anonymous = TestClient(mobile_app(rig.engine, mobile_config()), base_url=ORIGIN)
    assert action(anonymous, path, "anonymous", {"revision": 1, "interval_s": 3}).status_code == 401
    internal = TestClient(api_app(rig.engine, TOKEN), headers={"Authorization": "Bearer " + TOKEN})
    assert action(internal, path, "loopback", {"revision": 1, "interval_s": 3}).status_code == 404
    assert http.get(API + "/config").status_code == 404
    for interval in (2, 16, "5", True):
        assert action(http, path, "range", {"revision": 1, "interval_s": interval}).status_code == 422
    assert action(http, path, "extra", {"revision": 1, "interval_s": 3, "stale_s": 20}).status_code == 422
    original = rig.engine.settings.model_dump()
    request = {"revision": 1, "interval_s": 10}
    result = action(http, path, "write", request)
    assert result.status_code == 200 and result.json() == {"config_revision": 2, "interval_s": 10}
    assert rig.engine.settings.model_dump() == original | {"interval_s": 10}
    assert action(http, path, "write", request).json() == result.json()
    assert action(http, path, "write", request | {"interval_s": 11}).status_code == 409
    assert action(http, path, "stale", request).status_code == 409
    assert http.get(API + "/status").json()["config_revision"] == 2
    rig.reopen("test-boot")
    assert rig.engine.settings.interval_s == 10 and rig.engine.revision == 2
    assert action(client(rig), path, "write", request).json() == result.json()
    rig.engine.set_config(2, rig.engine.settings.model_copy(update={"interval_s": 5, "stale_s": 10}))
    assert action(client(rig), path, "too-stale", {"revision": 3, "interval_s": 6}).status_code == 422
    assert rig.engine.settings.interval_s == 5


def test_cadence_restarts_regression_and_preserves_active_overheat(rig):
    identifier = rig.warm()
    for i in range(61):
        rig.tick(84 - i * .04)
    assert rig.engine.status()["trend"]["slope_c_min"] is not None
    http = client(rig)
    assert action(http, "/config/measurement", "slow", {"revision": 1, "interval_s": 15}).status_code == 200
    status = rig.engine.status()
    assert status["sensors"]["chamber"]["quality"] == "valid"
    assert status["trend"]["unavailable_reason"] == "insufficient_samples"
    for i in range(21):
        rig.tick(81 - i * .1, seconds=15)
    rows = [row for row in rig.db.samples(identifier, 0, 500) if row["role"] == "chamber"]
    assert rows[-1]["monotonic_s"] - rows[-2]["monotonic_s"] == 15
    assert rig.engine.status()["trend"]["slope_c_min"] is not None
    for _ in range(4):
        rig.tick(103, seconds=15)
    alarm = rig.engine.status()["alarms"]["OVERHEAT"]
    assert alarm["phase"] == "ACTIVE"
    assert action(http, "/config/measurement", "fast", {"revision": 2, "interval_s": 3}).status_code == 200
    rig.tick(None, seconds=3)
    current = rig.engine.status()
    assert current["trend"]["unavailable_reason"] == "invalid_current_sample"
    assert current["alarms"]["OVERHEAT"]["id"] == alarm["id"]


def test_running_measurement_uses_new_cadence_and_keeps_in_flight_sample(rig):
    import asyncio
    import json
    import threading

    from udirna.models import Reading
    from udirna.run import ScaledClock, measure

    entered = threading.Event()
    release = threading.Event()

    class Probe:
        def read(self, settings, elapsed):
            if not entered.is_set():
                entered.set()
                assert release.wait(2)
            return {"chamber": Reading(80), "ambient": Reading(12)}

    def change_interval(seconds):
        engine = rig.engine
        engine.mutate(f"interval-{seconds}", str(seconds), lambda: engine.set_config(
            engine.revision, engine.settings.model_copy(update={"interval_s": seconds})))

    async def verify():
        speed = 8
        rig.engine.clock = ScaledClock(speed)
        rig.engine.started = rig.engine.now()
        change_interval(15)
        stop = asyncio.Event()
        task = asyncio.create_task(measure(rig.engine, Probe(), stop, speed))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            change_interval(3)
            release.set()
            while rig.engine.sample_seq < 8:
                assert not task.done()
                await asyncio.sleep(.02)
        finally:
            release.set()
            stop.set()
            await task
        rows = rig.db.db.execute("SELECT payload FROM samples WHERE role='chamber' ORDER BY seq").fetchall()
        epochs = [json.loads(row[0])["monotonic_s"] for row in rows]
        assert epochs[0] - rig.engine.started < 2
        assert all(1.5 <= b - a <= 5 for a, b in zip(epochs, epochs[1:])), epochs

    asyncio.run(asyncio.wait_for(verify(), timeout=5))


def test_history_is_read_only_and_indexes_events_by_sample_window(rig, monkeypatch):
    identifier = rig.warm()
    rig.engine.intervene(identifier, "refuel", None)
    for i in range(110):
        rig.tick(81, 10)
    rig.engine.intervene(identifier, "door", None)
    rig.tick(None, 11)
    # A real clock advances between freezing the duration and recording the audit row.
    record = rig.engine.record

    def delayed_finish(event, **data):
        if event == "session_finished":
            rig.clock.step(0.001)
        record(event, **data)

    monkeypatch.setattr(rig.engine, "record", delayed_finish)
    assert action(client(rig), f"/sessions/{identifier}/finish", "history-finish").status_code == 200
    rig.engine.record("settings_changed")
    rig.engine._save()
    origin = "http://192.168.50.20:8080"
    password = "history-test-password"
    salt = "a0" * 16
    web = TestClient(service_app(rig.engine, origin, None, salt, password_hash(password, salt), None), base_url=origin)
    route = f"/monitor/history/{identifier}"
    assert web.get(route).status_code == 401
    assert web.post("/login", json={"password": password}, headers={"Origin": origin}).status_code == 200
    assert 'href="/history"' in web.get("/monitor").text
    assert 'id="history-session"' in web.get("/history").text
    first = web.get(route).json()
    cursor = first["samples"]["next_after"]
    assert len(first["samples"]["items"]) == 240 and cursor
    assert all(row["session_elapsed_s"] is not None for row in first["samples"]["items"])
    assert "refuel" in [event["reason"] for event in first["events"]["items"]]
    assert "session_finished" not in [event["kind"] for event in first["events"]["items"]]
    latter = web.get(route, params={"after": cursor}).json()
    assert latter["samples"]["next_after"] is None
    assert all(row["seq"] > cursor for row in latter["samples"]["items"])
    assert "door" in [event["reason"] for event in latter["events"]["items"]]
    assert latter["samples"]["items"][-2]["quality"] == "error"
    kinds = [event["kind"] for event in latter["events"]["items"]]
    assert kinds.count("session_finished") == 1
    assert kinds[-1] == "session_finished"
    assert web.get(f"/export/{identifier}/csv").status_code == 200
    assert web.post(API + "/config/measurement", json={"revision": 1, "interval_s": 3},
                    headers={"Origin": origin}).status_code == 404


def test_probe_assignment_follows_identity_and_keeps_history(rig):
    from udirna.run import api_app

    old = rig.engine.settings
    rig.engine.set_config(1, old.model_copy(update={
        "chamber": old.chamber.model_copy(update={"offset_c": 1.5}),
        "ambient": old.ambient.model_copy(update={"offset_c": -2}),
    }))
    session = rig.warm()
    rig.engine.finish(session)
    previous = rig.db.samples(session, 0, 500)
    assert any(row["role"] == "chamber" and row["sensor_id"] == "sim-chamber" for row in previous)
    rig.tick(75, 10)
    http = client(rig)
    anonymous = TestClient(mobile_app(rig.engine, mobile_config()), base_url=ORIGIN)
    assert anonymous.get(API + "/probes").status_code == 401
    internal = TestClient(api_app(rig.engine, TOKEN), headers={"Authorization": "Bearer " + TOKEN})
    assert internal.get(API + "/probes").status_code == 404
    assert http.get(API + "/status").json()["health"]["probe_assignment_write"] is True
    listing = http.get(API + "/probes").json()
    assert [item["sensor_id"] for item in listing["items"]] == ["sim-ambient", "sim-chamber"]
    assert not listing["confirmed"] and listing["editable"]
    request = {"revision": 2, "chamber_id": "sim-ambient", "ambient_id": "sim-chamber", "confirmed": True}
    path = "/config/probes"
    assert action(http, path, "duplicate", request | {"ambient_id": "sim-ambient"}).status_code == 422
    assert action(http, path, "unknown", request | {"ambient_id": "28-000000000000"}).status_code == 422
    assert action(http, path, "revision", request | {"revision": 1}).status_code == 409
    assert action(http, path, "simulate-unconfirmed", request | {"confirmed": False}).status_code == 422
    assert action(anonymous, path, "anonymous", request).status_code == 401
    rig.tick(None, 10)
    bad_probe = http.get(API + "/probes").json()["items"][1]
    assert bad_probe["quality"] == "error" and bad_probe["raw_c"] is None
    assert action(http, path, "invalid", request).status_code == 422
    rig.tick()
    assert rig.engine.points["chamber"]
    result = action(http, path, "swap", request)
    assert result.status_code == 200
    changed = result.json()
    assert changed["confirmed"] and changed["config_revision"] == 3
    assert changed["chamber"]["sensor_id"] == old.ambient.sensor_id and changed["chamber"]["offset_c"] == -2
    assert changed["chamber"]["name"] == old.chamber.name and changed["ambient"]["name"] == old.ambient.name
    assert changed["ambient"]["offset_c"] == 1.5
    assert all(not points for points in rig.engine.points.values())
    assert action(http, path, "swap", request).json() == changed
    assert rig.db.samples(session, 0, 500) == previous
    rig.reopen("test-boot")
    assert rig.engine.settings.chamber.sensor_id == old.ambient.sensor_id
    assert rig.engine.probe_roles_confirmed
    assert action(client(rig), path, "swap", request).json() == changed
    rig.tick()
    rig.engine.start()
    assert client(rig).get(API + "/probes").json()["editable"] is False
    assert action(client(rig), path, "active", request | {"revision": 3}).status_code == 409


def test_w1_inventory_uses_stable_ids_and_marks_disappeared_probe(rig, tmp_path):
    from udirna.models import Reading
    from udirna.sensors import W1Source

    first = "28-000000000001"
    second = "28-000000000002"
    root = tmp_path / "sysfs"
    root.mkdir()
    paths = {}
    for identifier, temperature in ((second, 9000), (first, 25000)):
        folder = root / identifier
        folder.mkdir()
        paths[identifier] = folder / "w1_slave"
        paths[identifier].write_text(f"00 : crc=00 YES\n00 t={temperature}\n")
    (root / "w1_bus_master1").mkdir()
    source = W1Source(root)
    settings = rig.engine.settings
    settings = settings.model_copy(update={
        "chamber": settings.chamber.model_copy(update={"sensor_id": first}),
        "ambient": settings.ambient.model_copy(update={"sensor_id": second}),
    })
    rig.engine.set_config(1, settings)
    rig.engine.simulated = False
    rig.engine.probe_ids = source.discover()
    assert source.read(settings, 0) == {"chamber": Reading(25), "ambient": Reading(9)}
    rig.engine.ingest(source.read(settings, 0))
    http = client(rig)
    expected = [(first, 25), (second, 9)]
    assert [(p["sensor_id"], p["raw_c"]) for p in http.get(API + "/probes").json()["items"]] == expected
    paths[first].rename(paths[first].with_name("unplugged"))
    rig.engine.probe_ids = source.discover()
    rig.engine.ingest(source.read(settings, 0))
    listing = http.get(API + "/probes").json()
    assert listing["items"][0]["quality"] == "unavailable" and listing["items"][0]["raw_c"] is None
    assert listing["chamber"]["sensor_id"] == first
    rig.clock.step(31)
    assert http.get(API + "/probes").json()["items"][1]["quality"] == "stale"


def test_lan_listener_checks_source_host_and_token(rig):
    from udirna.run import LANMobileRuntime

    lan = LANMobileRuntime(ip="192.168.18.25", clients="192.168.18.0/24",
                           vpn_clients="192.168.51.0/24",
                           token=TOKEN, certificate="/tmp/lan-cert.pem",
                           private_key="/tmp/lan-key.pem")
    app = mobile_app(rig.engine, lan, clients=lan.client_networks)
    origin = "https://192.168.18.25:8444"
    approved = TestClient(app, base_url=origin, client=("192.168.18.26", 55000))
    external = TestClient(app, base_url=origin, client=("192.168.19.26", 55000))
    vpn = TestClient(app, base_url=origin, client=("192.168.51.26", 55000))
    endpoint = API + "/status"
    credentials = {"Authorization": f"Bearer {TOKEN}"}
    assert approved.get(endpoint).status_code == 401
    assert approved.get(endpoint, headers=credentials).status_code == 200
    assert vpn.get(endpoint).status_code == 401
    assert vpn.get(endpoint, headers=credentials).status_code == 200
    assert external.get(endpoint, headers=credentials | {"X-Forwarded-For": "192.168.18.26"}).status_code == 403
    assert approved.get(endpoint, headers=credentials | {"Host": "outside.invalid"}).status_code == 403
    with pytest.raises(ValidationError):
        LANMobileRuntime.model_validate(lan.model_dump() | {"clients": "192.168.19.0/24"})
    for outside in ("0.0.0.0/0", "127.0.0.0/8", "192.168.18.0/24", "10.43.0.0/24"):
        with pytest.raises(ValidationError):
            LANMobileRuntime.model_validate(lan.model_dump() | {"vpn_clients": outside})


def test_lan_web_requires_local_origin_and_secure_session(rig):
    from ipaddress import IPv4Network

    origin = "https://192.168.18.25:8445"
    salt = "01" * 16
    app = service_app(rig.engine, origin, None, salt, password_hash("service-test", salt), None,
                      clients=(IPv4Network("192.168.18.0/24"), IPv4Network("192.168.51.0/24")))
    local = TestClient(app, base_url=origin, client=("192.168.18.26", 51000))
    outside = TestClient(app, base_url=origin, client=("192.168.19.26", 51000))
    vpn = TestClient(app, base_url=origin, client=("192.168.51.26", 51000))
    assert local.get("/monitor", follow_redirects=False).status_code == 303
    assert outside.get("/").status_code == 403
    assert local.post("/login", headers={"Origin": "https://other.invalid"}, json={"password": "service-test"}).status_code == 403
    login = local.post("/login", headers={"Origin": origin}, json={"password": "service-test"})
    assert login.status_code == 200
    assert login.headers["set-cookie"].startswith("__Host-udirna_session=")
    assert "Secure" in login.headers["set-cookie"]
    assert local.get("/monitor").status_code == 200
    assert vpn.get("/monitor", follow_redirects=False).status_code == 303
    assert vpn.post("/login", headers={"Origin": origin}, json={"password": "service-test"}).status_code == 200
    assert vpn.get("/monitor").status_code == 200


def test_network_settings_shared_between_web_and_mobile(rig):
    from udirna.network_access import NetworkAccess
    from udirna.run import LANMobileRuntime
    from udirna.store import Store

    lan = LANMobileRuntime(ip="192.168.18.25", clients="192.168.18.0/24", vpn_clients="192.168.51.0/24",
                           token=TOKEN, certificate="/tmp/lan-cert.pem", private_key="/tmp/lan-key.pem")
    access = NetworkAccess(rig.engine, lan.clients, lan.vpn_clients)
    home_peer = ("192.168.18.26", 51000)
    vpn_peer = ("192.168.51.26", 51000)
    mobile = mobile_app(rig.engine, lan, clients=access.networks, network_access=access)
    native = TestClient(mobile, base_url="https://192.168.18.25:8444", client=home_peer)
    remote = TestClient(mobile, base_url="https://192.168.18.25:8444", client=vpn_peer)
    address = "https://192.168.18.25:8445"
    salt = "01" * 16
    web = service_app(rig.engine, address, None, salt, password_hash("service-test", salt), None,
                      clients=access.networks, network_access=access)
    browser = TestClient(web, base_url=address, client=home_peer, headers={"Origin": address})
    endpoint = API + "/config/networks"
    auth = {"Authorization": f"Bearer {TOKEN}"}

    assert native.get(endpoint).status_code == 401
    assert native.get(endpoint, headers=auth).json() == {
        "lan": "192.168.18.0/24", "vpn": "192.168.51.0/24", "can_edit": True,
    }
    assert remote.get(endpoint, headers=auth).json()["can_edit"] is False
    assert remote.post(endpoint, headers=auth, json={"vpn": None}).status_code == 403
    for bad in ("0.0.0.0/0", "127.0.0.1/32", "10.43.0.0/24", "192.168.18.0/24", "172.20.1.1/24"):
        assert native.post(endpoint, headers=auth, json={"vpn": bad}).status_code == 422
    assert browser.post("/networks", json={"vpn": None}).status_code == 401
    assert browser.post("/login", json={"password": "service-test"}).status_code == 200
    assert 'value="192.168.51.0/24"' in browser.get("/").text
    assert browser.post("/networks", json={"vpn": None}).json()["vpn"] is None
    assert remote.get(endpoint, headers=auth).status_code == 403
    reopened = Store(rig.engine.store.path)
    try:
        assert reopened.vpn_network(lan.vpn_clients) is None
        assert native.post(endpoint, headers=auth, json={"vpn": "192.168.51.0/24"}).status_code == 200
        assert reopened.vpn_network(None) == lan.vpn_clients
    finally:
        reopened.db.close()
    assert remote.get(endpoint, headers=auth).status_code == 200


def test_web_batch_refuel_receipt_and_timed_history(rig):
    origin = "http://192.168.50.20:8080"
    salt = "01" * 16
    app = service_app(rig.engine, origin, None, salt, password_hash("service-test", salt), None)
    web = TestClient(app, base_url=origin, headers={"Origin": origin})
    native = client(rig)
    rig.tick()
    rig.engine.probe_roles_confirmed = True
    rig.engine.power_status = 1
    rig.tick()
    assert web.post("/login", json={"password": "service-test"}).status_code == 200
    before = web.get("/monitor").text
    assert "Nízké napětí Raspberry Pi" in before and "role nepotvrzená" not in before
    assert "Orientačně k dolní mezi" not in before
    settings = web.get("/service").text
    assert "Role potvrzené na Pi" in settings
    start = {"action": "start", "session_id": None, "request_id": "1" * 32,
             "batch": {"product": "Ověření webu", "mass_kg": 2}}
    session = web.post("/session", json=start).raise_for_status().json()
    identifier = session["id"]
    rig.tick()
    assert "Přiložil jsem" in web.get("/monitor").text
    refuel = {"action": "refuel", "session_id": identifier, "request_id": "2" * 32}
    result = web.post("/session", json=refuel).raise_for_status().json()
    assert result["last_refuel"]["request_id"] == refuel["request_id"]
    assert result["last_refuel"]["session_elapsed_s"] >= 0
    rig.tick()
    assert web.post("/session", json=refuel).json() == result
    status = native.get(API + "/status").raise_for_status().json()
    assert status["probe_roles_confirmed"] is True
    assert status["session"]["last_refuel"] == result["last_refuel"]
    assert status["alarms"]["DEVICE_HEALTH"]["display_title"] == "Nízké napětí Raspberry Pi"
    assert web.post("/session", json={"action": "finish", "session_id": identifier,
                                    "request_id": "3" * 32}).json()["state"] == "FINISHED"
    archive = web.get(f"/monitor/history/{identifier}").raise_for_status().json()
    events = [event for event in archive["events"]["items"] if event["kind"] == "intervention"]
    assert len(events) == 1
    assert events[0]["reason"] == "refuel" and events[0]["session_elapsed_s"] is not None
    assert "Ověření webu" in web.get("/history").text
    assert "Orientačně k dolní mezi" not in web.get("/monitor/snapshot").text

def test_quiet_voltage_is_per_request_and_never_acks_or_hides_other_alerts(rig):
    from udirna.models import Reading
    from udirna.monitor import monitor_page

    http = client(rig)
    rig.engine.ingest({"chamber": Reading(80), "ambient": Reading(12)}, {"power_status": 0x50005})
    alarm = rig.engine.alarms["DEVICE_HEALTH"]
    assert alarm["reason"] == "undervoltage" and alarm["phase"] == "ACTIVE"
    quiet = "/notifications/claim?quiet_voltage=true"
    assert action(http, quiet, "skip-low-voltage").json()["notification"] is None
    assert not alarm["acknowledged"] and not alarm.get("dispatch")
    page = monitor_page(rig.engine.status())
    assert 'id="quiet-voltage"' in page and 'class="voltage-short"' in page
    assert "Aktivní výstrahy" not in page
    action(http, "/notifications/test", "test-other-alarm")
    assert action(http, quiet, "test-ok-quiet").json()["notification"]["kind"] == "TEST"
    assert action(http, "/notifications/claim", "normal-voltage").json()["notification"]["id"] == alarm["id"]
    rig.engine.disk_free = 100 * 1024 * 1024
    rig.engine._evaluate(rig.engine.now())
    assert alarm["reason"] == "disk_low"
    assert "Aktivní výstrahy" in monitor_page(rig.engine.status())
    assert action(http, quiet, "still-disk-low").json()["notification"]["id"] == alarm["id"]
    rig.engine.persistence_error = True
    rig.engine._evaluate(rig.engine.now())
    assert alarm["reason"] == "history_not_recorded"
    assert action(http, quiet, "still-history").json()["notification"]["id"] == alarm["id"]
    rig.engine.persistence_error = False
    rig.engine.disk_free = 512 * 1024 * 1024
    rig.engine._evaluate(rig.engine.now())
    assert not rig.engine.can_claim(quiet_voltage=True)
    assert rig.engine.can_claim()


def test_idle_power_changes_are_audited_outside_the_finished_session(rig):
    import json
    from udirna.models import Reading

    session = rig.warm()
    readings = {"chamber": Reading(80), "ambient": Reading(12)}
    rig.engine.ingest(readings, {"power_status": 0})
    rig.engine.intervene(session, "refuel")
    rig.engine.finish(session)
    rig.engine._save()
    before = rig.db.events(session)
    assert before[-1]["event"] == "session_finished"
    assert any(e["event"] == "power_changed" for e in before)
    assert any(e["event"] == "intervention" for e in before)
    for flags in (0x50005, 0x50000, 0x50005):
        rig.clock.step(5)
        rig.engine.ingest(readings, {"power_status": flags})
    assert rig.db.events(session) == before
    idle = [json.loads(row[0]) for row in rig.db.db.execute(
        "SELECT payload FROM events WHERE session_id IS NULL ORDER BY seq"
    )]
    assert [e["flags"] for e in idle if e["event"] == "power_changed"][-3:] == [0x50005, 0x50000, 0x50005]
    assert all(e["session_elapsed_s"] is None for e in idle)
    assert any(e["event"] == "alarm_active" and e["alarm"]["reason"] == "undervoltage" for e in idle)
    assert rig.engine.session["id"] == session and rig.engine.session["state"] == "FINISHED"
