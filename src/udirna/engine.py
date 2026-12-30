"""Autoritativní stav zařízení, seance a životní cyklus alarmů."""

import copy
import math
import re
import shutil
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from . import VERSION
from .auxiliary import DoorDebounce, sauna_tick, sauna_door, sauna_status
from .procedure import Guide, context as model_context, personal, cooling, progress
from .fuel_study import MAX_FOLLOWUP_S, analogue_prediction, weather_context
from .advice import Response, power_state, recommend
from .analytics import Trend, fit
from .models import ROLES, Profile, Reading, Settings
from .i18n import text
from .presentation import alarm_label, probe_label
from .store import Store

KINDS = ("REFUEL", "OVERHEAT", "CHAMBER_SENSOR_FAULT", "AMBIENT_SENSOR_FAULT", "DEVICE_HEALTH")
LEVELS = ("advisory", "critical", "critical", "warning", "warning")
TITLES = ("Zkontroluj přiložení", "Přehřátí udírny", "Výpadek sondy v udírně", "Výpadek venkovní sondy", "Porucha zařízení")
ACTIVE_SESSION = {"WARMUP", "MONITORING", "RECOVERY"}


class Rejected(Exception):
    """Očekávaná chyba požadavku se stavovým kódem HTTP."""

    def __init__(self, message: str, code: int = 409):
        super().__init__(message)
        self.code = code


class SystemClock:
    """Odděluje monotónní čas systému od proměnlivého UTC."""

    monotonic = staticmethod(time.monotonic)
    epoch = staticmethod(time.time)


