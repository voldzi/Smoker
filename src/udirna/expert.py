"""Append-only journal. Analytical reads have a separate consistent SQLite snapshot."""
from bisect import bisect_left, bisect_right
from contextlib import closing
import json
import sqlite3
from typing import Literal
from pydantic import Field, FiniteFloat

from .engine import Rejected
from .models import StrictModel
from .procedure import evaluation, schedule
from .thermal import effect, metrics


class Entry(StrictModel):
    event: int = Field(gt=0)
    amount: Literal["small", "normal", "large"] | None = None
    pieces: int | None = Field(default=None, ge=1, le=500)
    kg: FiniteFloat | None = Field(default=None, gt=0, le=200)
    wood: str | None = Field(default=None, max_length=40)
    moisture: FiniteFloat | None = Field(default=None, ge=0, le=100)
    draft: Literal["open", "same", "close"] | None = None
    at: FiniteFloat | None = Field(default=None, ge=0)
    timing: Literal["early", "right", "late"] | None = None
    void: bool = False


class Result(StrictModel):
    repeat: bool
    juice: int | None = Field(default=None, ge=1, le=5)
    smoke: int | None = Field(default=None, ge=1, le=5)
    colour: int | None = Field(default=None, ge=1, le=5)
    note: str | None = Field(default=None, max_length=240)


class Annotation(StrictModel):
    revision: int = Field(ge=0)
    entry: Entry | None = None
    result: Result | None = None
    shared: str | None = Field(default=None, max_length=480)


def annotate(engine, identifier, body):
    session = engine.store.session(identifier)
    if not session:
        raise Rejected("Měření už není dostupné.", 404)
    if sum(x is not None for x in (body.entry, body.shared, body.result)) != 1:
        raise Rejected("Vyber jedinou úpravu.", 422)
    row = engine.store.db.execute(
        """SELECT coalesce(max(seq),0) FROM events WHERE session_id=? AND payload GLOB '{"event":"journal",*'""",
        (identifier,)).fetchone()
    if row[0] != body.revision:
        raise Rejected("Deník se změnil. Obnov údaje.")
    invalidate = False
    if body.entry:
        original = engine.store.db.execute("SELECT payload FROM events WHERE session_id=? AND seq=?",
                                           (identifier, body.entry.event)).fetchone()
        if not original or json.loads(original[0])["event"] != "intervention":
            raise Rejected("Zásah nenalezen.", 404)
        at = body.entry.at
        recorded = json.loads(original[0]).get("session_elapsed_s") or 0
        if at is not None and at > recorded:
            raise Rejected("Čas musí předcházet zápisu.", 422)
        invalidate = body.entry.void or (at is not None and abs(at-recorded) > 0.001)
        if invalidate:
            # Never keep an obsolete label. A correction cannot replay the physical alarms.
            engine.responses = [item for item in engine.responses if item.get("session_id") != identifier]
            if engine.active() and engine.session["id"] == identifier:
                engine.session["lessons_invalid"] = True
                engine.cancel_response("journal_correction")
    elif body.result and (session["state"] != "FINISHED" or session.get("profile") == "sauna"):
        raise Rejected("Nejprve ukonči uzení.")
    engine.record("journal", session_id=identifier, session_elapsed_s=None, invalidate=invalidate,
                  **body.model_dump(exclude_none=True))
    return {"saved": True}


def read_events(db, identifier):
    return [(seq, json.loads(payload)) for seq, payload in db.execute(
        "SELECT seq,payload FROM events WHERE session_id=? ORDER BY seq", (identifier,))]


def journal(events):
    edits, actions = {}, []
    result = shared = shared_at = None
    revision = 0
    for seq, event in events:
        if event["event"] == "journal":
            revision = seq
            if "entry" in event:
                edits[event["entry"]["event"]] = event["entry"]
            if "result" in event:
                result = event["result"]
            if "shared" in event:
                shared, shared_at = event["shared"], event["utc"]
        if event["event"] in ("intervention", "fuel_checked", "phase_started", "door_contact"):
            at = event.get("session_elapsed_s")
            if at is None:
                continue
            advice = event.get("advice") or event.get("context", {}).get("advice") or {}
            actions.append(dict(seq=seq, kind=event.get("reason", "phase"), recorded=at, at=at,
                                advice=advice.get("action", advice.get("state")),
                                limit_min=advice.get("limit_min"), utc=event["utc"]))
    for action in actions:
        action.update(edits.get(action["seq"], {}))
    return dict(revision=revision, actions=sorted(actions, key=lambda a: a["at"]),
                result=result, shared=shared, shared_at=shared_at)


