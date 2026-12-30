"""Installation and language regressions for a fresh local Pi."""

import ssl
import subprocess

from fastapi.testclient import TestClient
import pytest

from udirna.run import Runtime, mobile_app, mobile_pairing_proof
from udirna.setup_lan import prepare
from udirna.web import password_hash, service_app


def test_fresh_configuration_uses_two_identities_and_never_replaces_existing(tmp_path):
    folder = tmp_path / "config"
    database = tmp_path / "data" / "history.sqlite"
    # This common router subnet only belongs to the legacy AP in managed installations.
    values = dict(ip="10.42.0.20", network="10.42.0.0/24", chamber="28-000000000001", ambient="28-000000000002",
                  name="Patio & sauna", timezone="Europe/London")
    lan = prepare(folder, database, **values)
    before = (folder / "runtime.json").read_bytes()
    runtime = Runtime.model_validate_json(before)
    assert runtime.clock_mode == "system" and runtime.weather == "off"
    assert runtime.database == database and runtime.setup.chamber.sensor_id == values["chamber"]
    assert runtime.mobile_lan == lan and lan.token != runtime.token
    assert "Patio &amp; sauna" in (folder / "udirna.service.xml").read_text()
    assert (folder / "service-password").stat().st_mode & 0o777 == 0o600
    assert (folder / "app.cert.pem").read_bytes() != (folder / "web.cert.pem").read_bytes()
    assert mobile_pairing_proof(lan) is not None
    ssl.create_default_context(cafile=folder / "web-ca.crt")
    subprocess.run(["openssl", "verify", "-CAfile", str(folder / "web-ca.crt"), "-verify_ip", values["ip"],
                    str(folder / "web.cert.pem")], check=True, capture_output=True)
    assert not list(folder.rglob("ca.key")) and not list(folder.glob("web-cert-*"))
    with pytest.raises(FileExistsError):
        prepare(folder, database, **values)
    assert (folder / "runtime.json").read_bytes() == before


def test_public_web_selects_language_and_updates_limits_with_same_history(rig):
    origin = "http://192.168.50.20:8080"
    salt = "1a" * 16
    password = "test-password"
    app = service_app(rig.engine, origin, None, salt, password_hash(password, salt), None,
                      timezone_name="Europe/London", weather=False)
    web = TestClient(app, base_url=origin, headers={"Origin": origin, "Accept-Language": "en-US,cs;q=0.2"})
    page = web.get("/")
    assert page.headers["content-language"] == "en"
    assert '<html lang="en">' in page.text and "Service password" in page.text
    assert "Servisní heslo" not in page.text
    assert web.get("/?lang=cs").headers["content-language"] == "cs"
    assert "Servisní heslo" in web.get("/").text
    web.get("/?lang=en")
    assert '"timezone": "Europe/London"' in web.get("/language.js").text
    assert web.post("/login", json={"password": password}).is_success
    service = web.get("/service").text
    assert "Operating limits" in service and "disabled" in service
    assert "History" in web.get("/history").text
    limits = {"revision": 1, "minimum_c": 61, "target_c": 75, "maximum_c": 90,
              "horizon_min": 10, "intervention_s": 300, "chamber_name": "Test chamber", "ambient_name": "Test outside",
              "confirmed": True}
    stored = web.post("/limits", json=limits).raise_for_status().json()
    assert stored["config_revision"] == 2
    assert stored["settings"]["target_c"] == 75
    assert "Test chamber" in web.get("/monitor").text
    assert web.post("/limits", json=limits).status_code == 409


def test_mobile_language_and_cached_pi_weather(rig, tmp_path):
    data = dict(ip="192.168.50.20", network="192.168.50.0/24", chamber="28-000000000001", ambient="28-000000000002",
                name="Patio")
    lan = prepare(tmp_path / "config", tmp_path / "data.sqlite", **data)
    api = TestClient(mobile_app(rig.engine, lan, weather=True), base_url=f"https://{lan.ip}:{lan.port}",
                     headers={"Accept-Language": "en"}, client=("192.168.50.21", 51234))
    unauthorized = api.get("/api/v1/status")
    assert unauthorized.status_code == 401 and "key" in unauthorized.json()["detail"]
    rig.db.set_weather_location({"name": "Patio", "latitude": 51, "longitude": 0})
    place = rig.db.weather_location()
    rig.db.save_weather(place["id"], {"observed_utc": 1766058600, "temperature_2m": 7.5})
    snapshot = api.get("/api/v1/status", headers={"Authorization": f"Bearer {lan.token}"}).raise_for_status().json()
    assert snapshot["weather"]["location"] == "Patio"
    assert snapshot["weather"]["temperature_c"] == 7.5 and "latitude" not in snapshot["weather"]
    assert snapshot["health"]["clock_write"] is False


