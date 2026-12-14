"""Simulierter Kona Elektro hinter einem simulierten ELM327.

Der Simulator erzeugt echte ELM327-Textzeilen (ISO-TP Frames mit Header), damit der
komplette Weg Adapter -> Zusammenbau -> Dekodierung -> Speicherung -> Oberfläche
ohne Auto getestet wird. Die Zeit läuft beschleunigt (Standard 10x), damit Fahrten,
Ladevorgänge und SOH-Schätzung in wenigen Minuten sichtbar werden.

Die simulierte Batterie hat absichtlich eine echte Kapazität von 168 Ah (= 93 %),
während das BMS 100 % SOH meldet - so sieht man, was die eigene Schätzung leistet.
"""
from __future__ import annotations

import math
import random
import threading
import time
from typing import Dict, List

from . import pids
from .dtc import bytes_from_code
from .elm327 import ObdLink
from .protocol import split_isotp


class SimClock:
    def __init__(self, factor: float = 10.0):
        self.factor = factor
        self.real0 = time.time()
        self.sim0 = self.real0

    def now(self) -> float:
        return self.sim0 + (time.time() - self.real0) * self.factor


def ocv(soc: float) -> float:
    pts = [(0, 3.00), (5, 3.35), (10, 3.47), (20, 3.57), (35, 3.64), (50, 3.72),
           (65, 3.84), (80, 3.97), (90, 4.06), (100, 4.16)]
    soc = max(0.0, min(100.0, soc))
    for (s0, v0), (s1, v1) in zip(pts, pts[1:]):
        if soc <= s1:
            return v0 + (v1 - v0) * (soc - s0) / (s1 - s0)
    return pts[-1][1]


PHASES = [
    ("park", 180), ("city", 1100), ("highway", 1500), ("park", 240), ("dc", None),
    ("highway", 1300), ("city", 700), ("park", 600), ("ac", None), ("park", 300),
]


