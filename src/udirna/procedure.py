"""Versioned, advisory procedures and prospective evaluation. Never drive an actuator."""
from math import log
from typing import Literal
from pydantic import Field, FiniteFloat, model_validator
from .models import StrictModel

from math import exp, isfinite, sqrt
from statistics import median

def personal(history, context):
    """Shadow-only estimate; history must contain finished sessions only."""
    def num(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool) and isfinite(x)

    def valid(r):
        return (isinstance(r, dict)
                and all(isinstance(r.get(k), (str, int)) and str(r[k]).strip()
                        for k in ("session_id", "rig", "product_id"))
                and all(num(r.get(k)) for k in ("initial_c", "ambient_c", "target_c"))
                and -40 <= r["ambient_c"] <= 60
                and -30 <= r["initial_c"] <= 350)

    if not valid(context):
        return None
    batches = {}
    for r in history:
        if not valid(r) or r["session_id"] == context["session_id"]:
            continue
        if any(r.get(k) != context.get(k) for k in ("rig", "product_id", "wood", "phase")):
            continue
        if not num(r.get("delay_s")) or not 1 <= r["delay_s"] <= 900:
            continue
        d = [abs(r[k] - context[k]) / scale for k, scale in
             (("initial_c", 10), ("ambient_c", 8), ("target_c", 5))]
        for k in ("mass_kg", "thickness_mm"):
            a, b = r.get(k), context.get(k)
            if a is None and b is None:
                continue
            d.append(abs(a / b - 1) / 0.2 if num(a) and num(b) and min(a, b) > 0 else 2)
        if max(d) <= 1:
            batches.setdefault(r["session_id"], []).append((r["delay_s"], sum(x*x for x in d)))

    if len(batches) < 6:
        return None
    samples = [(median(t), exp(-median(d) / 2 - index / 16))
               for index, rows in enumerate(batches.values()) for t, d in [zip(*rows)]]
    total = sum(w for _, w in samples)
    n_eff = total**2 / sum(w*w for _, w in samples)
    if n_eff < 5:
        return None

    def weighted_median(pairs):
        acc = 0
        for x, w in sorted(pairs):
            acc += w
            if acc >= total / 2:
                return x

    delay = weighted_median(samples)
    mad = weighted_median((abs(t - delay), w) for t, w in samples)
    uncertainty = max(30, 0.10 * delay, 1.4826 * mad) * sqrt(1 + 1 / n_eff)
    if uncertainty > 0.35 * delay:
        return None
    return dict(delay_s=delay, mad_s=mad, uncertainty_s=uncertainty,
                batches=len(samples), effective_n=n_eff, shadow_only=True)


class Phase(StrictModel):
    name: str = Field(min_length=1, max_length=40)
    minutes: int = Field(ge=1, le=1440)
    lower: FiniteFloat = Field(ge=-55, le=400)
    upper: FiniteFloat = Field(ge=-55, le=400)
    condition: Literal["timer", "band", "both"] = "timer"

    @model_validator(mode="after")
    def limits(self):
        if not self.name.strip() or self.lower >= self.upper:
            raise ValueError("Invalid phase")
        return self


class Guide(StrictModel):
    revision: int = Field(default=0, ge=0)
    name: str = Field(default="Udírna", min_length=1, max_length=40)
    wood: str = Field(default="", max_length=40)
    position: str = Field(default="", max_length=60)
    enabled: bool = False
    phases: list[Phase] = Field(default_factory=list, max_length=8)
    sauna_goal: FiniteFloat = Field(default=75, ge=5, le=125)
    sauna_top: str = Field(default="", max_length=40)
    sauna_bottom: str = Field(default="", max_length=40)
    extras: bool = False

    @model_validator(mode="after")
    def verify(self):
        if not self.name.strip() or (self.enabled and not self.phases):
            raise ValueError("Missing procedure")
        return self


class Advance(StrictModel):
    phase: int = Field(ge=0, le=7)


def context(engine, initial, ambient):
    session = engine.session
    g = session.get("guide") or Guide().model_dump()
    batch = session.get("batch") or {}
    return dict(session_id=session["id"], target_c=engine.settings.target_c, initial_c=initial,
                ambient_c=ambient, rig=g["revision"], wood=g["wood"], phase=session.get("phase_index"),
                product_id=batch.get("product_id") or (batch.get("product") or "").casefold(),
                mass_kg=batch.get("mass_kg"), thickness_mm=batch.get("thickness_mm"))


