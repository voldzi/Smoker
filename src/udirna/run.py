"""Start místních rozhraní a jednoho měřicího cyklu."""

import argparse
import asyncio
import base64
import fcntl
import hashlib
import hmac
import json
import os
import platform
import re
import signal
import socket
import sqlite3
import ssl
import subprocess
import time
from contextlib import contextmanager
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ConfigDict, Field, model_validator

from . import VERSION
from .api import error_response, request_language, router_for, storage_error
from .engine import Engine, Rejected, SystemClock
from .i18n import text
from .models import ROLES, Settings, StrictModel
from .network_access import NetworkAccess, PRIVATE_NETWORKS, RESERVED_NETWORKS, valid_vpn
from .sensors import SimulatedSource, W1Source
from .store import Store, backup, encoded
from .weather import collect_weather
from .web import ClientNetworks, allowed_client, service_app

MARKER = Path("/run/udirna-clock/ready")
HELPER = "/usr/local/libexec/udirna-privileged"
NATIVE_MARKER = Path("/run/udirna-native-clock/ready")
NATIVE_HELPER = "/usr/local/libexec/udirna-native-privileged"
TIMESYNCD_READY = Path("/run/systemd/timesync/synchronized")
LOCAL_NETWORKS = (*PRIVATE_NETWORKS, IPv4Network("127.0.0.0/8"))
PAIRING_DOMAIN = b"udirna:pairing:v1:"


class PairingProof(StrictModel):
    """Veřejný otisk a autentizační kód ověřitelný heslem aplikace."""

    certificate_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    mac: str = Field(pattern=r"^[0-9a-f]{64}$")


