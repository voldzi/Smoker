"""Měřicí pravidla, alarmy a perzistence nad deterministickým časem."""

import math
import sqlite3
from pathlib import Path

import pytest

from udirna.analytics import fit
from udirna.engine import Rejected
from udirna.models import Reading, Settings
from udirna.sensors import SimulatedSource, W1Source, parse_w1
from udirna.store import backup


def phase(rig, name):
    """Přečte fázi konkrétního alarmu z autoritativního stavu."""
    return rig.engine.status()["alarms"][name]["phase"]


def test_cold_start_and_hot_start(rig):
    rig.tick(10, -20)
    rig.engine.start()
    for _ in range(25):
        rig.tick(12, -20)
    assert rig.engine.session["state"] == "WARMUP"
    assert phase(rig, "REFUEL") == "NORMAL"
    rig.tick(110, -20)
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    assert rig.engine.status()["sensors"]["chamber"]["value_c"] == 110


def test_fixed_measurement_has_freshness_and_flat_trend(rig):
    for _ in range(181):
        rig.tick(85)
    snapshot = rig.engine.status()
    assert snapshot["sensors"]["chamber"]["value_c"] == 85
    assert snapshot["sensors"]["chamber"]["sample_age_s"] == 0
    assert snapshot["trend"]["slope_c_min"] == pytest.approx(0)
    assert snapshot["trend"]["time_to_min_min"] is None


def test_regression_control_and_quality():
    cfg = Settings()
    series = [(t, 72 + 0.8 * (300 - t) / 60) for t in range(0, 301, 5)]
    result = fit(series, 300, cfg)
    assert result.slope_c_min == pytest.approx(-0.8)
    assert result.predicted_c == pytest.approx(64)
    assert result.time_to_min_min == pytest.approx(8.75)
    assert result.coverage == 1 and result.span_s == 300
    assert fit([point for point in series if not 100 <= point[0] <= 130], 300, cfg).unavailable_reason == "sample_gap"
    noisy = [(t, value + (4 if i % 2 else -4)) for i, (t, value) in enumerate(series)]
    assert fit(noisy, 300, cfg).unavailable_reason == "noisy_fit"


def test_low_threshold_independent_of_trend_and_invalid_interrupts(rig):
    rig.warm()
    for _ in range(12):
        rig.tick(64.9)
    assert phase(rig, "REFUEL") == "PENDING"
    rig.tick(math.nan)
    assert phase(rig, "REFUEL") == "NORMAL"
    for _ in range(12):
        rig.tick(64.9)
    assert phase(rig, "REFUEL") == "PENDING"
    rig.tick(64.9)
    assert phase(rig, "REFUEL") == "ACTIVE"
    assert rig.engine.alarms["REFUEL"]["reason"] == "below_minimum"


def test_stable_recovery_and_hysteresis(rig):
    rig.warm()
    rig.tick(96)
    for value in [92.5, 94.9, 95.1] * 4:
        rig.tick(value)
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    for _ in range(6):
        rig.tick(91)
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    rig.tick(91)
    assert phase(rig, "OVERHEAT") == "RESOLVED"


def test_door_suppresses_refuel_only_and_fault_holds_overheat(rig):
    session = rig.warm()
    rig.engine.intervene(session, "door")
    for _ in range(13):
        rig.tick(64)
    assert phase(rig, "REFUEL") == "ACTIVE"
    assert not rig.engine.can_claim()
    rig.tick(110)
    notice = rig.engine.claim()["notification"]
    assert notice["kind"] == "OVERHEAT"
    for _ in range(6):
        rig.tick(None)
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    assert phase(rig, "CHAMBER_SENSOR_FAULT") == "ACTIVE"
    assert rig.engine.claim()["notification"]["kind"] == "CHAMBER_SENSOR_FAULT"


