"""Verbindung zu ELM327-kompatiblen OBD-Adaptern.

Unterstützte Wege zum Adapter:
* USB oder Bluetooth Classic über einen (virtuellen) COM-Port  -> Elm327
* WLAN-Adapter per TCP (typisch 192.168.0.10:35000)             -> Elm327Tcp
* Bluetooth Classic direkt per RFCOMM-Socket (MAC-Adresse)       -> Elm327Rfcomm
* Bluetooth Low Energy (BLE, z. B. vLinker, Veepeak BLE, iCar)   -> Elm327Ble (braucht 'bleak')

Alle teilen sich die Befehlslogik in ElmAdapter; die Unterklassen liefern nur
das Schreiben und Lesen von Bytes."""
from __future__ import annotations

import logging
import re
import socket
import threading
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
        desc, hwid = p.description or "", p.hwid or ""
        # Windows: "Standard Serial over Bluetooth link", hwid mit BTHENUM; Linux: /dev/rfcomm*
        bt = "BLUETOOTH" in desc.upper() or "BTHENUM" in hwid.upper() or "rfcomm" in p.device
        out.append({"device": p.device, "description": desc, "hwid": hwid, "bluetooth": bt})
    return out


MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")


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


INIT_CMDS = ("ATE0", "ATL0", "ATS1", "ATH1", "ATSP6", "ATAT1", "ATST64", "ATCAF1")


class ElmAdapter(ObdLink):
    """Befehlslogik eines echten ELM327, unabhängig vom Übertragungsweg."""

    kind = "Adapter"

    def _write(self, data: bytes) -> None:
        raise NotImplementedError

    def _read(self) -> bytes:
        """Liest, was gerade da ist (kurz blockierend), sonst b''."""
        raise NotImplementedError

    def _clear_input(self) -> None:
        while self._read():
            pass

    def _connected(self) -> bool:
        raise NotImplementedError

    def _send(self, cmd: str, timeout: float = 2.0) -> List[str]:
        if not self._connected():
            raise ObdError("Adapter nicht verbunden")
        self._clear_input()
        self._write((cmd + "\r").encode("ascii"))
        buf = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            chunk = self._read()
            if chunk:
                buf += chunk
                if b">" in buf:
                    break
        text = buf.decode("ascii", errors="replace").replace(">", "")
        lines = [ln.strip() for ln in text.replace("\r", "\n").split("\n") if ln.strip()]
        lines = [ln for ln in lines if ln.upper() != cmd.upper()]  # Echo entfernen
        log.debug("%s -> %s", cmd, lines)
        return lines

    def _reset_ok(self) -> bool:
        self._write(b"\r")
        time.sleep(0.2)
        resp = " ".join(self._send("ATZ", timeout=4.0)).upper()
        return "ELM" in resp or "OK" in resp or "?" in resp

    def _init(self, where: str) -> str:
        version = " ".join(self._send("ATI"))
        for c in INIT_CMDS:
            self._send(c)
        volt = " ".join(self._send("ATRV"))
        log.info("ELM327 verbunden (%s): %s, Bordspannung %s", where, version, volt)
        return f"{version.strip()} über {where}, Adapter misst {volt.strip()}"


class Elm327(ElmAdapter):
    """USB-Adapter oder Bluetooth-Classic-Adapter über einen (virtuellen) COM-Port."""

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
                # Bluetooth-COM-Ports brauchen beim ersten Öffnen etwas länger (Verbindungsaufbau)
                self.ser = serial.Serial(self.port, b, timeout=0.2, write_timeout=10)
                time.sleep(0.3)
                self.ser.reset_input_buffer()
                if self._reset_ok():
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
        return self._init(f"{self.port} @ {self.baud} Baud")

    def close(self) -> None:
        if self.ser:
            try:
                self.ser.close()
            except Exception:  # noqa: BLE001
                pass
        self.ser = None

    def _connected(self) -> bool:
        return self.ser is not None

    def _write(self, data: bytes) -> None:
        self.ser.write(data)

    def _read(self) -> bytes:
        return self.ser.read(256)

    def _clear_input(self) -> None:
        self.ser.reset_input_buffer()


