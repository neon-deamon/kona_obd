"""SQLite-Speicher: alle Messwerte strukturiert, plus Rohantworten zum Nachdekodieren."""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, Dict, Iterable, List, Optional

SAMPLE_COLS = [
    "soc_bms", "soc_display", "soh_bms", "pack_v", "current_a", "power_kw",
    "temp_min", "temp_max", "temp_m1", "temp_m2", "temp_m3", "temp_m4", "inlet_temp",
    "heater_temp", "cell_v_min", "cell_v_max", "cell_spread_mv", "cell_v_avg", "speed",
    "aux_v", "aux_a", "aux_soc", "odo", "cum_chg_kwh", "cum_dis_kwh", "cum_chg_ah",
    "cum_dis_ah", "outside_temp", "cabin_temp", "max_charge_kw", "max_discharge_kw",
    "motor_temp", "inverter_temp", "state",
]

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, start_ts REAL, end_ts REAL,
    mode TEXT, adapter TEXT);
CREATE TABLE IF NOT EXISTS samples (id INTEGER PRIMARY KEY, session_id INTEGER, ts REAL,
    {", ".join(c + (" TEXT" if c == "state" else " REAL") for c in SAMPLE_COLS)});
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts);
CREATE TABLE IF NOT EXISTS cell_snapshots (id INTEGER PRIMARY KEY, session_id INTEGER, ts REAL,
    soc_bms REAL, current_a REAL, temp_avg REAL, volts TEXT);
CREATE INDEX IF NOT EXISTS idx_cells_ts ON cell_snapshots(ts);
CREATE TABLE IF NOT EXISTS raw_responses (id INTEGER PRIMARY KEY, ts REAL, ecu TEXT,
    request TEXT, response_hex TEXT);
