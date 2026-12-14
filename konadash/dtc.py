"""Fehlercodes (DTC) dekodieren und erklären. Nur lesen, es wird nichts gelöscht."""
from __future__ import annotations

from typing import List, Sequence

SYSTEM = {"P": "Antrieb", "C": "Fahrwerk", "B": "Karosserie", "U": "Netzwerk/Kommunikation"}

# Allgemein (SAE J2012) definierte Codes, die bei Elektroautos typisch sind.
KNOWN = {
    "P0A7E": "Hochvoltbatterie Übertemperatur",
    "P0A7F": "Hochvoltbatterie Degradation (Kapazitätsverlust erkannt)",
    "P0A80": "Hochvoltbatterie austauschen / Zellmodul schwach",
    "P0A81": "Batterie-Kühlgebläse 1 Steuerkreis",
    "P0A82": "Batterie-Kühlgebläse 1 Leistung/Funktion",
    "P0A9B": "Batterie-Temperatursensor A Schaltkreis",
    "P0AA6": "Hochvolt-Isolationsfehler",
    "P0ABF": "Batterie-Stromsensor Schaltkreis",
    "P0AC0": "Batterie-Stromsensor Bereich/Leistung",
    "P0AFA": "Hochvoltbatterie Systemspannung zu niedrig",
    "P0AFB": "Hochvoltbatterie Systemspannung zu hoch",
    "P0562": "Bordnetzspannung (12V) zu niedrig",
    "P0563": "Bordnetzspannung (12V) zu hoch",
    "U0100": "Keine Kommunikation mit Motor-/Antriebssteuergerät",
    "U0111": "Keine Kommunikation mit Batteriemanagement (BMS)",
    "U0293": "Keine Kommunikation mit Hybrid-/EV-Steuergerät",
    "U0155": "Keine Kommunikation mit Kombiinstrument",
}

RANGES = [
    ("P0A", "Hybrid/EV-Antrieb und Hochvoltsystem (SAE allgemein)"),
    ("P0B", "Hybrid/EV-Antrieb und Hochvoltsystem (SAE allgemein)"),
    ("P0C", "Hybrid/EV-Antrieb und Hochvoltsystem (SAE allgemein)"),
    ("P0D", "Ladesystem / Hochvolt (SAE allgemein)"),
    ("P1", "Herstellerspezifischer Antriebscode (Hyundai) – Werkstatthandbuch nötig"),
    ("P0", "Antrieb (SAE allgemein)"),
    ("U0", "Netzwerk-Kommunikation (SAE allgemein)"),
    ("U1", "Herstellerspezifischer Netzwerkcode"),
    ("B1", "Herstellerspezifischer Karosseriecode"),
    ("C1", "Herstellerspezifischer Fahrwerkscode"),
]


def code_from_bytes(a: int, b: int) -> str:
    letter = "PCBU"[(a >> 6) & 0x3]
    return f"{letter}{(a >> 4) & 0x3}{a & 0xF:X}{b >> 4:X}{b & 0xF:X}"


def bytes_from_code(code: str) -> List[int]:
    letter = "PCBU".index(code[0])
    a = (letter << 6) | (int(code[1]) << 4) | int(code[2], 16)
    b = int(code[3:5], 16)
    return [a, b]


def explain(code: str) -> str:
    if code in KNOWN:
        return KNOWN[code]
    for prefix, text in RANGES:
        if code.startswith(prefix):
            return text
    return SYSTEM.get(code[0], "Unbekannt")


def parse_mode03(payload: Sequence[int]) -> List[str]:
    """payload beginnt mit 0x43 (bzw. 0x47 für Modus 07). Bei CAN folgt ein Zählbyte."""
    data = list(payload[1:])
    if data and len(data) % 2 == 1:
        data = data[1:]  # Anzahl-Byte
    codes = []
    for i in range(0, len(data) - 1, 2):
        if data[i] == 0 and data[i + 1] == 0:
            continue
        codes.append(code_from_bytes(data[i], data[i + 1]))
    return codes
