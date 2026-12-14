"""Abfrageschleife: fragt die Steuergeräte zyklisch ab, dekodiert, speichert, wertet aus."""
from __future__ import annotations

import collections
import json
import logging
import os
import queue
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from . import pids
from .analytics import Analytics
from .dtc import explain, parse_mode03
from .elm327 import ObdLink, make_adapter
from .protocol import NegativeResponse, ObdError
from .simulator import SimulatedElm
from .storage import Storage

log = logging.getLogger("konadash")


class LogBuffer(logging.Handler):
    def __init__(self, n=300):
        super().__init__()
        self.lines = collections.deque(maxlen=n)

    def emit(self, record):
        self.lines.append({"ts": record.created, "level": record.levelname,
                           "msg": record.getMessage()})


class Collector:
    def __init__(self, data_dir: str, log_buffer: LogBuffer):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.log_buffer = log_buffer
        self.link: Optional[ObdLink] = None
        self.store: Optional[Storage] = None
        self.analytics: Optional[Analytics] = None
        self.session_id: Optional[int] = None
        self.metrics: Dict[str, Any] = {}
        self.updated: Dict[str, float] = {}
        self.status: Dict[str, Any] = {"connected": False, "mode": None, "message": "Nicht verbunden"}
        self.vin: Optional[str] = None
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._jobs: "queue.Queue[tuple]" = queue.Queue()
        self._lock = threading.RLock()
        self._stores: Dict[str, Storage] = {}
        self._soh_cache: Dict[str, Any] = {}
        self._soh_cache_ts = 0.0
        # Ohne Verbindung die echten Daten zeigen, falls schon vorhanden, sonst die Simulation
        self.view_mode = "elm" if os.path.exists(os.path.join(data_dir, "kona.db")) else "sim"
        self.open_store(self.view_mode)

    # ------------------------------------------------------------ Speicher
    def open_store(self, mode: str) -> Storage:
        name = "kona_sim.db" if mode == "sim" else "kona.db"
        path = os.path.join(self.data_dir, name)
        if path not in self._stores:
            self._stores[path] = Storage(path)
        self.store = self._stores[path]
        self.view_mode = mode
        self.n_cells = int(self.store.get_kv("n_cells", pids.N_CELLS) or pids.N_CELLS)
        if self.store.get_kv("n_cells") is None:  # ältere Aufzeichnung: Zellenzahl aus Rohdaten bestimmen
            rows = self.store.query("SELECT response_hex FROM raw_responses WHERE request='220104' "
                                    "ORDER BY ts DESC LIMIT 1")
            if rows:
                try:
                    payload = [int(x, 16) for x in rows[0]["response_hex"].split()]
                    dec = pids.BMS_04.decode(payload)
                    last = pids.filter_cells("bms_04", payload, dec)
                    self._set_cell_count(64 + last + (2 if last == 32 else 0))
                except (ValueError, KeyError) as e:
                    log.debug("Zellenzahl aus Rohdaten nicht bestimmbar: %s", e)
        return self.store

    def _set_cell_count(self, n: int) -> None:
        """Zellenzahl aus der Belegungsmaske des BMS übernehmen (98 = 64 kWh, 90 = 39,2 kWh)."""
        if n < 64:
            return
        if n == self.n_cells and self.store.get_kv("n_cells") == n:
            return
        log.info("Akku hat %d Zellen (%s)", n, pids.PACKS.get(n, (0, 0, "unbekannte Variante"))[2])
        self.n_cells = n
        self.store.set_kv("n_cells", n)
        self.store.trim_cell_snapshots(n)
        if self.analytics:
            self.analytics.apply_pack(n)

    def now(self) -> float:
        clock = getattr(self.link, "clock", None)
        return clock.now() if clock else time.time()

    # ------------------------------------------------------------ Verbindung
    def connect(self, mode: str, port: Optional[str] = None, baud: Optional[int] = None,
                sim_factor: float = 10.0, transport: str = "usb", host: Optional[str] = None,
                tcp_port: Optional[int] = None, address: Optional[str] = None) -> Dict[str, Any]:
        """mode: sim | elm (echtes Auto). transport (nur elm): usb | bt | wifi | ble."""
        self.disconnect()
        link: ObdLink = SimulatedElm(sim_factor) if mode == "sim" else \
            make_adapter(transport, port, baud, host, tcp_port, address)
        info = link.open()
        store = self.open_store(mode)
        if mode == "sim":  # Simulationszeit läuft vor; nach Neustart nicht in die Vergangenheit springen
            last = store.query("SELECT MAX(ts) AS t FROM samples")[0]["t"]
            if last and last > link.clock.sim0:
                link.clock.sim0 = last + 60
        self.link = link
        self.metrics, self.updated = {}, {}
        ts = self.now()
        self.session_id = store.insert("sessions", {"start_ts": ts, "mode": mode, "adapter": info})
        self.analytics = Analytics(store, self.session_id)
        where = {"wifi": f"WLAN {getattr(link, 'host', '')}", "ble": "Bluetooth LE"}.get(transport) \
            if mode != "sim" else None
        if mode != "sim" and not where:
            where = port or address
        self.status = {"connected": True, "mode": mode, "transport": transport if mode != "sim" else None,
                       "port": where, "adapter": info,
                       "message": "Verbunden", "errors": 0, "queries": 0, "since": ts,
                       "db": store.path}
        log.info("Verbunden (%s): %s", mode, info)
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="collector", daemon=True)
        self._thread.start()
        return self.status

    def disconnect(self) -> None:
        if self._thread and self._thread.is_alive():
            self._stop.set()
            self._thread.join(timeout=8)
        self._thread = None
        if self.link:
            try:
                self.link.close()
            except Exception:  # noqa: BLE001
                pass
        if self.store and self.session_id:
            self.store.execute("UPDATE sessions SET end_ts=? WHERE id=?", (self.now(), self.session_id))
        self.link = None
        self.status = {"connected": False, "mode": None, "message": "Nicht verbunden"}

    def submit(self, fn: Callable[[], Any], timeout: float = 60.0) -> Any:
        """Führt fn im Abfrage-Thread aus (damit nie zwei Befehle gleichzeitig am Adapter landen)."""
        if not self._thread or not self._thread.is_alive():
            raise ObdError("Nicht verbunden")
        done = threading.Event()
        box: Dict[str, Any] = {}

        def job():
            try:
                box["result"] = fn()
            except Exception as e:  # noqa: BLE001
                box["error"] = e
            done.set()
        self._jobs.put((job,))
        if not done.wait(timeout):
            raise ObdError("Zeitüberschreitung")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    # ------------------------------------------------------------ Schleife
    def _query(self, req) -> Optional[List[int]]:
        try:
            payload = self.link.query(req.tx, req.rx, req.cmd)
            self.status["queries"] = self.status.get("queries", 0) + 1
            return payload
        except NegativeResponse as e:
            log.debug("%s %s: %s", req.ecu, req.cmd, e)
        except ObdError as e:
            self.status["errors"] = self.status.get("errors", 0) + 1
            log.debug("%s %s: %s", req.ecu, req.cmd, e)
        return None

    def _run(self) -> None:
        next_due = {r.key: 0.0 for r in pids.REQUESTS}
        last_raw: Dict[str, float] = {}
        last_process = 0.0
        last_snap = 0.0
        cells_fresh = set()
        miss: Dict[str, int] = {}
        fails = 0
        while not self._stop.is_set():
            try:
                while not self._jobs.empty():
                    self._jobs.get_nowait()[0]()
                loop_start = time.time()
                got_bms = False
                for r in pids.REQUESTS:
                    if self._stop.is_set():
                        break
                    if time.time() < next_due[r.key]:
                        continue
                    if r.interval == 0 and r.key in self.updated:
                        continue
                    payload = self._query(r)
                    next_due[r.key] = time.time() + (r.interval or 3600)
                    if payload is None:
                        # Steuergerät antwortet nicht (z. B. Gateway bei Zündung aus): seltener fragen,
                        # damit die Akku-Werte nicht ausgebremst werden
                        miss[r.key] = miss.get(r.key, 0) + 1
                        if miss[r.key] >= 3 and r.interval:
                            next_due[r.key] = time.time() + max(r.interval, 20.0)
                        if r.interval == 0:
                            next_due[r.key] = time.time() + 30
                        continue
                    miss[r.key] = 0
                    ts = self.now()
                    if ts - last_raw.get(r.key, 0) >= 10:
                        self.store.add_raw(ts, r.ecu, r.cmd, payload)
                        last_raw[r.key] = ts
                    with self._lock:
                        if r.key == "vmcu_vin":
                            vin = pids.decode_vin(payload)
                            if vin:
                                self.vin = vin
                                self.store.set_kv("vin", vin)
                        dec = r.decode(payload)
                        if r.key in pids.CELL_PAGES:
                            last = pids.filter_cells(r.key, payload, dec)
                            if r.key == "bms_04":
                                self._set_cell_count(64 + last + (2 if last == 32 else 0))
                        elif r.key == "bms_05" and self.n_cells <= 96:
                            dec["cell_97"] = dec["cell_98"] = None
                        self.metrics.update(dec)
                        self.updated[r.key] = ts
                    if r.key in ("bms_02", "bms_03", "bms_04", "bms_05"):
                        cells_fresh.add(r.key)
                    if r.key == "bms_01":
                        got_bms = True
                if got_bms:
                    fails = 0
                    self.status["message"] = "Daten werden empfangen"
                else:
                    fails += 1
                    if fails > 5:
                        self.status["message"] = ("Keine Antwort vom BMS – Zündung an? Adapter richtig "
                                                  "eingesteckt?")
                if got_bms and time.time() - last_process >= 1.0:
                    last_process = time.time()
                    ts = self.now()
                    with self._lock:
                        m = self.analytics.process(ts, self.metrics)
                        self.store.add_sample(self.session_id, ts, m)
                        if len(cells_fresh) == 4 and ts - last_snap >= 20:
                            volts = [m.get(f"cell_{i:02d}") for i in range(1, self.n_cells + 1)]
                            temps = [m.get(k) for k in ("temp_m1", "temp_m2", "temp_m3", "temp_m4")
                                     if m.get(k) is not None]
                            self.store.insert("cell_snapshots", {
                                "session_id": self.session_id, "ts": ts, "soc_bms": m.get("soc_bms"),
                                "current_a": m.get("current_a"),
                                "temp_avg": sum(temps) / len(temps) if temps else None,
                                "volts": json.dumps(volts)})
                            last_snap = ts
                            cells_fresh.clear()
                    if time.time() - self._soh_cache_ts > 10:
                        self.analytics.refresh_capacity_cache()
                        self._soh_cache = self.analytics.soh_summary()
                        self._soh_cache_ts = time.time()
                elapsed = time.time() - loop_start
                self._stop.wait(max(0.05, 0.5 - elapsed) if fails < 20 else 5.0)
            except Exception as e:  # noqa: BLE001
                log.exception("Fehler in der Abfrageschleife: %s", e)
                self.status["message"] = f"Fehler: {e}"
                self._stop.wait(2.0)

    # ------------------------------------------------------------ Aktionen
    def read_dtcs(self) -> List[Dict[str, Any]]:
        def job():
            ts = self.now()
            found = []
            for mode, label in (("03", "gespeichert"), ("07", "ausstehend")):
                res = self.link.query_functional(mode)
                for can_id, payload in res.items():
                    if not payload or payload[0] != int(mode, 16) + 0x40:
                        continue
                    ecu = next((k for k, v in pids.ECUS.items() if v[1] == can_id), f"{can_id:03X}")
                    for code in parse_mode03(payload):
                        row = {"ts": ts, "ecu": ecu, "code": code, "mode": label,
                               "description": explain(code)}
                        self.store.insert("dtcs", row)
                        found.append(row)
            self.link._tx = None  # Header beim nächsten Befehl neu setzen
            self.link._rx = None
            log.info("Fehlerspeicher gelesen: %d Code(s)", len(found))
            if not found:
                self.store.insert("dtcs", {"ts": ts, "ecu": "-", "code": "-", "mode": "leer",
                                           "description": "Keine Fehlercodes gespeichert"})
            return found
        return self.submit(job)

    def scan_ecus(self) -> List[Dict[str, Any]]:
        def job():
            ts = self.now()
            out = []
            for ecu, (tx, rx, name) in pids.ECUS.items():
                for did, label in pids.SCAN_DIDS.items():
                    try:
                        payload = self.link.query(tx, rx, "22" + did)
                    except ObdError:
                        continue
                    data = payload[3:]
                    text = "".join(chr(b) if 32 <= b < 127 else "." for b in data).strip(". ")
                    row = {"ts": ts, "ecu": f"{ecu} ({name})", "did": did, "name": label,
                           "raw_hex": " ".join(f"{b:02X}" for b in payload), "text": text}
                    self.store.insert("ecu_info", row)
                    out.append(row)
            log.info("Steuergeräte-Scan: %d Werte gelesen", len(out))
            return out
        return self.submit(job, timeout=180)

    # ------------------------------------------------------------ Status
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            m = dict(self.metrics)
        a = self.analytics
        cells = [m.pop(f"cell_{i:02d}", None) for i in range(1, pids.N_CELLS + 1)][:self.n_cells]
        m.pop("cell_dev_mv", None)
        out: Dict[str, Any] = {
            "ts": self.now(), "status": self.status, "metrics": m, "cells": cells,
            "n_cells": self.n_cells, "pack": pids.PACKS.get(self.n_cells, (0, 0, f"{self.n_cells} Zellen"))[2],
            "vin": self.vin or (self.store.get_kv("vin") if self.store else None),
            "updated": self.updated,
        }
        if a and self.status.get("connected"):
            out["soh_live"] = a.soh_live
            out["soh"] = self._soh_cache
            out["cap_test"] = a.cap_test
            out["alarms"] = list(a.active_alarms.values())
            out["trip"] = a.trip_summary(a.trip, self.now(), m) if a.trip else None
            out["charge"] = a.live_charge()
            out["range"] = a.range_info(m)
            out["lifetime_regen_kwh"] = round(a.lifetime_regen_kwh, 1)
        return out
