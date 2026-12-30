"""Verzované příkazy pro interní službu a omezeného místního klienta."""

import copy
import csv
import hmac
import io
import sqlite3
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .procedure import Guide, Advance
from .expert import Annotation, annotate, report
from .engine import Engine, Rejected
from .i18n import preferred_language, text
from .models import ROLES, BatchDetails, Probe, Profile, Settings, StrictModel
from .store import SQLITE_SEQUENCE_MAX, encoded

ID_PATTERN = r"^[0-9a-f]{32}$"
Identifier = Annotated[str, Path(pattern=ID_PATTERN)]
ActionKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=160,
                                  pattern=r"^[A-Za-z0-9:.@_-]+$")]


class ProfileChange(StrictModel):
    profile: Profile


class ConfigChange(StrictModel):
    """Atomická výměna poslední přečtené revize."""

    revision: int = Field(ge=1)
    settings: Settings


class LimitsChange(StrictModel):
    """Pracovní nastavení měnitelné z hlavního přehledu."""

    revision: int = Field(ge=1)
    minimum_c: float
    target_c: float
    maximum_c: float
    horizon_min: float = Field(ge=1, le=30)
    walk_min: int | None = Field(default=None, ge=0, le=30)
    intervention_s: int = Field(ge=0, le=1800)
    chamber_name: str = Field(min_length=1, max_length=40)
    ambient_name: str = Field(min_length=1, max_length=40)
    confirmed: Literal[True]


class MeasurementChange(StrictModel):
    """Změní jen interval snímání v potvrzené revizi."""

    revision: int = Field(strict=True, ge=1)
    interval_s: int = Field(strict=True, ge=3, le=15)


class MeasurementSetting(StrictModel):
    """Potvrzená hodnota a výsledná revize na Pi."""

    config_revision: int
    interval_s: int


class ProbeAssignment(StrictModel):
    revision: int = Field(strict=True, ge=1)
    chamber_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    ambient_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    confirmed: bool = Field(strict=True)


class ProbePreview(StrictModel):
    sensor_id: str
    quality: Literal["valid", "error", "stale", "unavailable"]
    raw_c: float | None
    sample_age_s: float | None
    error: str | None


class ProbeMapping(StrictModel):
    config_revision: int
    chamber: Probe
    ambient: Probe
    confirmed: bool


class ProbeInventory(ProbeMapping):
    editable: bool
    items: list[ProbePreview]


class Acknowledgement(StrictModel):
    """Oznámení se vztahuje k době a seanci, pro které bylo vydáno."""

    session_id: str | None = Field(default=None, pattern=ID_PATTERN)


class Intervention(StrictModel):
    """Zásah z UI nebo akce spojená s konkrétní výzvou."""

    reason: Literal["refuel", "door", "enough"]
    alarm_id: str | None = Field(default=None, pattern=ID_PATTERN)


class Dispatch(StrictModel):
    """Potvrzení předání pro konkrétní pronajatý pokus."""

    attempt: str = Field(pattern=ID_PATTERN)
    handed_off: bool


class Shutdown(StrictModel):
    """Výslovně potvrzené vypnutí se stavem z přehledu."""

    confirmed: Literal[True]
    session_id: str | None = Field(default=None, pattern=ID_PATTERN)


class ClockChange(StrictModel):
    """Celočíselné Unix UTC s rozsahem pokrývajícím životnost projektu."""

    epoch: int = Field(strict=True, ge=1735689600, lt=4102444800)


class TemperatureStatus(StrictModel):
    """Veřejná reprezentace výsledku a čerstvosti jedné sondy."""

    sensor_id: str
    role: Literal["chamber", "ambient"]
    name: str
    unit: Literal["°C"]
    value_c: float | None
    raw_c: float | None
    last_known_c: float | None
    sample_age_s: float | None
    last_success_utc: datetime | None
    quality: Literal["valid", "error", "stale", "unavailable"]
    error: str | None
    offset_c: float | None = None
    utc: datetime | None = None
    time_quality: str | None = None
    boot_id: str | None = None
    monotonic_s: float | None = None