class Engine:
    """Serializuje mutace a při poruše disku zachová živé měření."""

    def __init__(self, store: Store, settings: Settings, boot_id: str, clock=None,
                 simulated=False, time_quality=None, capture_notifications=False):
        self.store = store
        self.lock = threading.RLock()
        self.clock = clock or SystemClock()
        self.boot_id = boot_id
        self.started = self.clock.monotonic()
        self.simulated = simulated
        self.time_quality = time_quality or (lambda: "unverified")
        self.capture_notifications = capture_notifications
        self.poweroff_pending = False
        self.wifi_until = 0.0
        self.persistence_error = False
        self.recording_paused = False
        self.disk_free = 0
        self.power_status = None
        self.cpu_temperature_c = None
        self.points = {key: deque() for key in (*ROLES, "delta")}
        self.analysis = Trend(unavailable_reason="waiting_for_samples")
        self.delta_analysis = self.analysis
        self.fuel_case = None
        self.fuel_next_after = 0.0
        self.response = None
        self.responses = store.fuel_responses()
        self.extras = {}
        self.door = DoorDebounce()
        self.sauna_times = []
        self.samples = {}
        self.last_success = {}
        self.last_value = {}
        self.last_attempt = None
        self.probe_ids = set()
        self.probe_previews = {}
        self.warm_since = None
        self.events = []
        self._rows = []
        previous = store.restore()
        self.guide = Guide.model_validate((previous or {}).get("guide", {}))
        self.profile: Profile = previous.get("profile", "smoker") if previous else "smoker"
        self.settings = Settings.model_validate(previous["settings"]) if previous else settings
        self.probe_roles_confirmed = previous.get("probe_roles_confirmed", False) if previous else False
        self.revision = previous["revision"] if previous else 1
        self.seq = previous["seq"] if previous else 0
        self.sample_seq = previous["sample_seq"] if previous else 0
        self.session = previous.get("session") if previous else None
        if self.session:
            self.session.setdefault("profile", "smoker")
            if self.session["state"] == "FINISHED" and self.session["profile"] != self.profile:
                self.session = None
        self.alarms = previous["alarms"] if previous else {
            kind: {"phase": "NORMAL", "kind": kind, "severity": severity, "title": title}
            for kind, severity, title in zip(KINDS, LEVELS, TITLES)
        }
        self.test_notice = previous.get("test_notice") if previous else None
        for alarm in self.alarms.values():
            alarm["since"], alarm["clear_since"] = None, None
            if previous and previous["boot_id"] != boot_id:
                alarm["dispatch"], alarm["next_dispatch"] = None, None
            if alarm["phase"] == "PENDING":
                alarm["phase"] = "NORMAL"
        if self.session and self.session["state"] in ACTIVE_SESSION:
            self.session.update(state="RECOVERY", segment_start=None, protection_until=None,
                                unknown_gap=True, recovery_boot_id=boot_id, intervention_at=None)
            self.record("session_recovery")
        self._save()

    def now(self) -> float:
        """Vrátí čas pro veškerá měřicí pravidla."""
        return self.clock.monotonic()

    def stamp(self, now: float) -> dict:
        """Nese časovou kvalitu platnou v okamžiku záznamu."""
        return {"utc": datetime.fromtimestamp(self.clock.epoch(), timezone.utc).isoformat(timespec="milliseconds"),
                "time_quality": self.time_quality(), "boot_id": self.boot_id, "monotonic_s": now}

    def active(self) -> bool:
        """Rozlišuje rozpracovanou a ukončenou seanci."""
        return bool(self.session and self.session["state"] in ACTIVE_SESSION)

    def record(self, event: str, **data):
        """Přidá audit s identitou seance i aktuální kvalitou času."""
        now = self.now()
        # A finished session stays on the dashboard. Subsequent power changes
        # and other device events belong to the device log only.
        active = self.active()
        self.events.append({"event": event, "session_id": self.session["id"] if active else None,
                            "session_elapsed_s": self.session_elapsed(now) if active else None,
                            **self.stamp(now), **data})

    def _save(self, request=None):
        """Potvrdí stav a audit společně; při chybě signalizuje výpadek historie."""
        state = {"guide": self.guide.model_dump(), "settings": self.settings.model_dump(), "profile": self.profile, "revision": self.revision, "seq": self.seq,
                 "probe_roles_confirmed": self.probe_roles_confirmed,
                 "sample_seq": self.sample_seq, "boot_id": self.boot_id, "session": self.session,
                 "alarms": self.alarms, "test_notice": self.test_notice,
                 "idle_keep_after": max(0, self.sample_seq - 7200)}
        try:
            with self.store.transaction():
                self.store.save(state, self.session, self._rows, self.events)
                if request:
                    self.store.remember(*request)
        except (sqlite3.Error, OSError):
            self.persistence_error = True
            self._rows.clear()
            self.events.clear()
            raise
        self._rows.clear()
        self.events.clear()
        self.persistence_error = False

    def mutate(self, key: str, fingerprint: str, operation) -> dict:
        """Zajistí trvalou idempotenci a vrácení nepotvrzené změny."""
        with self.lock:
            replay = self.store.replay(key)
            if replay:
                if replay[0] != fingerprint:
                    raise Rejected("Klíč požadavku už patří jiné operaci.")
                return replay[1]
            fields = ("extras", "door", "sauna_times", "guide", "settings", "profile", "revision", "seq", "session", "alarms", "test_notice",
                      "warm_since", "points", "analysis", "delta_analysis", "fuel_case", "fuel_next_after", "samples", "response", "responses",
                      "last_success", "last_value", "events", "probe_roles_confirmed")
            old = {key: copy.deepcopy(getattr(self, key)) for key in fields}
            try:
                response = operation()
                self.seq += 1
                self._save((key, fingerprint, response))
                return response
            except (Rejected, OSError, sqlite3.Error):
                self.__dict__.update(old)
                raise

    def ingest(self, results: dict, health: dict | None = None, extra=None):
        """Zpracuje obě sondy a zapíše výsledky i přechody atomicky."""
        with self.lock:
            now = self.now()
            self.disk_free = shutil.disk_usage(self.store.path.parent).free
            pause = self.disk_free < 64 * 1024 * 1024
            if pause != self.recording_paused:
                self.record("history_paused_low_space" if pause else "history_recording_resumed",
                            free_bytes=self.disk_free)
                self.recording_paused = pause
            if pause and self.active():
                self.session["history_incomplete"] = True
            if health is not None:
                flags = health.get("power_status")
                if self.power_status != flags:
                    self.record("power_changed", flags=flags, state=power_state(flags))
                self.power_status = flags
                self.cpu_temperature_c = health.get("cpu_temperature_c")
            if self.last_attempt is not None and now - self.last_attempt >= self.settings.stale_s:
                self.warm_since = None
                for alarm in self.alarms.values():
                    if alarm["phase"] == "PENDING":
                        alarm["phase"] = "NORMAL"
                    alarm["clear_since"] = None
                if self.session and "sauna" in self.session:
                    self.session["sauna"].pop("warming_since", None)
                    self.session["sauna"].pop("return_since", None)
                self.record("measurement_cycle_gap", gap_s=now - self.last_attempt)
            for role in ROLES:
                reading = results.get(role, Reading(None, "missing_reading"))
                probe = getattr(self.settings, role)
                if self.simulated:
                    self.probe_ids.add(probe.sensor_id)
                self.probe_previews[probe.sensor_id] = (now, reading)
                self._track(role, reading, now)
            self.last_attempt = now
            self._append_points(now)
            self.extras = {}
            if (self.guide.extras and extra and self.time_quality() != "unverified"
                    and 0 <= self.clock.epoch()-extra[0] <= 20):
                timestamp, readings = extra
                self.extras = {"timestamp":timestamp, **readings}
                if self.profile == "sauna":
                    for key in ("core_c","firebox_c"):
                        self.extras.pop(key,None)
                if (self.door.update(timestamp, readings.get("door_open")) and self.active()
                        and self.session["state"] in {"WARMUP","MONITORING"}):
                    self.intervene(self.session["id"], "door", request_id="sensor")
            else:
                self.door = DoorDebounce()
            sauna_tick(self, now)
            self._evaluate(now)
            try:
                self.observe_response(now)
                self.study_fuel(now)
            except (OSError, sqlite3.Error):
                self.censor_fuel("storage_error", now)
            self.log_session_progress()
            self.seq += 1
            active_id = self.session["id"] if self.active() else None
            elapsed = self.session_elapsed(now) if active_id else None
            for role in ROLES:
                self.sample_seq += 1
                if not self.recording_paused:
                    self._rows.append({"seq": self.sample_seq, "session_id": active_id, "profile": self.profile,
                                       "session_elapsed_s": elapsed, **self.samples[role],
                                       **({"extras":self.extras} if role == "chamber" and self.extras else {}),
                                       "delta_c": self.delta(now) if role == "chamber" else None})
            try:
                self._save()
            except (sqlite3.Error, OSError):
                self.fuel_case = None
                if self.active():
                    self.session["history_incomplete"] = True
                self._evaluate(now)
                self.events.clear()

    def _track(self, role: str, reading: Reading, now: float):
        """Rozlišuje neplatný pokus, surovou hodnotu a kalibraci."""
        probe = getattr(self.settings, role)
        raw, error = reading.raw_c, reading.error
        valid = raw is not None and math.isfinite(raw) and probe.low_c <= raw <= probe.high_c and not error
        if valid:
            if role in self.last_value and abs(raw + probe.offset_c - self.last_value[role]) >= 15:
                self.record("temperature_jump", role=role, raw_c=raw)
            self.last_success[role] = self.stamp(now)
            self.last_value[role] = raw + probe.offset_c
        elif self.samples.get(role, {}).get("error") != (error or "invalid_range"):
            self.record("sensor_read_error", role=role, reason=error or "invalid_range")
        self.samples[role] = {**self.stamp(now), "role": role, "sensor_id": probe.sensor_id,
                              "raw_c": raw if raw is not None and math.isfinite(raw) else None,
                              "offset_c": probe.offset_c, "value_c": self.last_value[role] if valid else None,
                              "quality": "valid" if valid else "error", "error": None if valid else (error or "invalid_range")}

    def current(self, role: str, now: float) -> dict:
        """Zastaralou či chybnou hodnotu poskytne jen jako poslední známou."""
        item = self.samples.get(role)
        probe = getattr(self.settings, role)
        success = self.last_success.get(role)
        age = max(0, now - success["monotonic_s"]) if success else None
        result = dict(item or {"role": role, "sensor_id": probe.sensor_id, "raw_c": None,
                               "value_c": None, "quality": "unavailable", "error": "waiting_for_measurement"})
        if age is not None and age >= self.settings.stale_s:
            result.update(quality="stale", value_c=None)
        name = probe_label(self.profile, role, probe.name)
        return {**result, "name": name, "unit": "°C", "sample_age_s": age,
                "last_success_utc": success["utc"] if success else None,
                "last_known_c": self.last_value.get(role)}

    def delta(self, now: float) -> float | None:
        """Rozdíl vznikne pouze ze dvou platných hodnot téhož cyklu."""
        chamber, ambient = (self.current(role, now)["value_c"] for role in ROLES)
        return round(chamber - ambient, 4) if chamber is not None and ambient is not None else None

    def _append_points(self, now: float):
        """Průběžně udržuje omezená samostatná okna."""
        values = {role: self.current(role, now)["value_c"] for role in ROLES}
        values["delta"] = self.delta(now)
        for key, points in self.points.items():
            while points and points[0][0] < now - 300:
                points.popleft()
            if values[key] is not None:
                points.append((now, values[key]))
        self._refresh_analysis(now)

    def _refresh_analysis(self, now):
        """Fit má smysl jen při současné platné hodnotě."""
        unavailable = Trend(unavailable_reason="invalid_current_sample")
        self.analysis = fit(list(self.points["chamber"]), now, self.settings) if self.current("chamber", now)["value_c"] is not None else unavailable
        self.delta_analysis = fit(list(self.points["delta"]), now, self.settings) if self.delta(now) is not None else unavailable

    def cancel_response(self, reason):
        if self.response is not None:
            self.record("fuel_response_censored", reason=reason)
            self.response = None

    def observe_response(self, now):
        if self.response is None:
            return
        current = self.current("chamber", now)["value_c"]
        if (current is None or self.recording_paused or self.persistence_error
                or any(e["event"] == "measurement_cycle_gap" for e in self.events)):
            self.cancel_response("measurement_gap")
            return
        result = self.response.observe(now, current, self.settings.maximum_c)
        if result is not None:
            result.update(model_context(self, self.response.initial, self.response.ambient))
            result.update(self.response.evidence or {})
            self.record("fuel_response", **result)
            if not any(self.session.get(key) for key in ("history_incomplete", "unknown_gap", "lessons_invalid")):
                self.responses = [result | {"session_id": self.session["id"]}, *self.responses[:199]]
            self.response = None

    def censor_fuel(self, reason, now):
        if self.fuel_case is not None:
            self.record("fuel_forecast_censored", forecast_id=self.fuel_case["id"], reason=reason)
            self.fuel_case = None
            self.fuel_next_after = now + 300

    def study_fuel(self, now):
        """Keep a single observable cooling episode without changing the existing alarm."""
        if (self.profile != "smoker" or not self.active() or self.session["state"] != "MONITORING"
                or self.recording_paused or self.persistence_error):
            self.censor_fuel("session_or_recording_unavailable", now)
            return
        current = self.current("chamber", now)["value_c"]
        if current is None or any(event["event"] == "measurement_cycle_gap" for event in self.events):
            self.censor_fuel("measurement_gap", now)
            return
        if self.fuel_case is not None:
            case = self.fuel_case
            if case["revision"] == self.revision and case.get("slope") is not None:
                seconds = now - case["start_s"]
                for minute in (2, 5, 10):
                    if minute not in case["scored"] and minute*60 <= seconds < minute*60+self.settings.interval_s*2:
                        case["scored"].append(minute)
                        self.record("horizon_score", forecast_id=case["id"], minute=minute,
                                    error_c=round(current-case["chamber_c"]-case["slope"]*seconds/60, 2))
            if (case["session_id"] != self.session["id"] or case["revision"] != self.revision
                    or now - case["start_s"] > MAX_FOLLOWUP_S):
                self.censor_fuel("configuration_or_timeout", now)
            elif current <= case["minimum_c"]:
                self.record("fuel_forecast_result", case=case, actual_min=round((now - case["start_s"]) / 60, 2))
                self.fuel_case = None
                self.fuel_next_after = now + 300
            elif "comparison" not in case:
                # The short window can still be unstable when the first trend appears.
                baseline = self.analysis.time_to_min_min
                if baseline is not None and 2 <= baseline <= 30:
                    advice = recommend(self, now)
                    if "limit_min" in advice:
                        pair = dict(offset_min=round((now - case["start_s"]) / 60, 2),
                                    baseline_min=round(baseline, 2), limit_min=advice["limit_min"])
                        self.fuel_case = case | {"comparison": pair}
                        self.record("fuel_forecast_pair", forecast_id=case["id"], **pair)
            return
        baseline = self.analysis.time_to_min_min
        if (now < self.fuel_next_after or (self.session.get("protection_until") or 0) > now
                or baseline is None or not 2 <= baseline <= 30 or current <= self.settings.minimum_c):
            return
        weather = weather_context(self.store, self.clock.epoch()) if self.time_quality() != "unverified" else None
        batch = self.session.get("batch") or {}
        case = {"id": uuid4().hex, "session_id": self.session["id"], "revision": self.revision,
                "start_s": now, "baseline_min": round(baseline, 2), "minimum_c": self.settings.minimum_c,
                "product": batch.get("product"), "product_id": batch.get("product_id"),
                "mass_kg": batch.get("mass_kg"), "thickness_mm": batch.get("thickness_mm"),
                "chamber_volume_l": batch.get("chamber_volume_l"),
                "chamber_c": current, "ambient_c": self.current("ambient", now)["value_c"], "weather": weather}
        shadow, matches = analogue_prediction(case, self.store.fuel_results(self.session["id"])) if weather else (None, 0)
        case.update(slope=self.analysis.slope_c_min, scored=[], cooling_min=cooling(case, self.analysis.slope_c_min),
                    rig=self.guide.revision, phase=self.session.get("phase_index"))
        case.update(shadow_min=shadow, comparable_sessions=matches, advice=recommend(self, now))
        if "limit_min" in case["advice"]:
            case["comparison"] = dict(offset_min=0, baseline_min=case["baseline_min"],
                                      limit_min=case["advice"]["limit_min"])
        self.fuel_case = case
        self.record("fuel_forecast", **case)

    def _evaluate(self, now: float):
        """Vyhodnotí alarmy z jednoho snímku bez závislosti na absolutním čase."""
        config = self.settings
        current = self.current("chamber", now)["value_c"]
        if self.disk_free:
            disk_issue = self.persistence_error or self.disk_free < 128 * 1024 * 1024
        else:
            disk_issue = self.persistence_error
        under_voltage = self.power_status is not None and bool(self.power_status & 1)
        health_reason = "history_not_recorded" if self.persistence_error or self.recording_paused else "disk_low" if disk_issue else "undervoltage"
        self._condition("DEVICE_HEALTH", disk_issue or under_voltage, not disk_issue and not under_voltage, now, reason=health_reason)
        health_alarm = self.alarms["DEVICE_HEALTH"]
        if (disk_issue or under_voltage) and health_alarm["phase"] == "ACTIVE" and health_alarm["reason"] != health_reason:
            health_alarm["reason"] = health_reason
            # A lease for a previous reason must never delay an unrelated storage warning.
            health_alarm.update(acknowledged=False, dispatch=None, next_dispatch=None, dispatch_state=None)
            self.record("alarm_reason_changed", alarm_id=health_alarm["id"], kind="DEVICE_HEALTH", reason=health_reason)
        for role in ROLES:
            success = self.last_success.get(role)
            reference = success["monotonic_s"] if success else self.started
            failed = now - reference >= config.stale_s
            self._condition(f"{role.upper()}_SENSOR_FAULT", failed, self.current(role, now)["quality"] == "valid",
                            now, reason=self.current(role, now)["error"] or "stale_data")
        if self.profile == "sauna":
            return
        if current is None:
            self.warm_since = None
            for kind in ("OVERHEAT", "REFUEL"):
                self._condition(kind, False, False, now)
            return
        protection = self.session.get("protection_until") if self.active() else None
        self._condition("OVERHEAT", current >= config.maximum_c, current < config.maximum_c - config.upper_hysteresis_c,
                        now, clear_delay=30, reason="above_maximum")
        if self.active() and self.session["state"] == "WARMUP":
            if current >= config.minimum_c + config.lower_hysteresis_c:
                self.warm_since = now if self.warm_since is None else self.warm_since
                if now - self.warm_since >= config.warmup_s:
                    self.session["state"] = "MONITORING"
                    self.record("monitoring_started")
            else:
                self.warm_since = None
        if not self.active() or self.session["state"] != "MONITORING":
            self._condition("REFUEL", False, False, now)
            return
        below = current < config.minimum_c
        forecast = self.analysis.time_to_min_min
        # Begin confirmation early enough to include both travel and first response.
        lead = recommend(self, now).get("lead_s")
        imminent = ((forecast is not None and forecast <= config.horizon_min)
                    or (lead is not None and lead <= config.refuel_delay_s + config.interval_s))
        protected = protection is not None and now < protection
        previous = self.alarms["REFUEL"].get("reason")
        recovered = current > config.minimum_c + config.lower_hysteresis_c and not imminent
        self._condition("REFUEL", below or (imminent and not protected), recovered, now,
                        delay=config.refuel_delay_s, clear_delay=120 if previous == "below_minimum" else 30,
                        reason="below_minimum" if below else "forecast")
        if self.alarms["REFUEL"]["phase"] == "ACTIVE" and below and previous == "forecast":
            self.alarms["REFUEL"].update(reason="below_minimum", acknowledged=False, dispatch=None, next_dispatch=None, dispatch_state=None)
            self.record("alarm_reason_changed", alarm_id=self.alarms["REFUEL"]["id"], reason="below_minimum")

    def _condition(self, kind, triggered, cleared, now, delay=0, clear_delay=0, reason=None):
        """Prodlevy platí pouze pro souvislý průběh a aktivní alarm přežívá absenci dat."""
        alarm = self.alarms[kind]
        if alarm["phase"] == "ACTIVE":
            alarm["clear_since"] = (now if alarm.get("clear_since") is None else alarm["clear_since"]) if cleared else None
            if cleared and now - alarm["clear_since"] >= clear_delay:
                self._resolve(kind, "condition_cleared")
            return
        if not triggered:
            if alarm["phase"] == "PENDING":
                alarm.update(phase="NORMAL", since=None)
            return
        if alarm["phase"] != "PENDING" or alarm.get("reason") != reason:
            alarm.update(phase="PENDING", since=now, reason=reason)
        if now - alarm["since"] >= delay:
            alarm.update(phase="ACTIVE", id=uuid4().hex, acknowledged=False, clear_since=None,
                         reason=reason, dispatch=None, next_dispatch=None, opened=self.stamp(now),
                         session_id=self.session["id"] if self.active() else None)
            self.record("alarm_active", alarm=copy.deepcopy(alarm), settings=self.settings.model_dump(),
                        values={role: self.current(role, now) for role in ROLES}, trend=self.analysis.result())

    def _resolve(self, kind: str, cause: str):
        """Ukončí konkrétní epizodu a zastaví její čekající notifikace."""
        alarm = self.alarms[kind]
        if alarm["phase"] == "ACTIVE":
            self.record("alarm_resolved", alarm_id=alarm["id"], kind=kind, cause=cause)
            alarm.update(phase="RESOLVED", resolved=self.stamp(self.now()), dispatch=None, next_dispatch=None)
        elif alarm["phase"] == "PENDING":
            alarm.update(phase="NORMAL", since=None)

    def set_config(self, expected: int, replacement: Settings) -> dict:
        """Auditovaná výměna celé verze konfigurace s okamžitým vyhodnocením."""
        if expected != self.revision:
            raise Rejected("Nastavení se změnilo. Načti novou revizi.")
        old = self.settings
        mapping_changed = any(getattr(old, role).sensor_id != getattr(replacement, role).sensor_id for role in ROLES)
        if self.active() and mapping_changed:
            raise Rejected("ID sond lze měnit mimo aktivní seanci.")
        if not self.simulated and any(not re.fullmatch(r"28-[0-9a-f]{12}", getattr(replacement, role).sensor_id) for role in ROLES):
            raise Rejected("Reálné snímání vyžaduje ID sond 1-Wire.", 422)
        sampling_fields = {"interval_s", "stale_s"}
        cadence_changed = any(getattr(old, field) != getattr(replacement, field) for field in sampling_fields)
        cadence_only = cadence_changed and old.model_dump(exclude=sampling_fields) == replacement.model_dump(exclude=sampling_fields)
        self.cancel_response("configuration_changed")
        self.settings = replacement
        self.revision += 1
        if mapping_changed:
            self.probe_roles_confirmed = False
        if cadence_changed:
            # Pokrytí regrese se počítá z jedné kadence. Poslední platná teplota zůstává viditelná.
            for points in self.points.values():
                points.clear()
        for role in ROLES:
            a, b = getattr(old, role), getattr(replacement, role)
            if (a.sensor_id, a.offset_c, a.low_c, a.high_c) != (b.sensor_id, b.offset_c, b.low_c, b.high_c):
                self.samples.pop(role, None)
                self.last_success.pop(role, None)
                self.last_value.pop(role, None)
                self.points[role].clear()
                self.points["delta"].clear()
        self.record("settings_changed", revision=self.revision, previous=old.model_dump(), current=replacement.model_dump())
        now = self.now()
        self._refresh_analysis(now)
        if not cadence_only:
            self.warm_since = None
            for alarm in self.alarms.values():
                if alarm["phase"] == "PENDING":
                    alarm["phase"] = "NORMAL"
                alarm["clear_since"] = None
            self._evaluate(now)
        return {"config_revision": self.revision, "settings": self.settings.model_dump()}

    def set_profile(self, profile: Profile) -> dict:
        """Přepíná pouze mimo seanci a ukončí výstrahy předchozího použití."""
        if profile != self.profile:
            if self.active():
                raise Rejected("Před změnou profilu dokonči seanci.")
            previous = self.profile
            self.profile = profile
            self.extras = {}
            self.door = DoorDebounce()
            # The completed session remains in SQLite. Avoid carrying its batch,
            # fuel receipt and elapsed time into the other profile's dashboard.
            self.session = None
            for kind in ("REFUEL", "OVERHEAT"):
                self._resolve(kind, "profile_changed")
            for points in self.points.values():
                points.clear()
            self.warm_since = None
            self._refresh_analysis(self.now())
            self.record("profile_changed", previous=previous, profile=profile)
        return {"profile": self.profile}

    def plan(self, guide):
        if self.active() or guide.revision != self.guide.revision:
            raise Rejected("Nejprve ukonči měření nebo obnov postup.")
        self.extras = {}
        self.door = DoorDebounce()
        self.guide = guide.model_copy(update={"revision": guide.revision + 1})
        self.record("guide_saved", guide=self.guide.model_dump())
        return self.guide.model_dump()

    def advance(self, identifier, expected):
        self.require_session(identifier, {"MONITORING", "WARMUP"})
        index = self.session.get("phase_index")
        if index != expected or index + 1 >= len(self.session["guide"]["phases"]):
            raise Rejected("Fáze se změnila nebo už je poslední.")
        self.cancel_response("phase")
        self.censor_fuel("phase", self.now())
        self.session.update(phase_index=index+1, phase_at=self.session_elapsed(self.now()), phase_notified=False)
        self.record("phase_started", index=index+1)
        return self.public_session(self.now())

    def start(self, batch=None) -> dict:
        """Vytvoří novou seanci až po potvrzení mezí a platném hlavním měření."""
        if self.poweroff_pending:
            raise Rejected("Probíhá řízené vypnutí.")
        if self.wifi_until > self.now():
            raise Rejected("Nejprve dokonči změnu Wi-Fi.")
        if self.active():
            return self.public_session(self.now())
        if self.recording_paused or self.persistence_error:
            raise Rejected("Nejprve obnov ukládání historie.", 503)
        if self.current("chamber", self.now())["value_c"] is None:
            raise Rejected("Nejprve ověř první sondu.")
        if self.profile == "smoker" and not self.settings.limits_confirmed:
            raise Rejected("Nejprve potvrď pracovní meze a ověř sondu v udírně.")
        now = self.now()
        self.session = {"id": uuid4().hex, "profile": self.profile,
                        "state": "MONITORING" if self.profile == "sauna" else "WARMUP", "started": self.stamp(now),
                        "elapsed_s": 0, "segment_start": now, "protection_until": None,
                        "unknown_gap": False, "history_incomplete": False, "planned_notice": False}
        self.warm_since = None
        self.session["guide"] = self.guide.model_dump()
        if self.profile == "sauna":
            self.sauna_times = [s["sauna"] for s in self.store.sessions() if s.get("profile") == "sauna"
                and s["state"] == "FINISHED" and not s.get("unknown_gap") and not s.get("history_incomplete")
                and s.get("guide", {}).get("revision") == self.guide.revision
                and s.get("sauna", {}).get("reached_s") is not None and s["sauna"].get("initial") is not None]
            sauna_tick(self, now)
        if self.guide.enabled and self.profile == "smoker":
            self.session.update(phase_index=0, phase_at=0, phase_notified=False)
        if batch and self.profile == "smoker":
            self.session["batch"] = batch
        self.record("session_started", config_revision=self.revision, settings=self.settings.model_dump())
        return self.public_session(now)

    def require_session(self, identifier, states=ACTIVE_SESSION):
        """Opožděná akce nesmí zasáhnout novější seanci."""
        if not self.session or self.session["id"] != identifier or self.session["state"] not in states:
            raise Rejected("Akce neodpovídá aktuální seanci.")

    def finish(self, identifier) -> dict:
        """Uloží ukončení a zmrazí dobu i souhrn vzorků."""
        self.require_session(identifier, ACTIVE_SESSION | {"FINISHED"})
        if self.session["state"] != "FINISHED":
            now = self.now()
            # Freeze elapsed time, then close the audit trail before detaching the session.
            self.session.update(elapsed_s=self.public_session(now)["elapsed_s"],
                                finished=self.stamp(now), segment_start=None, protection_until=None)
            self.cancel_response("session_finished")
            if self.session.get("history_incomplete") or self.session.get("unknown_gap"):
                self.responses = self.store.fuel_responses()
            self.censor_fuel("session_finished", now)
            self._resolve("REFUEL", "session_finished")
            self.record("session_finished", summary=self.session.get("summary", {}))
            self.session["state"] = "FINISHED"
        return self.public_session(self.now())

    def resume(self, identifier) -> dict:
        """Po restartu vyžaduje čerstvou sondu i nové roztápěcí okno."""
        self.require_session(identifier, {"RECOVERY"})
        if self.current("chamber", self.now())["value_c"] is None:
            raise Rejected("Sonda v udírně ještě nemá čerstvá data.")
        self.session.update(state="MONITORING" if self.profile == "sauna" else "WARMUP",
                            segment_start=self.now(), segment_base=self.session["elapsed_s"])
        self.warm_since = None
        self.record("session_resumed")
        return self.public_session(self.now())

    def intervene(self, identifier, reason, alarm_id=None, *, request_id=None) -> dict:
        """Zaznamená přiložení nebo dvířka bez ztišení kritických alarmů."""
        self.require_session(identifier, {"WARMUP", "MONITORING"})
        if self.profile == "sauna" and reason == "door":
            sauna_door(self, self.now())
            return self.public_session(self.now())
        if self.profile == "sauna":
            raise Rejected("Přiložení je dostupné pouze v profilu Udírna.")
        alarm = self.alarms["REFUEL"]
        if alarm_id and (alarm["phase"] != "ACTIVE" or alarm.get("id") != alarm_id or alarm.get("session_id") != identifier):
            raise Rejected("Tato výzva už není aktivní.")
        now = self.now()
        if reason == "enough":
            # A judgement about fuel is not a thermal intervention or acknowledgement.
            last = self.session.get("enough_elapsed_s", -10)
            elapsed = self.session_elapsed(now)
            if elapsed - last >= 5:
                self.session["enough_elapsed_s"] = elapsed
                self.record("fuel_checked", notice_id=alarm.get("id"), reason="enough", advice=recommend(self, now))
            return self.public_session(now)
        previous = self.session.get("intervention_at")
        if previous is None or now - previous >= 5 or self.session.get("intervention_reason") != reason:
            change_id = uuid4().hex
            self.cancel_response("another_intervention")
            before = recommend(self, now)
            temp = self.current("chamber", now)["value_c"]
            if (reason == "refuel" and temp is not None and self.session["state"] == "MONITORING"
                    and (self.analysis.slope_c_min or 0) <= -0.06 and (self.session.get("protection_until") or 0) <= now
                    and not self.recording_paused and not self.persistence_error):
                details = model_context(self, temp, self.current("ambient", now)["value_c"])
                shadow = personal(self.responses, details)
                self.response = Response(now, temp, self.current("ambient", now)["value_c"],
                                         self.settings.target_c, temp, temp,
                                         evidence={"event_id": change_id, "personal": shadow},
                                         predicted_delay_min=before["response_min"] if before.get("learned") else None)
            self.session.update(protection_until=now + self.settings.intervention_s, intervention_at=now,
                                intervention_reason=reason)
            if reason == "refuel":
                self.session["last_refuel"] = self.stamp(now) | {
                    "session_elapsed_s": self.session_elapsed(now), "request_id": request_id,
                }
            case = self.fuel_case
            context = {"advice": before, "chamber_c": self.current("chamber", now)["value_c"],
                       "ambient_c": self.current("ambient", now)["value_c"],
                       "baseline_min": self.analysis.time_to_min_min,
                       "forecast_id": case["id"] if case else None,
                       "weather": weather_context(self.store, self.clock.epoch())
                       if self.time_quality() != "unverified" else None}
            self.record("intervention", source="contact" if request_id=="sensor" else "manual", event_id=change_id, notice_id=alarm.get("id"), reason=reason, alarm_id=alarm_id, protection_s=self.settings.intervention_s,
                        context=context)
            self.censor_fuel("intervention", now)
        if alarm.get("reason") == "forecast":
            self._resolve("REFUEL", "user_intervention")
        return self.public_session(now)

    def acknowledge(self, identifier, session_id) -> dict:
        """Potvrdí konkrétní aktivní epizodu bez změny tepelného stavu."""
        for alarm in self.alarms.values():
            if alarm.get("id") == identifier and alarm["phase"] == "ACTIVE":
                active_id = self.session["id"] if self.active() else None
                if session_id != active_id:
                    raise Rejected("Oznámení patří jiné seanci.")
                if not alarm["acknowledged"]:
                    alarm["acknowledged"] = True
                    self.record("alarm_acknowledged", alarm_id=identifier)
                return {"id": identifier, "acknowledged": True}
        raise Rejected("Alarm již není aktivní.")

    def session_elapsed(self, now: float) -> float:
        if not self.session:
            return 0
        elapsed = self.session["elapsed_s"]
        segment = self.session.get("segment_start")
        if segment is not None:
            elapsed = max(elapsed, self.session.get("segment_base", 0) + max(0, now - segment))
        return elapsed

    def public_session(self, now: float) -> dict:
        """Vypočte trvání bez skoku UTC a bez neznámé mezery po restartu."""
        if not self.session:
            return {"state": "IDLE", "id": None, "elapsed_s": 0}
        session = dict(self.session)
        session.pop("segment_start", None)
        session["elapsed_s"] = self.session_elapsed(now)
        if "phase_index" in session and self.active():
            session["stage"] = progress(session, session["elapsed_s"], self.current("chamber", now)["value_c"])
        minutes = (session.get("batch") or {}).get("planned_minutes", 240)
        session["planned_duration_reached"] = minutes is not None and session["elapsed_s"] >= minutes * 60
        return session

    def log_session_progress(self):
        """Udržuje poslední trvání a souhrn pro restart i export."""
        if not self.active() or self.session["state"] == "RECOVERY":
            return
        now = self.now()
        public = self.public_session(now)
        self.session["elapsed_s"] = public["elapsed_s"]
        if (public.get("stage") or {}).get("ready") and not self.session.get("phase_notified"):
            self.record("phase_ready", index=self.session["phase_index"])
            self.session["phase_notified"] = True
        if public["planned_duration_reached"] and not self.session["planned_notice"]:
            self.session["planned_notice"] = True
            self.record("planned_duration_reached")
        summary = self.session.setdefault("summary", {})
        for role in ROLES:
            value = self.current(role, now)["value_c"]
            if value is None:
                continue
            stat = summary.setdefault(role, {"count": 0, "min_c": value, "max_c": value, "mean_c": value})
            stat["count"] += 1
            stat["min_c"] = min(stat["min_c"], value)
            stat["max_c"] = max(stat["max_c"], value)
            stat["mean_c"] += (value - stat["mean_c"]) / stat["count"]

    def status(self) -> dict:
        """Vytvoří konzistentní stav pro přehled, diagnostiku a notifikace."""
        with self.lock:
            now = self.now()
            readings = {role: self.current(role, now) for role in ROLES}
            latest_age = now - self.last_attempt if self.last_attempt is not None else None
            chamber_ok = readings["chamber"]["quality"] == "valid"
            delta = self.delta(now)
            reasons = []
            if not chamber_ok:
                reasons.append("chamber_unavailable")
            if self.persistence_error or self.recording_paused:
                reasons.append("history_not_recorded")
            if self.time_quality() == "unverified" and not self.simulated:
                reasons.append("clock_unverified")
            return {"version": VERSION, "snapshot_seq": self.seq, **self.stamp(now), "simulated": self.simulated,
                    "profile": self.profile, "config_revision": self.revision, "probe_roles_confirmed": self.probe_roles_confirmed,
                    "settings": self.settings.model_dump(), "sensors": readings,
                    "sample_attempt_age_s": latest_age, "session": self.public_session(now), "delta_c": delta,
                    "trend": self.analysis.result() if chamber_ok else Trend(unavailable_reason="invalid_current_sample").result(),
                    "delta_trend": self.delta_analysis.result() if delta is not None else Trend(unavailable_reason="invalid_current_sample").result(),
                    "sauna": sauna_status(self, now),
                    "extras": (self.extras if self.extras and 0 <= self.clock.epoch()-self.extras["timestamp"] <= 20 else {}) if self.guide.extras else None,
                    "fuel_advice": recommend(self, now),
                    "fuel_study": copy.deepcopy(self.fuel_case),
                    "alarms": {kind: copy.deepcopy(alarm) | {"display_title": alarm_label(alarm)}
                               for kind, alarm in self.alarms.items()},
                    "health": {"ready": not reasons, "reasons": reasons, "uptime_s": max(0, now - self.started),
                               "ambient_ready": readings["ambient"]["quality"] == "valid",
                               "time_ready": self.time_quality() != "unverified",
                               "session_start_ready": self.wifi_until <= now and chamber_ok and not (self.persistence_error or self.recording_paused)
                               and (self.profile == "sauna" or self.settings.limits_confirmed),
                               "phone_receipt_verified": bool(not self.simulated and self.test_notice and self.test_notice.get("acknowledged")),
                               "free_bytes": self.disk_free, "recording": not (self.persistence_error or self.recording_paused),
                               "power_state": power_state(self.power_status),
                               "pi_throttled_flags": self.power_status, "cpu_temperature_c": self.cpu_temperature_c,
                               "powerbank": "Stav powerbanky není dostupný",
                               "test_notice": copy.deepcopy(self.test_notice)}}

    def queue_test(self) -> dict:
        """Jedna výslovně vyžádaná testovací zpráva se stejnou cestou doručení."""
        self.test_notice = {"id": uuid4().hex, "kind": "TEST", "title": "TEST · Udírna",
                            "phase": "ACTIVE", "acknowledged": False, "opened": self.stamp(self.now()),
                            "session_id": self.session["id"] if self.active() else None}
        self.record("notification_test_requested", id=self.test_notice["id"])
        return {"id": self.test_notice["id"]}

    def eligible_notices(self, *, quiet_voltage=False):
        """Vybere jen aktuální epizody připravené k předání."""
        now = self.now()
        notices = [self.alarms[name] for name in ("OVERHEAT", "CHAMBER_SENSOR_FAULT", "DEVICE_HEALTH",
                                                  "AMBIENT_SENSOR_FAULT", "REFUEL")]
        if self.test_notice:
            notices.insert(0, self.test_notice)
        active_id = self.session["id"] if self.active() else None
        for notice in notices:
            if notice["phase"] != "ACTIVE" or notice["acknowledged"]:
                continue
            # A quiet client does not lease the alert. Other clients can still receive it.
            if (quiet_voltage and notice["kind"] == "DEVICE_HEALTH" and notice.get("reason") == "undervoltage"
                    and notice.get("severity") != "critical"):
                continue
            test = notice["kind"] == "TEST"
            if self.simulated and not (test or self.capture_notifications):
                continue
            if test and (notice["opened"]["boot_id"] != self.boot_id or now - notice["opened"]["monotonic_s"] > 300):
                continue
            if notice["kind"] == "REFUEL":
                protected = self.session.get("protection_until") if self.active() else None
                if not self.active() or self.session["state"] != "MONITORING" or notice.get("session_id") != active_id:
                    continue
                if self.current("chamber", now)["value_c"] is None or (protected is not None and now < protected):
                    continue
            if now < (notice.get("next_dispatch") or 0):
                continue
            yield notice, active_id

    def can_claim(self, *, quiet_voltage=False) -> bool:
        """Ověří pracovní frontu bez změny nebo zápisu."""
        return next(self.eligible_notices(quiet_voltage=quiet_voltage), None) is not None

    def claim(self, language: str = "cs", *, quiet_voltage=False) -> dict:
        """Vydá jeden pronajatý pokus pouze pro aktuální epizodu a platný cíl."""
        now = self.now()
        for notice, active_id in self.eligible_notices(quiet_voltage=quiet_voltage):
            test = notice["kind"] == "TEST"
            attempt = uuid4().hex
            notice.update(dispatch=attempt, next_dispatch=now + 45, dispatch_state="claimed")
            self.record("notification_claimed", id=notice["id"], attempt=attempt)
            chamber = self.current("chamber", now)["value_c"]
            description = text("Ověř skutečné zobrazení na telefonu.", code=language)
            if not test:
                description = self.describe(notice, chamber, language)
            prefix = "TEST · " if self.simulated and not test else ""
            return {"notification": {"id": notice["id"], "attempt": attempt, "kind": notice["kind"],
                                     "title": prefix + text(notice["title"], code=language), "message": description,
                                     "session_id": active_id, "can_refuel": notice["kind"] == "REFUEL"}}
        return {"notification": None}

    def describe(self, notice, chamber, language="cs"):
        """Připraví krátké doporučení s aktuální hodnotou a dostupným trendem."""
        value = text("Udírna {0} °C. ", f"{chamber:.1f}", code=language) if chamber is not None else ""
        if notice["kind"] == "REFUEL":
            slope, forecast = self.analysis.slope_c_min, recommend(self, self.now()).get("limit_min")
            trend = text("Trend {0} °C/min. ", f"{slope:.1f}", code=language) if slope is not None else ""
            prediction = text("Minimum přibližně za {0} min. ", f"{forecast:.0f}", code=language) if forecast is not None else ""
            return value + trend + prediction + text("Zkontroluj palivo a přiložení.", code=language)
        guidance = {
            "OVERHEAT": "Zkontroluj udírnu." if chamber is not None else "Aktuální teplota je neznámá. Zkontroluj udírnu a sondu.",
            "CHAMBER_SENSOR_FAULT": "Teplotu v udírně nelze ověřit. Zkontroluj sondu.",
            "AMBIENT_SENSOR_FAULT": "Zkontroluj venkovní sondu.",
            "DEVICE_HEALTH": {"history_not_recorded": "Historie se neukládá.",
                              "disk_low": "Dochází volné místo.", "undervoltage": "Zkontroluj napájení a kabel."}.get(notice.get("reason"), "Zkontroluj diagnostiku."),
        }[notice["kind"]]
        return value + text(guidance, code=language)

    def dispatch_result(self, identifier, attempt, handed_off) -> dict:
        """Zaznamená předání do HA zvlášť od potvrzení člověkem."""
        for notice in (*self.alarms.values(), self.test_notice or {}):
            if notice.get("id") != identifier or notice.get("dispatch") != attempt:
                continue
            if notice.get("dispatch_state") != "claimed":
                return {"id": identifier, "status": notice["dispatch_state"]}
            state = "handed_off" if handed_off else "failed"
            notice.update(dispatch_state=state, next_dispatch=self.now() + (self.settings.repeat_s if handed_off else 60))
            if notice["kind"] == "TEST" and handed_off:
                notice["phase"] = "RESOLVED"
            self.record("notification_result", id=identifier, attempt=attempt, state=state)
            return {"id": identifier, "status": state}
        raise Rejected("Pokus o předání již není aktuální.")

    def confirm_test(self, identifier) -> dict:
        """Uloží lidské potvrzení pouze pro skutečně předaný test."""
        notice = self.test_notice
        if not notice or notice["id"] != identifier or notice.get("dispatch_state") != "handed_off":
            raise Rejected("Testovací zpráva zatím nemá záznam o předání.")
        if not notice["acknowledged"]:
            notice["acknowledged"] = True
            self.record("notification_test_received", id=identifier)
        return {"id": identifier, "status": "user_confirmed"}