def test_static_assets_revalidate_while_live_data_and_translations_stay_private(rig):
    from udirna.i18n import BROWSER_KEYS, ENGLISH

    origin = "http://127.0.0.1:8080"
    app = service_app(rig.engine, origin, None, "01" * 16, password_hash("example", "01" * 16), None)
    web = TestClient(app, base_url=origin, headers={"Origin": origin, "Accept-Language": "en"})
    assert not (BROWSER_KEYS - ENGLISH.keys())
    for path in ("/service.js", "/history.js", "/service.css"):
        asset = web.get(path).raise_for_status()
        assert asset.headers["cache-control"] == "private, no-cache"
        same = web.get(path, headers={"If-None-Match": asset.headers["etag"]})
        assert same.status_code == 304 and not same.content
        assert web.get(path, headers={"If-None-Match": '"older"'}).content == asset.content
        assert web.get(path, headers={"Host": "invalid.example"}).status_code == 403
    strings = web.get("/language.js")
    assert "Probe error" in strings.text and "<form" not in strings.text
    assert strings.headers["cache-control"] == "no-store"
    assert web.get("/monitor/snapshot").status_code == 401
    assert web.post("/login", json={"password": "example"}).is_success
    assert "Temperature overview" in web.get("/monitor").text
    assert web.get("/monitor/snapshot").headers["cache-control"] == "no-store"
    assert "Přehled teplot" in web.get("/monitor?lang=cs").text
    assert "Probe error" not in web.get("/language.js").text


def test_sauna_monitor_updates_profile_and_readiness_in_english(rig):
    origin = "http://127.0.0.1:8080"
    app = service_app(rig.engine, origin, None, "01" * 16, password_hash("example", "01" * 16), None)
    web = TestClient(app, base_url=origin, headers={"Origin": origin, "Accept-Language": "en"})
    assert web.post("/login", json={"password": "example"}).is_success
    assert "Alert lead time (min)" in web.get("/service").text
    assert 'data-session-key="smoker:' in web.get("/monitor").text
    assert web.post("/profile", json={"profile": "sauna"}).is_success
    assert 'data-ready="0"' in web.get("/monitor").text
    rig.tick(81, 52)
    fragment = web.get("/monitor/snapshot").text
    assert 'data-session-key="sauna:' in fragment and 'data-ready="1"' in fragment
    assert "Probe 1 · sauna" in fragment and "Probe 2 · sauna" in fragment
    assert "When to add fuel" not in fragment

def test_native_clock_accepts_timesyncd_after_boot_without_phone(tmp_path, monkeypatch):
    from udirna import run

    native = tmp_path / "native"
    synced = tmp_path / "synchronized"
    monkeypatch.setattr(run, "NATIVE_MARKER", native)
    monkeypatch.setattr(run, "TIMESYNCD_READY", synced)
    assert run.marker_quality(False, "boot", native) == "unverified"
    synced.touch()
    assert run.marker_quality(False, "boot", native) == "trusted"
    assert run.marker_quality(True, "boot", native) == "unverified"
    assert run.marker_quality(False, "boot", tmp_path / "other") == "unverified"
    synced.unlink()
    assert run.marker_quality(False, "boot", native) == "unverified"


def test_native_clock_preserves_explicit_source_and_rejects_bad_markers(tmp_path, monkeypatch):
    from udirna import run

    native = tmp_path / "native"
    synced = tmp_path / "synchronized"
    monkeypatch.setattr(run, "NATIVE_MARKER", native)
    monkeypatch.setattr(run, "TIMESYNCD_READY", synced)
    synced.touch()
    native.write_text("boot user_synced\n")
    assert run.marker_quality(False, "boot", native) == "user_synced"
    assert run.marker_quality(False, "another", native) == "unverified"
    native.write_text("damaged")
    assert run.marker_quality(False, "boot", native) == "unverified"
