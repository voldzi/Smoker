"""Create the source tree intended for the public Raspberry Pi repository."""

import argparse
import gzip
import hashlib
import tarfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_FILES = (
    ".gitignore", "LICENSE", "README.md", "README.en.md", "pyproject.toml", "requirements.lock",
    "requirements-test.lock", "openapi.json", "ios/openapi.mobile.json",
    "docs/images/monitor.cs.png", "docs/images/monitor.en.png",
    "docs/images/expert.cs.png", "docs/images/expert.en.png",
    "docs/INSTALL_PI.cs.md", "docs/INSTALL_PI.en.md", "docs/USE_PI.cs.md", "docs/USE_PI.en.md",
    "deploy/lan/export_source.py", "deploy/lan/udirna.service", "deploy/ios-pi/mqtt_bridge.py",
    "deploy/ios-pi/mqtt-requirements.lock", "deploy/ios-pi/mqtt.example.json",
    "simulator/run.py", "deploy/lan/wifi_agent.py", "deploy/lan/udirna-wifi@.service", "tests/test_advice.py", "tests/test_expert.py", "tests/test_wifi.py", "tests/conftest.py", "tests/test_api.py", "tests/test_domain.py", "tests/test_fuel_study.py",
    "tests/test_mobile.py", "tests/test_public_lan.py", "tests/history.test.mjs", "tests/test_weather.py",
)


# Keep this explicit. A local configuration or an experimental Python module must
# never be included simply because it has the same suffix as a public file.
PUBLIC_MODULES = tuple("src/udirna/" + name for name in (
    "__init__.py", "advice.py", "analytics.py", "api.py", "engine.py", "fuel_study.py", "history.js",
    "expert.py", "expert.js", "thermal.py", "procedure.py", "auxiliary.py",
    "i18n.py", "messages.en.json", "models.py", "monitor.py", "network_access.py",
    "presentation.py", "run.py", "sensors.py", "service.css", "service.js", "setup_lan.py",
    "store.py", "weather.py", "web.py", "wifi.py",
))


def build_archive(destination: Path):
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    paths = sorted(ROOT / name for name in PUBLIC_FILES + PUBLIC_MODULES)
    for path in paths:
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Not a regular public source file: {path.relative_to(ROOT)}")
    destination.mkdir(parents=True, exist_ok=True)
    prefix = f"udirna-pi-{version}"
    archive_path = destination / (prefix + ".tar.gz")
    pending = archive_path.with_suffix(".tmp")
    with pending.open("wb") as raw, gzip.GzipFile(fileobj=raw, filename="", mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            for path in paths:
                member = archive.gettarinfo(str(path), arcname=f"{prefix}/{path.relative_to(ROOT).as_posix()}")
                member.uid = member.gid = member.mtime = 0
                member.uname = member.gname = ""
                member.mode = 0o644
                with path.open("rb") as payload:
                    archive.addfile(member, payload)
    pending.replace(archive_path)
    with archive_path.open("rb") as payload:
        sha256 = hashlib.file_digest(payload, "sha256").hexdigest()
    archive_path.with_name(archive_path.name + ".sha256").write_text(f"{sha256}  {archive_path.name}\n", encoding="ascii")
    return archive_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    arguments = parser.parse_args()
    print(build_archive(arguments.output))
