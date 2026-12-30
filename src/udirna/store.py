"""SQLite transakce a online záloha autoritativních dat."""

import json
import os
import sqlite3
import tempfile
from contextlib import contextmanager
from ipaddress import IPv4Network
from pathlib import Path

SQLITE_SEQUENCE_MAX = 2**63 - 1
SCHEMA = """
CREATE TABLE equipment (id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL);
CREATE TABLE sessions (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE samples (
    seq INTEGER PRIMARY KEY, session_id TEXT, role TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX samples_session_seq ON samples(session_id, seq);
CREATE TABLE events (seq INTEGER PRIMARY KEY, session_id TEXT, payload TEXT NOT NULL);
CREATE INDEX events_session_seq ON events(session_id, seq);
CREATE TABLE requests (id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, response TEXT NOT NULL);
PRAGMA user_version = 1;
"""


WEATHER_SCHEMA = """
CREATE TABLE IF NOT EXISTS weather_locations (id INTEGER PRIMARY KEY, payload TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS weather_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1), location_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS weather_samples (
    location_id INTEGER NOT NULL, observed_utc INTEGER NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (location_id, observed_utc)
);
CREATE INDEX IF NOT EXISTS weather_recent ON weather_samples(observed_utc DESC);
"""


def encoded(value) -> str:
    """Zapisuje jen standardní JSON bez NaN a nekonečen."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Store:
    """WAL s plnou synchronizací a atomickým stavem, vzorky i auditem."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.db = sqlite3.connect(path, timeout=2, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            self.db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
        elif version != 1:
            raise ValueError(f"Nepodporovaná verze databáze: {version}")
        self.db.executescript(WEATHER_SCHEMA)
        # Forecasts are sparse in the audit. Match the same prefix as fuel_results.
        self.db.execute("""CREATE INDEX IF NOT EXISTS events_fuel_results ON events(seq)
                           WHERE payload GLOB '{"event":"fuel_forecast_result",*'""")
        self.db.execute("""CREATE INDEX IF NOT EXISTS events_fuel_response ON events(seq)
                           WHERE payload GLOB '{"event":"fuel_response",*'""")
        self.db.execute("""CREATE INDEX IF NOT EXISTS events_journal ON events(session_id)
                           WHERE payload GLOB '{"event":"journal",*'""")
        self.db.execute("CREATE TABLE IF NOT EXISTS network_settings "
                        "(id INTEGER PRIMARY KEY CHECK (id = 1), vpn TEXT)")
        # Version 0.3.2 strictly validates equipment.settings and rewrites it on
        # startup. Keep new preferences outside that object, in the same transaction.
        self.db.execute("CREATE TABLE IF NOT EXISTS fuel_preferences "
                        "(id INTEGER PRIMARY KEY CHECK (id = 1), walk_min INTEGER NOT NULL "
                        "CHECK (walk_min BETWEEN 0 AND 30))")

    def vpn_network(self, default: IPv4Network | None) -> IPv4Network | None:
        row = self.db.execute("SELECT vpn FROM network_settings WHERE id=1").fetchone()
        if row is None:
            return default
        return IPv4Network(row[0]) if row[0] is not None else None

    def save_vpn_network(self, vpn: IPv4Network | None):
        with self.transaction():
            self.db.execute("INSERT OR REPLACE INTO network_settings VALUES (1, ?)",
                            (str(vpn) if vpn is not None else None,))

    @contextmanager
    def transaction(self):
        """Všechny zápisy snímku uspějí společně nebo se vrátí zpět."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def fuel_responses(self) -> list:
        rows = self.db.execute(
            "SELECT e.payload FROM events e JOIN sessions s ON s.id=e.session_id "
            "WHERE json_extract(s.payload,'$.state')='FINISHED' "
            "AND coalesce(json_extract(s.payload,'$.history_incomplete'),0)=0 "
            "AND coalesce(json_extract(s.payload,'$.unknown_gap'),0)=0 "
            """AND NOT EXISTS (SELECT 1 FROM events j WHERE j.session_id=e.session_id
               AND j.payload GLOB '{"event":"journal",*' AND json_extract(j.payload,'$.invalidate')=1)
               AND e.payload GLOB '{"event":"fuel_response",*' ORDER BY e.seq DESC LIMIT 200"""
        )
        return [json.loads(row[0]) for row in rows]

    def fuel_results(self, exclude_session: str) -> list:
        rows = self.db.execute(
            "SELECT e.payload FROM events e JOIN sessions s ON s.id=e.session_id "
            "WHERE e.session_id<>? AND json_extract(s.payload,'$.state')='FINISHED' "
            "AND coalesce(json_extract(s.payload,'$.history_incomplete'),0)=0 "
            "AND coalesce(json_extract(s.payload,'$.unknown_gap'),0)=0 "
            """AND NOT EXISTS (SELECT 1 FROM events j WHERE j.session_id=e.session_id
               AND j.payload GLOB '{"event":"journal",*' AND json_extract(j.payload,'$.invalidate')=1)
               AND e.payload GLOB '{"event":"fuel_forecast_result",*' ORDER BY e.seq DESC LIMIT 200""",
            (exclude_session,),
        )
        return [json.loads(row[0]) for row in rows]

    def weather_location(self) -> dict | None:
        row = self.db.execute(
            "SELECT l.id, l.payload FROM weather_settings s JOIN weather_locations l ON l.id=s.location_id"
        ).fetchone()
        return {"id": row[0], **json.loads(row[1])} if row else None

    def set_weather_location(self, place: dict | None):
        with self.transaction():
            if place is None:
                self.db.execute("DELETE FROM weather_settings WHERE id=1")
            else:
                payload = encoded(place)
                self.db.execute("INSERT OR IGNORE INTO weather_locations (payload) VALUES (?)", (payload,))
                self.db.execute(
                    "INSERT OR REPLACE INTO weather_settings SELECT 1, id FROM weather_locations WHERE payload=?",
                    (payload,),
                )

    def save_weather(self, location: int, sample: dict):
        with self.transaction():
            self.db.execute("INSERT OR IGNORE INTO weather_samples VALUES (?, ?, ?)",
                            (location, sample["observed_utc"], encoded(sample)))

    def latest_weather(self, location: int) -> dict | None:
        row = self.db.execute(
            "SELECT payload FROM weather_samples WHERE location_id=? ORDER BY observed_utc DESC LIMIT 1", (location,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def weather_export(self) -> list:
        rows = self.db.execute(
            "SELECT l.payload, s.payload FROM weather_samples s JOIN weather_locations l ON l.id=s.location_id "
            "ORDER BY s.observed_utc DESC LIMIT 50000"
        ).fetchall()
        return [(json.loads(location), json.loads(sample)) for location, sample in rows]

    def restore(self) -> dict | None:
        """Načte poslední potvrzený stav zařízení."""
        row = self.db.execute("SELECT payload FROM equipment WHERE id=1").fetchone()
        if not row:
            return None
        state = json.loads(row[0])
        preference = self.db.execute("SELECT walk_min FROM fuel_preferences WHERE id=1").fetchone()
        if preference:
            state["settings"]["walk_min"] = preference[0]
        return state

    def save(self, state: dict, session: dict | None, rows: list[dict], events: list[dict]):
        """Promítne stav, vzorky a audit do jedné otevřené transakce."""
        settings = state["settings"].copy()
        walk = settings.pop("walk_min")
        self.db.execute("INSERT INTO fuel_preferences VALUES (1, ?) ON CONFLICT(id) DO UPDATE "
                        "SET walk_min=excluded.walk_min WHERE walk_min<>excluded.walk_min", (walk,))
        self.db.execute("INSERT OR REPLACE INTO equipment VALUES (1, ?)", (encoded(state | {"settings": settings}),))
        if session:
            self.db.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?)", (session["id"], encoded(session)))
        self.db.executemany("INSERT INTO samples VALUES (?, ?, ?, ?)",
                            [(r["seq"], r["session_id"], r["role"], encoded(r)) for r in rows])
        self.db.executemany("INSERT INTO events (session_id,payload) VALUES (?, ?)",
                            [(e["session_id"], encoded(e)) for e in events])
        if rows and rows[-1]["seq"] % 720 < len(rows):
            self.db.execute("DELETE FROM samples WHERE session_id IS NULL AND seq < ?", (state["idle_keep_after"],))

    def session(self, identifier: str) -> dict | None:
        """Vrátí metadata konkrétní seance."""
        row = self.db.execute("SELECT payload FROM sessions WHERE id=?", (identifier,)).fetchone()
        return json.loads(row[0]) if row else None

    def sessions(self) -> list[dict]:
        """Vrátí posledních padesát uložených seancí."""
        rows = self.db.execute("SELECT payload FROM sessions ORDER BY rowid DESC LIMIT 50")
        return [json.loads(row[0]) for row in rows]

    def samples(self, identifier: str, after: int, count: int) -> list[dict]:
        """Vrátí stránky seřazené podle globálního pořadí."""
        rows = self.db.execute("SELECT payload FROM samples WHERE session_id=? AND seq>? ORDER BY seq LIMIT ?",
                               (identifier, after, count))
        return [json.loads(row[0]) for row in rows]

    def sample_at(self, identifier: str, sequence: int) -> dict | None:
        """Přečte hraniční vzorek před další stránkou v téže seanci."""
        row = self.db.execute("SELECT payload FROM samples WHERE session_id=? AND seq=?",
                              (identifier, sequence)).fetchone()
        return json.loads(row[0]) if row else None

    def events(self, identifier: str) -> list[dict]:
        """Vrátí audit dané seance v pořadí zápisu."""
        rows = self.db.execute("SELECT payload FROM events WHERE session_id=? ORDER BY seq", (identifier,))
        return [json.loads(row[0]) for row in rows]

    def export_page(self, identifier: str, name: str, after: int, end: int) -> list[tuple[int, str]]:
        """Read a bounded slice of the append-only JSON log at the export cutoff."""
        if name == "samples":
            return self.db.execute(
                "SELECT seq,payload FROM samples WHERE session_id=? AND seq>? AND seq<=? ORDER BY seq LIMIT 240",
                (identifier, after, end),
            ).fetchall()
        if name != "events":
            raise ValueError("Unknown export stream")
        return self.db.execute(
            "SELECT seq,payload FROM events WHERE session_id=? AND seq>? AND seq<=? ORDER BY seq LIMIT 80",
            (identifier, after, end),
        ).fetchall()

    def last_event_sequence(self, identifier: str) -> int:
        """Konečný kurzor pro konzistentní čtecí export během měření."""
        return self.db.execute("SELECT MAX(seq) FROM events WHERE session_id=?", (identifier,)).fetchone()[0] or 0

    def event_page(self, identifier: str, after: int, count: int, *, finished: bool,
                   windows: dict[str, tuple[float, float]] | None = None,
                   final_window: bool = False) -> list[tuple[int, dict]]:
        """Načte omezenou část auditu se stabilní identitou z databáze."""
        end = SQLITE_SEQUENCE_MAX
        if finished:
            # Starší verze ukládají některé provozní události i za konec poslední seance.
            # Zápis Engine.record ukládá typ jako první položku kompaktního auditu.
            marker = encoded({"event": "session_finished"})[:-1] + ",*"
            finishing = self.db.execute(
                "SELECT seq, payload FROM events WHERE session_id=? AND payload GLOB ? ORDER BY seq DESC LIMIT 1",
                (identifier, marker),
            ).fetchone()
            if finishing:
                end = finishing[0]
                # The audit marker is written just after the duration is frozen.
                # Extend only its boot on the last page. The sequence bound still
                # excludes later activity even if it has the same timestamp.
                if final_window and windows:
                    stamp = json.loads(finishing[1])
                    boot, at = stamp.get("boot_id"), stamp.get("monotonic_s")
                    if boot in windows and at is not None:
                        start, stop = windows[boot]
                        windows = {**windows, boot: (start, max(stop, at))}
        sql = "SELECT seq, payload FROM events WHERE session_id=? AND seq>? AND seq<=?"
        parameters = [identifier, after, end]
        if windows is not None:
            if not windows:
                return []
            predicate = "(json_extract(payload,'$.boot_id')=? AND json_extract(payload,'$.monotonic_s') BETWEEN ? AND ?)"
            sql += " AND (" + " OR ".join([predicate] * len(windows)) + ")"
            for boot, (start, stop) in windows.items():
                parameters.extend((boot, start, stop))
        rows = self.db.execute(sql + " ORDER BY seq LIMIT ?", (*parameters, count))
        return [(sequence, json.loads(payload)) for sequence, payload in rows]

    def replay(self, key: str) -> tuple[str, dict] | None:
        """Načte trvale uloženou odpověď na idempotentní mutaci."""
        row = self.db.execute("SELECT fingerprint,response FROM requests WHERE id=?", (key,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def remember(self, key: str, fingerprint: str, response: dict):
        """Uloží odpověď do stejné transakce jako účinek požadavku."""
        self.db.execute("INSERT INTO requests VALUES (?,?,?)", (key, fingerprint, encoded(response)))

    def close(self):
        """Dokončí přenos WAL po zastavení měřicího cyklu."""
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.close()


def backup(source: Path, destination: Path):
    """SQLite Backup API vytvoří ověřenou kopii a zveřejní ji atomicky."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.resolve() == source.resolve():
        raise ValueError("Záloha musí mít jiný cíl než zdroj.")
    fd, temporary = tempfile.mkstemp(prefix=".udirna-", dir=destination.parent)
    os.close(fd)
    original = target = None
    try:
        original = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(temporary)
        original.backup(target)
        if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise RuntimeError("Kontrola zálohy selhala.")
        target.close()
        target = None
        with open(temporary, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        parent = os.open(destination.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if original:
            original.close()
        if target:
            target.close()
        Path(temporary).unlink(missing_ok=True)
