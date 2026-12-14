"""Schnelltests: python -m unittest discover tests"""
import unittest

from konadash import pids
from konadash.dtc import code_from_bytes, parse_mode03
from konadash.protocol import assemble, parse_lines, split_isotp
from konadash.simulator import SimulatedElm


class Protocol(unittest.TestCase):
    def test_multiframe_with_and_without_spaces(self):
        lines = ["7EC 10 27 62 01 02 FF FF FF", "7EC 21 BE BE BE BE BE BE BE",
                 "7EC 22 BE BE BE BE BE BE BE", "7EC 23 BE BE BE BE BE BE BE",
                 "7EC 24 BE BE BE BE BE BE BE", "7EC 25 BE BE BE BE BE AA AA"]
        p = assemble(parse_lines(lines)[0x7EC])
        self.assertEqual(len(p), 0x27)
        d = pids.BMS_02.decode(p)
        self.assertAlmostEqual(d["cell_01"], 0xBE * 0.02)
        self.assertEqual(len([k for k in d if k[5:].isdigit()]), 32)
        nospace = [l.replace(" ", "") for l in lines]
        self.assertEqual(assemble(parse_lines(nospace)[0x7EC]), p)

    def test_cell_mask_39kwh(self):
        # Echte Antwort eines Kona 39,2 kWh (90 Zellen): Maske FF FF FF C0 -> 26 Zellen auf Seite 3
        hx = ("62 01 04 FF FF FF C0 " + "C4 " * 20 + "C3 " + "C4 " * 5 + "01 00 00 00 00 00").split()
        p = [int(x, 16) for x in hx]
        d = pids.BMS_04.decode(p)
        self.assertEqual(pids.filter_cells("bms_04", p, d), 26)
        self.assertAlmostEqual(d["cell_90"], 0xC4 * 0.02)
        self.assertIsNone(d["cell_91"])
        self.assertIsNone(d["cell_96"])

    def test_roundtrip_all_requests(self):
        sim = SimulatedElm(1)
        for r in pids.REQUESTS:
            payload = sim.query(r.tx, r.rx, r.cmd)
            self.assertEqual(payload[0], r.cmd_bytes[0] + 0x40, r.key)
            self.assertEqual(assemble(split_isotp(payload)), payload)
        m = {}
        for r in pids.REQUESTS:
            m.update(r.decode(sim.query(r.tx, r.rx, r.cmd)))
        self.assertTrue(0 < m["soc_bms"] <= 100)
        self.assertTrue(250 < m["pack_v"] < 420)
        self.assertEqual(sum(1 for k in m if k[5:].isdigit()), 98)
        self.assertEqual(pids.decode_vin(sim.query(0x7E2, 0x7EA, "1A80")), SimulatedElm.VIN)

    def test_dtc(self):
        self.assertEqual(code_from_bytes(0x05, 0x62), "P0562")
        self.assertEqual(code_from_bytes(0xC1, 0x55), "U0155")
        self.assertEqual(parse_mode03([0x43, 2, 0x0A, 0x7E, 0x05, 0x62]), ["P0A7E", "P0562"])


if __name__ == "__main__":
    unittest.main()
