"""Tests der Übertragungswege ohne echte Hardware: ein WLAN-Adapter wird per TCP
nachgebaut (antwortet wie ein ELM327, Daten kommen aus dem Simulator)."""
import socket
import threading
import unittest

from konadash import pids
from konadash.elm327 import Elm327Ble, Elm327Rfcomm, Elm327Tcp, ObdError, make_adapter
from konadash.simulator import SimulatedElm


class FakeWifiElm(threading.Thread):
    """Minimaler ELM327 über TCP, inkl. Echo und Prompt '>' wie bei echten WLAN-Adaptern."""

    def __init__(self):
        super().__init__(daemon=True)
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.sim = SimulatedElm(1)
        self.commands = []

    def run(self):
        conn, _ = self.srv.accept()
        self.srv.close()
        buf = b""
        with conn:
            while True:
                data = conn.recv(256)
                if not data:
                    return
                buf += data
                while b"\r" in buf:
                    raw, buf = buf.split(b"\r", 1)
                    cmd = raw.decode().strip().upper()
                    if not cmd:
                        continue
                    self.commands.append(cmd)
                    if cmd.startswith("ATSH"):
                        self.sim._tx, lines = int(cmd[4:], 16), ["OK"]
                    elif cmd.startswith("ATCRA"):
                        self.sim._rx, lines = int(cmd[5:], 16), ["OK"]
                    elif cmd == "ATAR":
                        self.sim._rx, lines = None, ["OK"]
                    else:
                        lines = self.sim._send(cmd)
                    # Antwort in kleinen Stücken schicken, wie es WLAN-Adapter oft tun
                    out = (cmd + "\r" + "\r".join(lines) + "\r\r>").encode()
                    for i in range(0, len(out), 7):
                        conn.sendall(out[i:i + 7])


class FakeBleak:
    """Ersetzt das Paket 'bleak': ein BLE-Adapter mit Dienst FFF0 (FFF2 schreiben, FFF1 lesen)."""

    def __init__(self):
        sim = SimulatedElm(1)
        bleak_mod = self

        class Char:
            def __init__(self, uuid, props):
                self.uuid, self.properties = uuid, props

        w = Char("0000fff2-0000-1000-8000-00805f9b34fb", ["write-without-response"])
        n = Char("0000fff1-0000-1000-8000-00805f9b34fb", ["notify"])

        class Svc:
            uuid = "0000fff0-0000-1000-8000-00805f9b34fb"
            characteristics = [w, n]

            def get_characteristic(self, u):
                return next((c for c in self.characteristics if c.uuid == u), None)

        class Services(list):
            def get_service(self, u):
                return next((x for x in self if x.uuid == u), None)

        class Client:
            def __init__(self, address, timeout=10):
                self.is_connected = False
                self.services = Services([Svc()])
                self.cb = None
                self.buf = b""

            async def connect(self):
                self.is_connected = True

            async def disconnect(self):
                self.is_connected = False

            async def start_notify(self, char, cb):
                self.cb = cb

            async def write_gatt_char(self, char, data, response=None):
                self.buf += bytes(data)
                while b"\r" in self.buf:
                    raw, self.buf = self.buf.split(b"\r", 1)
                    cmd = raw.decode().strip().upper()
                    if not cmd:
                        continue
                    if cmd.startswith("ATSH"):
                        sim._tx, lines = int(cmd[4:], 16), ["OK"]
                    elif cmd.startswith("ATCRA"):
                        sim._rx, lines = int(cmd[5:], 16), ["OK"]
                    else:
                        lines = sim._send(cmd)
                    out = ("\r".join(lines) + "\r\r>").encode()
                    for i in range(0, len(out), 20):  # Benachrichtigungen in 20-Byte-Stücken
                        self.cb(n, bytearray(out[i:i + 20]))

        self.BleakClient = Client


class Transports(unittest.TestCase):
    def test_ble_with_fake_bleak(self):
        import sys
        sys.modules["bleak"] = FakeBleak()
        try:
            link = Elm327Ble("AA:BB:CC:DD:EE:FF")
            self.assertIn("Bluetooth LE", link.open())
            m = {}
            for r in pids.REQUESTS[:4]:
                m.update(r.decode(link.query(r.tx, r.rx, r.cmd)))
            self.assertTrue(0 < m["soc_bms"] <= 100)
            link.close()
        finally:
            del sys.modules["bleak"]

    def test_wifi_tcp_roundtrip(self):
        fake = FakeWifiElm()
        fake.start()
        link = Elm327Tcp("127.0.0.1", fake.port)
        info = link.open()
        try:
            self.assertIn("WLAN 127.0.0.1", info)
            self.assertIn("ATSP6", fake.commands)
            m = {}
            for r in pids.REQUESTS:
                m.update(r.decode(link.query(r.tx, r.rx, r.cmd)))
            self.assertTrue(0 < m["soc_bms"] <= 100)
            self.assertEqual(sum(1 for k in m if k[5:].isdigit()), 98)
        finally:
            link.close()

    def test_wifi_unreachable(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()  # Port ist frei -> Verbindung wird abgelehnt
        with self.assertRaises(ObdError):
            Elm327Tcp("127.0.0.1", port).open()

    def test_factory(self):
        self.assertIsInstance(make_adapter("wifi"), Elm327Tcp)
        self.assertEqual(make_adapter("wifi").tcp_port, 35000)
        self.assertIsInstance(make_adapter("bt", address="00:1D:A5:68:98:8B"), Elm327Rfcomm)
        self.assertIsInstance(make_adapter("ble", address="AA:BB:CC:DD:EE:FF"), Elm327Ble)
        self.assertEqual(make_adapter("bt", port="COM7").port, "COM7")
        with self.assertRaises(ObdError):
            make_adapter("usb")
        with self.assertRaises(ObdError):
            make_adapter("ble")


if __name__ == "__main__":
    unittest.main()
