"""ISO-TP Zusammenbau der ELM327-Antworten und generische Feld-Dekodierung.

Alle Positionsangaben in den Feldlisten beziehen sich auf die *flache* Nutzlast
einer Antwort, inklusive Service-Byte und PID. Beispiel BMS 22 01 01:
    F[0] = 0x62, F[1] = 0x01, F[2] = 0x01, F[3..] = Daten
Das entspricht der Zählweise "ISO-TP Frame n, Byte k" -> Index 6 + (n-1)*7 + k.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

_HEX = re.compile(r"^[0-9A-Fa-f]+$")
_IGNORE = ("SEARCHING", "BUS INIT", "STOPPED", "OK", "ELM", ">")
ERRORS = ("NO DATA", "CAN ERROR", "BUFFER FULL", "BUS ERROR", "UNABLE TO CONNECT",
          "FB ERROR", "DATA ERROR", "?", "ACT ALERT", "LV RESET")


class ObdError(Exception):
    pass


class NegativeResponse(ObdError):
    def __init__(self, service: int, nrc: int):
        super().__init__(f"Negative Antwort: Service 0x{service:02X}, NRC 0x{nrc:02X}")
        self.service = service
        self.nrc = nrc


def parse_lines(text_lines: Sequence[str]) -> Dict[int, List[List[int]]]:
    """Zerlegt ELM-Zeilen (Header an, z. B. '7EC 10 3E 62 01 01 FF F7 E7')
    in {can_id: [frame_bytes, ...]}. Funktioniert mit und ohne Leerzeichen."""
    frames: Dict[int, List[List[int]]] = {}
    for raw in text_lines:
        line = raw.strip().upper()
        if not line or any(line.startswith(x) for x in _IGNORE):
            continue
        if any(e in line for e in ERRORS):
            raise ObdError(line)
        tokens = line.split()
        if len(tokens) == 1:  # ohne Leerzeichen: '7EC103E620101FFF7E7'
            t = tokens[0]
            if not _HEX.match(t) or len(t) < 5:
                continue
            tokens = [t[:3]] + [t[i:i + 2] for i in range(3, len(t), 2)]
        if not all(_HEX.match(t) for t in tokens):
            continue
        if len(tokens[0]) != 3:  # nur 11-bit IDs
            continue
        can_id = int(tokens[0], 16)
        data = [int(t, 16) for t in tokens[1:]]
        # Manche Clones geben bei ATD1 zusätzlich die DLC aus -> erkennen und entfernen
        if len(data) == 9 and data[0] == 8:
            data = data[1:]
        frames.setdefault(can_id, []).append(data)
    return frames


def assemble(frames: List[List[int]]) -> List[int]:
    """Setzt ISO-TP Single/First/Consecutive Frames zu einer Nutzlast zusammen."""
    if not frames:
        raise ObdError("NO DATA")
    first = frames[0]
    pci = first[0] >> 4
    if pci == 0:
        n = first[0] & 0x0F
        return first[1:1 + n]
    if pci != 1:
        raise ObdError("Unerwarteter ISO-TP Frame: " + " ".join(f"{b:02X}" for b in first))
    total = ((first[0] & 0x0F) << 8) | first[1]
    payload = list(first[2:])
    expected_seq = 1
    for fr in frames[1:]:
        if not fr or fr[0] >> 4 != 2:
            continue
        seq = fr[0] & 0x0F
        if seq != (expected_seq & 0x0F):
            raise ObdError(f"ISO-TP Sequenzfehler (erwartet {expected_seq & 0xF}, bekam {seq})")
        expected_seq += 1
        payload.extend(fr[1:])
        if len(payload) >= total:
            break
    if len(payload) < total:
        raise ObdError(f"Antwort unvollständig ({len(payload)}/{total} Bytes)")
    return payload[:total]


def split_isotp(payload: Sequence[int]) -> List[List[int]]:
    """Gegenstück zu assemble() - wird vom Simulator benutzt."""
    p = list(payload)
    if len(p) <= 7:
        return [[len(p)] + p + [0xAA] * (7 - len(p))]
    frames = [[0x10 | (len(p) >> 8), len(p) & 0xFF] + p[:6]]
    rest = p[6:]
    seq = 1
    while rest:
        chunk = rest[:7]
        rest = rest[7:]
        frames.append([0x20 | (seq & 0x0F)] + chunk + [0xAA] * (7 - len(chunk)))
        seq += 1
    return frames


def check_positive(payload: List[int], request: Sequence[int]) -> None:
    if payload and payload[0] == 0x7F:
        raise NegativeResponse(payload[1] if len(payload) > 1 else 0,
                               payload[2] if len(payload) > 2 else 0)
    if not payload or payload[0] != (request[0] + 0x40):
        raise ObdError("Unerwartete Antwort: " + " ".join(f"{b:02X}" for b in payload[:8]))


# ----------------------------------------------------------------- Felder ---
@dataclass
class Field:
    name: str
    offset: int
    length: int = 1
    signed: bool = False
    scale: float = 1.0
    add: float = 0.0
    little_endian: bool = False
    mask: Optional[int] = None
    unit: str = ""
    label: str = ""
    verified: bool = True   # False = Community-Wert, am eigenen Auto noch zu prüfen

    def decode(self, F: Sequence[int]) -> Optional[float]:
        if self.offset + self.length > len(F):
            return None
        raw_bytes = F[self.offset:self.offset + self.length]
        if self.little_endian:
            raw_bytes = list(reversed(raw_bytes))
        raw = 0
        for b in raw_bytes:
            raw = (raw << 8) | b
        if self.mask is not None:
            raw &= self.mask
        if self.signed and raw & (1 << (8 * self.length - 1)):
            raw -= 1 << (8 * self.length)
        val = raw * self.scale + self.add
        return round(val, 4)

    def encode(self, F: List[int], value: float) -> None:
        raw = int(round((value - self.add) / self.scale))
        bits = 8 * self.length
        if raw < 0:
            raw += 1 << bits
        raw &= (1 << bits) - 1
        out = [(raw >> (8 * (self.length - 1 - i))) & 0xFF for i in range(self.length)]
        if self.little_endian:
            out.reverse()
        if self.mask is not None:  # Masken nur auf 1-Byte-Feldern
            F[self.offset] = (F[self.offset] & ~self.mask & 0xFF) | (out[0] & self.mask)
            return
        F[self.offset:self.offset + self.length] = out


@dataclass
class Request:
    key: str
    ecu: str
    tx: int
    rx: int
    cmd: str
    length: int                 # typische Nutzlastlänge (für Simulator)
    interval: float             # Sekunden zwischen Abfragen (0 = einmalig)
    fields: List[Field] = field(default_factory=list)
    description: str = ""

    @property
    def cmd_bytes(self) -> List[int]:
        return [int(self.cmd[i:i + 2], 16) for i in range(0, len(self.cmd), 2)]

    def decode(self, F: Sequence[int]) -> Dict[str, float]:
        out = {}
        for f in self.fields:
            v = f.decode(F)
            if v is not None:
                out[f.name] = v
        return out
