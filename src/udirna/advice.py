"""Local fuel advice. Never changes an alarm or commands the appliance."""

from dataclasses import dataclass
from math import ceil, floor
from statistics import median


def power_state(flags):
    if flags is None:
        return "unknown"
    if flags & 1:
        return "low"
    if flags & 0x10000:
        return "previous"
    return "limited" if flags & 0xE000E else "normal"


@dataclass
class Response:
    start: float
    initial: float
    ambient: float | None
    target: float
    minimum: float
    peak: float
    low_at: float = 0
    rising_since: float | None = None
    response_s: float | None = None
    predicted_delay_min: float | None = None
    evidence: dict | None = None

    def observe(self, now, value, maximum):
        """Require a sustained recovery and observe the full 15 minute window."""
        t = now - self.start
        self.peak = max(value, self.peak)
        if value < self.minimum:
            self.minimum, self.low_at = value, t
            self.response_s = None
        if value < self.minimum + 0.5:
            self.rising_since = None
        elif self.rising_since is None:
            self.rising_since = t
        elif self.response_s is None and t - self.rising_since >= 60:
            self.response_s = self.rising_since
        if t < 900:
            return None
        return dict(delay_s=self.response_s, predicted_delay_min=self.predicted_delay_min,
                    continued_drop_c=round(self.initial - self.minimum, 2),
                    bottom_s=self.low_at, peak_c=self.peak, overshoot_c=max(0, self.peak - maximum),
                    target_c=self.target, ambient_c=self.ambient, initial_c=self.initial)


def projection(engine, now):
    config = engine.settings
    current = engine.current("chamber", now)["value_c"]
    session = engine.session or {}
    advice = {"state": "waiting", "examples": 0, "walk_min": config.walk_min}
    if engine.profile != "smoker" or session.get("state") != "MONITORING":
        return advice
    if (current is None or engine.persistence_error or engine.recording_paused or not config.limits_confirmed
            or current >= config.maximum_c or any(a["severity"] == "critical" and a["phase"] == "ACTIVE"
                                                  for a in engine.alarms.values())):
        return advice | {"state": "unavailable"}
    if current <= config.minimum_c:
        return advice | {"state": "below"}
    if (session.get("protection_until") or 0) > now:
        return advice | {"state": "protected"}
    trend = engine.analysis
    if trend.unavailable_reason or trend.slope_c_min is None:
        return advice | {"state": "uncertain"}
    # A shorter, independent check suppresses stale advice after a reversal.
    recent = [(t, v) for t, v in engine.points["chamber"] if now - t <= 120]
    if len(recent) < 4 or recent[-1][0] - recent[0][0] < 90:
        return advice | {"state": "uncertain"}
    n = max(1, len(recent) // 4)
    def mid(points, axis):
        return median(p[axis] for p in points)
    rate = (mid(recent[:n], 1) - mid(recent[-n:], 1)) * 60 / (mid(recent[-n:], 0) - mid(recent[:n], 0))
    long = -trend.slope_c_min
    advice.update(short_c_min=round(-rate, 3), long_c_min=round(-long, 3))
    if long < 0.06 and rate < 0.06:
        return advice | {"state": "steady"}
    if min(rate, long) < 0.05 or max(rate, long) > 2.2 * min(rate, long) or trend.rmse_c > 0.75:
        return advice | {"state": "uncertain"}
    margin = current - config.minimum_c
    early = max(0, margin - trend.rmse_c) / max(rate, long)
    late = (margin + trend.rmse_c) / min(rate, long)
    if early > max(30, config.walk_min + 20) or late - early > 12:
        return advice | {"state": "distant" if early > 30 else "uncertain"}
    ambient = engine.current("ambient", now)["value_c"]
    matches = [r for r in engine.responses if r.get("rig", 0) == engine.guide.revision and abs(r["target_c"] - config.target_c) <= 5
               and abs(r["initial_c"] - current) <= 15 and ambient is not None
               and r["ambient_c"] is not None and abs(ambient - r["ambient_c"]) <= 10][:24]
    usable = [r for r in matches if r["delay_s"] is not None]
    batches = {r["session_id"] for r in usable if r.get("session_id") not in (None, session["id"])}
    advice.update(completed_batches=len(batches), current_examples=sum(
        r.get("session_id") in (None, session["id"]) for r in usable))
    delays = [r["delay_s"] / 60 for r in usable]
    learned = len(delays) >= 3 and len(delays) >= 0.75 * len(matches)
    # Cold start uses a labelled engineering allowance, never a learned claim.
    delay = median(delays) if learned else 5
    spread = max(1, median(abs(x - delay) for x in delays)) if learned else 2
    low = max(0, floor(early - config.walk_min - delay - spread))
    high = max(low, ceil(late - config.walk_min - delay + spread))
    return advice | dict(state="check" if low == 0 else "estimate", examples=len(delays),
                         learned=learned, basis=("history" if len(batches) >= 3 else "current") if learned else "allowance",
                         lead_s=(early - config.walk_min - delay - spread) * 60, response_min=round(delay, 1),
                         early_min=low, late_min=high, limit_min=round(margin / ((long + rate) / 2), 1),
                         median_drop_c=median(r["continued_drop_c"] for r in usable) if learned else None,
                         overshoots=sum(r["overshoot_c"] > 0 for r in matches))


def recommend(engine, now):
    """Keep model output for calibration. Only action is an instruction to clients."""
    result = projection(engine, now)
    state = result["state"]
    alarm = engine.alarms["REFUEL"]
    age = engine.current("chamber", now)["sample_age_s"]
    ttl = max(0, engine.settings.stale_s - age) if age is not None else 0
    reason, action = state, state
    if state not in {"waiting", "below", "unavailable"} and alarm["phase"] == "ACTIVE":
        action, reason = "check", alarm.get("reason", "forecast")
    elif state == "check":
        reason = "travel_and_response"
    return result | dict(action=action, reason=reason, sample_age_s=age,
                         expires_at_s=now + ttl, measured_at_s=None if age is None else now - age)