class MobileRuntime(StrictModel):
    """Certifikát a samostatný token klienta na konkrétní místní adrese."""

    model_config = ConfigDict(hide_input_in_errors=True)
    ip: IPv4Address
    port: int = Field(default=8443, ge=1024, le=65535)
    token: str = Field(min_length=24, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$", repr=False)
    certificate: Path
    private_key: Path

    @model_validator(mode="after")
    def local_tls(self):
        """Naslouchání vyžaduje privátní unicast adresu a úplný pár TLS."""
        if not any(self.ip in network for network in LOCAL_NETWORKS):
            raise ValueError("Mobilní rozhraní vyžaduje konkrétní privátní IPv4 adresu.")
        if not (self.certificate.is_absolute() and self.private_key.is_absolute()):
            raise ValueError("TLS certifikát a klíč vyžadují absolutní cestu.")
        return self


class LANMobileRuntime(MobileRuntime):
    """Druhé HTTPS rozhraní pro rezervovanou adresu Pi v místní síti."""

    port: int = Field(default=8444, ge=1024, le=65535)
    clients: IPv4Network
    vpn_clients: IPv4Network | None = None
    web_port: int | None = Field(default=None, ge=1024, le=65535)
    web_certificate: Path | None = None
    web_private_key: Path | None = None
    reserved_networks: tuple[IPv4Network, ...] = RESERVED_NETWORKS

    @property
    def client_networks(self) -> tuple[IPv4Network, ...]:
        return (self.clients,) if self.vpn_clients is None else (self.clients, self.vpn_clients)

    @model_validator(mode="after")
    def restrict_clients(self):
        if (not any(self.clients.subnet_of(network) for network in PRIVATE_NETWORKS)
                or self.ip not in self.clients or self.ip in {self.clients.network_address, self.clients.broadcast_address}
                or any(self.clients.overlaps(network) for network in self.reserved_networks)):
            raise ValueError("LAN API musí používat vlastní privátní podsíť mimo hotspot a servisní Ethernet.")
        if self.vpn_clients is not None and not valid_vpn(self.vpn_clients, self.clients, self.reserved_networks):
            raise ValueError("VPN klienti musí být v samostatné privátní podsíti mimo hotspot a servisní Ethernet.")
        if self.web_certificate is not None or self.web_private_key is not None:
            if not (self.web_port and self.web_certificate and self.web_certificate.is_absolute()
                    and self.web_private_key and self.web_private_key.is_absolute()):
                raise ValueError("HTTPS web vyžaduje samostatný úplný pár TLS s absolutními cestami.")
        return self


class Runtime(StrictModel):
    """Nastavení procesu a samostatný interní token i servisní verifier."""

    model_config = ConfigDict(hide_input_in_errors=True)
    source: Literal["w1", "simulator"]
    database: Path
    token: str = Field(min_length=24, max_length=128, pattern=r"^[a-zA-Z0-9_-]+$", repr=False)
    salt: str = Field(pattern=r"^[0-9a-f]{32}$")
    verifier: str = Field(pattern=r"^[0-9a-f]{128}$")
    service_ip: IPv4Address = IPv4Address("127.0.0.1")
    service_port: int = Field(default=8080, ge=1024, le=65535)
    core_port: int = Field(default=8765, ge=1024, le=65535)
    ha_port: int = Field(default=8123, ge=1024, le=65535)
    capture_notifications: bool = False
    speed: int = Field(default=1, ge=1, le=120)
    setup: Settings = Settings()
    mobile: MobileRuntime | None = None
    mobile_lan: LANMobileRuntime | None = None
    clock_mode: Literal["managed", "system"] = "managed"
    timezone: str | None = None
    weather: Literal["off", "personal", "customer"] = "personal"
    weather_key_file: Path | None = None

    @model_validator(mode="after")
    def separate_interfaces(self):
        """Mobilní rozhraní nesmí sdílet interní token ani port služby."""
        mobiles = [mobile for mobile in (self.mobile, self.mobile_lan) if mobile is not None]
        tokens = [self.token, *(mobile.token for mobile in mobiles)]
        if len(set(tokens)) != len(tokens):
            raise ValueError("Rozhraní API vyžadují vzájemně rozdílné přístupové klíče.")
        ports = [self.service_port, self.core_port, self.ha_port, *(mobile.port for mobile in mobiles)]
        if self.mobile_lan and self.mobile_lan.web_port is not None:
            ports.append(self.mobile_lan.web_port)
        if len(set(ports)) != len(ports):
            raise ValueError("Servisní, interní, HA a mobilní port musí být rozdílné.")
        if (self.mobile_lan and (self.clock_mode == "managed" or self.mobile)
                and self.mobile_lan.reserved_networks != RESERVED_NETWORKS):
            raise ValueError("A managed hotspot and service Ethernet keep their reserved subnets.")
        if self.timezone is not None:
            try:
                ZoneInfo(self.timezone)
            except (ValueError, ZoneInfoNotFoundError) as error:
                raise ValueError("Use an IANA time zone, for example Europe/Prague or UTC.") from error
        if self.weather == "customer":
            if self.weather_key_file is None or not self.weather_key_file.is_absolute():
                raise ValueError("The customer weather service needs an absolute API key file path.")
        elif self.weather_key_file is not None:
            raise ValueError("The API key is only used in customer weather mode.")
        return self


class ScaledClock(SystemClock):
    """Řídí simulaci relativně ke startu a ponechá pravdivý kalendářní čas."""

    def __init__(self, speed):
        self.speed = speed
        self.start = time.monotonic()

    def monotonic(self):
        return self.start + (time.monotonic() - self.start) * self.speed


class ManagedServer(uvicorn.Server):
    """Sdílí signály s druhým lokálním rozhraním."""

    @contextmanager
    def capture_signals(self):
        yield


def marker_quality(simulated, boot_id, marker=MARKER):
    """Aktuální boot vyžaduje výslovně ověřený marker."""
    if simulated:
        return "unverified"
    try:
        boot, quality = marker.read_text().split()
    except FileNotFoundError:
        # A native Pi on a LAN may have synced before a phone connected.
        # Only trust the system's per-boot marker, never the wall clock alone.
        return system_clock_quality() if marker == NATIVE_MARKER else "unverified"
    except (OSError, ValueError):
        return "unverified"
    return quality if boot == boot_id and quality in {"trusted", "user_synced"} else "unverified"


def system_clock_quality():
    """The systemd-timesyncd marker is created after a successful sync in this boot."""
    return "trusted" if TIMESYNCD_READY.is_file() else "unverified"


def privileged(operation, epoch=None, *, helper=HELPER):
    """Provádí jen pevně vymezené operace úzkého systémového pomocníka."""
    try:
        result = subprocess.run(["/usr/bin/sudo", "-n", helper, operation],
                                input=f"{epoch}\n" if epoch is not None else "",
                                text=True, capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise Rejected("Požadavek na systémovou operaci selhal.", 503) from error
    if result.returncode:
        raise Rejected("Systémový pomocník operaci odmítl.", 503)


def power_flags():
    """Čte firmware jen na dostupném Raspberry Pi a oddělí chybu od nulového stavu."""
    try:
        result = subprocess.run(["/usr/bin/vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=1)
        value = re.fullmatch(r"throttled=0x([0-9a-f]+)\s*", result.stdout)
        return int(value[1], 16) if result.returncode == 0 and value else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def api_app(engine: Engine, token: str, shutdown=None, *, mobile=False, sync_clock=None,
            pairing: PairingProof | None = None, network_access: NetworkAccess | None = None, weather=False):
    """Sestaví ASGI aplikaci s autentizací a odpovídajícím rozsahem přístupu."""
    title = "Udírna · místní API pro iPhone" if mobile else "Udírna Core"
    app = FastAPI(title=title, version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_exception_handler(Rejected, error_response)
    app.add_exception_handler(sqlite3.Error, storage_error)
    app.add_exception_handler(OSError, storage_error)
    app.include_router(router_for(engine, token, shutdown, mobile=mobile, sync_clock=sync_clock,
                                  network_access=network_access, weather=weather))
    if mobile and pairing is not None:
        @app.get("/api/v1/pairing-proof", response_model=PairingProof)
        async def pairing_proof(request: Request):
            """Vrátí veřejný doklad identity před odesláním párovacího hesla."""
            if request.url.scheme != "https":
                raise Rejected("Párování vyžaduje místní HTTPS.", 403)
            return pairing
    return app


def mobile_pairing_proof(config: MobileRuntime) -> PairingProof | None:
    """Podepíše otisk listového certifikátu pouze klíčem ve formátu z prvotního nastavení."""
    secret = config.token
    if len(secret) != 43:
        return None
    secret_bytes = base64.urlsafe_b64decode(secret + "=")
    if len(secret_bytes) != 32 or base64.urlsafe_b64encode(secret_bytes).decode().rstrip("=") != secret:
        return None
    # TLS používá první certifikát v souboru i při doplnění navazujícího řetězce.
    pem = config.certificate.read_text(encoding="ascii")
    leaf = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", pem, re.DOTALL)
    if leaf is None:
        raise ValueError("Chybí veřejný TLS certifikát pro spárování aplikace.")
    fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf[0])).hexdigest()
    mac = hmac.digest(secret.encode("utf-8"), PAIRING_DOMAIN + fingerprint.encode("ascii"), "sha256")
    return PairingProof(certificate_sha256=fingerprint, mac=mac.hex())


def mobile_app(engine: Engine, config: MobileRuntime, sync_clock=None, *, clients: ClientNetworks | None = None,
               network_access: NetworkAccess | None = None, weather=False):
    """Povolí malá API volání na přesně zadaném párovaném hostiteli."""
    app = api_app(engine, config.token, mobile=True, sync_clock=sync_clock, pairing=mobile_pairing_proof(config),
                  network_access=network_access, weather=weather)
    expected_host = f"{config.ip}:{config.port}"

    @app.middleware("http")
    async def constrain(request: Request, call_next):
        code = request_language(request)
        if clients is not None and not allowed_client(request, clients):
            return JSONResponse({"detail": text("LAN API je dostupné jen z povolené místní sítě.", code=code)}, 403)
        if request.headers.get("host") != expected_host:
            return JSONResponse({"detail": text("Použij adresu spárované udírny.", code=code)}, 403)
        if request.method == "POST":
            length = request.headers.get("content-length", "0")
            if request.headers.get("transfer-encoding") or not length.isascii() or not length.isdecimal():
                return JSONResponse({"detail": text("Neplatná délka požadavku.", code=code)}, 400)
            if len(length) > 4 or int(length) > 4096:
                return JSONResponse({"detail": text("Požadavek je příliš velký.", code=code)}, 413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Language"] = code
        return response

    return app


def listener(host, port, freebind=False):
    """Naslouchá jen určené adrese, i když AP během bootu ještě nevzniklo."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if freebind:
            sock.setsockopt(socket.IPPROTO_IP, 15, 1)  # Linux IP_FREEBIND
        sock.bind((host, port))
    except BaseException:
        sock.close()
        raise
    return sock


def cpu_temperature():
    """Čte teplotu čipu; chybějící nebo nečitelný údaj vrací jako nedostupný."""
    try:
        milli_c = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text())
    except (OSError, ValueError):
        return None
    return milli_c / 1000 if -40000 <= milli_c <= 150000 else None


async def measure(engine, source, stop, speed):
    """Čte mimo event loop a odmítne cyklus z jiného mapování nebo kalibrace."""
    started = None
    next_health = 0
    previous_extra = None
    while not stop.is_set():
        with engine.lock:
            settings = engine.settings
            now = engine.now()
        delay = (started + settings.interval_s - now) / speed if started is not None else 0
        if delay > 0:
            try:
                await asyncio.wait_for(stop.wait(), timeout=min(delay, .25))
                return
            except asyncio.TimeoutError:
                continue
        started = now
        readings = await asyncio.to_thread(source.read, settings, started - engine.started)
        discovered = await asyncio.to_thread(source.discover) if isinstance(source, W1Source) else None
        from .auxiliary import read_sensors
        extra = await asyncio.to_thread(read_sensors) if engine.guide.extras and not engine.simulated else None
        health = None
        if not engine.simulated and started >= next_health:
            health = {"power_status": await asyncio.to_thread(power_flags),
                      "cpu_temperature_c": await asyncio.to_thread(cpu_temperature)}
            next_health = started + 30
        with engine.lock:
            mapped = {getattr(engine.settings, role).sensor_id for role in ROLES}
            if discovered is not None:
                engine.probe_ids = discovered
                engine.probe_previews = {key: value for key, value in engine.probe_previews.items()
                                         if key in discovered or key in mapped}
            if all(getattr(settings, role) == getattr(engine.settings, role) for role in ROLES):
                engine.ingest(readings, health, extra)
        if discovered is not None and not stop.is_set():
            extra = sorted(discovered - mapped)
            # Změna intervalu během diagnostiky může další cyklus posunout až na tři sekundy.
            remaining = started + 3 - engine.now() - .12
            if extra and remaining >= .85:
                candidate = next((key for key in extra if previous_extra is None or key > previous_extra), extra[0])
                previous_extra = candidate
                probe = await asyncio.to_thread(source.read_probe, candidate, min(remaining, 2))
                with engine.lock:
                    engine.probe_previews[candidate] = (engine.now(), probe)


async def serve(config: Runtime, simulation_source=None):
    """Spustí interní API, omezený web a řízené ukončení ve společném procesu."""
    simulated = config.source == "simulator"
    if simulated and (not config.service_ip.is_loopback or config.mobile_lan is not None
                      or (config.mobile and not config.mobile.ip.is_loopback)):
        raise ValueError("Simulační servisní web má být dostupný pouze lokálně.")
    if not simulated and (platform.system() != "Linux" or config.speed != 1 or config.capture_notifications):
        raise ValueError("Fyzický režim vyžaduje Linux a běžnou rychlost bez testovacího odesílání.")
    if not simulated and not all(re.fullmatch(r"28-[0-9a-f]{12}", getattr(config.setup, role).sensor_id) for role in ROLES):
        raise ValueError("Nejprve potvrď skutečná ID obou sond 1-Wire.")
    boot_id = uuid4().hex if simulated else Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    config.database.parent.mkdir(parents=True, exist_ok=True)
    lock_path = config.database.with_suffix(config.database.suffix + ".lock")
    with lock_path.open("a") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError("Databázi už používá jiný proces Udírny.") from error
        await serve_locked(config, boot_id, simulated, simulation_source)


async def serve_locked(config, boot_id, simulated, simulation_source):
    """Drží jediného zapisujícího po celou dobu běhu služby."""
    weather_enabled = not simulated and config.weather != "off"
    weather_key = None
    if weather_enabled and config.weather_key_file is not None:
        weather_key = config.weather_key_file.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", weather_key):
            raise ValueError("Invalid Open-Meteo API key file.")
    store = Store(config.database)
    sockets = []
    try:
        native = config.mobile is not None or config.mobile_lan is not None
        marker = NATIVE_MARKER if native else MARKER
        helper = NATIVE_HELPER if native else HELPER
        clock_operation = "set-clock-native" if native else "set-clock"
        poweroff_operation = "poweroff-native" if native else "poweroff"
        managed_clock = not simulated and config.clock_mode == "managed"
        set_clock = (lambda epoch: privileged(clock_operation, epoch, helper=helper)) if managed_clock else None
        shutdown = (lambda: privileged(poweroff_operation, helper=helper)) if managed_clock else None
        quality = system_clock_quality if not simulated and config.clock_mode == "system" else (
            lambda: marker_quality(simulated, boot_id, marker)
        )
        engine = Engine(store, config.setup, boot_id, clock=ScaledClock(config.speed) if simulated else None,
                        simulated=simulated, time_quality=quality,
                        capture_notifications=config.capture_notifications)
        internal = api_app(engine, config.token, shutdown)
        web_ip = str(config.service_ip)
        ha_url = None if native else f"http://{web_ip}:{config.ha_port}/udirna-prehled/prehled"
        web = service_app(engine, f"http://{web_ip}:{config.service_port}", ha_url,
                          config.salt, config.verifier, set_clock, timezone_name=config.timezone, weather=weather_enabled)
        sockets.append(listener("127.0.0.1", config.core_port))
        sockets.append(listener(web_ip, config.service_port, not simulated))
        server_options = {"access_log": False, "proxy_headers": False, "timeout_graceful_shutdown": 10}
        servers = [ManagedServer(uvicorn.Config(app, **server_options)) for app in (internal, web)]
        lan = config.mobile_lan
        access = NetworkAccess(engine, lan.clients, lan.vpn_clients, lan.reserved_networks) if lan else None
        for mobile in (config.mobile, config.mobile_lan):
            if mobile is None:
                continue
            sockets.append(listener(str(mobile.ip), mobile.port, not simulated))
            mobile_access = access if isinstance(mobile, LANMobileRuntime) else None
            servers.append(ManagedServer(uvicorn.Config(
                mobile_app(engine, mobile, set_clock, clients=mobile_access.networks if mobile_access else None,
                           network_access=mobile_access, weather=weather_enabled), **server_options,
                ssl_certfile=str(mobile.certificate), ssl_keyfile=str(mobile.private_key),
            )))
        if lan and access and lan.web_port is not None:
            origin = f"https://{lan.ip}:{lan.web_port}"
            lan_web = service_app(engine, origin, None, config.salt, config.verifier, set_clock,
                                  clients=access.networks, network_access=access, timezone_name=config.timezone,
                                  weather=weather_enabled, shutdown=shutdown)
            sockets.append(listener(str(lan.ip), lan.web_port, not simulated))
            servers.append(ManagedServer(uvicorn.Config(
                lan_web, **server_options,
                ssl_certfile=str(lan.web_certificate or lan.certificate),
                ssl_keyfile=str(lan.web_private_key or lan.private_key),
            )))
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, stop.set)
        source = (simulation_source or SimulatedSource()) if simulated else W1Source()
        tasks = [asyncio.create_task(server.serve(sockets=[sock])) for server, sock in zip(servers, sockets)]
        tasks += [asyncio.create_task(measure(engine, source, stop, config.speed)), asyncio.create_task(stop.wait())]
        if weather_enabled:
            tasks.append(asyncio.create_task(collect_weather(engine, stop, weather_key)))
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        stop.set()
        for server in servers:
            server.should_exit = True
        await asyncio.gather(*tasks)
    finally:
        for sock in sockets:
            sock.close()
        store.close()


def main():
    """Spouští službu, zálohu nebo export kontraktu bez nutnosti měřicího zařízení."""
    parser = argparse.ArgumentParser(description="Lokální služba Udírna Pi")
    action = parser.add_subparsers(dest="action", required=True)
    start = action.add_parser("serve")
    start.add_argument("config", type=Path)
    copy = action.add_parser("backup")
    copy.add_argument("source", type=Path)
    copy.add_argument("destination", type=Path)
    schema = action.add_parser("openapi")
    schema.add_argument("--mobile", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "serve":
        asyncio.run(serve(Runtime.model_validate_json(args.config.read_text())))
    elif args.action == "backup":
        backup(args.source, args.destination)
    else:
        pairing = PairingProof(certificate_sha256="0" * 64, mac="0" * 64) if args.mobile else None
        app = api_app(None, "schema-generation-only", mobile=args.mobile, pairing=pairing)
        print(json.dumps(app.openapi(), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
