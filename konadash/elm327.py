"""Verbindung zum ELM327-kompatiblen USB-Adapter (serieller/COM-Port)."""
from __future__ import annotations

import logging
import time
from typing import Dict, List, Optional

from .protocol import ObdError, assemble, check_positive, parse_lines

log = logging.getLogger("konadash.elm")


def list_ports() -> List[Dict[str, str]]:
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        return []
    out = []
    for p in lp.comports():
        out.append({"device": p.device, "description": p.description or "",
                    "hwid": p.hwid or ""})
    return out


class ObdLink:
    """Gemeinsame Logik für echten Adapter und Simulator: Header setzen, Abfrage,
    ISO-TP zusammensetzen. Unterklassen implementieren _send(cmd) -> Zeilen."""

    def __init__(self):
        self._tx: Optional[int] = None
        self._rx: Optional[int] = None
        self.last_raw: List[str] = []

    def _send(self, cmd: str, timeout: float = 2.0) -> List[str]:
        raise NotImplementedError

    def open(self) -> str:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def set_target(self, tx: int, rx: Optional[int]) -> None:
        if tx != self._tx:
            self._send(f"ATSH{tx:03X}")
            self._tx = tx
        if rx != self._rx:
            self._send(f"ATCRA{rx:03X}" if rx is not None else "ATAR")
            self._rx = rx

    def query(self, tx: int, rx: int, cmd: str) -> List[int]:
        self.set_target(tx, rx)
        lines = self._send(cmd, timeout=3.0)
        self.last_raw = lines
        frames = parse_lines(lines)
        if rx not in frames:
            if frames:
                raise ObdError(f"Antwort von unerwarteter ID {list(frames)}")
            raise ObdError("NO DATA")
        payload = assemble(frames[rx])
        check_positive(payload, [int(cmd[i:i + 2], 16) for i in range(0, len(cmd), 2)])
        return payload

    def query_functional(self, cmd: str) -> Dict[int, List[int]]:
        """Broadcast an 7DF (z. B. Modus 03 Fehlercodes) -> {Antwort-ID: Nutzlast}."""
        self.set_target(0x7DF, None)
        lines = self._send(cmd, timeout=5.0)
        out = {}
        try:
            frames = parse_lines(lines)
        except ObdError:
            return out
        for can_id, fr in frames.items():
            try:
                out[can_id] = assemble(fr)
            except ObdError as e:
                log.warning("Antwort %03X unvollständig: %s", can_id, e)
        return out


class Elm327(ObdLink):
    def __init__(self, port: str, baud: Optional[int] = None):
        super().__init__()
        self.port = port
        self.baud = baud
        self.ser = None

    def open(self) -> str:
        try:
            import serial
        except ImportError as e:
            raise ObdError("Das Python-Paket 'pyserial' fehlt. Bitte 'pip install pyserial'.") from e
        bauds = [self.baud] if self.baud else [38400, 115200, 9600, 230400, 500000]
        last_err = None
        for b in bauds:
            try:
                self.ser = serial.Serial(self.port, b, timeout=0.2)
                time.sleep(0.3)
                self.ser.reset_input_buffer()
                self.ser.write(b"\r")
                time.sleep(0.2)
                resp = " ".join(self._send("ATZ", timeout=4.0))
                if "ELM" in resp.upper() or "OK" in resp.upper() or "?" in resp:
                    self.baud = b
                    break
                self.ser.close()
            except Exception as e:  # noqa: BLE001
                last_err = e
                if self.ser:
                    try:
                        self.ser.close()
                    except Exception:  # noqa: BLE001
                        pass
                self.ser = None
        if not self.ser:
            raise ObdError(f"Kein ELM327 an {self.port} gefunden ({last_err or 'keine Antwort'})")
        version = " ".join(self._send("ATI"))
        for c in ("ATE0", "ATL0", "ATS1", "ATH1", "ATSP6", "ATAT1", "ATST64", "ATCAF1"):
            self._send(c)
        volt = " ".join(self._send("ATRV"))
        log.info("ELM327 verbunden: %s @ %d Baud, Bordspannung %s", version, self.baud, volt)
        return f"{version.strip()} @ {self.baud} Baud, Adapter misst {volt.strip()}"

    def close(self) -> None:
        if self.ser:
            try:
                self.ser.close()
            except Exception:  # noqa: BLE001
                pass
        self.ser = None

    def _send(self, cmd: str, timeout: float = 2.0) -> List[str]:
        if not self.ser:
            raise ObdError("Adapter nicht verbunden")
        self.ser.reset_input_buffer()
        self.ser.write((cmd + "\r").encode("ascii"))
        buf = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            chunk = self.ser.read(256)
            if chunk:
                buf += chunk
                if b">" in buf:
                    break
        text = buf.decode("ascii", errors="replace").replace(">", "")
        lines = [ln.strip() for ln in text.replace("\r", "\n").split("\n") if ln.strip()]
        lines = [ln for ln in lines if ln.upper() != cmd.upper()]  # Echo entfernen
        log.debug("%s -> %s", cmd, lines)
        return lines
