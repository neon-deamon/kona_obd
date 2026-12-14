"""Auswertung der Live-Daten: Zustände, Fahrten, Ladevorgänge, SOH-Schätzung, Alarme."""
from __future__ import annotations

import json
import math
import statistics
from typing import Any, Dict, List, Optional

from . import pids
from .storage import Storage

DEFAULT_SETTINGS = {
    "price_home": 0.35,        # €/kWh Haushaltsstrom / Wallbox (AC)
    "price_dc": 0.59,          # €/kWh Schnelllader (DC)
    "nominal_kwh": pids.NOMINAL_KWH,
    "nominal_ah": pids.NOMINAL_AH,
    "soh_min_delta_soc": 10.0,
    "alarm_cell_spread_warn_mv": 60,
    "alarm_cell_spread_crit_mv": 120,
    "alarm_batt_temp_warn": 45,
    "alarm_aux_v_warn": 12.0,
    "alarm_tpms_min_bar": 2.2,
    "trip_end_idle_s": 300,
}

SPEED_BANDS = [(0, 50, "0–50"), (50, 90, "50–90"), (90, 110, "90–110"), (110, 999, ">110")]


def cell_stats(cells: List[Optional[float]]) -> Dict[str, Any]:
    vals = [c for c in cells if c]
    if len(vals) < 10:
        return {}
    avg = sum(vals) / len(vals)
    sd = statistics.pstdev(vals)
    vmin, vmax = min(vals), max(vals)
    dev = [round((c - avg) * 1000, 1) if c else None for c in cells]
    outliers = [i + 1 for i, d in enumerate(dev) if d is not None and abs(d) >= max(25, 3 * sd * 1000)]
    return {"cell_v_avg": round(avg, 4), "cell_v_sd_mv": round(sd * 1000, 1),
            "cell_v_min_calc": vmin, "cell_v_max_calc": vmax,
            "cell_min_no_calc": cells.index(vmin) + 1, "cell_max_no_calc": cells.index(vmax) + 1,
            "cell_spread_mv": round((vmax - vmin) * 1000), "cell_dev_mv": dev,
            "cell_outliers": outliers, "cells_count": len(vals)}


