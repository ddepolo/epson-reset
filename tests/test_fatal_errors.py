import unittest

from epson_tool import fatal_errors as fe
from epson_tool import models


class FatalErrorTests(unittest.TestCase):
    def test_parse_code(self):
        for s in ("0x89", "89", "89h", "0X89", " 0089 "):
            self.assertEqual(fe.parse_code(s), 0x89)

    def test_table_depends_on_family(self):
        xp = fe.explain(0xE1, fe.table_for("XP-205"))
        l220 = fe.explain(0xE1, fe.table_for("L130"))
        self.assertIsNone(xp.label)
        self.assertEqual(l220.label, "CR PID excess load error")

    def test_xp201_history(self):
        # historial real del XP-201 probado
        t = fe.table_for(models.find_model("XP-201 204 208 Series")[0])
        lines = [fe.explain(c, t).line() for c in (0x89, 0x0A, 0x08, 0x00)]
        self.assertIn("Insufficient light", lines[0])
        self.assertIn("CR LOAD POSITION excess load", lines[1])
        self.assertIn("carro", lines[2])
        self.assertTrue(lines[3].startswith("0x00  Fatal error does not occur"))

    def test_l3110_uses_16bit_table(self):
        t = fe.table_for(models.find_model("L3110 Series")[0])
        self.assertEqual(fe.explain(0x21, t).code_str(), "0x0021")

    def test_unknown_model(self):
        self.assertIn("sin tabla", fe.explain(0x89, None).line())

    def test_every_label_has_hint(self):
        for t in fe.TABLES.values():
            for code, label in t.codes.items():
                if code and label not in ("Factor other than printer device error", "PWM duty error"):
                    self.assertTrue(fe.hint(label), f"{t.key} 0x{code:X} {label}")


if __name__ == "__main__":
    unittest.main()
