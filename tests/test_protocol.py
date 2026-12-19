"""Pruebas en seco con una impresora simulada que habla D4 como dice d4lib.c."""
import struct
import unittest

from epson_tool.d4 import ENTER_D4, packet
from epson_tool.epson import (EpsonCtrl, eeprom_read_cmd, job_head_cleaning, job_nozzle_check,
                              parse_status)
from epson_tool import models

CTRL = 0x02


class FakePrinter:
    def __init__(self, eeprom=None, read_key=(151, 7)):
        self.rx = bytearray()          # lo que la "impresora" manda al host
        self.inbuf = bytearray()
        self.eeprom = eeprom or {}
        self.read_key = read_key
        self.d4 = False
        self.log = []
        self.drop = set()        # direcciones cuya PRIMERA respuesta se pierde
        self.defer = set()       # direcciones cuya respuesta llega antes que la del próximo Credit
        self.deferred = []
        self.enters = 0

    # interfaz Transport
    def write(self, data, timeout=5.0):
        self.log.append(bytes(data))
        if data == ENTER_D4:
            self.d4 = True
            self.enters += 1
            self.rx += b"\x00\x00\x00\x08\x01\x00\xc5\x00"
            return
        self.inbuf += data
        while len(self.inbuf) >= 6:
            ln = (self.inbuf[2] << 8) | self.inbuf[3]
            if len(self.inbuf) < ln:
                break
            pkt, self.inbuf = bytes(self.inbuf[:ln]), self.inbuf[ln:]
            self.handle(pkt)

    def read(self, n, timeout=3.0):
        out = bytes(self.rx[:n]); del self.rx[:n]; return out

    def drain(self, timeout=0.3):
        out = bytes(self.rx); self.rx.clear(); return out

    def reply0(self, body):
        self.rx += packet(0, 0, body, credit=1)

    def handle(self, pkt):
        psid, body = pkt[0], pkt[6:]
        if psid == 0:
            c = body[0]
            if c == 0x00: self.reply0(b"\x80\x00\x10")
            elif c == 0x09: self.reply0(b"\x89\x00" + bytes([CTRL]) + body[1:])
            elif c == 0x01: self.reply0(bytes([0x81, 0, CTRL, CTRL, 0x02, 0x00, 0x02, 0x00, 0, 0]))
            elif c == 0x02: self.reply0(bytes([0x82, 0, CTRL, CTRL]))
            elif c == 0x03:
                for d in self.deferred:  # respuesta de datos ANTES que la del Credit (caso gutenprint)
                    self.rx += d
                self.deferred.clear()
                self.reply0(bytes([0x83, 0, CTRL, CTRL]))
            elif c == 0x04: self.reply0(bytes([0x84, 0, CTRL, CTRL, 0x00, 0x01]))
            elif c == 0x08: self.reply0(b"\x88\x00")
            return
        name, ln = body[:2], struct.unpack("<H", body[2:4])[0]
        args = body[4:4 + ln]
        if name == b"di":
            r = b"@EJL ID\r\nMFG:EPSON;CMD:ESCPL2,BDC,D4;MDL:L3150 Series;\r\n\x0c"
        elif name == b"st":
            items = bytes([0x01, 1, 0x04, 0x02, 1, 0x10, 0x0f, 13, 3, 1, 0, 80, 3, 1, 55, 4, 2, 40, 5, 3, 22])
            r = b"@BDC ST2\r\n" + struct.pack("<H", len(items)) + items
        elif name == b"||":
            if tuple(args[:2]) != self.read_key:
                r = b"||:42:NA;\x0c"
            elif args[2] == 0x42:  # escritura
                key = bytes(b - 1 for b in args[8:])
                if key != b"Wakatobi":
                    r = b"||:42:NA;\x0c"
                else:
                    self.eeprom[args[5] | (args[6] << 8)] = args[7]
                    r = b"||:42:OK;\x0c"
            else:
                addr = args[5] | (args[6] << 8)
                r = b"@BDC PS\r\nEE:%04X%02X;\x0c" % (addr, self.eeprom.get(addr, 0))
                if addr in self.drop:
                    self.drop.discard(addr)
                    return
                if addr in self.defer:
                    self.defer.discard(addr)
                    self.deferred.append(packet(CTRL, CTRL, r, credit=1))
                    return
        else:
            r = name + b":NA;\x0c"
        self.rx += packet(CTRL, CTRL, r, credit=1)


