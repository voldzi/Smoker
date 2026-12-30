#!/usr/bin/env python3
"""Local WPA2 enrolment under systemd. No public socket, no command-line keys."""
import grp
import hashlib
import json
import os
import re
import secrets
import shutil
import socketserver
import subprocess
import sys
import time
import uuid
from ipaddress import IPv4Address, IPv4Interface
from pathlib import Path

STATE = Path("/var/lib/udirna-wifi")
PENDING = STATE / "pending.json"
SOCKET = Path("/run/udirna-wifi/control")
WPA = Path("/etc/wpa_supplicant/wpa_supplicant-wlan0.conf")
NM = Path("/etc/NetworkManager/system-connections")
IFACE = "wlan0"


def run(*args, timeout=5):
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, check=True,
                          timeout=timeout, text=True, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}).stdout.strip()


def wpa(command):
    # PrivateTmp isolates /tmp from wpa_supplicant. Put the reply socket
    # in the service runtime directory, which both processes can see.
    return run("wpa_cli", "-s", str(SOCKET.parent), "-i", IFACE, command)


def atomic(path, data):
    tmp = path.with_suffix(".udirna-tmp")
    with tmp.open("wb") as stream:
        os.chmod(tmp, 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)
    fd = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def link():
    data = run("iw", "dev", IFACE, "link")
    name = re.search(r"SSID: (.+)", data)
    signal = re.search(r"signal: (-?\d+)", data)
    return (name[1] if name else "", int(signal[1]) if signal else None)


def has_ip(ip):
    return f"inet {ip}/" in run("ip", "-o", "-4", "addr", "show", "dev", IFACE)


def backend():
    try:
        if run("systemctl", "show", "NetworkManager", "-p", "ActiveState", "--value") == "active":
            return "nm"
    except subprocess.CalledProcessError:
        pass
    if WPA.is_file() and not WPA.is_symlink() and not WPA.stat().st_mode & 0o077 and "PONG" in wpa("ping"):
        return "wpa"
    return None


def key_for(ssid, password):
    if not (isinstance(ssid, str) and ssid.isprintable() and 1 <= len(ssid.encode()) <= 32
            and isinstance(password, str) and password.isascii() and password.isprintable()
            and 8 <= len(password) <= 63):
        raise ValueError()
    return hashlib.pbkdf2_hmac("sha1", password.encode(), ssid.encode(), 4096, 32).hex()


def candidate(p):
    return NM / ("udirna-" + str(uuid.UUID(p["attempt"])) + ".nmconnection")


def boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def offline():
    # A setup card may not bridge another network. No routing, DNS or NAT.
    return (not run("ip", "-4", "route", "show", "default")
            and not run("ip", "-6", "route", "show", "default")
            and all(a["ifname"] in ("lo", IFACE) or not a["addr_info"]
                    for a in json.loads(run("ip", "-j", "addr", "show", "up")))
            and Path("/proc/sys/net/ipv4/ip_forward").read_text().strip() == "0")


def setup_plan(lan):
    address = IPv4Interface(str(lan["ip"]) + "/" + lan["clients"].split("/")[1])
    if (str(address.network) != lan["clients"] or not address.ip.is_private
            or not 16 <= address.network.prefixlen <= 28):
        raise ValueError()
    client = next(x for x in address.network.hosts() if x != address.ip)
    return dict(ip=str(address.ip), address=str(address), client=str(client),
                mask=str(address.netmask), attempt=str(uuid.uuid4()))


def arm():
    """Local operator, private terminal and only a fresh standalone card."""
    if os.getuid() or not sys.stdout.isatty() or not sys.stdin.isatty():
        raise ValueError()
    if (not STATE.is_dir() or PENDING.exists() or (STATE / "card.json").exists()
            or (STATE / "radio.json").exists() or not shutil.which("dnsmasq") or backend() != "nm"):
        raise ValueError()
    runtime = json.loads(Path("/etc/udirna/runtime.json").read_text())
    import sqlite3
    with sqlite3.connect(Path(runtime["database"]).as_uri() + "?mode=ro", uri=True) as db:
        if db.execute("SELECT 1 FROM sessions LIMIT 1").fetchone():
            raise ValueError()
    p = setup_plan(runtime["mobile_lan"])
    ssid, password = "Udirna-" + secrets.token_hex(4), secrets.token_urlsafe(18)
    p.update(boot=boot(), ssid=ssid, key=key_for(ssid, password))
    print("Private setup Wi-Fi / Soukromá instalační Wi-Fi", ssid, password)
    if shutil.which("qrencode"):
        subprocess.run(["qrencode", "-t", "ANSIUTF8"], check=True,
                       input=f"WIFI:T:WPA;S:{ssid};P:{password};;".encode())
    if input("Next boot only / Jen při dalším startu [YES] ") == "YES":
        atomic(STATE / "card.json", json.dumps(p).encode())


