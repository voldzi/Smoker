"""Omezený servisní web s monotónní relací, synchronizací a exportem."""

import hashlib
import hmac
import html
import secrets
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime, timezone
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import Field

from .api import (ClockChange, Identifier, LimitsChange, ProbeAssignment, ProfileChange, error_response, export_session,
                  probe_inventory, session_events, session_index, session_samples, set_limits, set_probe_roles,
                  storage_error, synchronize_clock)
from .engine import Engine, Rejected
from .fuel_study import study_summary
from .i18n import LANGUAGES, language, local_zone, localized, preferred_language, script, text
from .models import PROFILE_NAMES, BatchDetails, StrictModel
from .monitor import decimal, event_windows, history_page, language_links, monitor_page, monitor_snapshot, nav
from .network_access import NetworkAccess, NetworkChange, NetworkSetting
from .presentation import probe_label
from .store import SQLITE_SEQUENCE_MAX, encoded
from .weather import WeatherLocation, render_csv

STYLE = Path(__file__).with_name("service.css").read_text(encoding="utf-8")
SCRIPT = Path(__file__).with_name("service.js").read_text()
HISTORY_SCRIPT = Path(__file__).with_name("history.js").read_text()


def password_hash(password: str, salt: str) -> str:
    """Vypočte verifier servisního hesla bez uložení hesla v otevřeném tvaru."""
    from hashlib import scrypt
    return scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


class Login(StrictModel):
    """Omezený vstup ještě před výpočtem verifieru."""

    password: str = Field(min_length=1, max_length=128)


class SessionAction(StrictModel):
    action: Literal["start", "finish", "resume", "refuel", "door"]
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    batch: BatchDetails | None = None
    session_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class WeatherChange(StrictModel):
    location: WeatherLocation | None


class WebAuth:
    """Drží omezené pokusy i náhodné relace pouze v paměti."""

    def __init__(self, engine, salt, verifier, cookie):
        self.engine, self.salt, self.verifier = engine, salt, verifier
        self.cookie = cookie
        self.lock = threading.RLock()
        self.attempts = deque()
        self.sessions = {}

    def login(self, password: str) -> str:
        """Kombinuje globální limit s konstantním porovnáním verifieru."""
        with self.lock:
            now = self.engine.now()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 8:
                raise Rejected("Příliš mnoho pokusů. Zkus to za minutu.", 429)
            self.attempts.append(now)
            if not hmac.compare_digest(password_hash(password, self.salt), self.verifier):
                raise Rejected("Servisní heslo nesouhlasí.", 401)
            self.sessions = {key: until for key, until in self.sessions.items() if until > now}
            if len(self.sessions) >= 32:
                self.sessions.pop(next(iter(self.sessions)))
            token = secrets.token_urlsafe(32)
            self.sessions[token] = now + 1800
            return token

    def accepted(self, request: Request) -> bool:
        """Použije pouze serverovou monotónní platnost."""
        with self.lock:
            return self.sessions.get(request.cookies.get(self.cookie, ""), 0) > self.engine.now()


