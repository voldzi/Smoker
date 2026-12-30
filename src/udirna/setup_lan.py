"""Prepare a standalone LAN installation with fresh credentials for this Pi."""

import argparse
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.sax.saxutils import escape

from .models import Settings
from .run import LANMobileRuntime, Runtime
from .web import password_hash


def openssl(*arguments):
    subprocess.run(["openssl", *arguments], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def create_certificates(folder: Path, ip: str):
    """Use a pinned app identity and a separate, local HTTPS web trust anchor."""
    key_options = ("-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-sha256")
    leaf_extensions = ("-addext", f"subjectAltName=IP:{ip}", "-addext", "basicConstraints=critical,CA:FALSE",
                       "-addext", "keyUsage=critical,digitalSignature", "-addext", "extendedKeyUsage=serverAuth")
    openssl("req", "-x509", *key_options, "-days", "3650", "-subj", "/CN=Udirna App",
            *leaf_extensions, "-keyout", str(folder / "app.key.pem"), "-out", str(folder / "app.cert.pem"))

    with TemporaryDirectory(prefix="web-cert-", dir=folder) as temp:
        scratch = Path(temp)
        ca_key, web_request, extensions = (scratch / name for name in ("ca.key", "web.csr", "leaf.cnf"))
        openssl("req", "-x509", *key_options, "-days", "3650", "-subj", "/CN=Udirna Local Web CA",
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                "-keyout", str(ca_key), "-out", str(folder / "web-ca.crt"))
        openssl("req", "-new", *key_options, "-subj", f"/CN={ip}",
                "-keyout", str(folder / "web.key.pem"), "-out", str(web_request))
        extensions.write_text(f"subjectAltName=IP:{ip}\nbasicConstraints=critical,CA:FALSE\n"
                              "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n", encoding="ascii")
        openssl("x509", "-req", "-in", str(web_request), "-CA", str(folder / "web-ca.crt"), "-CAkey", str(ca_key),
                "-set_serial", f"0x{secrets.token_hex(16)}", "-days", "397", "-sha256", "-extfile", str(extensions),
                "-out", str(folder / "web.cert.pem"))


def prepare(directory: Path, database: Path, *, ip: str, network: str, chamber: str, ambient: str,
            name: str, timezone: str | None = None):
    directory = directory.resolve()
    if directory.exists():
        raise FileExistsError(directory)
    if not all(re.fullmatch(r"28-[0-9a-f]{12}", identifier) for identifier in (chamber, ambient)):
        raise ValueError("Use the two DS18B20 IDs shown in /sys/bus/w1/devices (28- followed by 12 hex digits).")
    if not 1 <= len(name.encode("utf-8")) <= 63 or any(not char.isprintable() for char in name):
        raise ValueError("Use a printable Bonjour name of at most 63 UTF-8 bytes.")
    default = Settings()
    settings = Settings.model_validate(default.model_dump() | {
        "chamber": default.chamber.model_dump() | {"sensor_id": chamber},
        "ambient": default.ambient.model_dump() | {"sensor_id": ambient},
    })
    service_password, salt = secrets.token_urlsafe(24), secrets.token_hex(16)
    lan = LANMobileRuntime(ip=ip, clients=network, token=secrets.token_urlsafe(32),
                           certificate=directory / "app.cert.pem", private_key=directory / "app.key.pem",
                           web_port=8445, web_certificate=directory / "web.cert.pem", web_private_key=directory / "web.key.pem",
                           reserved_networks=())
    runtime = Runtime(source="w1", database=database.resolve(), token=secrets.token_urlsafe(32), salt=salt,
                      verifier=password_hash(service_password, salt), setup=settings, mobile_lan=lan,
                      clock_mode="system", timezone=timezone, weather="off")
    # Rename a fully populated directory into place. A failed provision leaves no partial configuration.
    with TemporaryDirectory(prefix=".udirna-", dir=directory.parent) as temp:
        staged = Path(temp) / "config"
        staged.mkdir(mode=0o700)
        create_certificates(staged, str(lan.ip))
        # The default walk time is supplied by the app and stored in SQLite.
        # Omitting it here keeps this file readable after a 0.3.2 rollback.
        config = runtime.model_dump_json(indent=2, exclude={"setup": {"walk_min"}})
        (staged / "runtime.json").write_text(config + "\n", encoding="utf-8")
        (staged / "service-password").write_text(service_password + "\n", encoding="ascii")
        for filename in ("runtime.json", "service-password", "app.key.pem", "web.key.pem"):
            (staged / filename).chmod(0o600)
        (staged / "udirna.service.xml").write_text(
            '<?xml version="1.0" standalone="no"?><!DOCTYPE service-group SYSTEM "avahi-service.dtd">\n'
            f'<service-group><name>{escape(name)}</name><service protocol="ipv4">'
            f'<type>_udirna._tcp</type><port>{lan.port}</port><txt-record>endpoint={lan.ip}:{lan.port}</txt-record>'
            '</service></service-group>\n', encoding="utf-8",
        )
        staged.rename(directory)
    return lan


def main():
    parser = argparse.ArgumentParser(description="Udírna LAN setup / Nastavení Udírny v místní síti")
    actions = parser.add_subparsers(dest="action", required=True)
    setup = actions.add_parser("init", help="Create a new installation / Vytvořit novou instalaci")
    setup.add_argument("--directory", type=Path, default=Path("/etc/udirna"))
    setup.add_argument("--database", type=Path, default=Path("/var/lib/udirna/udirna.sqlite"))
    setup.add_argument("--ip", required=True)
    setup.add_argument("--network", required=True)
    setup.add_argument("--chamber", required=True)
    setup.add_argument("--ambient", required=True)
    setup.add_argument("--name", default="Udírna")
    setup.add_argument("--timezone")
    credentials = actions.add_parser("credentials", help="Show secrets in a local terminal / Zobrazit hesla v terminálu")
    credentials.add_argument("--qr", action="store_true", help="Private QR code / Soukromý QR kód")
    credentials.add_argument("--directory", type=Path, default=Path("/etc/udirna"))
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "init":
            lan = prepare(args.directory, args.database, ip=args.ip, network=args.network,
                          chamber=args.chamber, ambient=args.ambient, name=args.name, timezone=args.timezone)
            print(f"Service website / Servisní web: https://{lan.ip}:{lan.web_port}/")
            print(f"App address / Adresa aplikace: {lan.ip}:{lan.port}")
        else:
            if not sys.stdout.isatty():
                parser.exit(2, "Open a private terminal / Otevři soukromý terminál.\n")
            lan = Runtime.model_validate_json((args.directory / "runtime.json").read_text()).mobile_lan
            if lan is None:
                parser.exit(2, "LAN is not configured / Místní síť není nastavena.\n")
            print(f"App address / Adresa aplikace: {lan.ip}:{lan.port}")
            if args.qr:
                subprocess.run(["qrencode", "-t", "ANSIUTF8"], check=True,
                               input=f"UDIRNA1|{lan.ip}:{lan.port}|{lan.token}".encode())
                return
            print(f"App password / Heslo aplikace: {lan.token}")
            print("Service password / Servisní heslo: " + (args.directory / "service-password").read_text().strip())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(2, f"Setup failed / Nastavení selhalo: {error}\n")


if __name__ == "__main__":
    main()
