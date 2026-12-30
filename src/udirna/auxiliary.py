"""Passive read-only integration. No pin changes or commands."""

import json
import math
import os
import stat
import time

PATH = "/run/udirna-extras/readings.json"
MAX_BYTES = 4096
MAX_AGE = 20.0

LIMITS = {
    "core_c": (-50, 300),
    "firebox_c": (-50, 1200),
    "humidity_pct": (0, 100),
    "voltage_v": (0, 1000),
    "power_w": (0, 100000),
    "remaining_wh": (0, 1000000),
}

def _reject(value):
    raise ValueError(f"Invalid JSON constant: {value}")

def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result

def _read_sensors():
    """Return (Unix timestamp, validated readings); raise on file errors."""
    with os.fdopen(os.open(PATH, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError("Sensor file not regular")
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Sensor file too large")
    data = json.loads(raw.decode("utf-8"), parse_constant=_reject,
                      object_pairs_hook=_unique)
    if not isinstance(data, dict):
        raise ValueError("Expected JSON object")

    ts = data.get("timestamp")
    now = time.time()
    if type(ts) not in (int, float) or not now - MAX_AGE <= ts <= now:
        raise ValueError("Invalid, future, or stale timestamp")

    readings = {}
    for key, (low, high) in LIMITS.items():
        value = data.get(key)
        if type(value) in (int, float) and low <= value <= high:
            readings[key] = value
    if type(data.get("door_open")) is bool:
        readings["door_open"] = data["door_open"]
    return ts, readings

class DoorDebounce:
    """Require two distinct consecutive observations to confirm either state."""

    def __init__(self):
        self.last_ts = None
        self.stable = None
        self.pending = None

    def update(self, ts, door_open):
        """Return True once per confirmed closed-to-open transition."""
        if type(ts) not in (int, float) or not math.isfinite(ts):
            raise ValueError("Invalid observation timestamp")
        if self.last_ts is not None:
            if ts <= self.last_ts:
                return False
            if ts - self.last_ts > MAX_AGE:
                self.stable = self.pending = None
        self.last_ts = ts
        if type(door_open) is not bool:
            self.stable = self.pending = None
            return False
        if door_open is not self.pending:
            self.pending = door_open
            return False
        opened = self.stable is False and door_open is True
        self.stable = door_open
        return opened


def read_sensors():
    try:
        return _read_sensors()
    except (OSError, ValueError, RecursionError, OverflowError):
        return None


def sauna_tick(engine, now):
    session = engine.session
    if not engine.active() or session["state"]!="MONITORING" or engine.profile != "sauna":
        return
    elapsed = engine.session_elapsed(now)
    value = engine.current("chamber", now)["value_c"]
    stats = session.setdefault("sauna", dict(goal=engine.guide.sauna_goal, doors=0))
    if value is None:
        stats.pop("warming_since", None)
        stats.pop("return_since", None)
        return
    stats.setdefault("initial", value)
    if value >= stats["goal"]:
        stats.setdefault("warming_since", elapsed)
        if elapsed-stats["warming_since"] >= 60 and "reached_s" not in stats:
            stats["reached_s"] = stats["warming_since"]
            engine.record("sauna_goal", reached_s=stats["reached_s"])
    else:
        stats.pop("warming_since", None)
    if stats.get("door_at") is not None:
        if elapsed-stats["door_at"] > 1800:
            stats.pop("door_at")
            return
        stats["loss"] = max(stats["loss"], stats["before"]-value)
        if value < stats["before"]-0.5 or stats["loss"] < 0.5:
            stats.pop("return_since", None)
        else:
            stats.setdefault("return_since", elapsed)
            if elapsed-stats["return_since"] >= 60:
                stats["return_s"] = stats["return_since"]-stats.pop("door_at")
                engine.record("sauna_return", delay_s=stats["return_s"], loss=stats["loss"])


def sauna_door(engine, now):
    current = engine.current("chamber", now)["value_c"]
    stats = engine.session.setdefault("sauna", dict(goal=engine.guide.sauna_goal, doors=0))
    elapsed = engine.session_elapsed(now)
    if elapsed-stats.get("last_event",-10)<5:
        return
    stats.update(doors=stats["doors"]+1, last_event=elapsed)
    for key in ("return_s","return_since","loss","door_at"):
        stats.pop(key,None)
    if current is not None:
        stats.update(door_at=elapsed,before=current,loss=0)
    engine.record("intervention",reason="door")


def sauna_status(engine, now):
    if engine.profile != "sauna" or not engine.active():
        return None
    stats = engine.session.get("sauna", {})
    value = engine.current("chamber", now)["value_c"]
    slope = engine.analysis.slope_c_min
    goal = engine.guide.sauna_goal
    out = dict(goal=goal, delta=engine.delta(now), eta_min=None, previous=len(engine.sauna_times),
               top=engine.guide.sauna_top, bottom=engine.guide.sauna_bottom, **{
                   k:stats[k] for k in ("loss","return_s","reached_s","doors","initial") if k in stats})
    if (engine.session["state"] != "MONITORING" or value is None or value >= goal
            or engine.session.get("unknown_gap") or engine.persistence_error
            or "door_at" in stats or "reached_s" in stats):
        return out
    if slope and slope>0.08 and engine.analysis.rmse_c <= 0.75:
        estimate=(goal-value)/slope
        if estimate <= 120:
            out.update(eta_min=round(estimate,1), basis="trend")
    elif stats.get("initial") is not None:
        from statistics import median
        matches=[t["reached_s"] for t in engine.sauna_times if abs(t["initial"]-stats["initial"])<=3]
        remaining=median(matches)-engine.session_elapsed(now) if len(matches)>=3 else 0
        if remaining>0:
            out.update(eta_min=round(remaining/60,1), basis="history", previous=len(matches))
    return out