class Status(StrictModel):
    """Konzistentní snímek, jeho verze a stav hlavních funkcí."""

    version: str
    snapshot_seq: int
    boot_id: str
    monotonic_s: float
    utc: datetime
    time_quality: Literal["trusted", "user_synced", "unverified"]
    simulated: bool
    profile: Profile
    config_revision: int
    probe_roles_confirmed: bool
    settings: Settings
    sensors: dict[str, TemperatureStatus]
    sample_attempt_age_s: float | None
    session: dict
    delta_c: float | None
    trend: dict
    delta_trend: dict
    extras: dict | None = None
    sauna: dict | None = None
    fuel_study: dict | None = None
    fuel_advice: dict | None = None
    alarms: dict
    health: dict


class MobileHealth(BaseModel):
    """Dokládá dostupný zápis pro klienta a ponechá stávající diagnostiku."""

    model_config = ConfigDict(extra="allow")
    measurement_interval_write: Literal[True]
    probe_assignment_write: Literal[True]
    cpu_temperature_c: float | None = None
    batch_write: Literal[True] = True
    clock_write: bool = False


class MobileWeather(StrictModel):
    location: str
    observed_utc: datetime
    temperature_c: float | None


class MobileStatus(Status):
    health: MobileHealth
    weather: MobileWeather | None = None


class HistoryEvent(StrictModel):
    """Událost viditelná v časové ose seance s omezeným obsahem."""

    seq: int
    utc: datetime
    kind: str
    reason: str | None = None
    alarm_kind: str | None = None
    alarm_id: str | None = None
    time_quality: str | None = None
    boot_id: str | None = None
    monotonic_s: float | None = None
    session_elapsed_s: float | None = None


class HistoryEventPage(StrictModel):
    """Konec určuje prázdný kurzor, nikoli počet viditelných událostí."""

    items: list[HistoryEvent]
    next_after: int | None


HISTORY_EVENT_KINDS = frozenset({
    "session_started", "monitoring_started", "session_finished", "session_recovery", "session_resumed",
    "intervention", "alarm_active", "alarm_resolved", "alarm_acknowledged", "alarm_reason_changed",
    "settings_changed", "profile_changed", "history_paused_low_space", "history_recording_resumed",
    "measurement_cycle_gap", "sensor_read_error", "planned_duration_reached",
})


def session_elapsed(record: dict, started: dict) -> float | None:
    """Dopočte staré záznamy jen uvnitř doloženého bootu."""
    if record.get("session_elapsed_s") is not None:
        return record["session_elapsed_s"]
    if (started.get("boot_id") and record.get("boot_id") == started["boot_id"]
            and record.get("monotonic_s") is not None and started.get("monotonic_s") is not None):
        return max(0, record["monotonic_s"] - started["monotonic_s"])
    return None


def history_event(sequence: int, record: dict, started=None) -> HistoryEvent | None:
    """Promítne jen provozní události, bez interních dat a pokusů o oznámení."""
    kind = record["event"]
    if kind not in HISTORY_EVENT_KINDS:
        return None
    alarm = record.get("alarm", {})
    return HistoryEvent(
        seq=sequence, utc=record["utc"], kind=kind,
        reason=alarm.get("reason") or record.get("reason") or record.get("cause"),
        alarm_kind=alarm.get("kind") or record.get("kind"),
        alarm_id=alarm.get("id") or record.get("alarm_id"),
        time_quality=record.get("time_quality"), boot_id=record.get("boot_id"),
        monotonic_s=record.get("monotonic_s"), session_elapsed_s=session_elapsed(record, started or {}),
    )


def session_index(engine: Engine):
    """Sdílí seznam historie a aktuální stav běžící seance."""
    with engine.lock:
        items = engine.store.sessions()
        if engine.session:
            current = engine.public_session(engine.now())
            items = [current if item["id"] == current["id"] else item for item in items]
    return {"items": items}