class _SocketElm(ElmAdapter):
    """Gemeinsame Basis für WLAN (TCP) und Bluetooth-RFCOMM: beides sind Stream-Sockets."""

    def __init__(self):
        super().__init__()
        self.sock: Optional[socket.socket] = None

    def _make_socket(self) -> socket.socket:
        raise NotImplementedError

    def _target(self):
        raise NotImplementedError

    def _where(self) -> str:
        raise NotImplementedError

    def open(self) -> str:
        try:
            self.sock = self._make_socket()
            self.sock.settimeout(8.0)
            self.sock.connect(self._target())
            self.sock.settimeout(0.2)
        except OSError as e:
            self.close()
            raise ObdError(f"Keine Verbindung zu {self._where()}: {e}") from e
        time.sleep(0.3)
        try:
            ok = self._reset_ok()
        except OSError as e:
            self.close()
            raise ObdError(f"Verbindung zu {self._where()} abgebrochen: {e}") from e
        if not ok:
            self.close()
            raise ObdError(f"{self._where()} antwortet nicht wie ein ELM327")
        return self._init(self._where())

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def _connected(self) -> bool:
        return self.sock is not None

    def _write(self, data: bytes) -> None:
        self.sock.sendall(data)

    def _read(self) -> bytes:
        try:
            data = self.sock.recv(256)
        except socket.timeout:
            return b""
        if not data:
            raise ObdError("Adapter hat die Verbindung getrennt")
        return data


class Elm327Tcp(_SocketElm):
    """WLAN-Adapter. Der Rechner muss mit dem WLAN des Adapters verbunden sein
    (meist 'WiFi_OBDII', 'OBDII' o. ä.), Standard 192.168.0.10:35000."""

    DEFAULT_HOST = "192.168.0.10"
    DEFAULT_PORT = 35000

    def __init__(self, host: Optional[str] = None, port: Optional[int] = None):
        super().__init__()
        self.host = (host or self.DEFAULT_HOST).strip()
        self.tcp_port = int(port or self.DEFAULT_PORT)

    def _make_socket(self) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return s

    def _target(self):
        return (self.host, self.tcp_port)

    def _where(self) -> str:
        return f"WLAN {self.host}:{self.tcp_port}"


class Elm327Rfcomm(_SocketElm):
    """Bluetooth Classic direkt per RFCOMM (ohne COM-Port). Geht unter Linux und
    unter Windows ab Python 3.9; der Adapter muss vorher im System gekoppelt sein."""

    def __init__(self, address: str, channel: int = 1):
        super().__init__()
        self.address = address.replace("-", ":").upper()
        self.channel = int(channel or 1)

    def _make_socket(self) -> socket.socket:
        if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
            raise OSError("Dieses Python unterstützt kein Bluetooth-RFCOMM. Bitte den COM-Port "
                          "des gekoppelten Adapters verwenden.")
        return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)

    def _target(self):
        return (self.address, self.channel)

    def _where(self) -> str:
        return f"Bluetooth {self.address}"


# ---------------------------------------------------------------- Bluetooth LE
# Bekannte Dienste/Kennungen von BLE-OBD-Adaptern (Schreiben, Benachrichtigen).
BLE_KNOWN = [
    ("0000fff0-0000-1000-8000-00805f9b34fb", "0000fff2-0000-1000-8000-00805f9b34fb",
     "0000fff1-0000-1000-8000-00805f9b34fb"),  # viele Clones, Veepeak, Konnwei
    ("0000ffe0-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb",
     "0000ffe1-0000-1000-8000-00805f9b34fb"),  # HM-10-basierte Adapter
    ("e7810a71-73ae-499d-8c15-faa9aef0c3f2", "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
     "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f"),  # vLinker, OBDLink CX u. a.
]
BLE_IGNORE = {"00001800", "00001801", "0000180a", "0000180f"}  # GAP, GATT, Geräteinfo, Batterie


def _bleak():
    try:
        import bleak  # noqa: F401
        return bleak
    except ImportError as e:
        raise ObdError("Für Bluetooth LE fehlt das Python-Paket 'bleak'. "
                       "Bitte einmal 'pip install bleak' ausführen (start.bat versucht das automatisch).") from e


def ble_available() -> bool:
    try:
        _bleak()
        return True
    except ObdError:
        return False


def ble_scan(seconds: float = 5.0) -> List[Dict[str, object]]:
    """Sucht BLE-Geräte in der Nähe. OBD-typische Namen stehen oben."""
    import asyncio
    bleak = _bleak()

    async def run():
        found = await bleak.BleakScanner.discover(timeout=seconds, return_adv=True)
        out = []
        for dev, adv in found.values():
            name = dev.name or adv.local_name or ""
            obd = bool(re.search(r"OBD|ELM|LINK|VEEPEAK|KONNWEI|ICAR|VGATE|V-LINK|IOS-VLINK|CAR", name.upper()))
            out.append({"address": dev.address, "name": name, "rssi": adv.rssi, "obd": obd})
        out.sort(key=lambda d: (not d["obd"], not d["name"], -(d["rssi"] or -999)))
        return out

    return asyncio.run(run())


