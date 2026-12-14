"""Kleiner HTTP-Server (nur Standardbibliothek) für Oberfläche und JSON-API."""
from __future__ import annotations

import csv
import io
import json
import logging
import mimetypes
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Tuple
from urllib.parse import parse_qs, urlparse

from . import pids
from .analytics import DEFAULT_SETTINGS, SPEED_BANDS
from .collector import Collector
from .elm327 import ble_available, ble_scan, list_ports
from .storage import SAMPLE_COLS

log = logging.getLogger("konadash.http")
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("text/javascript", ".js")  # Windows-Registry meldet .js teils als text/plain -> ES-Module würden blockiert
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")

EXPORTS = {
    "samples": "SELECT * FROM samples WHERE ts >= ? ORDER BY ts",
    "trips": "SELECT * FROM trips ORDER BY start_ts",
    "charges": "SELECT * FROM charges ORDER BY start_ts",
    "charge_points": "SELECT * FROM charge_points ORDER BY ts",
    "soh_estimates": "SELECT * FROM soh_estimates ORDER BY ts",
    "alarms": "SELECT * FROM alarms ORDER BY ts",
    "dtcs": "SELECT * FROM dtcs ORDER BY ts",
    "ecu_info": "SELECT * FROM ecu_info ORDER BY ts",
    "raw_responses": "SELECT * FROM raw_responses ORDER BY ts",
    "cell_snapshots": "SELECT * FROM cell_snapshots WHERE ts >= ? ORDER BY ts",
}
TS_COLS = {"ts", "start_ts", "end_ts", "cleared_ts"}