class Analytics:
    def __init__(self, store: Storage, session_id: int):
        self.store = store
        self.session_id = session_id
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update(store.get_kv("settings", {}) or {})
        self.prev: Optional[Dict[str, Any]] = None
        self.prev_ts: Optional[float] = None
        self.state = "unbekannt"
        self._charge_votes = 0
        self.trip: Optional[Dict[str, Any]] = None
        self.trip_idle_since: Optional[float] = None
        self.charge: Optional[Dict[str, Any]] = None
        self.charge_idle_since: Optional[float] = None
        self.soh_anchor: Optional[Dict[str, float]] = None
        self.cap_test: Optional[Dict[str, Any]] = store.get_kv("capacity_test")
        self.soh_live: Dict[str, Any] = {}
        self.active_alarms: Dict[str, Dict[str, Any]] = {}
        self._slow_dc_since: Optional[float] = None
        self._last_drift_check = 0.0
        self.drift_cells: List[int] = []
        self.lifetime_regen_kwh = store.get_kv("lifetime_regen_kwh", 0.0)
        self.n_cells = int(store.get_kv("n_cells", pids.N_CELLS) or pids.N_CELLS)
        self.apply_pack(self.n_cells)

    def apply_pack(self, n: int) -> None:
        """Nennkapazität passend zur Akku-Variante setzen, solange der Nutzer sie nicht
        selbst auf einen eigenen Wert gestellt hat."""
        self.n_cells = n
        pack = pids.PACKS.get(n)
        if not pack:
            return
        known = {(k, a) for k, a, _ in pids.PACKS.values()}
        cur = (float(self.settings["nominal_kwh"]), float(self.settings["nominal_ah"]))
        if cur in known and cur != pack[:2]:
            self.settings["nominal_kwh"], self.settings["nominal_ah"] = pack[0], pack[1]
            self.store.set_kv("settings", self.settings)

    def save_settings(self, new: Dict[str, Any]) -> Dict[str, Any]:
        for k, v in new.items():
            if k in DEFAULT_SETTINGS:
                self.settings[k] = float(v)
        self.store.set_kv("settings", self.settings)
        return self.settings

    # ------------------------------------------------------------------ Kern
    def process(self, ts: float, m: Dict[str, Any]) -> Dict[str, Any]:
        """m = aktuelle dekodierte Werte. Ergänzt abgeleitete Größen und gibt sie zurück."""
        d: Dict[str, Any] = {}
        if m.get("pack_v") is not None and m.get("current_a") is not None:
            d["power_kw"] = round(m["pack_v"] * m["current_a"] / 1000, 2)
        cells = [m.get(f"cell_{i:02d}") for i in range(1, self.n_cells + 1)]
        d.update(cell_stats(cells))
        if "cell_spread_mv" not in d and m.get("cell_v_max") and m.get("cell_v_min"):
            d["cell_spread_mv"] = round((m["cell_v_max"] - m["cell_v_min"]) * 1000)
        if m.get("gear_raw") is not None:
            d["gear"] = pids.GEARS.get(int(m["gear_raw"]), "?")
        m.update(d)
        dt = 0.0 if self.prev_ts is None else max(0.0, min(ts - self.prev_ts, 60.0))
        self._update_state(m)
        m["state"] = self.state
        self._update_trip(ts, dt, m)
        self._update_charge(ts, dt, m)
        self._update_soh(ts, m)
        self._update_alarms(ts, m)
        self._update_range(m)
        self.prev, self.prev_ts = dict(m), ts
        return m

    def _update_state(self, m):
        speed = m.get("speed") or 0
        cur = m.get("current_a")
        if cur is not None and cur < -5 and speed < 1:
            self._charge_votes = 3
        elif cur is not None and cur < -1.5 and speed < 1:
            self._charge_votes = min(self._charge_votes + 1, 3)
        else:
            self._charge_votes = max(self._charge_votes - 1, 0) if speed < 1 else 0
        if self._charge_votes >= 2 or (self.state.startswith("laden") and self._charge_votes > 0):
            p = -(m.get("power_kw") or 0)
            self.state = "laden_dc" if p > 11.8 or (self.state == "laden_dc" and p > 3) else "laden_ac"
        elif speed >= 1 or m.get("gear") in ("D", "R"):
            self.state = "fahrt"
        elif (m.get("bms_relay") or 0) >= 1 or abs(cur or 0) > 0.6:
            self.state = "stand"
        else:
            self.state = "aus"

    # --------------------------------------------------------------- Fahrten
    def _update_trip(self, ts, dt, m):
        speed = m.get("speed") or 0
        p = m.get("power_kw") or 0
        driving = self.state == "fahrt"
        if driving and self.trip is None:
            self.trip = {"session_id": self.session_id, "start_ts": ts, "odo_start": m.get("odo"),
                         "soc_start": m.get("soc_bms"), "km": 0.0, "kwh_drive": 0.0,
                         "kwh_regen": 0.0, "kwh_aux": 0.0, "max_speed": 0.0, "max_power": 0.0,
                         "max_regen": 0.0, "moving_s": 0.0, "temps": [],
                         "bands": {b[2]: {"km": 0.0, "kwh": 0.0} for b in SPEED_BANDS}}
        t = self.trip
        if t is None:
            return
        if self.state.startswith("laden"):
            self._finish_trip(ts, m)
            return
        if driving:
            self.trip_idle_since = None
        elif self.trip_idle_since is None:
            self.trip_idle_since = ts
        if dt > 0:
            km = speed * dt / 3600
            e = p * dt / 3600
            t["km"] += km
            if speed >= 1:
                t["moving_s"] += dt
                if e >= 0:
                    t["kwh_drive"] += e
                else:
                    t["kwh_regen"] += -e
                    self.lifetime_regen_kwh += -e
                for lo, hi, name in SPEED_BANDS:
                    if lo <= speed < hi:
                        t["bands"][name]["km"] += km
                        t["bands"][name]["kwh"] += e
            elif e > 0:
                t["kwh_aux"] += e
        if speed >= 1:
            t["max_speed"] = max(t["max_speed"], speed)
            t["max_power"] = max(t["max_power"], p)
            t["max_regen"] = max(t["max_regen"], -p)
        if m.get("outside_temp") is not None:
            t["temps"].append(m["outside_temp"])
        if self.trip_idle_since and ts - self.trip_idle_since > self.settings["trip_end_idle_s"]:
            self._finish_trip(ts, m)

    def trip_summary(self, t, ts, m) -> Dict[str, Any]:
        used = t["kwh_drive"] + t["kwh_aux"] - t["kwh_regen"]
        km = t["km"]
        return {
            "session_id": t["session_id"], "start_ts": t["start_ts"], "end_ts": ts,
            "odo_start": t["odo_start"], "odo_end": m.get("odo"), "km": round(km, 2),
            "kwh_used": round(used, 3), "kwh_drive": round(t["kwh_drive"], 3),
            "kwh_regen": round(t["kwh_regen"], 3), "kwh_aux": round(t["kwh_aux"], 3),
            "soc_start": t["soc_start"], "soc_end": m.get("soc_bms"),
            "avg_speed": round(km / (t["moving_s"] / 3600), 1) if t["moving_s"] > 0 else 0,
            "max_speed": t["max_speed"], "max_power": round(t["max_power"], 1),
            "max_regen": round(t["max_regen"], 1),
            "kwh_per_100km": round(used / km * 100, 1) if km > 0.5 else None,
            "cost": round(used * self.settings["price_home"], 2),
            "outside_temp": round(sum(t["temps"]) / len(t["temps"]), 1) if t["temps"] else None,
            "speed_bands": json.dumps({k: {"km": round(v["km"], 2), "kwh": round(v["kwh"], 3)}
                                       for k, v in t["bands"].items()}),
        }

    def _finish_trip(self, ts, m):
        t = self.trip
        end_ts = self.trip_idle_since or ts
        self.trip, self.trip_idle_since = None, None
        if t is None or t["km"] < 0.3:
            return
        row = self.trip_summary(t, end_ts, m)
        self.store.insert("trips", row)
        self.store.set_kv("lifetime_regen_kwh", self.lifetime_regen_kwh)
        self._save_soh_window(ts, m, "fahrt")

    # ---------------------------------------------------------- Ladevorgänge
    def _update_charge(self, ts, dt, m):
        charging = self.state.startswith("laden")
        p_in = -(m.get("power_kw") or 0)
        if charging and self.charge is None:
            row = {"session_id": self.session_id, "start_ts": ts, "soc_start": m.get("soc_bms"),
                   "temp_start": m.get("temp_max"), "type": "DC" if self.state == "laden_dc" else "AC",
                   "kwh_in": 0.0, "ah_in": 0.0, "max_power": 0.0}
            row["id"] = self.store.insert("charges", {k: v for k, v in row.items()})
            row["sum_p"], row["n"], row["last_point"] = 0.0, 0, 0.0
            self.charge = row
        c = self.charge
        if c is None:
            return
        if charging:
            self.charge_idle_since = None
            if self.state == "laden_dc":
                c["type"] = "DC"
            if dt > 0:
                c["kwh_in"] += max(0.0, p_in) * dt / 3600
                c["ah_in"] += max(0.0, -(m.get("current_a") or 0)) * dt / 3600
            c["max_power"] = max(c["max_power"], p_in)
            c["sum_p"] += p_in
            c["n"] += 1
            if ts - c["last_point"] >= 15:
                c["last_point"] = ts
                self.store.insert("charge_points", {
                    "charge_id": c["id"], "ts": ts, "soc": m.get("soc_bms"), "power_kw": round(p_in, 2),
                    "pack_v": m.get("pack_v"), "current_a": m.get("current_a"),
                    "temp_max": m.get("temp_max"), "cell_v_max": m.get("cell_v_max")})
            # Alarm: langsames DC-Laden
            if (self.state == "laden_dc" and (m.get("soc_bms") or 100) < 50
                    and (m.get("temp_min") or 0) >= 15 and p_in < 35):
                self._slow_dc_since = self._slow_dc_since or ts
            else:
                self._slow_dc_since = None
        else:
            if self.charge_idle_since is None:
                self.charge_idle_since = ts
            if ts - self.charge_idle_since > 60:
                self._finish_charge(ts, m)

    def _finish_charge(self, ts, m):
        c = self.charge
        self.charge, self.charge_idle_since, self._slow_dc_since = None, None, None
        if c is None:
            return
        price = self.settings["price_dc" if c["type"] == "DC" else "price_home"]
        if c["kwh_in"] < 0.2:
            self.store.execute("DELETE FROM charge_points WHERE charge_id=?", (c["id"],))
            self.store.execute("DELETE FROM charges WHERE id=?", (c["id"],))
            return
        self.store.update("charges", c["id"], {
            "end_ts": ts, "soc_end": m.get("soc_bms"), "kwh_in": round(c["kwh_in"], 3),
            "ah_in": round(c["ah_in"], 2), "max_power": round(c["max_power"], 1),
            "avg_power": round(c["sum_p"] / max(c["n"], 1), 1), "type": c["type"],
            "temp_end": m.get("temp_max"), "cost": round(c["kwh_in"] / 0.92 * price, 2)})
        self._save_soh_window(ts, m, "laden")

    def live_charge(self) -> Optional[Dict[str, Any]]:
        c = self.charge
        if not c:
            return None
        return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in c.items()
                if k not in ("sum_p", "n", "last_point")}

    # -------------------------------------------------------- SOH-Schätzung
    @staticmethod
    def _counters(m) -> Optional[Dict[str, float]]:
        keys = ("soc_bms", "cum_chg_ah", "cum_dis_ah", "cum_chg_kwh", "cum_dis_kwh")
        if any(m.get(k) is None for k in keys):
            return None
        return {k: float(m[k]) for k in keys}

    def _window(self, a: Dict[str, float], b: Dict[str, float]) -> Dict[str, Any]:
        dsoc = a["soc_bms"] - b["soc_bms"]          # positiv = entladen
        ah = (b["cum_dis_ah"] - a["cum_dis_ah"]) - (b["cum_chg_ah"] - a["cum_chg_ah"])
        kwh = (b["cum_dis_kwh"] - a["cum_dis_kwh"]) - (b["cum_chg_kwh"] - a["cum_chg_kwh"])
        out = {"soc_start": a["soc_bms"], "soc_end": b["soc_bms"], "delta_soc": round(dsoc, 1),
               "ah": round(ah, 2), "kwh": round(kwh, 3)}
        if abs(dsoc) >= 1:
            cap_ah = ah / (dsoc / 100)
            cap_kwh = kwh / (dsoc / 100)
            out.update({"cap_ah": round(cap_ah, 1), "cap_kwh": round(cap_kwh, 2),
                        "soh_ah": round(cap_ah / self.settings["nominal_ah"] * 100, 1),
                        "soh_kwh": round(cap_kwh / self.settings["nominal_kwh"] * 100, 1),
                        "uncertainty": round(min(50.0, 100 * 0.75 / abs(dsoc)), 1)})
        return out

    def _update_soh(self, ts, m):
        cur = self._counters(m)
        if cur is None:
            return
        if self.soh_anchor is None:
            self.soh_anchor = dict(cur, ts=ts)
        self.soh_live = self._window(self.soh_anchor, cur)
        self.soh_live["min_delta"] = self.settings["soh_min_delta_soc"]
        if self.cap_test and self.cap_test.get("start"):
            self.cap_test["live"] = self._window(self.cap_test["start"], cur)

    def _save_soh_window(self, ts, m, reason):
        cur = self._counters(m)
        if cur is None or self.soh_anchor is None:
            return
        w = self._window(self.soh_anchor, cur)
        if abs(w["delta_soc"]) >= self.settings["soh_min_delta_soc"] and "cap_ah" in w:
            self.store.insert("soh_estimates", {
                "ts": ts, "session_id": self.session_id, "method": f"auto ({reason})",
                "soc_start": w["soc_start"], "soc_end": w["soc_end"], "delta_soc": w["delta_soc"],
                "ah": w["ah"], "kwh": w["kwh"], "cap_ah": w["cap_ah"], "cap_kwh": w["cap_kwh"],
                "soh_ah": w["soh_ah"], "soh_kwh": w["soh_kwh"], "soh_bms": m.get("soh_bms")})
            self.soh_anchor = dict(cur, ts=ts)

    def start_capacity_test(self, ts, m) -> Dict[str, Any]:
        cur = self._counters(m)
        if cur is None:
            raise ValueError("Noch keine BMS-Daten vorhanden")
        self.cap_test = {"start": dict(cur, ts=ts), "started": ts}
        self.store.set_kv("capacity_test", self.cap_test)
        return self.cap_test

    def stop_capacity_test(self, ts, m, save=True) -> Dict[str, Any]:
        if not self.cap_test:
            raise ValueError("Kein Kapazitätstest aktiv")
        cur = self._counters(m)
        w = self._window(self.cap_test["start"], cur) if cur else {}
        if save and "cap_ah" in w:
            self.store.insert("soh_estimates", {
                "ts": ts, "session_id": self.session_id, "method": "Kapazitätstest",
                "soc_start": w["soc_start"], "soc_end": w["soc_end"], "delta_soc": w["delta_soc"],
                "ah": w["ah"], "kwh": w["kwh"], "cap_ah": w["cap_ah"], "cap_kwh": w["cap_kwh"],
                "soh_ah": w["soh_ah"], "soh_kwh": w["soh_kwh"], "soh_bms": m.get("soh_bms"),
                "note": "manuell gestartet"})
        self.cap_test = None
        self.store.set_kv("capacity_test", None)
        return w

    def soh_summary(self) -> Dict[str, Any]:
        rows = self.store.query("SELECT * FROM soh_estimates ORDER BY ts DESC LIMIT 200")
        live = self.soh_live
        items = [(r["soh_ah"], abs(r["delta_soc"]), r["soh_kwh"]) for r in rows
                 if r["soh_ah"] and 50 < r["soh_ah"] < 120]
        if live.get("soh_ah") and abs(live["delta_soc"]) >= self.settings["soh_min_delta_soc"]:
            items.append((live["soh_ah"], abs(live["delta_soc"]), live["soh_kwh"]))
        res: Dict[str, Any] = {"n": len(items), "estimates": rows[:50]}
        if items:
            wsum = sum(w for _, w, _ in items)
            mean = sum(s * w for s, w, _ in items) / wsum
            mean_kwh = sum((k or 0) * w for _, w, k in items) / wsum
            unc = 75.0 / wsum ** 0.5 * (1 if len(items) == 1 else 1.0)
            if len(items) > 2:
                sd = statistics.pstdev([s for s, _, _ in items])
                unc = max(unc, sd / math.sqrt(len(items)))
            res.update({"soh_est": round(mean, 1), "soh_est_kwh": round(mean_kwh, 1),
                        "uncertainty": round(min(unc, 25), 1),
                        "cap_ah_est": round(mean / 100 * self.settings["nominal_ah"], 1),
                        "cap_kwh_est": round(mean_kwh / 100 * self.settings["nominal_kwh"], 1)})
        return res

    # ------------------------------------------------------------- Reichweite
    def _update_range(self, m):
        soc = m.get("soc_bms")
        if soc is None:
            return
        cap = getattr(self, "_cap_cache", None) or self.settings["nominal_kwh"] * (m.get("soh_bms") or 100) / 100
        m["energy_left_kwh"] = round(cap * soc / 100, 1)

    def refresh_capacity_cache(self):
        s = self.soh_summary()
        self._cap_cache = s.get("cap_kwh_est")

    def range_info(self, m) -> Dict[str, Any]:
        e = m.get("energy_left_kwh")
        if e is None:
            return {}
        rows = self.store.query("SELECT km, kwh_used FROM trips WHERE km > 1 ORDER BY start_ts DESC LIMIT 30")
        km = sum(r["km"] for r in rows)
        kwh = sum(r["kwh_used"] for r in rows)
        hist = kwh / km * 100 if km > 5 else None
        cur = None
        if self.trip and self.trip["km"] > 2:
            t = self.trip
            cur = (t["kwh_drive"] + t["kwh_aux"] - t["kwh_regen"]) / t["km"] * 100
        scen = {"Stadt (12 kWh)": 12.0, "Land (14,5 kWh)": 14.5, "Autobahn 120 (19 kWh)": 19.0,
                "Winter Autobahn (23 kWh)": 23.0}
        out = {"energy_left_kwh": e, "cons_hist": round(hist, 1) if hist else None,
               "cons_trip": round(cur, 1) if cur else None, "scenarios": {}}
        for k, c in scen.items():
            out["scenarios"][k] = round(e / c * 100)
        base = cur or hist or 15.5
        out["range_km"] = round(e / base * 100)
        out["range_to_10_km"] = round(max(0, e - 0.1 * (e / max(m["soc_bms"], 1) * 100)) / base * 100)
        out["cons_used"] = round(base, 1)
        return out

    # ----------------------------------------------------------------- Alarme
    def _alarm(self, ts, code, active, level="warnung", message="", value=None):
        if active and code not in self.active_alarms:
            a = {"ts": ts, "level": level, "code": code, "message": message, "value": value}
            a["id"] = self.store.insert("alarms", dict(a))
            self.active_alarms[code] = a
        elif active:
            self.active_alarms[code].update(value=value, message=message)
        elif not active and code in self.active_alarms:
            a = self.active_alarms.pop(code)
            self.store.execute("UPDATE alarms SET cleared_ts=? WHERE id=?", (ts, a["id"]))

    def _update_alarms(self, ts, m):
        s = self.settings
        spread = m.get("cell_spread_mv")
        low_load = abs(m.get("current_a") or 0) < 25
        if spread is not None and low_load:
            crit = spread >= s["alarm_cell_spread_crit_mv"]
            on = spread >= s["alarm_cell_spread_warn_mv"] or (
                "ZELL_SPREIZUNG" in self.active_alarms and spread >= s["alarm_cell_spread_warn_mv"] - 15)
            self._alarm(ts, "ZELL_SPREIZUNG", on,
                        "kritisch" if crit else "warnung",
                        f"Zellspannungen weichen um {spread:.0f} mV voneinander ab", spread)
        vmin = m.get("cell_v_min")
        if vmin:
            self._alarm(ts, "ZELLE_NIEDRIG", vmin < 3.2, "kritisch" if vmin < 3.0 else "warnung",
                        f"Niedrigste Zelle {vmin:.2f} V (Nr. {m.get('cell_v_min_no')})", vmin)
        vmax = m.get("cell_v_max")
        if vmax:
            self._alarm(ts, "ZELLE_HOCH", vmax > 4.21, "warnung",
                        f"Höchste Zelle {vmax:.2f} V (Nr. {m.get('cell_v_max_no')})", vmax)
        tmax, tmin = m.get("temp_max"), m.get("temp_min")
        if tmax is not None:
            self._alarm(ts, "AKKU_HEISS", tmax >= s["alarm_batt_temp_warn"],
                        "kritisch" if tmax >= 55 else "warnung", f"Akku-Temperatur {tmax:.0f} °C", tmax)
        if tmin is not None:
            self._alarm(ts, "AKKU_KALT", tmin <= 0, "info",
                        f"Akku kalt ({tmin:.0f} °C): reduzierte Lade-/Rekuleistung", tmin)
        if tmax is not None and tmin is not None:
            self._alarm(ts, "TEMP_UNGLEICH", tmax - tmin >= 8, "warnung",
                        f"Temperaturunterschied im Akku {tmax - tmin:.0f} K", tmax - tmin)
        aux = m.get("aux_v")
        if aux is not None and self.state in ("aus", "stand") and aux < 13.0:
            self._alarm(ts, "12V_NIEDRIG", aux < s["alarm_aux_v_warn"],
                        "kritisch" if aux < 11.6 else "warnung", f"12V-Batterie nur {aux:.2f} V", aux)
        elif aux is not None and aux > 13.0:
            self._alarm(ts, "12V_NIEDRIG", False)
        tp = {k: m.get(f"tpms_{k}_p") for k in ("fl", "fr", "rl", "rr")}
        names = {"fl": "vorne links", "fr": "vorne rechts", "rl": "hinten links", "rr": "hinten rechts"}
        vals = {k: v for k, v in tp.items() if v}
        if vals:
            thr = s["alarm_tpms_min_bar"] + (0.06 if "REIFENDRUCK" in self.active_alarms else 0)
            low = [k for k, v in vals.items() if v < thr]
            self._alarm(ts, "REIFENDRUCK", bool(low), "warnung",
                        "Reifendruck niedrig: " + ", ".join(f"{names[k]} {vals[k]:.2f} bar" for k in low),
                        min(vals.values()))
            diff_thr = 0.25 if "REIFEN_UNGLEICH" in self.active_alarms else 0.3
            self._alarm(ts, "REIFEN_UNGLEICH", max(vals.values()) - min(vals.values()) > diff_thr, "info",
                        f"Reifendrücke unterscheiden sich um {max(vals.values()) - min(vals.values()):.2f} bar")
        self._alarm(ts, "DC_LADEN_LANGSAM", bool(self._slow_dc_since and ts - self._slow_dc_since > 120),
                    "warnung", "DC-Laden langsamer als erwartet (< 35 kW bei SOC < 50 % und warmem Akku)")
        if ts - self._last_drift_check > 300:
            self._last_drift_check = ts
            self.drift_cells = [c["cell"] for c in self.cell_drift().get("cells", [])
                                if c["flag"]]
        self._alarm(ts, "ZELL_DRIFT", bool(self.drift_cells), "warnung",
                    "Zelle(n) liegen dauerhaft unter dem Durchschnitt: " +
                    ", ".join(str(c) for c in self.drift_cells))

    # --------------------------------------------------------- Zell-Analyse
    def cell_drift(self, limit: int = 2000) -> Dict[str, Any]:
        rows = self.store.query(
            "SELECT soc_bms, current_a, volts FROM cell_snapshots ORDER BY ts DESC LIMIT ?", (limit,))
        n = self.n_cells
        sums = [0.0] * n
        sums_low = [0.0] * n
        cnt, cnt_low = 0, 0
        for r in rows:
            v = json.loads(r["volts"])
            if len(v) != n or any(x is None for x in v) or abs(r["current_a"] or 0) > 40:
                continue
            avg = sum(v) / n
            cnt += 1
            for i in range(n):
                sums[i] += (v[i] - avg) * 1000
            if (r["soc_bms"] or 100) < 35:
                cnt_low += 1
                for i in range(n):
                    sums_low[i] += (v[i] - avg) * 1000
        if cnt == 0:
            return {"snapshots": 0, "cells": []}
        cells = []
        for i in range(n):
            mean = sums[i] / cnt
            low = sums_low[i] / cnt_low if cnt_low else None
            flag = cnt >= 10 and ((mean < -15) or (low is not None and low < -25 and cnt_low >= 5))
            cells.append({"cell": i + 1, "mean_dev_mv": round(mean, 1),
                          "low_soc_dev_mv": round(low, 1) if low is not None else None, "flag": flag})
        return {"snapshots": cnt, "snapshots_low_soc": cnt_low, "cells": cells}