class Elm327Ble(ElmAdapter):
    """Bluetooth-Low-Energy-Adapter über 'bleak'. bleak arbeitet mit asyncio; dafür
    läuft hier eine eigene Ereignisschleife in einem Hintergrund-Thread."""

    def __init__(self, address: str):
        super().__init__()
        self.address = address.strip()
        self.client = None
        self._loop = None
        self._loop_thread: Optional[threading.Thread] = None
        self._buf = bytearray()
        self._cond = threading.Condition()
        self._write_char = None
        self._write_response = False

    def _run(self, coro, timeout: float = 20.0):
        import asyncio
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def _on_notify(self, _char, data: bytearray) -> None:
        with self._cond:
            self._buf.extend(data)
            self._cond.notify_all()

    def _pick_chars(self):
        services = self.client.services
        for svc_uuid, w_uuid, n_uuid in BLE_KNOWN:
            svc = services.get_service(svc_uuid)
            if svc:
                w, n = svc.get_characteristic(w_uuid), svc.get_characteristic(n_uuid)
                if w and n:
                    return w, n
        for svc in services:  # unbekannter Adapter: erstes passendes Paar suchen
            if svc.uuid[:8].lower() in BLE_IGNORE:
                continue
            w = next((c for c in svc.characteristics
                      if {"write", "write-without-response"} & set(c.properties)), None)
            n = next((c for c in svc.characteristics
                      if {"notify", "indicate"} & set(c.properties)), None)
            if w and n:
                return w, n
        raise ObdError("Kein serieller Dienst am BLE-Gerät gefunden. Ist es ein OBD-Adapter?")

    def open(self) -> str:
        import asyncio
        bleak = _bleak()
        self._loop = asyncio.new_event_loop()
        self._loop_thread = threading.Thread(target=self._loop.run_forever, name="ble", daemon=True)
        self._loop_thread.start()

        async def connect():
            self.client = bleak.BleakClient(self.address, timeout=15.0)
            await self.client.connect()
            w, n = self._pick_chars()
            self._write_char = w
            self._write_response = "write-without-response" not in w.properties
            await self.client.start_notify(n, self._on_notify)
            return w.uuid, n.uuid

        try:
            w, n = self._run(connect(), timeout=30.0)
        except ObdError:
            self.close()
            raise
        except Exception as e:  # noqa: BLE001
            self.close()
            raise ObdError(f"Keine BLE-Verbindung zu {self.address}: {e}") from e
        log.info("BLE verbunden: schreiben %s, lesen %s", w, n)
        time.sleep(0.3)
        if not self._reset_ok():
            self.close()
            raise ObdError(f"BLE-Gerät {self.address} antwortet nicht wie ein ELM327")
        return self._init(f"Bluetooth LE {self.address}")

    def close(self) -> None:
        if self._loop:
            if self.client:
                try:
                    self._run(self.client.disconnect(), timeout=5.0)
                except Exception:  # noqa: BLE001
                    pass
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._loop_thread:
                self._loop_thread.join(timeout=3)
        self.client = None
        self._loop = None
        self._loop_thread = None

    def _connected(self) -> bool:
        return bool(self.client and self.client.is_connected)

    def _write(self, data: bytes) -> None:
        for i in range(0, len(data), 20):  # kleinste übliche MTU
            self._run(self.client.write_gatt_char(self._write_char, data[i:i + 20],
                                                  response=self._write_response), timeout=5.0)

    def _read(self) -> bytes:
        with self._cond:
            if not self._buf:
                self._cond.wait(0.2)
            data = bytes(self._buf)
            self._buf.clear()
        return data

    def _clear_input(self) -> None:
        with self._cond:
            self._buf.clear()


def make_adapter(transport: str, port: Optional[str] = None, baud: Optional[int] = None,
                 host: Optional[str] = None, tcp_port: Optional[int] = None,
                 address: Optional[str] = None) -> ElmAdapter:
    """transport: usb | bt (COM-Port oder MAC) | wifi | ble"""
    transport = (transport or "usb").lower()
    if transport == "wifi":
        return Elm327Tcp(host, tcp_port)
    if transport == "ble":
        if not address:
            raise ObdError("Bitte ein Bluetooth-LE-Gerät auswählen")
        return Elm327Ble(address)
    if transport == "bt" and address and MAC_RE.match(address.strip()):
        return Elm327Rfcomm(address.strip())
    if not port:
        raise ObdError("Bitte einen COM-Port auswählen")
    return Elm327(port, baud)