class KonaModel:
    TRUE_AH = 168.0

    def __init__(self, seed: int = 7):
        rnd = random.Random(seed)
        self.rnd = random.Random(seed + 1)
        self.remaining_ah = self.TRUE_AH * 0.64
        self.speed = 0.0
        self.target = 0.0
        self.next_target_t = 0.0
        self.t = 0.0
        self.temp = 14.0
        self.outside = 7.5
        self.cum_chg_ah, self.cum_dis_ah = 26710.0, 25480.0
        self.cum_chg_kwh, self.cum_dis_kwh = 9650.0, 9180.0
        self.op_time = 3_960_000.0
        self.odo = 48213.4
        self.phase_idx = 0
        self.phase_t = 0.0
        self.current = 0.0
        self.pack_v = 360.0
        self.cell_offset = [rnd.gauss(0, 0.004) for _ in range(pids.N_CELLS)]
        self.cell_cap = [1.0 + rnd.gauss(0, 0.006) for _ in range(pids.N_CELLS)]
        self.cell_r = [0.00095 * (1 + rnd.gauss(0, 0.05)) for _ in range(pids.N_CELLS)]
        self.cell_cap[36] = 0.93      # Zelle 37 schwächelt
        self.cell_r[36] *= 1.35
        self.cell_cap[71] = 0.965     # Zelle 72 leicht
        self.cells = [3.7] * pids.N_CELLS
        self.tpms = {"fl": 2.50, "fr": 2.48, "rr": 2.44, "rl": 2.18}
        self.aux_soc = 86.0

    @property
    def phase(self) -> str:
        return PHASES[self.phase_idx][0]

    @property
    def soc(self) -> float:
        return max(0.0, min(100.0, self.remaining_ah / self.TRUE_AH * 100))

    def _next_phase(self):
        self.phase_idx = (self.phase_idx + 1) % len(PHASES)
        self.phase_t = 0.0
        if self.phase in ("dc", "ac") and self.soc > 75:
            self._next_phase()

    def step(self, dt: float) -> None:
        dt = max(0.0, min(dt, 30.0))
        if dt == 0:
            return
        self.t += dt
        self.phase_t += dt
        name, dur = PHASES[self.phase_idx]
        if (dur and self.phase_t >= dur) or (name == "dc" and self.soc >= 80) or \
                (name == "ac" and self.soc >= 90):
            if name in ("city", "highway") and self.speed > 3:
                self.target = 0  # erst ausrollen lassen
            else:
                self._next_phase()
                name = self.phase
        if name in ("city", "highway") and self.soc < 12:
            self._next_phase()
        r = self.rnd
        # --- Geschwindigkeit
        if name in ("city", "highway") and (dur is None or self.phase_t < dur):
            if self.t >= self.next_target_t:
                if name == "city":
                    self.target = 0.0 if r.random() < 0.25 else r.uniform(25, 55)
                    self.next_target_t = self.t + r.uniform(15, 60)
                else:
                    self.target = r.uniform(95, 128)
                    self.next_target_t = self.t + r.uniform(40, 120)
        elif name not in ("city", "highway"):
            self.target = 0.0
        acc_lim = 2.0 if name == "city" else 1.2
        dv = max(-acc_lim * 1.4, min(acc_lim, (self.target - self.speed) / 3.6 / max(dt, 1)))
        v0 = self.speed / 3.6
        v1 = max(0.0, v0 + dv * dt)
        self.speed = v1 * 3.6
        v = (v0 + v1) / 2
        a = (v1 - v0) / dt
        self.odo += v * dt / 1000
        # --- Leistung
        heating = 1.6 if self.outside < 12 else 0.4
        if name in ("city", "highway"):
            m = 1830
            f = m * a + 0.5 * 1.2 * 0.68 * v * v + 0.011 * m * 9.81
            p_wheel = f * v / 1000
            p = p_wheel / 0.88 if p_wheel > 0 else max(-70.0, p_wheel * 0.68)
            p += 0.35 + heating
        elif name == "dc":
            soc = self.soc
            cap = 74.0 if soc < 55 else 74.0 - (soc - 55) * 1.25 if soc < 75 else 40.0
            if self.temp < 15:
                cap *= 0.6
            p = -cap
        elif name == "ac":
            p = -10.4
        else:
            p = 0.25 if self.phase_t < 120 else 0.02
        self.current = p * 1000 / max(self.pack_v, 250)
        dah = self.current * dt / 3600
        self.remaining_ah = max(0.0, min(self.TRUE_AH, self.remaining_ah - dah))
        dkwh = p * dt / 3600
        if dah > 0:
            self.cum_dis_ah += dah
            self.cum_dis_kwh += dkwh
        else:
            self.cum_chg_ah -= dah
            self.cum_chg_kwh -= dkwh
        if name != "park" or self.phase_t < 120:
            self.op_time += dt
        # --- Zellen
        soc = self.soc
        cells = []
        for i in range(pids.N_CELLS):
            soc_i = 100 - (100 - soc) / self.cell_cap[i]
            i_cell = self.current / 2
            cells.append(ocv(soc_i) + self.cell_offset[i] - i_cell * self.cell_r[i])
        self.cells = cells
        self.pack_v = sum(cells)
        # --- Temperatur (Wärme durch Innenwiderstand, Kühlung oberhalb 32 °C)
        heat = (self.current ** 2) * 0.095
        cool = (self.temp - self.outside) * 9.0 + (max(0, self.temp - 32) * 400)
        self.temp += (heat - cool) * dt / 250_000
        self.outside = 7.5 + 1.5 * math.sin(self.t / 7200)
        # --- 12V
        on = name != "park" or self.phase_t < 120
        self.aux_soc += (0.002 if on else -0.0004) * dt / 10
        self.aux_soc = max(60, min(92, self.aux_soc))

    # ---------------------------------------------------------- Werte -> PIDs
    def values(self) -> Dict[str, float]:
        on = self.phase != "park" or self.phase_t < 120
        charging = self.phase in ("dc", "ac")
        mods = [self.temp, self.temp + 0.7, self.temp - 0.4, self.temp + 1.3]
        cells_q = [round(c / 0.02) * 0.02 for c in self.cells]
        vmax = max(cells_q)
        vmin = min(cells_q)
        soc = self.soc
        d = {
            "soc_bms": round(soc * 2) / 2,
            "soc_display": max(0.0, min(100.0, round((soc - 2.5) / 95 * 100 * 2) / 2)),
            "soh_bms": 100.0,
            "max_charge_kw": 98.0 if soc < 60 else max(20.0, 98 - (soc - 60) * 2),
            "max_discharge_kw": 150.0 if soc > 20 else 90.0,
            "bms_status": 0x80 if charging else 0x00,
            "bms_relay": 1 if (on or charging) else 0,
            "current_a": self.current,
            "pack_v": self.pack_v,
            "temp_max": round(max(mods)), "temp_min": round(min(mods)),
            "temp_m1": round(mods[0]), "temp_m2": round(mods[1]),
            "temp_m3": round(mods[2]), "temp_m4": round(mods[3]),
            "inlet_temp": round(self.temp - 1.5),
            "heater_temp": round(self.temp - 0.5),
            "cell_v_max": vmax, "cell_v_max_no": cells_q.index(vmax) + 1,
            "cell_v_min": vmin, "cell_v_min_no": cells_q.index(vmin) + 1,
            "fan_feedback": 0, "fan_status": 1 if self.temp > 30 else 0,
            "aux_v_bms": 14.3 if on or charging else 12.5,
            "cum_chg_ah": self.cum_chg_ah, "cum_dis_ah": self.cum_dis_ah,
            "cum_chg_kwh": self.cum_chg_kwh, "cum_dis_kwh": self.cum_dis_kwh,
            "op_time_s": self.op_time, "bms_ignition": 4 if on else 0,
            "det_max_no": 37, "det_min": 0.0, "det_min_no": 12,
            "gear_raw": 8 if self.speed > 0.5 else 1,
            "aux_v": (14.35 if on or charging else 12.3 + self.aux_soc / 200) + self.rnd.gauss(0, 0.02),
            "aux_a": 9.5 if on else -0.3,
            "aux_soc": round(self.aux_soc),
            "inverter_temp": round(self.outside + 12 + abs(self.current) / 25),
            "motor_temp": round(self.outside + 15 + abs(self.current) / 18),
            "cabin_temp": 21.0 if on else self.outside + 4,
            "outside_temp": round(self.outside * 2) / 2,
            "speed": round(self.speed),
            "odo": int(self.odo),
            "obc_temp": self.outside + (25 if self.phase == "ac" else 3),
            "obc_ac_v": 231 if self.phase == "ac" else 0,
        }
        # Karosserie: kurz nach dem Abstellen steigt der Fahrer aus, später Heckklappe; geparkt = verriegelt
        parked = self.phase in ("park", "ac", "dc")
        pt = self.phase_t
        lt = time.localtime()
        hour = lt.tm_hour + lt.tm_min / 60
        d.update({
            "door_fl": 1 if parked and 20 < pt < 45 else 0,
            "door_fr": 0, "door_rl": 0, "door_rr": 0,
            "trunk": 1 if parked and 60 < pt < 110 else 0,
            "hood": 0,
            "belt_driver": 0 if parked else 1, "belt_passenger": 0,
            "ign_igpm": 0x60 if on else 0,
            "headlights": 1 if (not parked or pt < 30) and (hour < 7.5 or hour > 16.5) else 0,
            "hazard": 1 if self.phase == "highway" and 300 < pt < 312 else 0,
        })
        locked = 1 if parked and pt > 130 else 0
        for k in ("lock_fl", "lock_fr", "lock_rl", "lock_rr"):
            d[k] = locked
        for i, c in enumerate(self.cells):
            d[f"cell_{i + 1:02d}"] = c
        heat = self.speed / 40
        for k, label in (("fl", "fl"), ("fr", "fr"), ("rr", "rr"), ("rl", "rl")):
            d[f"tpms_{k}_p"] = self.tpms[k] + heat * 0.02
            d[f"tpms_{k}_t"] = round(self.outside + 4 + heat * 3)
        return d