def test_ambient_loss_preserves_main_alarm(rig):
    rig.warm()
    for _ in range(6):
        rig.tick(77, None)
    snapshot = rig.engine.status()
    assert snapshot["health"]["ready"]
    assert snapshot["delta_c"] is None
    assert snapshot["sensors"]["ambient"]["last_known_c"] == 0
    assert phase(rig, "AMBIENT_SENSOR_FAULT") == "ACTIVE"
    rig.tick(110, None)
    assert phase(rig, "OVERHEAT") == "ACTIVE"


def test_sensor_id_mapping_is_stable_for_any_discovery_order(tmp_path):
    source = W1Source(tmp_path)
    ids = ("28-000000000001", "28-000000000002")
    for identifier, milli in reversed(list(zip(ids, (85000, 110000)))):
        folder = tmp_path / identifier
        folder.mkdir()
        (folder / "w1_slave").write_text(f"28 01 : crc=5a YES\n28 01 t={milli}\n")
    settings = Settings(chamber={"sensor_id": ids[0], "name": "První"}, ambient={"sensor_id": ids[1], "name": "Druhá"})
    assert source.read(settings, 0) == {"chamber": Reading(85), "ambient": Reading(110)}
    (tmp_path / ids[0] / "w1_slave").unlink()
    assert source.read(settings, 0)["chamber"].error == "missing_sensor"
    assert source.read(settings, 0)["ambient"].raw_c == 110
    assert parse_w1("28 : crc=5a NO\n28 t=0").raw_c is None


def test_app_restart_recovers_session_alarm_config_and_dispatch(rig):
    session = rig.warm()
    rig.tick(110)
    notice = rig.engine.mutate("claim-restart", "claim", rig.engine.claim)["notification"]
    rig.engine.mutate("dispatch-restart", "dispatch", lambda: rig.engine.dispatch_result(notice["id"], notice["attempt"], True))
    elapsed = rig.engine.public_session(rig.engine.now())["elapsed_s"]
    rig.reopen("test-boot")
    assert rig.engine.status()["session"]["state"] == "RECOVERY"
    assert rig.engine.session["id"] == session
    assert rig.engine.alarms["OVERHEAT"]["id"] == notice["id"]
    assert not rig.engine.can_claim()
    rig.tick(110)
    rig.engine.resume(session)
    rig.tick(110)
    assert rig.engine.public_session(rig.engine.now())["elapsed_s"] == pytest.approx(elapsed + 5)
    rig.clock.value = 1
    rig.reopen("new-boot")
    assert rig.engine.session["unknown_gap"]
    assert rig.engine.status()["trend"]["slope_c_min"] is None
    assert rig.engine.can_claim()


def test_limit_change_evaluates_existing_hot_sample_immediately(rig):
    rig.tick(90)
    cfg = rig.engine.settings.model_dump()
    cfg["maximum_c"] = 89
    rig.engine.set_config(1, Settings.model_validate(cfg))
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    with pytest.raises(Rejected):
        rig.engine.set_config(1, Settings.model_validate(cfg))


def test_calendar_jump_does_not_change_age_trend_or_pending(rig):
    rig.warm()
    for _ in range(12):
        rig.tick(64)
    elapsed = rig.engine.status()["session"]["elapsed_s"]
    for change in (3600, -7200):
        rig.clock.wall += change
        assert rig.engine.status()["session"]["elapsed_s"] == elapsed
        assert rig.engine.status()["sensors"]["chamber"]["sample_age_s"] == 0
        assert phase(rig, "REFUEL") == "PENDING"
    rig.tick(64)
    assert phase(rig, "REFUEL") == "ACTIVE"


