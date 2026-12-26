"""Virtuální hodiny a izolovaná databáze pro opakovatelné scénáře."""

from pathlib import Path

import pytest

from udirna.engine import Engine
from udirna.models import Reading, Settings
from udirna.store import Store


class Clock:
    """Nezávislý posun monotónního času i UTC bez čekání."""

    def __init__(self):
        self.value = 1000.0
        self.wall = 1795842000.0

    def monotonic(self):
        return self.value

    def epoch(self):
        return self.wall

    def step(self, seconds):
        """Posune normální chod obou hodin."""
        self.value += seconds
        self.wall += seconds


class Rig:
    """Udržuje jeden model zařízení a skutečné SQLite transakce."""

    def __init__(self, folder: Path):
        self.path = folder / "core.sqlite"
        self.clock = Clock()
        self.settings = Settings(limits_confirmed=True)
        self.reopen("test-boot")

    def reopen(self, boot_id):
        """Simuluje nový proces a volitelně nový start hardware."""
        if hasattr(self, "db"):
            self.db.close()
        self.db = Store(self.path)
        self.engine = Engine(self.db, self.settings, boot_id, self.clock, simulated=True, capture_notifications=True)

    def tick(self, chamber=80, ambient=0, seconds=5):
        """Odebere jeden vzorek z obou rolí, včetně výpadku."""
        self.clock.step(seconds)
        self.engine.ingest({"chamber": Reading(chamber), "ambient": Reading(ambient)})

    def warm(self):
        """Zahájí seanci a vyčká na pracovní pásmo s čerstvým měřením."""
        self.tick()
        self.engine.start()
        for _ in range(25):
            self.tick()
        assert self.engine.session["state"] == "MONITORING"
        return self.engine.session["id"]


@pytest.fixture
def rig(tmp_path):
    """Vytvoří čerstvé zařízení se samostatným souborem SQLite."""
    result = Rig(tmp_path)
    yield result
    result.db.close()