def session_samples(engine: Engine, identifier: str, after: int, limit: int):
    """Vrátí nejvýše jednu stránku vzorků s pokračováním."""
    with engine.lock:
        session = engine.store.session(identifier)
        if not session:
            raise Rejected("Seance nebyla nalezena.", 404)
        items = engine.store.samples(identifier, after, limit + 1)
    return {"items": [sample | {"session_elapsed_s": session_elapsed(sample, session["started"])}
                      for sample in items[:limit]],
            "next_after": items[limit - 1]["seq"] if len(items) > limit else None}


def session_events(engine: Engine, identifier: str, after: int, limit: int, *, windows=None, final_window=False):
    """Stránkuje audit seance i tehdy, když část událostí není veřejná."""
    with engine.lock:
        session = engine.store.session(identifier)
        if not session:
            raise Rejected("Seance nebyla nalezena.", 404)
        rows = engine.store.event_page(identifier, after, limit + 1, finished=session["state"] == "FINISHED",
                                       windows=windows, final_window=final_window)
    items = [event for sequence, record in rows[:limit]
             if (event := history_event(sequence, record, session["started"])) is not None]
    return HistoryEventPage(items=items, next_after=rows[limit - 1][0] if len(rows) > limit else None)


def request_language(request: Request) -> str:
    return getattr(request.state, "language", None) or preferred_language(request.headers.get("accept-language"))


def error_response(request: Request, error: Rejected) -> JSONResponse:
    """Převede očekávané odmítnutí do bezpečné a čitelné odpovědi."""
    return JSONResponse({"detail": text(str(error), code=request_language(request))}, status_code=error.code)


def storage_error(request: Request, _error: Exception) -> JSONResponse:
    """Oznámí chybu úložiště bez úniku cest či obsahu databáze."""
    return JSONResponse({"detail": text("Zápis se nepodařil. Zkontroluj stav úložiště.", code=request_language(request))}, status_code=503)


def synchronize_clock(engine: Engine, epoch: int, sync_clock) -> dict:
    """Přijme čas jednou za boot, před začátkem nebo při obnově seance."""
    if sync_clock is None:
        raise Rejected("Převzetí času není v tomto režimu dostupné.")
    if engine.time_quality() != "unverified" or (engine.active() and engine.session["state"] != "RECOVERY"):
        raise Rejected("Čas lze převzít při startu před zahájením měření seance.")
    sync_clock(epoch)
    engine.record("clock_synchronized_from_client")
    return {"ok": True}


def export_session(engine: Engine, identifier: str, format_name: str) -> Response:
    """Vytvoří konzistentní export konkrétní seance včetně chyb a událostí."""
    with engine.lock:
        session = engine.store.session(identifier)
        if not session:
            raise Rejected("Seance nebyla nalezena.", 404)
        if engine.session and engine.session["id"] == identifier:
            session = engine.public_session(engine.now())
        # The nested summary of a live session can change during transfer.
        session = copy.deepcopy(session)
        sample_end, event_end = engine.sample_seq, engine.store.last_event_sequence(identifier)
    headers = {"Content-Disposition": f'attachment; filename="udirna-{identifier}.{format_name}"',
               "Cache-Control": "no-store"}
    if format_name == "json":
        return StreamingResponse(json_pages(engine, identifier, session, sample_end, event_end),
                                 media_type="application/json", headers=headers)
    return StreamingResponse(csv_pages(engine, identifier, session, sample_end, event_end),
                             media_type="text/csv; charset=utf-8", headers=headers)


def json_pages(engine: Engine, identifier: str, session: dict, sample_end: int, event_end: int):
    """Reuse JSON written by the store and release the lock before each network write."""
    yield '{"session":' + encoded(session)
    for name, end in (("samples", sample_end), ("events", event_end)):
        yield ',"' + name + '":['
        cursor = 0
        while cursor < end:
            with engine.lock:
                page = engine.store.export_page(identifier, name, cursor, end)
            if not page:
                break
            yield ("," if cursor else "") + ",".join(payload for _, payload in page)
            cursor = page[-1][0]
        yield "]"
    yield "}"


