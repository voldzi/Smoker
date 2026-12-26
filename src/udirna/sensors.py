"""Deterministický simulátor a podmíněný linuxový adaptér pro DS18B20."""

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .models import ROLES, Reading, Role, Settings

W1_ID = re.compile(r"28-[0-9a-f]{12}")


def parse_w1(data: str) -> Reading:
    """Zpracuje výsledek konverze, CRC a případné stavové chyby ovladače."""
    lines = data.strip().splitlines()
    if len(lines) != 2 or not re.search(r"\bcrc=[0-9a-f]{2}\s+YES$", lines[0], re.I):
        return Reading(None, "crc_or_conversion")
    match = re.search(r"(?:^|\s)t=(-?\d+)$", lines[1])
    if not match:
        return Reading(None, "missing_temperature")
    value = int(match.group(1)) / 1000
    return Reading(value) if -55 <= value <= 125 else Reading(None, "driver_range")


class W1Source:
    """Používá pouze stabilní ID a časově omezené čtení sysfs."""

    def __init__(self, root: Path = Path("/sys/bus/w1/devices")):
        self.root = root

    def discover(self) -> set[str]:
        """Vrátí stabilní ID bez spuštění teplotní konverze."""
        try:
            return {path.name for path in self.root.iterdir()
                    if W1_ID.fullmatch(path.name) and (path / "w1_slave").is_file()}
        except OSError:
            return set()

    def read_probe(self, sensor_id: str, timeout: float = 2) -> Reading:
        """Čte jednu sondu z již nakonfigurované sběrnice."""
        if not W1_ID.fullmatch(sensor_id):
            return Reading(None, "unmapped_sensor")
        path = self.root / sensor_id / "w1_slave"
        if not path.is_file():
            return Reading(None, "missing_sensor")
        try:
            result = subprocess.run(["/bin/cat", str(path)], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return Reading(None, "timeout")
        except OSError:
            return Reading(None, "io_error")
        return parse_w1(result.stdout) if result.returncode == 0 else Reading(None, "driver_error")

    def read(self, settings: Settings, elapsed_s: float) -> dict[Role, Reading]:
        """Porucha ani timeout jedné sondy nenahradí výsledek druhé."""
        with ThreadPoolExecutor(max_workers=2) as pool:
            reads = {role: pool.submit(self.read_probe, getattr(settings, role).sensor_id) for role in ROLES}
            return {role: future.result() for role, future in reads.items()}


def interpolate(points: tuple[tuple[int, float], ...], time_s: float) -> float:
    """Spojí body scénáře lineárně a ponechá poslední hodnotu."""
    for (start, first), (end, last) in zip(points, points[1:]):
        if time_s < end:
            return first + (last - first) * max(0, time_s - start) / (end - start)
    return points[-1][1]


class SimulatedSource:
    """Reprodukovatelný průběh se samostatnými výpadky obou rolí."""

    def read(self, settings: Settings, elapsed_s: float) -> dict[Role, Reading]:
        """Počítá model výhradně z času scénáře, bez náhodných dat."""
        chamber = interpolate(((0, 20), (480, 80), (2700, 80), (3900, 61), (3930, 57),
                               (4500, 83), (7100, 83), (7500, 110), (7600, 86),
                               (11500, 85), (14400, 55)), elapsed_s)
        ambient = interpolate(((0, -2), (5400, -3), (14400, -7)), elapsed_s)
        return {
            "chamber": Reading(None, "simulated_crc") if 7480 <= elapsed_s < 7540 else Reading(round(chamber, 3)),
            "ambient": Reading(None, "simulated_missing") if 5400 <= elapsed_s < 5700 else Reading(round(ambient, 3)),
        }