class TestProtocol(unittest.TestCase):
    def test_eeprom_read_bytes(self):
        self.assertEqual(eeprom_read_cmd((151, 7), 0x0130).hex(" "),
                         "7c 7c 07 00 97 07 41 be a0 30 01")

    def test_session_and_eeprom(self):
        fp = FakePrinter(eeprom={48: 0x34, 49: 0x12, 47: 0x00})
        with EpsonCtrl(fp) as e:
            self.assertIn("L3150", e.device_id())
            vals = e.eeprom_read_many((151, 7), [48, 49, 47])
        self.assertEqual(models.waste_value(vals, [48, 49, 47]), 0x1234)
        # Init, GetSocketID, OpenChannel en ese orden
        self.assertEqual(fp.log[1], bytes.fromhex("00 00 00 08 01 00 00 10"))
        self.assertEqual(fp.log[2][6:], b"\x09EPSON-CTRL")
        self.assertEqual(fp.log[3], bytes.fromhex("00 00 00 11 01 00 01 02 02 02 00 02 00 00 00 00 00"))

    def test_wrong_key(self):
        fp = FakePrinter()
        with EpsonCtrl(fp) as e:
            with self.assertRaises(PermissionError):
                e.eeprom_read((1, 2), 48)

    def test_status(self):
        fp = FakePrinter()
        with EpsonCtrl(fp) as e:
            st = e.status()
        self.assertEqual(st.state, "Lista")
        self.assertIn("waste", st.error)
        self.assertEqual(st.inks, [("Negro", 80), ("Cian", 55), ("Magenta", 40), ("Amarillo", 22)])

    def test_jobs(self):
        self.assertIn(b"REMOTE1CH\x02\x00\x00\x00\x1b\x00\x00\x00", job_head_cleaning())
        self.assertIn(b"VI\x02\x00\x00\x00NC\x02\x00\x00\x10NC\x02\x00\x00\x00", job_nozzle_check())

    def test_eeprom_write(self):
        fp = FakePrinter(eeprom={24: 0x0A}, read_key=(25, 7))
        with EpsonCtrl(fp) as e:
            e.eeprom_write((25, 7), b"Wakatobi", 24, 0)
            self.assertEqual(fp.eeprom[24], 0)
            with self.assertRaises(PermissionError):
                e.eeprom_write((25, 7), b"Otraclav", 24, 5)
        self.assertEqual(fp.eeprom[24], 0)

    def test_lost_reply_reconnects(self):
        """Una respuesta perdida no aborta: se rearma la sesión D4 y se reintenta."""
        fp = FakePrinter(eeprom={48: 0x34, 49: 0x12})
        fp.drop = {49}
        with EpsonCtrl(fp) as e:
            vals = e.eeprom_read_many((151, 7), [48, 49])
            self.assertEqual(e.reconnects, 1)
        self.assertEqual(vals, {48: 0x34, 49: 0x12})
        self.assertEqual(fp.enters, 2)

    def test_reply_before_credit_reply(self):
        """La respuesta de datos que llega antes que la del Credit no se pierde."""
        fp = FakePrinter(eeprom={48: 0x34})
        fp.defer = {48}
        with EpsonCtrl(fp) as e:
            self.assertEqual(e.eeprom_read((151, 7), 48), 0x34)
            self.assertEqual(e.reconnects, 0)

    def test_find_model(self):
        self.assertEqual(models.find_model("L3150 Series")[0], "L3150")
        self.assertEqual(models.find_model("XP-207")[0], "XP-205")
        self.assertEqual(models.find_model("XP-201 204 208 Series")[0], "XP-205")
        self.assertEqual(models.find_model("ET-2810 Series")[0], "ET-2812")
        self.assertEqual(models.find_model("L4150 Series")[0], "L4160")
        self.assertIsNone(models.find_model("Impresora X1"))

    def test_imported_db_matches_verified(self):
        m = models.MODELS["XP-205"]
        self.assertEqual(m["read_key"], (25, 7))
        self.assertEqual(m["write_key"], b"Wakatobi")
        self.assertEqual(m["waste_reset"][24], 0)
        self.assertEqual(m["waste_reset"][46], 94)


if __name__ == "__main__":
    unittest.main()
