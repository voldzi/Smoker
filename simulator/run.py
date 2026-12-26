"""Zpřístupní simulátor na localhostu s oddělenými dočasnými daty."""

import argparse
import asyncio
import secrets
import tempfile
from pathlib import Path

from udirna.models import Settings
from udirna.run import Runtime, serve
from udirna.web import password_hash


def main():
    """Volitelný integrační režim posílá jen výrazně označená TEST oznámení."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speed", type=int, default=30, choices=range(1, 121), metavar="1–120")
    parser.add_argument("--capture-notifications", action="store_true")
    parser.add_argument("--directory", type=Path, help="Adresář s uchovanou DB a tokenem pro integrační test.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="udirna-sim-") as temporary:
        folder = args.directory or Path(temporary)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        salt, secret, token = secrets.token_hex(16), secrets.token_urlsafe(18), secrets.token_urlsafe(32)
        token_file = folder / "api.token"
        if not token_file.exists():
            token_file.touch(mode=0o600)
            token_file.write_text(token + "\n")
        token = token_file.read_text().strip()
        print("TEST · simulovaná data. Servisní stránka http://127.0.0.1:8080", flush=True)
        print(f"Testovací servisní heslo pro tento běh: {secret}", flush=True)
        config = Runtime(source="simulator", database=folder / "sim.sqlite", token=token, salt=salt,
                         verifier=password_hash(secret, salt), speed=args.speed,
                         capture_notifications=args.capture_notifications, setup=Settings(limits_confirmed=True))
        asyncio.run(serve(config))


if __name__ == "__main__":
    main()
