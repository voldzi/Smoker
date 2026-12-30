"""Paired Wi-Fi wizard. The operating-system helper has a separate lifetime."""

import json
import socket
import uuid
from pathlib import Path
from ipaddress import IPv4Address

from .engine import Rejected

SOCKET = Path("/run/udirna-wifi/control")


def command(request, engine, access, body):
    if request.url.scheme != "https" or not access or not access.can_edit(request) or engine.simulated:
        raise Rejected("Wi-Fi lze měnit jen doma přes HTTPS.", 403)
    if not isinstance(body, dict) or set(body) - {"action", "ssid", "password", "attempt"}:
        raise Rejected("Neplatný požadavek.", 422)
    action = body.get("action")
    if action not in ("status", "scan", "try", "confirm", "cancel"):
        raise Rejected("Neplatný požadavek.", 422)
    if action in ("try", "confirm", "cancel"):
        try:
            uuid.UUID(str(body.get("attempt")))
        except ValueError:
            raise Rejected("Neplatný požadavek.", 422) from None
    if action == "try":
        ssid, password = body.get("ssid"), body.get("password")
        if not (isinstance(ssid, str) and 1 <= len(ssid.encode()) <= 32 and ssid.isprintable()
                and isinstance(password, str) and 8 <= len(password) <= 63
                and password.isascii() and password.isprintable()):
            raise Rejected("Zkontroluj název sítě a heslo WPA2.", 422)
    if any(not isinstance(value, str) or len(value) > 80 for value in body.values()):
        raise Rejected("Neplatný požadavek.", 422)
    if not SOCKET.is_socket():
        return {"available": False, "networks": [], "pending": False}
    try:
        host = str(IPv4Address(request.url.hostname))
    except ValueError:
        raise Rejected("Použij přímou servisní IP adresu.", 403) from None
    payload = json.dumps({**body, "ip": host}).encode() + b"\n"
    try:
        with engine.lock:
            if action != "status" and (engine.active() or engine.poweroff_pending):
                raise Rejected("Dokonči dávku před změnou Wi-Fi.")
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(1.5)
                sock.connect(str(SOCKET))
                if action == "try":
                    # If the HTTP response is lost, the helper can still start a trial.
                    engine.wifi_until = engine.now() + 125
                sock.sendall(payload)
                reply = json.loads(sock.makefile("rb").readline(16384))
            if reply.get("error"):
                raise Rejected("Změnu Wi-Fi nelze potvrdit. Ověř spojení a zkus to znovu.")
            engine.wifi_until = engine.now() + (max(5, reply.get("remaining", 0)) if reply.get("pending") else 0)
            return reply
    except (OSError, ValueError):
        raise Rejected("Správa Wi-Fi je dočasně nedostupná.", 503) from None