class SetupRadio:
    """One local client. The setup profile cannot autoconnect on restart."""
    def __init__(self):
        self.plan = self.dhcp = None
        self.until = self.check_at = 0

    def stop_dhcp(self):
        if self.dhcp is not None:
            self.dhcp.terminate()
            self.dhcp.wait(timeout=3)
            self.dhcp = None

    def close(self):
        self.stop_dhcp()
        if self.plan:
            path = candidate(self.plan)
            identity = str(uuid.UUID(self.plan["attempt"]))
            if identity in run("nmcli", "-g", "UUID", "connection", "show").splitlines():
                run("nmcli", "connection", "delete", "uuid", identity)
            path.unlink(missing_ok=True)
            (STATE / "radio.json").unlink(missing_ok=True)
            self.plan = None

    def start(self):
        marker = STATE / "card.json"
        if not marker.exists():
            return
        p = json.loads(marker.read_text())
        if p["boot"] == boot():
            return
        marker.unlink()
        if not offline() or backend() != "nm" or run("ip", "-4", "-o", "addr", "show", "dev", IFACE):
            return
        path = candidate(p)
        if path.exists() or path.is_symlink():
            return
        self.plan = p
        self.until = time.monotonic() + 600
        atomic(STATE / "radio.json", json.dumps({"attempt": p["attempt"]}).encode())
        data = (f"[connection]\nid={p['ssid']}\nuuid={p['attempt']}\ntype=wifi\ninterface-name={IFACE}\n"
                "autoconnect=false\n[wifi]\nmode=ap\nband=bg\nssid=" + p["ssid"] +
                "\n[wifi-security]\nkey-mgmt=wpa-psk\nproto=rsn;\npsk=" + p["key"] +
                "\n[ipv4]\nmethod=manual\nnever-default=true\naddress1=" + p["address"] +
                "\n[ipv6]\nmethod=disabled\n")
        atomic(path, data.encode())
        run("nmcli", "connection", "load", str(path))
        run("nmcli", "--wait", "20", "connection", "up", "uuid", p["attempt"], timeout=25)
        self.resume()

    def resume(self):
        p = self.plan
        if not p or not offline() or not has_ip(p["ip"]) or time.monotonic() >= self.until:
            self.close()
            return
        self.dhcp = subprocess.Popen(
            ["dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null", "--port=0",
             "--interface=" + IFACE, "--bind-interfaces", "--except-interface=lo", "--dhcp-leasefile=/dev/null",
             "--dhcp-option=3", "--dhcp-option=6", "--dhcp-range=" + ",".join([p["client"], p["client"], p["mask"], "2m"])],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def expire(self):
        if self.plan and self.dhcp:
            now = time.monotonic()
            if now >= self.until or self.dhcp.poll() is not None:
                self.close()
            elif now >= self.check_at:
                self.check_at = now + 3
                if not offline() or not has_ip(self.plan["ip"]):
                    self.close()


def rollback(p, *, allow_setup=False):
    if p["backend"] == "nm":
        candidate(p).unlink(missing_ok=True)
        run("nmcli", "connection", "reload")
        if not p.get("setup") or allow_setup:
            run("nmcli", "--wait", "20", "connection", "up", "uuid", str(uuid.UUID(p["previous"])), timeout=25)
    else:
        atomic(WPA, (STATE / "saved.conf").read_bytes())
        if wpa("reconfigure") != "OK":
            raise ValueError()
    PENDING.unlink()
    (STATE / "saved.conf").unlink(missing_ok=True)


def configure(p):
    ssid = p["ssid"].encode()
    if p["backend"] == "nm":
        content = (f"[connection]\nid=Udirna-{p['attempt']}\nuuid={p['attempt']}\ntype=wifi\ninterface-name={IFACE}\n"
                   "autoconnect=false\n[802-11-wireless]\nmode=infrastructure\nhidden=true\nssid="
                   + "".join(f"{n};" for n in ssid) + "\n[802-11-wireless-security]\nkey-mgmt=wpa-psk\npsk="
                   + p["key"] + "\n[ipv4]\nmethod=auto\n[ipv6]\nmethod=auto\n")
        path = candidate(p)
        atomic(path, content.encode())
        run("nmcli", "connection", "load", str(path))
        run("nmcli", "--wait", "20", "connection", "up", "uuid", p["attempt"], timeout=25)
    else:
        saved = (STATE / "saved.conf").read_text()
        header = "\n".join(line for line in saved.splitlines()
                           if line.startswith(("country=", "ctrl_interface=", "update_config=", "ap_scan=")))
        atomic(WPA, (header + "\nnetwork={\n ssid=" + ssid.hex() + "\n scan_ssid=1\n key_mgmt=WPA-PSK\n psk="
                     + p["key"] + '\n id_str="udirna-' + p["attempt"] + '"\n}\n').encode())
        if wpa("reconfigure") != "OK":
            raise ValueError()


def networks():
    entries = wpa("scan_results").splitlines()[1:]
    return sorted({v[4] for row in entries if len(v := row.split("\t", 4)) == 5
                   and "PSK" in v[3] and v[4].isprintable() and v[4] and "\\" not in v[4]})[:32]


class Agent:
    def __init__(self):
        self.radio = SetupRadio()
        self.pending = None
        self.switch_at = None
        self.deadline = 0

    def recover(self):
        if PENDING.exists():
            p = json.loads(PENDING.read_text())
            rollback(p, allow_setup=bool(self.radio.plan) and time.monotonic() < self.radio.until)
            if self.radio.plan and not self.radio.dhcp:
                self.radio.resume()
        self.pending = self.switch_at = None

    def tick(self):
        self.radio.expire()
        if self.pending and time.monotonic() >= self.deadline:
            self.recover()
        elif self.switch_at and time.monotonic() >= self.switch_at:
            self.switch_at = None
            try:
                self.radio.stop_dhcp()
                configure(self.pending)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.recover()

    def handle(self, body):
        self.tick()
        action, ip = body["action"], str(IPv4Address(body["ip"]))
        now = time.monotonic()
        if action == "try":
            if self.radio.plan and self.radio.until - now < 125:
                raise ValueError()
            if self.pending or not has_ip(ip) or not (self.radio.dhcp or link()[0]):
                raise ValueError()
            driver = backend()
            if not driver:
                raise ValueError()
            p = dict(ssid=body["ssid"], key=key_for(body["ssid"], body["password"]), ip=ip,
                     backend=driver, attempt=str(uuid.UUID(body["attempt"])))
            if driver == "nm":
                if candidate(p).exists() or candidate(p).is_symlink():
                    raise ValueError()
                p["previous"] = str(uuid.UUID(run("nmcli", "-g", "GENERAL.CON-UUID", "device", "show", IFACE)))
                if self.radio.plan:
                    if p["previous"] != self.radio.plan["attempt"]:
                        raise ValueError()
                    p["setup"] = True
                if p["previous"] == p["attempt"] or p["attempt"] in run("nmcli", "-g", "UUID", "connection", "show").splitlines():
                    raise ValueError()
            else:
                atomic(STATE / "saved.conf", WPA.read_bytes())
            atomic(PENDING, json.dumps(p).encode())
            self.pending = p
            self.switch_at, self.deadline = now + 3, now + 120
        elif action in ("confirm", "cancel"):
            p = self.pending
            if not p or str(uuid.UUID(body["attempt"])) != p["attempt"] or ip != p["ip"]:
                raise ValueError()
            if action == "cancel":
                self.deadline = now
                self.switch_at = None
            else:
                if self.switch_at or link()[0] != p["ssid"] or not has_ip(ip) or time.monotonic() >= self.deadline:
                    raise ValueError()
                if p["backend"] == "nm":
                    if run("nmcli", "-g", "GENERAL.CON-UUID", "device", "show", IFACE) != p["attempt"]:
                        raise ValueError()
                    if p.get("setup") and self.radio.plan is None:
                        raise ValueError()
                    run("nmcli", "connection", "modify", "uuid", p["attempt"],
                        "connection.autoconnect", "yes", "connection.autoconnect-priority", "999")
                else:
                    status = wpa("status").splitlines()
                    if "id_str=udirna-" + p["attempt"] not in status or "wpa_state=COMPLETED" not in status:
                        raise ValueError()
                if time.monotonic() >= self.deadline:
                    raise ValueError()
                PENDING.unlink()
                self.pending = None
                self.radio.close()
                (STATE / "saved.conf").unlink(missing_ok=True)
        elif action == "scan" and not self.pending:
            wpa("scan")
        elif action != "status":
            raise ValueError()
        ssid, signal = (self.radio.plan["ssid"], None) if self.radio.dhcp else link()
        try:
            choices = networks() if action == "status" else []
        except (OSError, subprocess.SubprocessError):
            choices = []
        return dict(available=bool(backend()), ssid=ssid, signal=signal, networks=choices,
                    pending=bool(self.pending), remaining=max(1, 1 + int(self.deadline - now)) if self.pending else 0)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(1)
        try:
            data = self.server.agent.handle(json.loads(self.rfile.readline(4096)))
        except Exception:
            data = {"error": True}
        self.wfile.write(json.dumps(data).encode() + b"\n")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--arm-setup"]:
        try:
            arm()
        except Exception:
            sys.exit("Setup is not available / Příprava nové karty není dostupná.")
        sys.exit(0)
    agent = Agent()
    agent.recover()
    prior = STATE / "radio.json"
    if prior.exists():
        agent.radio.plan = json.loads(prior.read_text())
        agent.radio.close()
    if sys.argv[1:] == ["udirna"]:
        agent.radio.start()
    SOCKET.unlink(missing_ok=True)
    with socketserver.UnixStreamServer(str(SOCKET), Handler) as server:
        server.agent = agent
        os.chown(SOCKET, 0, grp.getgrnam(sys.argv[1]).gr_gid)
        SOCKET.chmod(0o660)
        server.timeout = 0.5
        while True:
            agent.tick()
            server.handle_request()