CREATE TABLE IF NOT EXISTS trips (id INTEGER PRIMARY KEY, session_id INTEGER, start_ts REAL,
    end_ts REAL, odo_start REAL, odo_end REAL, km REAL, kwh_used REAL, kwh_drive REAL,
    kwh_regen REAL, kwh_aux REAL, soc_start REAL, soc_end REAL, avg_speed REAL,
    max_speed REAL, max_power REAL, max_regen REAL, kwh_per_100km REAL, cost REAL,
    outside_temp REAL, speed_bands TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS charges (id INTEGER PRIMARY KEY, session_id INTEGER, start_ts REAL,
    end_ts REAL, soc_start REAL, soc_end REAL, kwh_in REAL, ah_in REAL, max_power REAL,
    avg_power REAL, type TEXT, temp_start REAL, temp_end REAL, cost REAL, note TEXT);
CREATE TABLE IF NOT EXISTS charge_points (charge_id INTEGER, ts REAL, soc REAL, power_kw REAL,
    pack_v REAL, current_a REAL, temp_max REAL, cell_v_max REAL);
CREATE TABLE IF NOT EXISTS soh_estimates (id INTEGER PRIMARY KEY, ts REAL, session_id INTEGER,
    method TEXT, soc_start REAL, soc_end REAL, delta_soc REAL, ah REAL, kwh REAL,
    cap_ah REAL, cap_kwh REAL, soh_ah REAL, soh_kwh REAL, soh_bms REAL, note TEXT);
CREATE TABLE IF NOT EXISTS alarms (id INTEGER PRIMARY KEY, ts REAL, level TEXT, code TEXT,
    message TEXT, value REAL, cleared_ts REAL);
CREATE TABLE IF NOT EXISTS dtcs (id INTEGER PRIMARY KEY, ts REAL, ecu TEXT, code TEXT,
    mode TEXT, description TEXT);
CREATE TABLE IF NOT EXISTS ecu_info (id INTEGER PRIMARY KEY, ts REAL, ecu TEXT, did TEXT,
    name TEXT, raw_hex TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);
"""


class Storage:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.executescript(SCHEMA)
            cols = [r[1] for r in self.db.execute("PRAGMA table_info(sessions)")]
            if "note" not in cols:
                self.db.execute("ALTER TABLE sessions ADD COLUMN note TEXT")
            self.db.commit()

    # ------------------------------------------------------------ allgemein
    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self.lock:
            cur = self.db.execute(sql, tuple(params))
            self.db.commit()
            return cur.lastrowid

    def query(self, sql: str, params: Iterable[Any] = ()) -> List[Dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, tuple(params)).fetchall()]

    def insert(self, table: str, row: Dict[str, Any]) -> int:
        cols = list(row)
        sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
        return self.execute(sql, [row[c] for c in cols])

    def update(self, table: str, row_id: int, row: Dict[str, Any]) -> None:
        sets = ", ".join(f"{c}=?" for c in row)
        self.execute(f"UPDATE {table} SET {sets} WHERE id=?", list(row.values()) + [row_id])

    # ------------------------------------------------------------ key/value
    def get_kv(self, key: str, default: Any = None) -> Any:
        rows = self.query("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_kv(self, key: str, value: Any) -> None:
        self.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)",
                     (key, json.dumps(value)))

    # ------------------------------------------------------------ spezifisch
    def add_sample(self, session_id: int, ts: float, m: Dict[str, Any]) -> None:
        row = {"session_id": session_id, "ts": ts}
        for c in SAMPLE_COLS:
            row[c] = m.get(c)
        self.insert("samples", row)

    def add_raw(self, ts: float, ecu: str, request: str, payload: List[int]) -> None:
        self.insert("raw_responses", {"ts": ts, "ecu": ecu, "request": request,
                                      "response_hex": " ".join(f"{b:02X}" for b in payload)})

    def history(self, since: float, until: Optional[float] = None, max_points: int = 600,
                cols: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        cols = [c for c in (cols or SAMPLE_COLS) if c in SAMPLE_COLS]
        until = until or 9e12
        n = self.query("SELECT COUNT(*) AS n FROM samples WHERE ts BETWEEN ? AND ?",
                       (since, until))[0]["n"]
        step = max(1, n // max_points)
        sel = ", ".join(["ts"] + cols)
        return self.query(
            f"SELECT {sel} FROM (SELECT *, ROW_NUMBER() OVER (ORDER BY ts) AS rn FROM samples "
            f"WHERE ts BETWEEN ? AND ?) WHERE rn % ? = 0 ORDER BY ts", (since, until, step))

    def sessions(self) -> List[Dict[str, Any]]:
        rows = self.query(
            "SELECT s.id, s.start_ts, s.end_ts, s.mode, s.note, COUNT(x.id) AS n, MIN(x.ts) AS t0, MAX(x.ts) AS t1, "
            "MIN(x.soc_bms) AS soc_min, MAX(x.soc_bms) AS soc_max, MAX(x.speed) AS vmax "
            "FROM sessions s LEFT JOIN samples x ON x.session_id = s.id GROUP BY s.id ORDER BY s.start_ts DESC")
        out = []
        for r in rows:
            if not r["n"]:
                continue
            first = self.query("SELECT soc_bms, odo FROM samples WHERE session_id=? ORDER BY ts LIMIT 1", (r["id"],))[0]
            last = self.query("SELECT soc_bms, odo FROM samples WHERE session_id=? ORDER BY ts DESC LIMIT 1", (r["id"],))[0]
            trips = self.query("SELECT COALESCE(SUM(km),0) AS km, COALESCE(SUM(kwh_used),0) AS kwh, COUNT(*) AS n "
                               "FROM trips WHERE session_id=?", (r["id"],))[0]
            ch = self.query("SELECT COALESCE(SUM(kwh_in),0) AS kwh, COUNT(*) AS n FROM charges WHERE session_id=?",
                            (r["id"],))[0]
            snaps = self.query("SELECT COUNT(*) AS n FROM cell_snapshots WHERE session_id=?", (r["id"],))[0]["n"]
            r.update({"soc_start": first["soc_bms"], "soc_end": last["soc_bms"], "km": round(trips["km"], 1),
                      "trips": trips["n"], "kwh_used": round(trips["kwh"], 2), "charges": ch["n"],
                      "kwh_charged": round(ch["kwh"], 2), "snapshots": snaps})
            out.append(r)
        return out

    def trim_cell_snapshots(self, n: int) -> None:
        """Nachträgliche Korrektur, sobald die echte Zellenzahl bekannt ist (z. B. 90 statt 98):
        Füllbytes hinter der letzten Zelle aus Momentaufnahmen, Spreizung und Alarmen entfernen.
        Die Rohantworten bleiben unverändert."""
        for r in self.query("SELECT id, volts FROM cell_snapshots"):
            v = json.loads(r["volts"] or "[]")
            if len(v) > n:
                self.execute("UPDATE cell_snapshots SET volts=? WHERE id=?", (json.dumps(v[:n]), r["id"]))
        self.execute("UPDATE samples SET cell_spread_mv = ROUND((cell_v_max - cell_v_min) * 1000), "
                     "cell_v_avg = pack_v / ? WHERE cell_spread_mv > 1000 AND cell_v_max IS NOT NULL",
                     (n,))
        self.execute("DELETE FROM alarms WHERE code='ZELL_SPREIZUNG' AND value > 1000")
        for r in self.query("SELECT id, message FROM alarms WHERE code='ZELL_DRIFT'"):
            nums = [int(x) for x in r["message"].split(":")[-1].replace(" ", "").split(",") if x.isdigit()]
            if nums and all(x > n for x in nums):
                self.execute("DELETE FROM alarms WHERE id=?", (r["id"],))

    def backup_to(self, path: str) -> None:
        with self.lock:
            dst = sqlite3.connect(path)
            self.db.backup(dst)
            dst.close()
