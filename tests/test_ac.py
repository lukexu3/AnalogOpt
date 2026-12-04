"""Synthetic AC fixtures and analytical references; not claimed as simulator output."""

import cmath
import math
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ac_analysis import extract_response, parse_ac_raw, parse_complex
from run_common_source_ac import build_variant, dc_comparison, supply_power
from run_smoke import ROOT


def points(frequencies, transfer, vin=1+0j):
    return [{"frequency_Hz": f, "values": {"v(g)": vin, "v(d)": vin * transfer(f)}} for f in frequencies]


class ACParsingTests(unittest.TestCase):
    def test_complex_formats_and_rejections(self):
        self.assertEqual(parse_complex(" ( -1.2e+1, +3e-2 ) "), complex(-12, .03))
        self.assertEqual(parse_complex("2,0"), 2+0j)
        for invalid in ("1", "1,2,3", "(1,2", "1,2)", "nan,0", "1,inf"):
            with self.assertRaises(ValueError):
                parse_complex(invalid)

    def test_ascii_utf16_and_reordered_voltage_columns(self):
        fixture = ("Title: synthetic fixture\nPlotname: AC Analysis\nFlags: complex forward log\n"
                   "No. Variables: 3\nNo. Points: 2\nVariables:\n"
                   "0 frequency frequency\n1 V(d) voltage\n2 V(g) voltage\n"
                   "Values:\n0 1,0\n -2,1\n (1, 1)\n1 10,0\n -1,0\n 1,0\n")
        temp = ROOT / ".tmp"
        temp.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp) as directory:
            path = Path(directory) / "fixture.raw"
            for encoding in ("utf-8", "utf-16"):
                path.write_text(fixture, encoding=encoding)
                parsed = parse_ac_raw(path)
                self.assertEqual(parsed[0]["values"]["v(d)"], complex(-2, 1))
                self.assertEqual(parsed[1]["frequency_Hz"], 10)
            invalids = (fixture.replace("1 10,0", "2 10,0"),
                        fixture.replace("1 10,0", "1 1,0"),
                        fixture.replace("1 10,0", "1 10,1"),
                        fixture.replace("0 1,0", "0 0,0"),
                        fixture.replace("-2,1", "nan,1"),
                        fixture.replace("No. Points: 2", "No. Points: 3"),
                        fixture.replace("2 V(g)", "2 V(d)"),
                        fixture.replace("Flags: complex", "Flags: real"),
                        fixture + "1,0\n")
            for invalid in invalids:
                path.write_text(invalid, encoding="utf-8")
                with self.assertRaises(ValueError):
                    parse_ac_raw(path)


class ResponseTests(unittest.TestCase):
    def test_complex_ratio_gain_and_phase(self):
        response = extract_response(points([1, 3, 10, 30], lambda f: -2+1j, vin=1+2j))
        row = response["samples"][0]
        self.assertAlmostEqual(row["gain_real"], -2)
        self.assertAlmostEqual(row["gain_imag"], 1)
        self.assertAlmostEqual(row["magnitude_V_per_V"], math.sqrt(5))
        self.assertAlmostEqual(row["phase_deg"], math.degrees(cmath.phase(-2+1j)))

    def test_exact_three_db_single_pole_cutoff(self):
        frequencies = [10**(i/80) for i in range(481)]
        response = extract_response(points(frequencies, lambda f: -2/(1+1j*f/1000)))
        expected = 1000 * math.sqrt(10**.3 * (1 + 1e-6) - 1)
        self.assertEqual(response["cutoff"]["status"], "found")
        self.assertLess(abs(response["cutoff"]["upper_3dB_Hz"]/expected-1), 2e-4)

    def test_flat_response_and_out_of_range_cutoff_are_unavailable(self):
        for transfer in (lambda f: -2+0j, lambda f: -2/(1+1j*f/1e9)):
            result = extract_response(points([1, 3, 10, 30], transfer))
            self.assertTrue(result["reference"]["valid"])
            self.assertIsNone(result["cutoff"]["upper_3dB_Hz"])
            self.assertEqual(result["cutoff"]["status"], "not_found_within_sweep")

    def test_first_crossing_is_not_replaced_by_later_recrossing(self):
        magnitudes = {1: 2, 3: 2, 10: 2, 30: 1, 100: 2, 300: .5}
        result = extract_response(points(list(magnitudes), lambda f: complex(-magnitudes[f], 0)))
        self.assertEqual(result["cutoff"]["bracket_Hz"], [10, 30])

    def test_bad_reference_and_zero_input(self):
        result = extract_response(points([1, 3, 10, 30], lambda f: -2/(1+1j*f)))
        self.assertFalse(result["reference"]["valid"])
        self.assertIsNone(result["cutoff"]["upper_3dB_Hz"])
        result = extract_response(points([1, 3, 4], lambda f: -2+0j))
        self.assertFalse(result["reference"]["valid"])
        with self.assertRaises(ValueError):
            extract_response(points([1, 3, 10], lambda f: 2+0j, vin=0j))

    def test_zero_output_is_json_safe_and_crossing_bracketed(self):
        result = extract_response(points([1, 3, 10, 30], lambda f: 2+0j if f <= 10 else 0j))
        self.assertIsNone(result["samples"][-1]["magnitude_dB"])
        self.assertEqual(result["cutoff"]["status"], "found")
        self.assertEqual(result["cutoff"]["bracket_Hz"], [10, 30])


class CircuitAndPowerTests(unittest.TestCase):
    def test_variant_preserves_dc_model_and_gate_bias(self):
        source = (ROOT / "circuits" / "common_source_op.cir").read_text()
        caps = {"cgs": 1e-12, "cgd": 2e-12, "cdb": 3e-12}
        op = build_variant(source, caps)
        ac = build_variant(source, caps, (80, 1, 1e10))
        self.assertIn("VGATE g 0 DC {VBIAS}\n", op)
        self.assertIn("VGATE g 0 DC {VBIAS} AC 1", ac)
        self.assertIn("C_cdb d s", ac)
        model = next(line for line in source.splitlines() if line.startswith(".model"))
        self.assertIn(model, ac)
        self.assertIn("M1 d g s s NMOS_GENERIC W={W} L={L}", ac)
        self.assertNotIn("C_cgs", build_variant(source, dict.fromkeys(caps, 0)))

    def test_actual_supply_current_sign_and_regression(self):
        values = {"v(supply)": 5, "i(vdd)": -.0005}
        self.assertEqual(supply_power(values)["supply_power_delivered_W"], .0025)
        self.assertLess(supply_power({"v(supply)": 5, "i(vdd)": .0005})["supply_power_delivered_W"], 0)
        comparison = dc_comparison({"VD_V": 4, "ID_A": .0005}, {"VD_V": 4, "ID_A": .001})
        self.assertTrue(comparison["VD_V"]["unchanged"])
        self.assertFalse(comparison["ID_A"]["unchanged"])

    def test_nonzero_capacitance_requires_metadata_before_launch(self):
        completed = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "run_common_source_ac.py"),
                                    "--cgd", "1e-12"], capture_output=True)
        self.assertEqual(completed.returncode, 2)
        self.assertIn(b"--capacitance-note", completed.stderr)


if __name__ == "__main__":
    unittest.main()