class SimulatedElm(ObdLink):
    VIN = "KMHK381GFMU000SIM"

    def __init__(self, factor: float = 10.0):
        super().__init__()
        self.clock = SimClock(factor)
        self.model = KonaModel()
        self._last = self.clock.now()
        self._lock = threading.Lock()

    def open(self) -> str:
        return f"Simulator (Zeitraffer {self.clock.factor:g}x)"

    def _advance(self):
        now = self.clock.now()
        dt = now - self._last
        while dt > 0:
            step = min(dt, 5.0)
            self.model.step(step)
            dt -= step
        self._last = now

    @staticmethod
    def _fmt(can_id: int, frames: List[List[int]]) -> List[str]:
        return [f"{can_id:03X} " + " ".join(f"{b:02X}" for b in fr) for fr in frames]

    def _send(self, cmd: str, timeout: float = 2.0) -> List[str]:
        cmd = cmd.strip().upper()
        time.sleep(0.015)
        if cmd.startswith("AT"):
            if cmd in ("ATZ", "ATI"):
                return ["ELM327 v1.5 (Simulator)"]
            if cmd == "ATRV":
                return ["12.6V"]
            return ["OK"]
        with self._lock:
            self._advance()
            vals = self.model.values()
        tx = self._tx
        if tx == 0x7DF:
            if cmd in ("03", "07"):
                sid = 0x43 if cmd == "03" else 0x47
                out = []
                if cmd == "03":
                    out += self._fmt(0x7EA, split_isotp([sid, 1] + bytes_from_code("P0562")))
                out += self._fmt(0x7EC, split_isotp([sid, 0]))
                return out
            return ["NO DATA"]
        for r in pids.REQUESTS:
            if r.tx == tx and r.cmd == cmd:
                F = [0] * r.length
                cb = r.cmd_bytes
                F[0] = cb[0] + 0x40
                F[1:len(cb)] = cb[1:]
                for f in r.fields:
                    if f.name in vals:
                        f.encode(F, vals[f.name])
                if r.key in pids.CELL_PAGES:  # Belegungsmaske: alle 32 Zellen der Seite vorhanden
                    F[3:7] = [0xFF] * 4
                if r.key == "vmcu_vin":
                    pids.encode_vin(F, self.VIN)
                return self._fmt(r.rx, split_isotp(F))
        if cmd.startswith("22") and len(cmd) == 6:
            rx = tx + 8
            texts = {"F187": "37501-K4000", "F195": "SIM-1.02", "F193": "HW-A1",
                     "F190": self.VIN}
            did = cmd[2:]
            if tx in (0x7E4, 0x7E2, 0x7E3) and did in texts:
                payload = [0x62, int(did[:2], 16), int(did[2:], 16)] + [ord(c) for c in texts[did]]
            else:
                payload = [0x7F, 0x22, 0x31]
            return self._fmt(rx, split_isotp(payload))
        return ["NO DATA"]
