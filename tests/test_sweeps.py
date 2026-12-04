"""Phase 2A offline tests; all mocked measurements here are synthetic fixtures."""

import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from run_common_source import ROOT, circuit_parameters
from run_sweeps import execute_sweeps, measure_point, parameterize
from sweep_plots import make_plot, write_plots


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.source = (ROOT / "circuits/common_source_op.cir").read_text()
        self.parameters = circuit_parameters(ROOT / "circuits/common_source_op.cir")
        self.temp = tempfile.TemporaryDirectory(prefix="public_synthetic_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.caps = dict.fromkeys(("cgs", "cgd", "cdb"), 0)

    def test_substitution_changes_only_selected_parameter_declarations(self):
        modified = parameterize(self.source, {"RD": 4000, "VBIAS": 2.5})
        self.assertIn("RD=4000", modified)
        self.assertIn("VBIAS=2.5", modified)
        self.assertEqual(parameterize(modified, {"RD": 2000, "VBIAS": 2}), self.source)
        for override in ({"KP": .1}, {"RD": 0}, {"RD": -1}, {"VBIAS": -1}, {"VBIAS": float('nan')}):
            with self.assertRaises(ValueError):
                parameterize(self.source, override)
        with self.assertRaises(ValueError):
            parameterize(self.source.replace("RD=2000", "RD={other}"), {"RD": 1000})

    def test_independent_sweep_execution_and_csv(self):
        received = []
        def evaluator(directory, source, params):
            received.append(params)
            return {"RD_ohm": params["RD"], "VBIAS_V": params["VBIAS"], "status": "valid", "reason": ""}
        rows = execute_sweeps(self.source, self.parameters, [1000, 2000], [1.5, 2.0], self.root, evaluator)
        self.assertEqual(len(received), 4)
        self.assertEqual([p["VBIAS"] for p in received[:2]], [2, 2])
        self.assertEqual([p["RD"] for p in received[2:]], [2000, 2000])
        for name in ("rd_sweep.csv", "vbias_sweep.csv"):
            with (self.root / name).open(newline="") as handle:
                self.assertEqual(len(list(csv.DictReader(handle))), 2)
        self.assertEqual(rows[2]["sweep_variable"], "VBIAS")

    def fixture_values(self):
        current = .0005 * 1.1 / 1.02
        return {"v(d)": 5-2000*current, "v(g)": 2.0, "v(s)": 0.0, "v(supply)": 5.0,
                "id(m1)": current, "i(vdd)": -current}

    def fixture_response(self):
        from ac_analysis import extract_response
        values = self.fixture_values()
        gm = .001 * (1 + .02 * values["v(d)"])
        gain = -gm / .00051
        points = [{"frequency_Hz": f, "values": {"v(g)": 1+0j, "v(d)": complex(gain, 0)}} for f in (1, 3, 10, 30)]
        return points

    def measure_mock(self, name, values=None, executor=None, response_error=None):
        executor = executor or (lambda exe, directory, text, timeout, original: directory / "fixture.raw")
        with patch('run_sweeps.parse_op_raw', return_value=values or self.fixture_values()), \
             patch('run_sweeps.parse_ac_raw', side_effect=response_error, return_value=self.fixture_response()):
            return measure_point(self.root / name, self.source, self.parameters, self.caps, (80, 1, 1e10),
                                 "fixture.exe", None, 1, executor)

    def test_valid_result_parsing_and_unavailable_bandwidth(self):
        row = self.measure_mock("valid")
        self.assertEqual(row["status"], "valid")
        self.assertLess(row["gain_real_V_per_V"], 0)
        self.assertGreater(row["power_W"], 0)
        self.assertIsNone(row["bandwidth_Hz"])
        self.assertEqual(row["bandwidth_status"], "not_found_within_sweep")
        stored = json.loads((self.root / 'valid/result.json').read_text())
        self.assertTrue(stored['dc']['verified'])

    def test_failures_are_recorded_not_accepted(self):
        def fail(*args):
            raise RuntimeError("synthetic simulator failure")
        row = self.measure_mock("simulation_error", executor=fail)
        self.assertEqual(row["status"], "simulation_failed")
        self.assertIn("synthetic simulator failure", row["reason"])
        row = self.measure_mock("parse_error", response_error=ValueError("synthetic truncated raw"))
        self.assertEqual(row["status"], "measurement_failed")
        self.assertIn("truncated", row["reason"])

    def test_triode_is_flagged_even_when_ac_is_parseable(self):
        values = self.fixture_values()
        values.update({"v(d)": .5, "id(m1)": .00225, "i(vdd)": -.00225})
        row = self.measure_mock("triode", values=values)
        self.assertEqual(row["status"], "invalid_region")
        self.assertEqual(row["region"], "triode")
        self.assertIsNotNone(row["gain_real_V_per_V"])
        self.assertIn("Outside intended", row["reason"])

    def test_all_six_svg_files_and_missing_data_semantics(self):
        rows = []
        for variable in ("RD", "VBIAS"):
            row = self.measure_mock(variable)
            row["sweep_variable"] = variable
            rows.append(row)
        files = write_plots(self.root, rows, "Synthetic plotting test & fixture")
        self.assertEqual(len(files), 6)
        for name in files:
            ET.parse(self.root / name)
        svg = (self.root / "bandwidth_vs_rd.svg").read_text()
        self.assertIn("No measured cutoff available", svg)
        self.assertIn("NOT a zero value", svg)
        rows[0]["status"] = "invalid_region"
        svg = make_plot(rows[:1], "RD", "gain_real_V_per_V", "Gain", 1, "fixture")
        self.assertIn('stroke="#b3261e"', svg)




class ExplicitSweepBaselineTests(unittest.TestCase):
    def test_missing_baseline_never_reads_simulator_settings(self):
        import run_sweeps as target
        from types import SimpleNamespace
        with patch.object(target, "find_ltspice", side_effect=AssertionError("No discovery")), patch.object(target, "startup_settings", side_effect=AssertionError("No settings")):
            with self.assertRaisesRegex(ValueError, "--baseline-result"):
                target.run(SimpleNamespace(baseline_result=None))

if __name__ == "__main__":
    unittest.main()