def to_csv(rows, ts_cols=TS_COLS) -> bytes:
    """CSV für deutsches Excel: Semikolon, Dezimalkomma, UTF-8 mit BOM, Zeit lesbar."""
    import datetime as dt
    buf = io.StringIO()
    if not rows:
        return "﻿keine Daten\n".encode("utf-8")
    cols = list(rows[0].keys())
    if "volts" in cols:  # Zellsnapshots aufspalten
        nc = max(len(json.loads(r["volts"] or "[]")) for r in rows)
        cols = [c for c in cols if c != "volts"] + [f"zelle_{i:02d}" for i in range(1, nc + 1)]
        new = []
        for r in rows:
            r = dict(r)
            v = json.loads(r.pop("volts") or "[]")
            for i in range(nc):
                r[f"zelle_{i + 1:02d}"] = v[i] if i < len(v) else None
            new.append(r)
        rows = new
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow(cols)
    for r in rows:
        out = []
        for c in cols:
            v = r.get(c)
            if c in ts_cols and isinstance(v, (int, float)):
                v = dt.datetime.fromtimestamp(v).strftime("%d.%m.%Y %H:%M:%S")
            elif isinstance(v, float):
                v = f"{v:.4f}".rstrip("0").rstrip(".").replace(".", ",")
            out.append("" if v is None else v)
        w.writerow(out)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def make_handler(col: Collector):
    class Handler(BaseHTTPRequestHandler):
        server_version = "KonaDash/1.0"

        def log_message(self, fmt, *args):  # leiser
            log.debug(fmt, *args)

        # ------------------------------------------------------- Antworten
        def _send(self, code: int, body: bytes, ctype: str, extra: Dict[str, str] = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200):
            self._send(code, json.dumps(obj, default=str, allow_nan=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

        # ------------------------------------------------------- Routing
        def do_GET(self):
            self._route("GET")

        def do_POST(self):
            self._route("POST")

        def _route(self, method: str):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            path = u.path
            try:
                if path.startswith("/api/"):
                    return self._api(method, path[5:], q)
                if method != "GET":
                    return self._json({"error": "nicht gefunden"}, 404)
                return self._static(path)
            except ValueError as e:
                self._json({"error": str(e)}, 400)
            except Exception as e:  # noqa: BLE001
                log.exception("API-Fehler %s", path)
                self._json({"error": str(e)}, 500)

        def _static(self, path: str):
            if path in ("/", ""):
                path = "/index.html"
            full = os.path.normpath(os.path.join(WEB_DIR, path.lstrip("/")))
            if not full.startswith(os.path.normpath(WEB_DIR)) or not os.path.isfile(full):
                return self._send(404, b"Nicht gefunden", "text/plain")
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                self._send(200, f.read(), ctype)

        def _api(self, method: str, p: str, q: Dict[str, str]):
            st = col.store
            a = col.analytics
            if p == "state":
                return self._json(col.snapshot())
            if p == "meta":
                return self._json({"fields": pids.FIELD_META, "n_cells": col.n_cells,
                                   "nominal_kwh": pids.PACKS.get(col.n_cells, (pids.NOMINAL_KWH,))[0],
                                   "nominal_ah": pids.PACKS.get(col.n_cells, (0, pids.NOMINAL_AH))[1],
                                   "sample_cols": SAMPLE_COLS,
                                   "requests": [{"key": r.key, "ecu": r.ecu, "tx": f"{r.tx:03X}",
                                                 "rx": f"{r.rx:03X}", "cmd": r.cmd,
                                                 "description": r.description,
                                                 "interval": r.interval} for r in pids.REQUESTS]})
            if p == "ports":
                return self._json(list_ports())
            if p == "ble/scan":
                if not ble_available():
                    return self._json({"available": False, "devices": []})
                return self._json({"available": True, "devices": ble_scan(5.0)})
            if p == "connect" and method == "POST":
                b = self._body()
                mode = b.get("mode", "sim")
                transport = b.get("transport") or "usb"
                if mode in ("usb", "bt", "wifi", "ble"):  # Oberfläche schickt den Weg als Modus
                    transport, mode = mode, "elm"
                if mode != "sim":
                    mode = "elm"
                return self._json(col.connect(mode, b.get("port"), int(b["baud"]) if b.get("baud") else None,
                                              float(b.get("sim_factor") or 10), transport=transport,
                                              host=b.get("host"),
                                              tcp_port=int(b["tcp_port"]) if b.get("tcp_port") else None,
                                              address=b.get("address")))
            if p == "disconnect" and method == "POST":
                col.disconnect()
                return self._json(col.status)
            if p == "log":
                return self._json(list(col.log_buffer.lines)[-200:])
            if p == "history":
                now = col.now()
                rng = float(q.get("range", 3600))
                cols = q["cols"].split(",") if q.get("cols") else None
                since = now - rng if rng > 0 else 0
                until = None
                if q.get("since"):
                    since, until = float(q["since"]), float(q.get("until") or 9e12)
                return self._json(st.history(since, until, int(q.get("points", 600)), cols))
            if p == "sessions":
                return self._json({"view": col.view_mode, "connected": bool(col.status.get("connected")),
                                   "sessions": st.sessions()})
            m = re.match(r"sessions/(\d+)/note$", p)
            if m and method == "POST":
                st.execute("UPDATE sessions SET note=? WHERE id=?", (self._body().get("note", ""), int(m.group(1))))
                return self._json({"ok": True})
            m = re.match(r"sessions/(\d+)$", p)
            if m:
                sid = int(m.group(1))
                return self._json({
                    "trips": st.query("SELECT * FROM trips WHERE session_id=? ORDER BY start_ts", (sid,)),
                    "charges": st.query("SELECT * FROM charges WHERE session_id=? ORDER BY start_ts", (sid,)),
                    "alarms": st.query("SELECT * FROM alarms WHERE ts BETWEEN (SELECT MIN(ts) FROM samples WHERE session_id=?) - 5 "
                                       "AND (SELECT MAX(ts) FROM samples WHERE session_id=?) ORDER BY ts", (sid, sid)),
                    "snapshots": [r["ts"] for r in st.query(
                        "SELECT ts FROM cell_snapshots WHERE session_id=? ORDER BY ts", (sid,))]})
            if p == "cells/at":
                ts = float(q["ts"])
                rows = st.query("SELECT ts, soc_bms, current_a, temp_avg, volts FROM cell_snapshots "
                                "ORDER BY ABS(ts - ?) LIMIT 1", (ts,))
                if not rows:
                    return self._json(None)
                r = rows[0]
                r["volts"] = json.loads(r["volts"])
                return self._json(r)
            if p == "view" and method == "POST":
                if col.status.get("connected"):
                    raise ValueError("Während einer Verbindung wird immer die aktive Datenbank angezeigt")
                col.open_store("sim" if self._body().get("mode") == "sim" else "elm")
                return self._json({"view": col.view_mode})
            if p == "backup":
                import datetime as dt
                import tempfile
                fd, tmp = tempfile.mkstemp(suffix=".db")
                os.close(fd)
                try:
                    st.backup_to(tmp)
                    with open(tmp, "rb") as f:
                        body = f.read()
                finally:
                    os.remove(tmp)
                name = ("kona_sim" if col.view_mode == "sim" else "kona") + dt.datetime.now().strftime("_%Y-%m-%d_%H%M.db")
                return self._send(200, body, "application/octet-stream",
                                  {"Content-Disposition": f'attachment; filename="{name}"'})
            if p == "cells/drift":
                if a is None:
                    from .analytics import Analytics
                    a2 = Analytics(st, 0)
                    return self._json(a2.cell_drift())
                return self._json(a.cell_drift())
            if p == "cells/history":
                rows = st.query("SELECT ts, soc_bms, current_a, temp_avg, volts FROM cell_snapshots "
                                "ORDER BY ts DESC LIMIT ?", (int(q.get("n", 300)),))
                out = []
                for r in reversed(rows):
                    v = [x for x in json.loads(r["volts"]) if x]
                    if len(v) < 10:
                        continue
                    avg = sum(v) / len(v)
                    sd = (sum((x - avg) ** 2 for x in v) / len(v)) ** 0.5
                    out.append({"ts": r["ts"], "soc": r["soc_bms"], "spread_mv": round((max(v) - min(v)) * 1000),
                                "sd_mv": round(sd * 1000, 1), "avg_v": round(avg, 3),
                                "current_a": r["current_a"], "temp": r["temp_avg"]})
                return self._json(out)
            if p == "trips":
                return self._json(st.query("SELECT * FROM trips ORDER BY start_ts DESC LIMIT ?",
                                           (int(q.get("limit", 200)),)))
            m = re.match(r"trips/(\d+)/note$", p)
            if m and method == "POST":
                st.execute("UPDATE trips SET note=? WHERE id=?", (self._body().get("note", ""), int(m.group(1))))
                return self._json({"ok": True})
            if p == "charges":
                return self._json(st.query("SELECT * FROM charges ORDER BY start_ts DESC LIMIT ?",
                                           (int(q.get("limit", 200)),)))
            m = re.match(r"charges/(\d+)/points$", p)
            if m:
                return self._json(st.query("SELECT * FROM charge_points WHERE charge_id=? ORDER BY ts",
                                           (int(m.group(1)),)))
            if p == "soh":
                if a:
                    return self._json(a.soh_summary())
                return self._json({"estimates": st.query("SELECT * FROM soh_estimates ORDER BY ts DESC")})
            if p.startswith("captest/") and method == "POST":
                if not a:
                    raise ValueError("Nicht verbunden")
                action = p.split("/")[1]
                if action == "start":
                    return self._json(a.start_capacity_test(col.now(), col.metrics))
                return self._json(a.stop_capacity_test(col.now(), col.metrics, save=(action == "stop")))
            if p == "alarms":
                return self._json(st.query("SELECT * FROM alarms ORDER BY ts DESC LIMIT 300"))
            if p == "dtc/read" and method == "POST":
                return self._json(col.read_dtcs())
            if p == "dtc":
                return self._json(st.query("SELECT * FROM dtcs ORDER BY ts DESC LIMIT 200"))
            if p == "scan" and method == "POST":
                return self._json(col.scan_ecus())
            if p == "ecuinfo":
                return self._json(st.query("SELECT * FROM ecu_info ORDER BY ts DESC LIMIT 300"))
            if p == "raw":
                return self._json(st.query("SELECT * FROM raw_responses ORDER BY ts DESC LIMIT ?",
                                           (int(q.get("limit", 60)),)))
            if p == "settings":
                if method == "POST":
                    if not a:
                        raise ValueError("Bitte zuerst verbinden (Einstellungen gehören zur Datenbank)")
                    return self._json(a.save_settings(self._body()))
                s = dict(DEFAULT_SETTINGS)
                s.update(st.get_kv("settings", {}) or {})
                return self._json(s)
            if p == "stats":
                return self._json(stats(st))
            m = re.match(r"export/(\w+)\.csv$", p)
            if m and m.group(1) in EXPORTS:
                sql = EXPORTS[m.group(1)]
                params: Tuple = ()
                if "?" in sql:
                    rng = float(q.get("range", 0))
                    params = (col.now() - rng if rng > 0 else 0,)
                body = to_csv(st.query(sql, params))
                return self._send(200, body, "text/csv; charset=utf-8",
                                  {"Content-Disposition": f'attachment; filename="kona_{m.group(1)}.csv"'})
            return self._json({"error": "unbekannter Endpunkt"}, 404)

    return Handler


def stats(st) -> Dict[str, Any]:
    trips = st.query("SELECT * FROM trips ORDER BY start_ts")
    charges = st.query("SELECT * FROM charges WHERE end_ts IS NOT NULL ORDER BY start_ts")
    km = sum(t["km"] or 0 for t in trips)
    used = sum(t["kwh_used"] or 0 for t in trips)
    drive = sum(t["kwh_drive"] or 0 for t in trips)
    regen = sum(t["kwh_regen"] or 0 for t in trips)
    aux = sum(t["kwh_aux"] or 0 for t in trips)
    bands = {b[2]: {"km": 0.0, "kwh": 0.0} for b in SPEED_BANDS}
    for t in trips:
        try:
            for k, v in json.loads(t["speed_bands"] or "{}").items():
                if k in bands:
                    bands[k]["km"] += v["km"]
                    bands[k]["kwh"] += v["kwh"]
        except (ValueError, TypeError):
            pass
    for v in bands.values():
        v["kwh_per_100km"] = round(v["kwh"] / v["km"] * 100, 1) if v["km"] > 1 else None
        v["km"] = round(v["km"], 1)
        v["kwh"] = round(v["kwh"], 2)
    last = st.query("SELECT cum_chg_kwh, cum_dis_kwh, cum_chg_ah, cum_dis_ah, odo FROM samples "
                    "WHERE cum_dis_kwh IS NOT NULL ORDER BY ts DESC LIMIT 1")
    life = {}
    if last:
        L = last[0]
        life = dict(L)
        nominal = pids.PACKS.get(int(st.get_kv("n_cells", pids.N_CELLS) or pids.N_CELLS), (pids.NOMINAL_KWH,))[0]
        life["full_cycles"] = round((L["cum_dis_kwh"] or 0) / nominal, 1)
    return {
        "trips": len(trips), "km": round(km, 1), "kwh_used": round(used, 2),
        "kwh_per_100km": round(used / km * 100, 1) if km > 1 else None,
        "breakdown": {"Antrieb": round(drive, 2), "Nebenverbraucher im Stand": round(aux, 2),
                      "Rekuperation (zurückgewonnen)": round(regen, 2)},
        "regen_share": round(regen / drive * 100, 1) if drive > 0 else None,
        "speed_bands": bands,
        "temp_points": [{"t": t["outside_temp"], "c": t["kwh_per_100km"], "km": t["km"]}
                        for t in trips if t["outside_temp"] is not None and t["kwh_per_100km"]],
        "charges": len(charges),
        "charged_kwh": round(sum(c["kwh_in"] or 0 for c in charges), 1),
        "charge_cost": round(sum(c["cost"] or 0 for c in charges), 2),
        "trip_cost": round(sum(t["cost"] or 0 for t in trips), 2),
        "lifetime": life,
    }


def serve(col: Collector, host: str, port: int) -> ThreadingHTTPServer:
    httpd = ThreadingHTTPServer((host, port), make_handler(col))
    httpd.daemon_threads = True
    return httpd