def weather_settings(place, sample):
    name = html.escape(place["name"], quote=True) if place else ""
    latitude = place["latitude"] if place else ""
    longitude = place["longitude"] if place else ""
    if sample:
        observed = datetime.fromtimestamp(sample["observed_utc"], timezone.utc)
        now = datetime.now(timezone.utc)
        timestamp = observed.isoformat()
        state = text('Poslední modelový údaj') if 0 <= (now - observed).total_seconds() <= 2700 else text('Zastaralý modelový údaj')
        temp = f'{decimal(sample["temperature_2m"])} °C' if sample["temperature_2m"] is not None else "—"
        summary = f'<p>{state}: {temp} · <time datetime="{timestamp}">{timestamp}</time></p>'
    else:
        summary = text('<p>Čeká na první modelová data.</p>') if place else text('<p>Sběr počasí je vypnutý.</p>')
    stop = text('<button type="button" id="weather-stop">Vypnout sběr</button>') if place else ""
    return (
        text('<h2>Počasí u udírny</h2>') + summary +
        text(
            '<p>Po uložení Pi posílá souřadnice službě Open-Meteo a ukládá modelová data po 15 '
            'minutách.</p><form id="weather-location"><label for="weather-name">Název místa</label><input '
            'id="weather-name" required maxlength="80" value="{0}"><label for="weather-latitude">Zeměpisná '
            'šířka</label><input id="weather-latitude" type="number" step="any" min="-90" max="90" required '
            'value="{1}"><label for="weather-longitude">Zeměpisná délka</label><input id="weather-longitude" '
            'type="number" step="any" min="-180" max="180" required value="{2}"><button type="submit">Uložit '
            'lokalitu</button></form>',
            name,
            latitude,
            longitude
        ) + stop +
        text('<p><a href="/weather/export.csv">Stáhnout historii počasí (CSV)</a></p>')
    )


ClientNetworks = IPv4Network | tuple[IPv4Network, ...] | Callable[[], tuple[IPv4Network, ...]]


def allowed_client(request: Request, clients: ClientNetworks) -> bool:
    if request.client is None:
        return False
    try:
        address = IPv4Address(request.client.host)
    except ValueError:
        return False
    networks = clients() if callable(clients) else clients
    if isinstance(networks, IPv4Network):
        networks = (networks,)
    return any(address in network for network in networks)


def network_panel(setting: NetworkSetting) -> str:
    lan = html.escape(setting.lan)
    vpn = html.escape(setting.vpn or "", quote=True)
    summary = (text(
        '<h2>Povolené sítě</h2><p>Domácí síť <strong>{0}</strong></p><details><summary>Jak nastavit '
        'přístup přes VPN?</summary><p>Zadej síť přidělovanou klientům VPN. Například 192.168.51.0/24. '
        'Nastavení platí pro mobilní API i tento web. Změnu ulož z domácí sítě.</p></details>',
        lan
    ))
    if not setting.can_edit:
        return summary + text('<p>Síť VPN <strong>{0}</strong></p>', vpn or text('Vypnutá'))
    return (summary + text(
        '<form id="networks"><label for="vpn-cidr">Síť VPN</label><input id="vpn-cidr" value="{0}" '
        'placeholder="192.168.51.0/24" maxlength="18" spellcheck="false" autocapitalize="off" '
        'aria-describedby="vpn-hint"><p id="vpn-hint">Prázdné pole vypne přístup přes VPN.</p><p '
        'id="vpn-state">VPN přístup {1}</p><div class="history-controls"><button type="submit">Uložit '
        'povolené sítě</button><button type="button" id="vpn-stop">Vypnout VPN '
        'přístup</button></div></form>',
        vpn,
        text('povolený') if vpn else text('vypnutý')
    ))


def probe_panel(inventory: dict, profile: str) -> str:
    confirmed = text('Role potvrzené na Pi') if inventory["confirmed"] else text('Role čekají na potvrzení')
    header = text('<h2 id="probe-settings">Přiřazení sond</h2><p id="probe-confirmed">{0}</p>', confirmed)
    options = []
    for item in inventory["items"]:
        temperature = f"{decimal(item.raw_c)} °C" if item.raw_c is not None else text('Nedostupná')
        label = f"{html.escape(item.sensor_id)} · {temperature}"
        options.append((item.sensor_id, label, item.quality != "valid"))
    assignments = ""
    for role in ("chamber", "ambient"):
        current = inventory[role]
        selected = current["sensor_id"]
        saved = html.escape(selected)
        label = html.escape(text(probe_label(profile, role, current["name"])))
        if not inventory["editable"]:
            assignments += f'<p>{label} · {saved}</p>'
            continue
        choices = "".join(
            f'<option value="{html.escape(key, quote=True)}"{" selected" if key == selected else ""}'
            f'{" disabled" if disabled else ""}>{name}</option>' for key, name, disabled in options)
        assignments += f'<label for="probe-{role}">{label}</label><select required id="probe-{role}">{choices}</select>'
    if not inventory["editable"]:
        return header + assignments + text('<p>Role lze změnit po ukončení seance.</p>')
    return (header + text(
        '<p>Zahřej jednu sondu v ruce a vyber ji podle živého odečtu.</p><form id="probe-form" '
        'data-revision="{0}">{1}<div class="history-controls"><button type="submit">Uložit obě '
        'role</button><a href="/service#probe-settings">Obnovit odečty</a></div></form>',
        inventory["config_revision"],
        assignments
    ))


