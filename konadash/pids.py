"""Abfragen und Dekodierung für den Hyundai Kona Elektro (64 kWh mit 98 Zellen, 39,2 kWh mit 90 Zellen).

Quellen: Open Vehicle Monitoring System 3 (vehicle_kianiroev, gilt für Kona/e-Niro/
e-Soul 64 kWh) sowie die Community-Sammlung "OBD-PIDs-for-HKMC-EVs" (JejuSoul).
Felder mit verified=False sind in der Community nicht eindeutig belegt; die
Rohantworten werden immer mitgespeichert, damit man sie später nachdekodieren kann.
"""
from __future__ import annotations

import string
from typing import Dict, List, Optional, Sequence

from .protocol import Field as Fd, Request

N_CELLS = 98
NOMINAL_AH = 180.0          # 98s2p, Zellen ca. 90 Ah -> 180 Ah Pack
NOMINAL_KWH = 64.0          # nutzbare Nennkapazität
NOMINAL_V = 356.0

# Akku-Varianten nach Zellenzahl: (Nenn-kWh, Nenn-Ah, Bezeichnung)
PACKS = {98: (64.0, 180.0, "64 kWh, 98 Zellen"), 90: (39.2, 120.0, "39,2 kWh, 90 Zellen")}
CELL_PAGES = {"bms_02": 0, "bms_03": 1, "bms_04": 2}


def cell_page_mask(payload: Sequence[int]) -> int:
    """Bytes 3-6 der Antworten 220102-220104 sind eine Bitmaske: Bit gesetzt = Zelle belegt.
    Beispiel 39-kWh-Akku, 220104: FF FF FF C0 -> nur die ersten 26 Zellen (65-90) sind echt,
    der Rest der Antwort ist Füllmaterial (01 00 00 ...)."""
    if len(payload) < 7:
        return 0
    return int.from_bytes(bytes(payload[3:7]), "big")


def filter_cells(key: str, payload: Sequence[int], decoded: Dict[str, float]) -> int:
    """Setzt nicht belegte Zellen einer Zellseite auf None. Gibt die Zahl belegter Zellen zurück
    (bis zur höchsten belegten Zelle)."""
    page = CELL_PAGES[key]
    mask = cell_page_mask(payload)
    last = 0
    for i in range(32):
        name = f"cell_{page * 32 + i + 1:02d}"
        if mask:
            ok = bool(mask & (1 << (31 - i)))
        else:  # ohne Maske (ältere Firmware?): nur plausible Werte zulassen
            v = decoded.get(name)
            ok = v is not None and 2.0 <= v <= 4.6
        if ok:
            last = i + 1
        else:
            decoded[name] = None
    return last

ECUS = {
    "BMS": (0x7E4, 0x7EC, "Batteriemanagement (BMS)"),
    "VMCU": (0x7E2, 0x7EA, "Fahrzeugsteuergerät (VCU)"),
    "MCU": (0x7E3, 0x7EB, "Motor/Inverter (MCU)"),
    "OBC": (0x7E5, 0x7ED, "On-Board-Charger (OBC)"),
    "BCM": (0x7A0, 0x7A8, "Karosserie/TPMS (BCM)"),
    "IGPM": (0x770, 0x778, "Sicherungskasten/Gateway (IGPM)"),
    "AIRCON": (0x7B3, 0x7BB, "Klimaanlage"),
    "CLUSTER": (0x7C6, 0x7CE, "Kombiinstrument"),
    "ABS": (0x7D1, 0x7D9, "ABS/ESP"),
}


def _req(key, ecu, cmd, length, interval, fields, description=""):
    tx, rx, _ = ECUS[ecu]
    return Request(key, ecu, tx, rx, cmd, length, interval, fields, description)