def progress(session, elapsed, value):
    if not session or session.get("profile") != "smoker" or "phase_index" not in session:
        return None
    phases = session["guide"]["phases"]
    index = session["phase_index"]
    phase = phases[index]
    seconds = elapsed-session["phase_at"]
    left = max(0, phase["minutes"]*60-seconds)
    in_band = value is not None and phase["lower"] <= value <= phase["upper"]
    ready = {"timer": left == 0, "band": in_band, "both": left == 0 and in_band}[phase["condition"]]
    return dict(**phase, index=index, count=len(phases), left_s=left, in_band=in_band, ready=ready)


def cooling(case, slope):
    # Newton cooling fitted only at prediction time. No observations after t0.
    outside, chamber, floor = case["ambient_c"], case["chamber_c"], case["minimum_c"]
    if outside is None or not slope or slope >= 0 or not outside < floor < chamber:
        return None
    k = -slope/(chamber-outside)
    return round(log((chamber-outside)/(floor-outside))/k, 2)


def evaluation(events):
    alarms = {e["alarm"]["id"]: e for _,e in events if e["event"] == "alarm_active" and e["alarm"]["kind"] == "REFUEL"}
    sent = {e["id"] for _,e in events if e["event"]=="notification_result" and e.get("state")=="handed_off"}
    checked = {e.get("notice_id") for _,e in events if e["event"] in ("fuel_checked","intervention")}
    pairs = [e for _,e in events if e["event"]=="fuel_forecast_result"]
    invalid = any(e["event"]=="journal" and e.get("invalidate") for _, e in events)
    pairs = [e for e in pairs if all(e["case"].get(k) is not None for k in ("cooling_min", "baseline_min"))]
    matched = [] if invalid else [e for _,e in events if e["event"]=="fuel_response"
              and e.get("personal") and e.get("delay_s") is not None and e.get("predicted_delay_min") is not None]
    def response_mae(shadow):
        if not matched:
            return None
        return round(sum(abs(e["delay_s"]/60 - (e["personal"]["delay_s"]/60 if shadow
                         else e["predicted_delay_min"])) for e in matched) / len(matched), 2)
    def mae(key):
        errors = [abs(e["actual_min"]-e["case"][key]) for e in pairs if e["case"].get(key) is not None]
        return round(sum(errors)/len(errors),2) if errors else None
    return dict(excluded=invalid, personal_pairs=len(matched), personal_mae=response_mae(True),
                response_mae=response_mae(False), alerts=len(alarms), handed_off=len(sent & alarms.keys()), unanswered=len(alarms.keys()-checked),
                enough=sum(e["event"]=="fuel_checked" for _,e in events),
                censored=sum(e["event"]=="fuel_forecast_censored" for _,e in events),
                baseline_mae=mae("baseline_min"), cooling_mae=mae("cooling_min"), pairs=len(pairs),
                horizons=[dict(minute=e["minute"], error_c=e["error_c"]) for _,e in events if e["event"]=="horizon_score"][-30:])


def schedule(target, rows):
    """Estimate a repeat run only from explicitly endorsed, complete sessions."""
    def key(s):
        batch = s.get("batch") or {}
        product = batch.get("product_id") or (batch.get("product") or "").strip().casefold()
        revision = (s.get("guide") or {}).get("revision")
        if not product or revision is None or s.get("profile") != "smoker":
            return None
        return (revision, product, batch.get("mass_kg"), batch.get("thickness_mm"),
                batch.get("chamber_volume_l"))

    wanted = key(target)
    if not wanted:
        return None
    durations = {}
    for previous, result, invalid in rows:
        t = previous.get("elapsed_s")
        if (not invalid and result.get("repeat") is True and previous.get("state") == "FINISHED"
                and not previous.get("unknown_gap") and not previous.get("history_incomplete")
                and key(previous) == wanted and type(t) in (float, int) and isfinite(t) and t > 0):
            durations[previous["id"]] = t
    if len(durations) < 3:
        return None
    times = durations.values()
    return dict(median_s=median(times), shortest_s=min(times), longest_s=max(times),
                sources=list(durations))