def limits_panel(status: dict, active: bool) -> str:
    settings = status["settings"]
    heading = text('<h2>Pracovní meze a názvy sond</h2>')
    if active:
        return heading + text('<p>Meze lze upravit po ukončení seance.</p>')
    fields = (("minimum_c", text('Dolní mez (°C)')), ("target_c", text('Cílová teplota (°C)')),
              ("maximum_c", text('Horní mez (°C)')), ("horizon_min", text("Horizont odhadu (min)")),
              ("intervention_s", text('Zklidnění po zásahu (s)')))
    numeric = "".join(f'<label for="limit-{name}">{text(label)}</label>'
                      f'<input id="limit-{name}" type="number" step="any" required value="{settings[name]}">'
                      for name, label in fields)
    names = "".join(f'<label for="limit-{role}_name">{text(label)}</label>'
                    f'<input id="limit-{role}_name" required maxlength="40" value="{html.escape(settings[role]["name"], quote=True)}">'
                    for role, label in (("chamber", text('Název vnitřní sondy')), ("ambient", text('Název venkovní sondy'))))
    checked = " checked" if settings["limits_confirmed"] else ""
    help_text = (f'<details><summary>{text("Jak funguje odhad?")}</summary>'
                 f'<p>{text("Horizont určuje, kolik minut před očekávaným poklesem k dolní mezi se má ozvat upozornění. Po přiložení nebo otevření dvířek dá Pi teplotě čas na ustálení.")}</p></details>')
    return (heading + help_text + text(
        '<form id="limits" data-revision="{0}">{1}{2}<label><input id="limit-confirmed" type="checkbox" '
        'required{3}>Potvrzuji pracovní meze pro tuto udírnu.</label><button type="submit">Uložit pracovní '
        'meze</button></form>',
        status["config_revision"],
        numeric,
        names,
        checked
    ))