BMS_01 = _req("bms_01", "BMS", "220101", 62, 1.0, [
    Fd("soc_bms", 7, scale=0.5, unit="%", label="SOC (BMS)"),
    Fd("max_charge_kw", 8, 2, scale=0.01, unit="kW", label="Max. Ladeleistung"),
    Fd("max_discharge_kw", 10, 2, scale=0.01, unit="kW", label="Max. Entladeleistung"),
    Fd("bms_status", 11, label="BMS-Status (roh)"),
    Fd("bms_relay", 12, mask=0x01, label="Hauptrelais"),
    Fd("current_a", 13, 2, signed=True, scale=0.1, unit="A", label="Batteriestrom (+ = Entladen)"),
    Fd("pack_v", 15, 2, scale=0.1, unit="V", label="Batteriespannung"),
    Fd("temp_max", 17, signed=True, unit="°C", label="Batterie Temp. max"),
    Fd("temp_min", 18, signed=True, unit="°C", label="Batterie Temp. min"),
    Fd("temp_m1", 19, signed=True, unit="°C", label="Modul 1"),
    Fd("temp_m2", 20, signed=True, unit="°C", label="Modul 2"),
    Fd("temp_m3", 21, signed=True, unit="°C", label="Modul 3"),
    Fd("temp_m4", 22, signed=True, unit="°C", label="Modul 4"),
    Fd("inlet_temp", 25, signed=True, unit="°C", label="Kühlmittel-Einlass"),
    Fd("cell_v_max", 26, scale=0.02, unit="V", label="Zellspannung max"),
    Fd("cell_v_max_no", 27, label="Zelle mit max. Spannung"),
    Fd("cell_v_min", 28, scale=0.02, unit="V", label="Zellspannung min"),
    Fd("cell_v_min_no", 29, label="Zelle mit min. Spannung"),
    Fd("fan_feedback", 30, label="Lüfter-Rückmeldung"),
    Fd("fan_status", 31, mask=0x0F, label="Lüfterstufe"),
    Fd("aux_v_bms", 32, scale=0.1, unit="V", label="12V (laut BMS)", verified=False),
    Fd("cum_chg_ah", 33, 4, scale=0.1, unit="Ah", label="Kumuliert geladen (Ah)"),
    Fd("cum_dis_ah", 37, 4, scale=0.1, unit="Ah", label="Kumuliert entladen (Ah)"),
    Fd("cum_chg_kwh", 41, 4, scale=0.1, unit="kWh", label="Kumuliert geladen (kWh)"),
    Fd("cum_dis_kwh", 45, 4, scale=0.1, unit="kWh", label="Kumuliert entladen (kWh)"),
    Fd("op_time_s", 49, 4, unit="s", label="Betriebszeit BMS"),
    Fd("bms_ignition", 53, mask=0x04, label="Zündung (BMS)"),
], "SOC, Strom, Spannung, Temperaturen, Energiezähler")


def _cell_fields(page: int) -> List[Fd]:
    return [Fd(f"cell_{page * 32 + i + 1:02d}", 7 + i, scale=0.02, unit="V")
            for i in range(32)]


BMS_02 = _req("bms_02", "BMS", "220102", 39, 4.0, _cell_fields(0), "Zellen 1-32")
BMS_03 = _req("bms_03", "BMS", "220103", 39, 4.0, _cell_fields(1), "Zellen 33-64")
BMS_04 = _req("bms_04", "BMS", "220104", 39, 4.0, _cell_fields(2), "Zellen 65-96")
BMS_05 = _req("bms_05", "BMS", "220105", 46, 4.0, [
    Fd("heater_temp", 26, signed=True, unit="°C", label="Batterieheizung"),
    Fd("soh_bms", 28, 2, scale=0.1, unit="%", label="SOH (BMS)"),
    Fd("det_max_no", 30, label="Zelle max. Degradation"),
    Fd("det_min", 31, 2, scale=0.1, unit="%", label="Min. Degradation", verified=False),
    Fd("det_min_no", 33, label="Zelle min. Degradation"),
    Fd("soc_display", 34, scale=0.5, unit="%", label="SOC (Anzeige)"),
    Fd("cell_97", 37, scale=0.02, unit="V"),
    Fd("cell_98", 38, scale=0.02, unit="V"),
], "SOH, Anzeige-SOC, Zellen 97-98")
BMS_06 = _req("bms_06", "BMS", "220106", 30, 30.0, [], "Kühlung (nur Rohdaten)")

VMCU_01 = _req("vmcu_01", "VMCU", "2101", 24, 2.0, [
    Fd("gear_raw", 7, mask=0x0F, label="Fahrstufe (roh)"),
], "Fahrstufe")
VMCU_02 = _req("vmcu_02", "VMCU", "2102", 30, 5.0, [
    Fd("aux_v", 21, 2, little_endian=True, scale=0.001, unit="V", label="12V-Spannung"),
    Fd("aux_a", 23, 2, little_endian=True, signed=True, scale=0.001, unit="A",
       label="12V-Strom", verified=False),
    Fd("aux_soc", 25, unit="%", label="12V-Ladezustand"),
], "12V-Batterie")
VMCU_VIN = _req("vmcu_vin", "VMCU", "1A80", 36, 0, [], "Fahrgestellnummer")
MCU_02 = _req("mcu_02", "MCU", "2102", 30, 5.0, [
    Fd("inverter_temp", 16, signed=True, unit="°C", label="Inverter-Temp.", verified=False),
    Fd("motor_temp", 17, signed=True, unit="°C", label="Motor-Temp.", verified=False),
], "Motor/Inverter")
AIRCON_00 = _req("aircon_00", "AIRCON", "220100", 40, 1.0, [
    Fd("cabin_temp", 8, scale=0.5, add=-40, unit="°C", label="Innenraum"),
    Fd("outside_temp", 9, scale=0.5, add=-40, unit="°C", label="Außen"),
    Fd("speed", 32, unit="km/h", label="Geschwindigkeit"),
], "Temperaturen innen/außen, Geschwindigkeit")
CLUSTER_ODO = _req("cluster_odo", "CLUSTER", "22B002", 16, 30.0, [
    Fd("odo", 12, 3, unit="km", label="Kilometerstand"),
], "Kilometerstand")
TPMS = _req("tpms", "BCM", "22C00B", 24, 10.0, [
    Fd("tpms_fl_p", 7, scale=0.2 * 0.0689476, unit="bar", label="Reifen VL"),
    Fd("tpms_fl_t", 8, add=-50, unit="°C"),
    Fd("tpms_fr_p", 11, scale=0.2 * 0.0689476, unit="bar", label="Reifen VR"),
    Fd("tpms_fr_t", 12, add=-50, unit="°C"),
    Fd("tpms_rr_p", 15, scale=0.2 * 0.0689476, unit="bar", label="Reifen HR"),
    Fd("tpms_rr_t", 16, add=-50, unit="°C"),
    Fd("tpms_rl_p", 19, scale=0.2 * 0.0689476, unit="bar", label="Reifen HL"),
    Fd("tpms_rl_t", 20, add=-50, unit="°C"),
], "Reifendruck und -temperatur")
OBC_01 = _req("obc_01", "OBC", "2101", 52, 10.0, [
    Fd("obc_temp", 44, scale=0.5, add=-40, unit="°C", label="Ladegerät-Temp.", verified=False),
    Fd("obc_ac_v", 47, unit="V", label="AC-Spannung", verified=False),
], "Bordlader")



