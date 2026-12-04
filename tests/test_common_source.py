"""Offline checks; fixture values are not LTspice simulation results."""

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_common_source import ROOT, circuit_parameters, evaluate, parse_op_raw


class OperatingPointTests(unittest.TestCase):
    def setUp(self):
        self.parameters = circuit_parameters(ROOT / "circuits" / "common_source_op.cir")

    def fixture(self, drain_voltage):
        return {"v(supply)": 5.0, "v(d)": drain_voltage, "v(g)": 2.0,
                "v(s)": 0.0, "id(m1)": (5 - drain_voltage) / 2000}

    def test_consistent_saturation_point(self):
        # Algebraic Level-1 reference with channel-length modulation.
        current = 0.0005 * 1.1 / 1.02
        result = evaluate(self.fixture(5 - 2000 * current), self.parameters)
        self.assertTrue(result["verified"])
        self.assertEqual(result["region"]["classification"], "saturation")

    def test_triode_and_cutoff_are_not_accepted(self):
        result = evaluate(self.fixture(0.5), self.parameters)
        self.assertEqual(result["region"]["classification"], "triode")
        self.assertFalse(result["verified"])
        values = self.fixture(5)
        values["v(g)"] = 0.5
        result = evaluate(values, self.parameters)
        self.assertEqual(result["region"]["classification"], "cutoff")
        self.assertFalse(result["verified"])

    def test_saturation_alone_does_not_pass_kcl(self):
        values = self.fixture(4)
        values["id(m1)"] = 0.01
        result = evaluate(values, self.parameters)
        self.assertEqual(result["region"]["classification"], "saturation")
        self.assertFalse(result["checks"]["load_kcl"])
        self.assertFalse(result["verified"])

    def test_ascii_and_utf16_raw_and_invalid_blocks(self):
        fixture = ("Title: offline test fixture\nPlotname: Operating Point\nFlags: real\n"
                   "No. Variables: 2\nNo. Points: 1\nVariables:\n"
                   "\t0\tV(d)\tvoltage\n\t1\tId(M1)\tdevice_current\n"
                   "Values:\n0\t4\n\t0.0005\n")
        temp_root = ROOT / ".tmp"
        temp_root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_root) as directory:
            path = Path(directory) / "fixture.raw"
            for encoding in ("utf-8", "utf-16"):
                path.write_text(fixture, encoding=encoding)
                self.assertEqual(parse_op_raw(path), {"v(d)": 4.0, "id(m1)": 0.0005})
            for invalid in (fixture.replace("Points: 1", "Points: 2"),
                            fixture.replace("0.0005", "nan"),
                            fixture.replace("\t0.0005\n", "")):
                path.write_text(invalid, encoding="utf-8")
                with self.assertRaises(ValueError):
                    parse_op_raw(path)


if __name__ == "__main__":
    unittest.main()