def service_app(engine: Engine, origin: str, ha_url: str | None, salt: str, verifier: str, sync_clock,
                *, clients: ClientNetworks | None = None, network_access: NetworkAccess | None = None,
                timezone_name: str | None = None, weather: bool = True):
    """Oddělí servisní web od interního API a omezí původ mutací."""
    import sqlite3
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_exception_handler(Rejected, error_response)
    app.add_exception_handler(sqlite3.Error, storage_error)
    url = urlsplit(origin)
    secure = url.scheme == "https"
    cookie = "__Host-udirna_session" if secure else "udirna_session"
    language_cookie = "__Host-udirna_language" if secure else "udirna_language"
    auth = WebAuth(engine, salt, verifier, cookie)
    allowed_host = url.netloc
    zone = local_zone(timezone_name)
    translations = {}
    for code in LANGUAGES:
        with localized(code, zone):
            translations[code] = script()
    static_assets = {
        "/service.css": (STYLE, "text/css"),
        "/service.js": (SCRIPT, "text/javascript"),
        "/history.js": (HISTORY_SCRIPT, "text/javascript"),
    }
    etags = {path: '"' + hashlib.sha256(body.encode()).hexdigest() + '"'
             for path, (body, _) in static_assets.items()}

    @app.exception_handler(RequestValidationError)
    async def form_error(request, _error):
        return error_response(request, Rejected("Zkontroluj vyplněné údaje.", 422))

    @app.middleware("http")
    async def constrain(request: Request, call_next):
        selection = request.query_params.get("lang") if request.url.path in {"/", "/monitor", "/history", "/service"} else None
        saved = request.cookies.get(language_cookie)
        code = selection if selection in LANGUAGES else saved if saved in LANGUAGES else preferred_language(
            request.headers.get("accept-language"))
        request.state.language = code
        with localized(code, zone):
            response = await restrict(request, call_next)
        response.headers["Content-Language"] = code
        if selection in LANGUAGES and response.status_code < 400:
            response.set_cookie(language_cookie, code, max_age=31536000, secure=secure, httponly=True, samesite="strict", path="/")
        return response

    async def restrict(request: Request, call_next):
        if clients is not None and not allowed_client(request, clients):
            return JSONResponse({"detail": text('Servisní web je dostupný jen z povolené místní sítě.')}, 403)
        if request.headers.get("host") != allowed_host:
            return JSONResponse({"detail": text('Použij přímou servisní IP adresu.')}, 403)
        if request.method != "GET" and (request.headers.get("origin") != origin or
                                        request.headers.get("content-type") != "application/json"):
            return JSONResponse({"detail": text('Požadavek musí vzniknout na místní servisní stránce.')}, 403)
        if request.method == "POST":
            try:
                length = int(request.headers.get("content-length", ""))
            except ValueError:
                length = 0
            if not 1 <= length <= 2048:
                return JSONResponse({"detail": text('Neplatná velikost požadavku.')}, 413)
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.update({"X-Content-Type-Options": "nosniff",
                                 "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                                 "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                                                            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"})
        return response

    @app.get("/language.js")
    async def language_script():
        return Response(translations[language.get()], media_type="text/javascript")

    @app.get("/service.js")
    @app.get("/history.js")
    @app.get("/service.css")
    async def asset(request: Request):
        path = request.url.path
        body, media_type = static_assets[path]
        headers = {"ETag": etags[path], "Cache-Control": "private, no-cache"}
        if request.headers.get("if-none-match") == etags[path]:
            return Response(status_code=304, headers=headers)
        return Response(body, media_type=media_type, headers=headers)

    @app.get("/", response_class=HTMLResponse)
    @app.get("/service", response_class=HTMLResponse)
    def page(request: Request):
        heading = "Udírna"
        links = ""
        simulation = text('<p class="test">TEST · simulovaná teplota</p>') if engine.simulated else ""
        if not auth.accepted(request):
            body = (text(
                '<h2>Servisní přihlášení</h2><p>Přihlášení k místnímu zařízení Udírna.</p><form id="login"><label '
                'for="password">Servisní heslo</label><input type="password" id="password" '
                'autocomplete="current-password" required maxlength="128"><button type="submit">Přihlásit '
                'se</button></form>'
            ))
        else:
            heading = text('Servis')
            links = nav("service")
            quality = engine.time_quality()
            if quality == "unverified" and sync_clock:
                clock = text('<p>Čas Pi čeká na ověření.</p><button id="sync">Nastavit čas z tohoto zařízení</button>')
            elif quality == "unverified":
                clock = text('<p>Čas Pi není ověřený.</p>')
            else:
                clock = text('<p>Čas zařízení je připravený.</p>')
            with engine.lock:
                profile, active = engine.profile, engine.active()
                place = engine.store.weather_location()
                latest_weather = engine.store.latest_weather(place["id"]) if place else None
                inventory = probe_inventory(engine)
                status = engine.status()
                study = study_summary(engine.store.fuel_results(status["session"]["id"] or "")) if profile == "smoker" else None
            choices = "".join(f'<option value="{value}"{" selected" if value == profile else ""}>{text(name)}</option>'
                              for value, name in PROFILE_NAMES.items())
            disabled = " disabled" if active else ""
            profile_panel = (text(
                '<h2>Provozní profil</h2><form id="profile"><label for="profile-value">Profil '
                'měření</label><select id="profile-value"{0}>{1}</select><button type="submit"{2}>Uložit '
                'profil</button>',
                disabled,
                choices,
                disabled
            )
                             + (text('<p>Profil lze změnit po ukončení seance.</p>') if active else "") + '</form>')
            cpu = status["health"]["cpu_temperature_c"]
            storage = text('Aktivní') if status["health"]["recording"] else text('Pozastavený')
            diagnostics = (text('<h2>Diagnostika</h2><p>Služba {0} · Záznam {1}</p>', html.escape(status["version"]), storage.lower())
                           + (f'<p>{text("Teplota procesoru Pi")} {decimal(cpu)} °C</p>' if cpu is not None else ""))
            dashboard = ""
            if ha_url and (quality != "unverified" or engine.simulated):
                dashboard += text('<p><a class="action" href="{0}">Otevřít Home Assistant</a></p>', html.escape(ha_url))
            weather_panel = "" if engine.simulated else (
                weather_settings(place, latest_weather) if weather else
                text('<h2>Počasí u udírny</h2><p>Počasí je vypnuté v nastavení služby na Pi.</p>')
            )
            analytics = ""
            if study is not None:
                count = study["sessions"]
                detail = (text(
                    '<p>Dokončené srovnatelné seance: {0}. Průměrná chyba trendu: {1} min · pokusného odhadu: {2} '
                    'min.</p>',
                    count,
                    study["baseline_mae"],
                    study["shadow_mae"]
                )
                          if count else text('<p>Čeká na dokončené seance se srovnatelným počasím.</p>'))
                analytics = text('<details><summary>Odhad dalšího přiložení</summary>') + detail + '</details>'
            networks = network_panel(network_access.setting(request)) if network_access else ""
            limits = limits_panel(status, active) if profile == "smoker" else ""
            sections = (profile_panel, probe_panel(inventory, profile), limits, networks,
                        weather_panel, diagnostics + clock + analytics)
            body = dashboard + '<div class="settings-grid">' + "".join(
                f'<section>{section}</section>' for section in sections if section
            ) + '</div>'
        return (text(
            '<!doctype html><html lang="{0}"><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"><title>Udírna · servis</title><link rel="stylesheet" '
            'href="/service.css"><script src="/language.js" defer></script><script src="/service.js" '
            'defer></script><main><header>{1}{2}<h1>{3}</h1></header>{4}{5}</main></html>',
            language.get(),
            links,
            language_links(),
            heading,
            simulation,
            body
        ))

    @app.post("/login")
    def login(body: Login):
        token = auth.login(body.password)
        response = JSONResponse({"ok": True})
        response.set_cookie(cookie, token, secure=secure, httponly=True, samesite="strict", path="/")
        return response

    if network_access is not None:
        @app.post("/networks")
        def update_networks(request: Request, change: NetworkChange):
            if not auth.accepted(request):
                raise Rejected("Nejprve se přihlas k měřicímu zařízení.", 401)
            return network_access.update(request, change)

    @app.post("/weather/location")
    def set_weather_location(request: Request, change: WeatherChange):
        if not auth.accepted(request) or engine.simulated:
            raise Rejected("Nejprve se přihlas k měřicímu zařízení.", 401)
        if not weather:
            raise Rejected("Počasí je vypnuté v nastavení služby na Pi.", 409)
        with engine.lock:
            engine.store.set_weather_location(change.location.model_dump() if change.location else None)
        return {"ok": True}

    @app.get("/weather/export.csv")
    def weather_csv(request: Request):
        if not auth.accepted(request) or engine.simulated:
            raise Rejected("Nejprve se přihlas k měřicímu zařízení.", 401)
        with engine.lock:
            rows = engine.store.weather_export()
        return Response(render_csv(rows), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="udirna-pocasi.csv"'})

    @app.post("/probes")
    def update_probes(request: Request, body: ProbeAssignment):
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        return engine.mutate(secrets.token_hex(16), "web-probes", lambda: set_probe_roles(engine, body))

    @app.post("/profile")
    def set_profile(request: Request, body: ProfileChange):
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        return engine.mutate(secrets.token_hex(16), "web-profile", lambda: engine.set_profile(body.profile))

    @app.post("/limits")
    def update_limits(request: Request, body: LimitsChange):
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        return engine.mutate(secrets.token_hex(16), "web-limits", lambda: set_limits(engine, body))

    @app.post("/session")
    def session_action(request: Request, body: SessionAction):
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        key = body.request_id or secrets.token_hex(16)

        def change():
            if body.action == "start":
                if body.request_id and (engine.active() or engine.public_session(engine.now())["id"] != body.session_id):
                    raise Rejected("Stav dávky se změnil. Načti aktuální přehled.")
                return engine.start(body.batch.model_dump() if body.batch else None)
            if body.action == "finish":
                return engine.finish(body.session_id)
            if body.action == "resume":
                return engine.resume(body.session_id)
            return engine.intervene(body.session_id, body.action, request_id=key)

        fingerprint = encoded(["web-session", body.model_dump(exclude={"request_id"})])
        return engine.mutate(key, fingerprint, change)

    @app.get("/monitor", response_class=HTMLResponse)
    def monitor(request: Request):
        """Stejná měřicí služba pro přehled a provozní příkazy."""
        if not auth.accepted(request):
            return RedirectResponse("/", 303)
        return monitor_page(engine.status())

    @app.get("/history", response_class=HTMLResponse)
    def history_view(request: Request):
        if not auth.accepted(request):
            return RedirectResponse("/", 303)
        with engine.lock:
            status = engine.status()
            return history_page(session_index(engine)["items"], status["session"]["id"])

    @app.get("/monitor/snapshot", response_class=HTMLResponse)
    def refresh_monitor(request: Request):
        """Obnoví čtecí fragment jen v existující servisní relaci."""
        if not auth.accepted(request):
            raise Rejected("Servisní přihlášení vypršelo.", 401)
        return monitor_snapshot(engine.status())

    @app.get("/monitor/history/{identifier}")
    def history(request: Request, identifier: Identifier,
                after: Annotated[int, Query(ge=0, le=SQLITE_SEQUENCE_MAX)] = 0,
                event_after: Annotated[int, Query(ge=0, le=SQLITE_SEQUENCE_MAX)] = 0):
        """Omezená stránka grafu a odpovídající část auditu pro servisní relaci."""
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        with engine.lock:
            samples = session_samples(engine, identifier, after, 240)
            session = engine.store.session(identifier)
            before = engine.store.sample_at(identifier, after) if after else session["started"]
            end = None
            if samples["next_after"] is None:
                end = engine.stamp(engine.now()) if engine.active() and engine.session["id"] == identifier else session.get("finished")
            windows = event_windows(samples["items"], before, end)
            events = session_events(engine, identifier, event_after, 80, windows=windows,
                                    final_window=samples["next_after"] is None)
        return {"samples": samples, "events": events, "profile": session.get("profile", "smoker"),
                "unknown_gap": session.get("unknown_gap", False)}

    @app.post("/clock")
    def set_clock(request: Request, body: ClockChange):
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        with engine.lock:
            result = synchronize_clock(engine, body.epoch, sync_clock)
            engine._save()
        return result

    @app.get("/export/{identifier}/{format_name}")
    def download(request: Request, identifier: Identifier, format_name: str):
        if not auth.accepted(request):
            raise Rejected("Nejprve se přihlas.", 401)
        if format_name not in {"csv", "json"}:
            raise Rejected("Neznámý formát.", 404)
        return export_session(engine, identifier, format_name)

    return app