def curve(points, gap, size=360):
    """Bound transport while keeping peaks and discontinuities."""
    result = []
    step = max(1, (len(points)+size-1)//size)
    segment = 0
    last = None
    for i in range(0, len(points), step):
        valid = []
        for t, value in points[i:i+step]:
            if value is None:
                last = None
                continue
            if last is None or t-last > gap:
                segment += 1
            valid.append((t, value, segment))
            last = t
        if valid:
            for t, v, group in sorted({min(valid, key=lambda x:x[1]), max(valid, key=lambda x:x[1])}):
                result.append(dict(t=round(t, 2), c=round(v, 2), segment=group))
    return result


def rated_sessions(db):
    ratings = {}
    invalid = set()
    for ident, raw in db.execute("""SELECT session_id, payload FROM events
                                    WHERE payload GLOB '{"event":"journal",*' ORDER BY seq"""):
        event = json.loads(raw)
        if "result" in event:
            ratings[ident] = event["result"]
        if event.get("invalidate"):
            invalid.add(ident)
    for ident, rating in ratings.items():
        if not rating.get("repeat"):
            continue
        row = db.execute("SELECT payload FROM sessions WHERE id=?", (ident,)).fetchone()
        if row:
            yield json.loads(row[0]), rating, ident in invalid


def report(path, identifier):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.execute("BEGIN")
        row = db.execute("SELECT payload FROM sessions WHERE id=?", (identifier,)).fetchone()
        if not row:
            raise Rejected("Měření už není dostupné.", 404)
        session = json.loads(row[0])
        events = read_events(db, identifier)
        plan = schedule(session, rated_sessions(db))
        start = next((e for _,e in events if e["event"] == "session_started"), {})
        cfg = start.get("settings")
        if not cfg:
            raise Rejected("Pro tuto dávku chybí původní meze.", 409)
        points = []
        boot = None
        for (raw,) in db.execute("SELECT payload FROM samples WHERE session_id=? AND role='chamber' ORDER BY seq", (identifier,)):
            sample = json.loads(raw)
            t = sample.get("session_elapsed_s")
            if t is None:
                continue
            if boot and boot != sample.get("boot_id"):
                points.append((points[-1][0], None))
            points.append((t, sample.get("value_c") if sample.get("quality") == "valid" else None))
            boot = sample.get("boot_id")
    end = max(session.get("elapsed_s", 0), points[-1][0] if points else 0)
    begin = next((e.get("session_elapsed_s") for _,e in events if e["event"] == "monitoring_started"), None)
    lower, upper, target = cfg["minimum_c"], cfg["maximum_c"], cfg["target_c"]
    gap = min(2 * cfg["interval_s"], cfg["stale_s"])
    changes_of_limits = [e for _,e in events if e["event"] == "settings_changed"
                         and any(e["current"].get(k) != cfg.get(k) for k in
                                 ("minimum_c","maximum_c","target_c","interval_s","stale_s","chamber"))]
    output = journal(events)
    times = [x[0] for x in points]
    changes = [a for a in output["actions"] if a["kind"] != "enough" and not a.get("void")]
    next_wood = None
    boundary = None
    for action in reversed(changes):
        at = action["at"]
        if action["kind"] == "refuel":
            stop = min(end, boundary if boundary is not None else end)
            window = points[max(0,bisect_left(times,at)-1):bisect_right(times,min(at+900,stop))+1]
            response = effect(window, at, max(at,stop), lower, upper, target, gap)
            response.update(mixed=boundary is not None and boundary-at < 900,
                            truncated=end-at < 900, next_s=None if next_wood is None else next_wood-at)
            action["effect"] = response
            next_wood = at
        boundary = at
    output.update(plan=plan, sauna=session.get("sauna"), study=evaluation(events), guide=session.get("guide"), id=identifier, state=session["state"], profile=session.get("profile", "smoker"),
                  batch=session.get("batch"), start=session["started"]["utc"],
                  warmup_s=begin if begin is not None else end, duration_s=end,
                  points=curve(points,gap), lower=lower, upper=upper, target=target,
                  limits_changed=bool(changes_of_limits), uncertain=bool(changes_of_limits or session.get("unknown_gap") or session.get("history_incomplete")),
                  metrics=metrics(points, min(end, begin if begin is not None else end), end, lower, upper, gap))
    return output