def csv_pages(engine: Engine, identifier: str, session: dict, sample_end: int, event_end: int):
    """Streamuje omezené dávky exportu k původnímu kurzoru a mezi dávkami uvolní měření."""
    output = io.StringIO()
    fields = ("kind", "seq", "utc", "time_quality", "boot_id", "monotonic_s", "profile", "role", "sensor_id", "quality",
              "raw_c", "offset_c", "value_c", "delta_c", "error", "details")
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerow({"kind": "session", "profile": session.get("profile", "smoker"), "details": encoded(session)})
    yield output.getvalue()
    for history, end in (("sample", sample_end), ("event", event_end)):
        after = 0
        while after < end:
            with engine.lock:
                if history == "sample":
                    batch = [(row["seq"], row) for row in engine.store.samples(identifier, after, 240)]
                else:
                    batch = engine.store.event_page(identifier, after, 80, finished=False)
            if not batch:
                break
            output.seek(0)
            output.truncate()
            for sequence, row in batch:
                if sequence > end:
                    break
                writer.writerow({"kind": history, **row, **({"details": encoded(row)} if history == "event" else {})})
            yield output.getvalue()
            after = batch[-1][0]


def probe_preview(engine: Engine, sensor_id: str, now: float) -> ProbePreview:
    item = engine.probe_previews.get(sensor_id)
    if sensor_id not in engine.probe_ids or item is None:
        error = "missing_sensor" if sensor_id not in engine.probe_ids else "waiting_for_reading"
        return ProbePreview(sensor_id=sensor_id, quality="unavailable", raw_c=None,
                            sample_age_s=None, error=error)
    stamp, reading = item
    age = max(0, now - stamp)
    quality = "stale" if age >= engine.settings.stale_s else "error" if reading.error or reading.raw_c is None else "valid"
    return ProbePreview(sensor_id=sensor_id, quality=quality,
                        raw_c=reading.raw_c if quality == "valid" else None, sample_age_s=age, error=reading.error)


def probe_mapping(engine: Engine) -> dict:
    return {"config_revision": engine.revision, "chamber": engine.settings.chamber.model_dump(),
            "ambient": engine.settings.ambient.model_dump(), "confirmed": engine.probe_roles_confirmed}


def probe_inventory(engine: Engine) -> dict:
    assigned = {getattr(engine.settings, role).sensor_id for role in ROLES}
    ids = sorted(assigned | set(sorted(engine.probe_ids - assigned)[:14]))
    now = engine.now()
    return {**probe_mapping(engine), "editable": not engine.active(),
            "items": [probe_preview(engine, key, now) for key in ids]}


def set_probe_roles(engine: Engine, body: ProbeAssignment) -> dict:
    """Stejná validace pro párované klienty a servisní web."""
    if not body.confirmed:
        raise Rejected("Potvrď současně přiřazení obou sond.", 422)
    if body.revision != engine.revision:
        raise Rejected("Nastavení se změnilo. Ověř obě sondy v nové revizi.")
    if engine.active():
        raise Rejected("Přiřazení sond lze potvrdit mimo aktivní seanci.")
    if body.chamber_id == body.ambient_id:
        raise Rejected("Každá role musí mít jiné ID sondy.", 422)
    now = engine.now()
    selected = dict(chamber=body.chamber_id, ambient=body.ambient_id)
    if any(probe_preview(engine, sensor_id, now).quality != "valid" for sensor_id in selected.values()):
        raise Rejected("Obě vybrané sondy musí mít čerstvé platné měření.", 422)
    current = engine.settings
    existing = {getattr(current, role).sensor_id: getattr(current, role) for role in ROLES}
    values = current.model_dump()
    for role, sensor_id in selected.items():
        name = getattr(current, role).name
        calibration = existing.get(sensor_id)
        values[role] = calibration.model_dump() | {"name": name} if calibration else {"sensor_id": sensor_id, "name": name}
    try:
        settings = Settings.model_validate(values)
    except ValueError as error:
        raise Rejected("Rozsah nově přiřazené vnitřní sondy neumožňuje uložené pracovní meze.", 422) from error
    if settings != current or not engine.probe_roles_confirmed:
        engine.set_config(body.revision, settings)
        engine.probe_roles_confirmed = True
        engine.record("probe_roles_confirmed", revision=engine.revision, roles=selected)
    return probe_mapping(engine)


