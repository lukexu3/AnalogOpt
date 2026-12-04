"""Offline failure handling / child environment tests. No real process may start."""

import configparser
import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from benchmark import missing_row, observation
from run_common_source_ac import launch
from run_part3b_live_smoke import FIELDS, review_record
from run_smoke import ROOT


class SmokeValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / ".tmp")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.guard = patch("subprocess.Popen", side_effect=AssertionError("Offline only"))
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def record(self, status="simulation_failed"):
        row = missing_row({"id": "candidate_000", "RD_ohm": 2000, "VBIAS_V": 2.0}, status, "original LTspice failure")
        row.update(dict.fromkeys(FIELDS), gain_phase_deg=None)
        return {"row": row, "observation": observation(row)}

    def old(self):
        return {"id": "candidate_020", "status": "valid", "gain_phase_deg": 180.0}

    def test_simulator_failure_never_compares_or_reads_raw(self):
        record = self.record()
        before = copy.deepcopy(record)
        with patch("run_part3b_live_smoke.compare", side_effect=AssertionError("No math on failed simulation")), \
             patch("run_part3b_live_smoke.raw_check", side_effect=AssertionError("No missing RAW reads")):
            result = review_record(self.root, record, self.old(), "saturation", True)
        self.assertEqual(result["simulation_failure"], "original LTspice failure")
        self.assertIsNone(result["verification_error"])
        self.assertEqual(result["comparisons"], {})
        self.assertEqual(record, before)
        self.assertTrue(all(v is None for v in record["observation"]["values"].values()))
        self.assertFalse(any(record["observation"]["mask"].values()))
        json.dumps(result, allow_nan=False)

    def test_ac_failure_keeps_available_dc_power(self):
        record = self.record()
        record["row"].update(dc_validated=True, power_W=.0027)
        record["observation"] = observation(record["row"])
        result = review_record(self.root, record, self.old(), "saturation", True)
        self.assertTrue(result["observation"]["mask"]["power_W"])
        self.assertIsNone(result["row"]["bandwidth_Hz"])
        self.assertEqual(result["simulation_failure"], "original LTspice failure")

    def test_measurement_failure_is_separate_verification_error(self):
        result = review_record(self.root, self.record("measurement_failed"), self.old(), "saturation", True)
        self.assertIsNone(result["simulation_failure"])
        self.assertEqual(result["verification_error"], "original LTspice failure")

    def test_missing_raw_is_reported_without_parser_call(self):
        with patch("run_part3b_live_smoke.raw_check", side_effect=AssertionError("Must not read")):
            result = review_record(self.root, self.record("valid"), self.old(), "saturation", True)
        self.assertIn("RAW evidence unavailable", result["verification_error"])
        self.assertEqual(result["phase_comparison_status"], "unavailable")

    def test_absent_historical_phase_has_no_typeerror(self):
        old = self.old()
        old["gain_phase_deg"] = None
        record = self.record("valid")
        record["row"]["gain_phase_deg"] = 180.0
        result = review_record(self.root, record, old, "saturation", True)
        self.assertEqual(result["phase_comparison_status"], "unavailable")
        self.assertNotIn("TypeError", result["verification_error"])

    def prepare_raw_names(self):
        for stage in ("op", "ac"):
            folder = self.root / "candidate_000" / stage
            folder.mkdir(parents=True)
            (folder / "circuit.raw").write_text("SYNTHETIC NAME ONLY", encoding="utf-8")

    def test_missing_bandwidth_remains_null_and_masked(self):
        self.prepare_raw_names()
        record = self.record("valid")
        record["row"].update(gain_magnitude_V_per_V=.11, power_W=.00011,
                             bandwidth_status="not_found_within_sweep", gain_phase_deg=180.)
        record["observation"] = observation(record["row"])
        old = dict(record["row"], id="candidate_002")
        with patch("run_part3b_live_smoke.raw_check", return_value={"matches": True}):
            result = review_record(self.root, record, old, "saturation", True)
        self.assertTrue(result["matches"])
        self.assertIsNone(result["row"]["bandwidth_Hz"])
        self.assertFalse(result["observation"]["mask"]["bandwidth_Hz"])

    def test_raw_verification_error_is_preserved_separately(self):
        self.prepare_raw_names()
        with patch("run_part3b_live_smoke.raw_check", side_effect=ValueError("Injected parser error")):
            result = review_record(self.root, self.record("valid"), self.old(), "saturation", True)
        self.assertIsNone(result["simulation_failure"])
        self.assertIn("Injected parser error", result["verification_error"])

    def fake_process(self, command, **kwargs):
        folder = kwargs["cwd"]
        for suffix in ("raw", "log"):
            (folder / ("circuit." + suffix)).write_text("SYNTHETIC ONLY", encoding="utf-8")
        process = MagicMock()
        process.__enter__.return_value = process
        process.poll.return_value = 0
        process.wait.return_value = 0
        return process

    def test_localappdata_changes_child_only(self):
        local = self.root / "actual_local"
        (local / "LTspice/lib").mkdir(parents=True)
        parent = os.environ.copy()
        with patch("subprocess.Popen", side_effect=self.fake_process) as popen:
            launch("synthetic.exe", self.root / "run", "synthetic", 1, configparser.ConfigParser(), local_appdata=local)
        child = popen.call_args.kwargs["env"]
        self.assertEqual(child["LOCALAPPDATA"], str(local.resolve()))
        expected = dict(parent, LOCALAPPDATA=str(local.resolve()), TEMP=str(self.root / "run/temp"), TMP=str(self.root / "run/temp"))
        self.assertEqual(child, expected)
        self.assertEqual(dict(os.environ), parent)
        metadata = json.loads((self.root / "run/execution.json").read_text())
        self.assertEqual(metadata["environment_adjustment"]["LOCALAPPDATA_child"], str(local.resolve()))

    def test_default_launch_environment_unchanged(self):
        with patch("subprocess.Popen", side_effect=self.fake_process) as popen:
            launch("synthetic.exe", self.root / "run", "synthetic", 1, configparser.ConfigParser())
        self.assertEqual(popen.call_args.kwargs["env"].get("LOCALAPPDATA"), os.environ.get("LOCALAPPDATA"))
        metadata = json.loads((self.root / "run/execution.json").read_text())
        self.assertNotIn("environment_adjustment", metadata)

    def test_invalid_library_path_fails_before_process_start(self):
        with patch("subprocess.Popen") as popen:
            with self.assertRaisesRegex(ValueError, "existing LTspice/lib"):
                launch("synthetic.exe", self.root / "run", "synthetic", 1, configparser.ConfigParser(),
                       local_appdata=self.root / "missing")
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