def _bit(name: str, offset: int, bit: int, label: str) -> Fd:
    """Einzelnes Statusbit als 0/1 (Maske + Skalierung, damit auch der Simulator es kodieren kann)."""
    return Fd(name, offset, mask=1 << bit, scale=1 / (1 << bit), label=label, verified=False)


# Karosserie-Status über das Gateway/Sicherungskasten-Modul (IGPM). Bitbelegung nach OVMS
# (vehicle_kianiroev, IncomingIGMP), Linkslenker. Nur lesen.
IGPM_03 = _req("igpm_03", "IGPM", "22BC03", 16, 1.0, [
    _bit("door_fl", 7, 5, "Tür vorne links"),
    _bit("door_fr", 7, 4, "Tür vorne rechts"),
    _bit("door_rl", 7, 0, "Tür hinten links"),
    _bit("door_rr", 7, 2, "Tür hinten rechts"),
    _bit("lock_rl", 7, 1, "Verriegelt hinten links"),
    _bit("lock_rr", 7, 3, "Verriegelt hinten rechts"),
    _bit("trunk", 7, 7, "Heckklappe"),
    _bit("hood", 8, 0, "Motorhaube (Fronthaube)"),
    _bit("belt_driver", 8, 1, "Gurt Fahrer"),
    _bit("belt_passenger", 8, 2, "Gurt Beifahrer"),
    Fd("ign_igpm", 8, mask=0x60, label="Zündung (IGPM, roh)", verified=False),
], "Türen, Hauben, Gurte, Zündung")
IGPM_04 = _req("igpm_04", "IGPM", "22BC04", 16, 2.0, [
    _bit("lock_fl", 7, 3, "Verriegelt vorne links"),
    _bit("lock_fr", 7, 2, "Verriegelt vorne rechts"),
    _bit("headlights", 11, 4, "Abblendlicht"),
], "Verriegelung vorne, Licht")
ABS_C1 = _req("abs_c1", "ABS", "22C101", 30, 2.0, [
    _bit("hazard", 22, 6, "Warnblinker"),
], "Warnblinker")

REQUESTS: List[Request] = [BMS_01, BMS_02, BMS_03, BMS_04, BMS_05, BMS_06, VMCU_01, VMCU_02,
                           VMCU_VIN, MCU_02, AIRCON_00, CLUSTER_ODO, TPMS, OBC_01,
                           IGPM_03, IGPM_04, ABS_C1]
BODY_FIELDS = [f.name for r in (IGPM_03, IGPM_04, ABS_C1) for f in r.fields]
BY_KEY: Dict[str, Request] = {r.key: r for r in REQUESTS}

GEARS = {1: "P", 2: "R", 4: "N", 8: "D"}

# Field-Metadaten für die Oberfläche
FIELD_META = {f.name: {"label": f.label or f.name, "unit": f.unit, "verified": f.verified,
                       "ecu": r.ecu, "request": r.cmd}
              for r in REQUESTS for f in r.fields if not f.name[5:].isdigit()}


def decode_vin(F: Sequence[int]) -> Optional[str]:
    if len(F) < 33:
        return None
    s = "".join(chr(b) for b in F[16:33])
    return s if all(c in string.ascii_uppercase + string.digits for c in s) else None


def encode_vin(F: List[int], vin: str) -> None:
    F[16:33] = [ord(c) for c in vin[:17]]


# Weitere Identifikations-DIDs (UDS 0x22, nur lesen) für den Komplett-Scan
SCAN_DIDS = {
    "F187": "Teilenummer",
    "F18C": "Seriennummer",
    "F190": "Fahrgestellnummer",
    "F191": "Hardware-Nummer",
    "F193": "Hardware-Version",
    "F195": "Software-Version",
    "F1A0": "Software-ID",
}