def set_limits(engine: Engine, body: LimitsChange):
    current = engine.settings.model_dump()
    for name in ("minimum_c", "target_c", "maximum_c", "horizon_min", "intervention_s"):
        current[name] = getattr(body, name)
    if body.walk_min is not None:
        current["walk_min"] = body.walk_min
    current["chamber"]["name"], current["ambient"]["name"] = body.chamber_name, body.ambient_name
    current["limits_confirmed"] = body.confirmed
    try:
        settings = Settings.model_validate(current)
    except ValueError as error:
        raise Rejected("Meze musí být v rozsahu sondy a platí minimum < cíl < horní mez.", 422) from error
    return engine.set_config(body.revision, settings)


def router_for(engine: Engine, token: str, shutdown, *, mobile=False, sync_clock=None,
               network_access=None, weather=False) -> APIRouter:
    """Sdílí doménové příkazy. Systémovou správu má jen interní volající."""

    bearer = HTTPBearer(auto_error=False)

    def authorize(request: Request, authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        """Nepřijímá cookies ani token v URL."""
        if not authorization or not hmac.compare_digest(authorization.credentials.encode(), token.encode()):
            raise HTTPException(401, text("Přístupový klíč chybí nebo není platný.", code=request_language(request)))

    router = APIRouter(dependencies=[Depends(authorize)])

    if mobile:
        from .network_access import NetworkChange, NetworkSetting

        @router.post("/api/v1/config/wifi")
        def wifi(request: Request, body: dict):
            from .wifi import command
            return command(request, engine, network_access, body)

        @router.get("/api/v1/config/networks", response_model=NetworkSetting)
        def network_settings(request: Request):
            if network_access is None:
                raise Rejected("Správa sítí je dostupná přes domácí adresu Pi.", 404)
            return network_access.setting(request)

        @router.post("/api/v1/config/networks", response_model=NetworkSetting)
        def update_networks(request: Request, body: NetworkChange):
            if network_access is None:
                raise Rejected("Správa sítí je dostupná přes domácí adresu Pi.", 404)
            return network_access.update(request, body)

    def change(key: str, endpoint: str, payload, function):
        """Spáruje použitý klíč s konkrétní cestou a validovaným obsahem."""
        return engine.mutate(key, encoded([endpoint, payload]), function)

    @router.get("/health/live")
    def live():
        return {"live": True}

    @router.get("/health/ready")
    def ready():
        health = engine.status()["health"]
        return JSONResponse(health, 200 if health["ready"] else 503)

    @router.get("/api/v1/status", response_model=MobileStatus if mobile else Status)
    def status(request: Request):
        with engine.lock:
            snapshot = engine.status()
            if mobile:
                snapshot["health"]["measurement_interval_write"] = True
                snapshot["health"]["probe_assignment_write"] = True
                snapshot["health"]["clock_write"] = sync_clock is not None
                code = request_language(request)
                for alarm in snapshot["alarms"].values():
                    for field in ("title", "display_title"):
                        alarm[field] = text(alarm[field], code=code)
                snapshot["health"]["powerbank"] = text(snapshot["health"]["powerbank"], code=code)
                if weather and snapshot["profile"] == "smoker" and (place := engine.store.weather_location()):
                    reading = engine.store.latest_weather(place["id"])
                    if reading:
                        snapshot["weather"] = MobileWeather(location=place["name"],
                            observed_utc=datetime.fromtimestamp(reading["observed_utc"], timezone.utc),
                            temperature_c=reading.get("temperature_2m"))
            return snapshot

    @router.post("/api/v1/profile")
    def profile(body: ProfileChange, key: ActionKey):
        return change(key, "profile", body.model_dump(), lambda: engine.set_profile(body.profile))

    def config():
        with engine.lock:
            return {"config_revision": engine.revision, "settings": engine.settings.model_dump()}

    def configure(body: ConfigChange, key: ActionKey):
        return change(key, "config", body.model_dump(), lambda: engine.set_config(body.revision, body.settings))

    @router.post("/api/v1/config/limits")
    def limits(body: LimitsChange, key: ActionKey):
        return change(key, "limits", body.model_dump(), lambda: set_limits(engine, body))

    @router.post("/api/v1/sessions")
    def start(key: ActionKey, body: BatchDetails | None = None):
        batch = body.model_dump() if body else None
        return change(key, "start", batch, lambda: engine.start(batch))

    @router.post("/api/v1/sessions/{identifier}/finish")
    def finish(identifier: Identifier, key: ActionKey):
        return change(key, "finish", identifier, lambda: engine.finish(identifier))

    @router.post("/api/v1/sessions/{identifier}/resume")
    def resume(identifier: Identifier, key: ActionKey):
        return change(key, "resume", identifier, lambda: engine.resume(identifier))

    @router.post("/api/v1/sessions/{identifier}/refuel")
    def refuel(identifier: Identifier, body: Intervention, key: ActionKey):
        return change(key, "refuel", [identifier, body.model_dump()],
                      lambda: engine.intervene(identifier, body.reason, body.alarm_id, request_id=key))

    @router.post("/api/v1/alarms/{identifier}/acknowledge")
    def acknowledge(identifier: Identifier, body: Acknowledgement, key: ActionKey):
        return change(key, "acknowledge", [identifier, body.model_dump()],
                      lambda: engine.acknowledge(identifier, body.session_id))

    @router.post("/api/v1/notifications/claim")
    def claim(request: Request, key: ActionKey, quiet_voltage: bool = False):
        # Prázdné kontroly nejsou trvalé požadavky a nezaplňují databázi.
        with engine.lock:
            replay = engine.store.replay(key)
            if not replay and not engine.can_claim(quiet_voltage=quiet_voltage):
                return {"notification": None}
            return change(key, "claim", {"quiet_voltage": True} if quiet_voltage else None,
                          lambda: engine.claim(request_language(request), quiet_voltage=quiet_voltage))

    @router.post("/api/v1/notifications/{identifier}/dispatch-result")
    def dispatch_result(identifier: Identifier, body: Dispatch, key: ActionKey):
        return change(key, "dispatch", [identifier, body.model_dump()],
                      lambda: engine.dispatch_result(identifier, body.attempt, body.handed_off))

    @router.post("/api/v1/notifications/test")
    def test(key: ActionKey):
        return change(key, "notification_test", None, engine.queue_test)

    @router.post("/api/v1/notifications/{identifier}/confirm-test")
    def confirm_test(identifier: Identifier, key: ActionKey):
        return change(key, "notification_test_confirm", identifier, lambda: engine.confirm_test(identifier))

    @router.get("/api/v1/sessions/{identifier}/samples")
    def samples(identifier: Identifier, after: Annotated[int, Query(ge=0, le=SQLITE_SEQUENCE_MAX)] = 0,
                limit: Annotated[int, Query(ge=1, le=5000)] = 1000):
        return session_samples(engine, identifier, after, limit)

    @router.get("/api/v1/sessions/{identifier}/export")
    def export(identifier: Identifier, format: Literal["csv", "json"] = "csv"):
        return export_session(engine, identifier, format)

    def poweroff(body: Shutdown, key: ActionKey):
        if shutdown is None:
            raise Rejected("Systémové vypnutí není v tomto režimu dostupné.", 409)

        def persist_shutdown():
            active = engine.session["id"] if engine.active() else None
            if active != body.session_id:
                raise Rejected("Seance se změnila. Znovu ověř stav před vypnutím.")
            if active:
                engine.finish(active)
            engine.record("shutdown_requested")
            return {"accepted": True, "boot_id": engine.boot_id}

        with engine.lock:
            result = change(key, "shutdown", body.model_dump(), persist_shutdown)
            # Při opakování stejného požadavku nesmí stará odpověď vypnout novou seanci.
            if result["boot_id"] != engine.boot_id or engine.active():
                raise Rejected("Požadavek patří k dřívějšímu provozu.")
            if not engine.poweroff_pending:
                shutdown()
                engine.poweroff_pending = True
        return result

    if mobile:
        @router.get("/api/v1/probes", response_model=ProbeInventory)
        def probes():
            with engine.lock:
                return probe_inventory(engine)

        @router.post("/api/v1/config/probes", response_model=ProbeMapping)
        def assign_probes(body: ProbeAssignment, key: ActionKey):
            return change(key, "probes", body.model_dump(), lambda: set_probe_roles(engine, body))

        @router.post("/api/v1/config/measurement", response_model=MeasurementSetting)
        def measurement(body: MeasurementChange, key: ActionKey):
            """Ponechá v platnosti mez zastarání i ostatní konfiguraci."""
            def update():
                if body.revision != engine.revision:
                    raise Rejected("Nastavení se změnilo. Načti a ověř novou hodnotu.")
                if body.interval_s == engine.settings.interval_s:
                    return {"config_revision": engine.revision, "interval_s": body.interval_s}
                if engine.settings.stale_s < 2 * body.interval_s:
                    raise Rejected("Interval musí být nejvýše polovina meze zastarání.", 422)
                values = engine.settings.model_dump()
                values["interval_s"] = body.interval_s
                engine.set_config(body.revision, Settings.model_validate(values))
                return {"config_revision": engine.revision, "interval_s": engine.settings.interval_s}

            return change(key, "measurement", body.model_dump(), update)

        @router.get("/api/v1/guide")
        def guide():
            with engine.lock:
                return engine.guide.model_dump()

        @router.post("/api/v1/guide")
        def update_guide(body: Guide, key: ActionKey):
            return change(key, "guide", body.model_dump(), lambda: engine.plan(body))

        @router.post("/api/v1/sessions/{identifier}/advance")
        def phase(identifier: Identifier, body: Advance, key: ActionKey):
            return change(key, "advance", [identifier, body.phase], lambda: engine.advance(identifier, body.phase))

        @router.get("/api/v1/sessions/{identifier}/expert")
        def expert(identifier: Identifier):
            return report(engine.store.path, identifier)

        @router.post("/api/v1/sessions/{identifier}/journal")
        def journal_action(identifier: Identifier, body: Annotation, key: ActionKey):
            return change(key, "journal", [identifier, body.model_dump()], lambda: annotate(engine, identifier, body))

        @router.get("/api/v1/sessions")
        def sessions():
            return session_index(engine)

        @router.get("/api/v1/sessions/{identifier}/events", response_model=HistoryEventPage)
        def history_events(identifier: Identifier, after: Annotated[int, Query(ge=0, le=SQLITE_SEQUENCE_MAX)] = 0,
                           limit: Annotated[int, Query(ge=1, le=250)] = 100):
            return session_events(engine, identifier, after, limit)

        @router.post("/api/v1/device/clock")
        def clock(body: ClockChange, key: ActionKey):
            """Zapisuje pouze čas telefonu a ukládá výsledek idempotentně."""
            return change(key, "clock", body.model_dump(), lambda: synchronize_clock(engine, body.epoch, sync_clock))
    else:
        router.add_api_route("/api/v1/config", config, methods=["GET"])
        router.add_api_route("/api/v1/config", configure, methods=["PUT"])
        router.add_api_route("/api/v1/device/shutdown", poweroff, methods=["POST"])

    return router