def test_failed_write_leaves_live_measurement_and_rejects_config(rig, monkeypatch):
    rig.warm()
    save = rig.db.save
    old_revision = rig.engine.revision

    def disk_full(*args):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(rig.db, "save", disk_full)
    rig.tick(110)
    snapshot = rig.engine.status()
    assert snapshot["health"]["recording"] is False
    assert snapshot["session"]["history_incomplete"]
    assert snapshot["sensors"]["chamber"]["value_c"] == 110
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    assert phase(rig, "DEVICE_HEALTH") == "ACTIVE"
    with pytest.raises(sqlite3.Error):
        rig.engine.mutate("change", "config", lambda: rig.engine.set_config(old_revision, rig.settings))
    assert rig.engine.revision == old_revision
    monkeypatch.setattr(rig.db, "save", save)
    rig.tick(95)
    assert rig.engine.status()["health"]["recording"]
    assert rig.engine.status()["session"]["history_incomplete"]


def test_sqlite_backup_includes_wal(rig, tmp_path):
    identifier = rig.warm()
    rig.tick(110)
    target = tmp_path / "backup.sqlite"
    backup(rig.path, target)
    with sqlite3.connect(target) as restored:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT COUNT(*) FROM samples WHERE session_id=?", (identifier,)).fetchone()[0] > 0


def test_four_hour_scenario_samples_faults_and_export_metadata(rig):
    source = SimulatedSource()
    events, observed_values = set(), []
    for offset in range(0, 14406, 5):
        rig.engine.ingest(source.read(rig.engine.settings, offset))
        if offset == 0:
            identifier = rig.engine.start()["id"]
        observed_values.append(rig.engine.current("chamber", rig.engine.now())["value_c"])
        events.update(name for name, alarm in rig.engine.alarms.items() if alarm["phase"] == "ACTIVE")
        rig.clock.step(5)
    result = rig.engine.finish(identifier)
    assert result["planned_duration_reached"]
    assert result["elapsed_s"] >= 14400
    assert {"REFUEL", "OVERHEAT", "CHAMBER_SENSOR_FAULT", "AMBIENT_SENSOR_FAULT"} <= events
    assert 85 in observed_values
    assert result["summary"]["chamber"]["max_c"] > 100
    assert any(event["event"] == "planned_duration_reached" for event in rig.db.events(identifier))


@pytest.mark.parametrize("minutes, expected", [(1, True), (None, False)])
def test_batch_check_timer_preserves_metadata_and_records_once(rig, minutes, expected):
    from udirna.models import BatchDetails

    rig.tick(80)
    batch = BatchDetails(product="Vepřový bok", product_id="pork-belly", mass_kg=2,
                         thickness_mm=50, chamber_volume_l=120,
                         planned_minutes=minutes).model_dump()
    session = rig.engine.mutate("catalog-start", "start", lambda: rig.engine.start(batch))
    for _ in range(15):
        rig.tick(80)
    identifier = session["id"]
    assert rig.engine.status()["session"]["planned_duration_reached"] is expected
    assert rig.db.session(identifier)["batch"] == batch
    assert sum(row["event"] == "planned_duration_reached" for row in rig.db.events(identifier)) == int(expected)
    assert rig.engine.active()


def test_stale_sampling_gap_also_breaks_pending(rig):
    rig.warm()
    for _ in range(12):
        rig.tick(64)
    assert phase(rig, "REFUEL") == "PENDING"
    rig.tick(64, seconds=35)
    assert phase(rig, "REFUEL") == "PENDING"
    assert rig.engine.alarms["REFUEL"]["since"] == rig.engine.now()


def test_low_space_blocks_samples_but_preserves_alerts(rig, monkeypatch):
    from shutil import _ntuple_diskusage
    session = rig.warm()
    monkeypatch.setattr("udirna.engine.shutil.disk_usage", lambda _: _ntuple_diskusage(128, 96, 32 * 1024 * 1024))
    samples = rig.db.samples(session, 0, 1000)
    rig.tick(110)
    assert rig.db.samples(session, 0, 1000) == samples
    assert phase(rig, "OVERHEAT") == "ACTIVE"
    assert phase(rig, "DEVICE_HEALTH") == "ACTIVE"
    assert not rig.engine.status()["health"]["recording"]
