"""CLI acceptance with synthetic executors only; real process creation is forbidden."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import run_random_search as cli
from benchmark import replay
from run_smoke import ROOT
from test_benchmark import FixtureEvaluator


class LiveCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="synthetic_cli_", dir=ROOT / "outputs")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.guard = patch("subprocess.Popen", side_effect=AssertionError("No real processes in offline CLI tests"))
        self.guard.start()
        self.addCleanup(self.guard.stop)

    def args(self, name="run"):
        return ["--execute", "--seed", "0", "--count", "2", "--max-launches", "4",
                "--ltspice", "synthetic.exe", "--output", str(self.base / name),
                "--confirm-live", "RUN-LTSPICE"]

    def change(self, args, key, value):
        args = list(args)
        args[args.index(key) + 1] = str(value)
        return args

    def invoke(self, args, evaluator=None):
        with patch.object(cli, "find_ltspice", return_value=Path("synthetic.exe")), \
             patch.object(cli, "startup_settings", return_value=object()), \
             patch.object(cli, "SpiceEvaluator", return_value=evaluator or FixtureEvaluator()), \
             patch.dict(os.environ, {"LOCALAPPDATA": "C:/synthetic-native-local"}), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.main(args)

    def rejected(self, args):
        with patch.object(cli, "startup_settings") as startup, patch.object(cli, "run_random") as run, \
             contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as error:
                cli.main(args)
            self.assertEqual(error.exception.code, 2)
        startup.assert_not_called()
        run.assert_not_called()
        self.assertFalse((self.base / "run").exists())

    def test_default_plan_cannot_launch_or_read_external_settings(self):
        with patch.object(cli, "startup_settings") as startup, patch.object(cli, "run_random") as run, \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main([]), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "plan_only_not_simulated")
        self.assertEqual(len(result["runs"]), 10)
        startup.assert_not_called()
        run.assert_not_called()

    def test_each_live_required_option_is_mandatory(self):
        for key in ("--seed", "--count", "--max-launches", "--ltspice", "--output", "--confirm-live"):
            with self.subTest(key=key):
                args = self.args()
                index = args.index(key)
                del args[index:index + 2]
                self.rejected(args)

    def test_confirmation_is_exact_and_has_no_implicit_yes(self):
        self.rejected(self.change(self.args(), "--confirm-live", "yes"))

    def test_live_options_without_execute_are_rejected(self):
        self.rejected(self.args()[1:])

    def test_replay_and_live_are_mutually_exclusive(self):
        self.rejected(self.args() + ["--replay", str(self.base)])

    def test_plan_multiseed_cannot_become_live_batch(self):
        self.rejected(self.args() + ["--seeds", "0", "1"])

    def test_invalid_budget_seed_and_timeout_boundaries(self):
        for key, value in (("--seed", -1), ("--count", 0), ("--count", 65),
                           ("--max-launches", 0), ("--max-launches", 5)):
            with self.subTest(key=key, value=value):
                self.rejected(self.change(self.args(), key, value))
        for value in ("0", "nan", "inf", "-1"):
            self.rejected(self.args() + ["--timeout", value])

    def test_existing_directory_is_not_overwritten(self):
        sentinel = self.base / "keep.txt"
        sentinel.write_text("existing evidence", encoding="utf-8")
        self.rejected(self.change(self.args(), "--output", self.base))
        self.assertEqual(sentinel.read_text(), "existing evidence")

    def test_output_outside_outputs_or_missing_parent_is_rejected(self):
        for path in (ROOT / "outputs", ROOT / "scripts/new_run", ROOT.parent / "external_run", self.base / "missing/run"):
            self.rejected(self.change(self.args(), "--output", path))

    def test_sandbox_rejection_before_settings_or_simulator(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": r"C:\Packages\sandbox.test\AC"}), \
             patch.object(cli, "startup_settings") as startup, patch.object(cli, "run_random") as run, \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(self.args()), 1)
        startup.assert_not_called()
        run.assert_not_called()
        self.assertFalse((self.base / "run").exists())

    def test_preflight_failure_creates_no_experiment(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": "C:/native"}), \
             patch.object(cli, "find_ltspice", side_effect=FileNotFoundError("fixture missing executable")), \
             patch.object(cli, "run_random") as run, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(self.args()), 1)
        run.assert_not_called()
        self.assertFalse((self.base / "run").exists())

    def test_complete_fixture_run_uses_existing_pipeline_and_separate_counts(self):
        self.assertEqual(self.invoke(self.args()), 0)
        root = self.base / "run"
        summary = json.loads((root / "summary.json").read_text())
        context = json.loads((root / "cli_execution.json").read_text())
        self.assertEqual(summary["candidate_evaluations"], 2)
        self.assertEqual(summary["budget"]["reserved_attempts"], 4)
        self.assertEqual(summary["budget"]["actual_spice_process_launches"], 0)
        self.assertEqual(context["evidence_kind"], "synthetic_fixture")
        self.assertEqual(context["launch_limit"], 4)
        self.assertTrue(replay(root)["matches_saved"])

    def test_failed_simulation_returns_nonzero_and_stops_without_replacement(self):
        self.assertEqual(self.invoke(self.args(), FixtureEvaluator("simulation_failed")), 1)
        root = self.base / "run"
        summary = json.loads((root / "summary.json").read_text())
        self.assertEqual(summary["candidate_evaluations"], 1)
        self.assertEqual(summary["budget"]["reserved_attempts"], 1)
        self.assertFalse(summary["completed"])
        self.assertTrue((root / "candidate_000/op/execution.json").exists())

    def test_launch_cap_exhaustion_is_nonzero_and_does_not_overrun(self):
        self.assertEqual(self.invoke(self.change(self.args(), "--max-launches", 1)), 1)
        summary = json.loads((self.base / "run/summary.json").read_text())
        self.assertEqual(summary["budget"]["reserved_attempts"], 1)
        self.assertEqual(summary["candidate_evaluations"], 1)
        self.assertEqual(summary["counts"], {"budget_exhausted": 1})

    def test_missing_bandwidth_is_preserved_and_not_an_execution_failure(self):
        self.assertEqual(self.invoke(self.args(), FixtureEvaluator("missing")), 0)
        root = self.base / "run"
        result = json.loads((root / "evaluations.json").read_text())
        for record in result["records"]:
            self.assertIsNone(record["row"]["bandwidth_Hz"])
            self.assertFalse(record["observation"]["mask"]["bandwidth_Hz"])
            self.assertFalse(record["row"]["optimization_feasible"])
        self.assertEqual(json.loads((root / "metrics_input.json").read_text())["pareto_ids"], [])

    def test_invalid_regions_skip_ac_but_count_every_candidate(self):
        for region in ("cutoff", "triode"):
            self.assertEqual(self.invoke(self.args(region), FixtureEvaluator(region)), 0)
            summary = json.loads((self.base / region / "summary.json").read_text())
            self.assertEqual(summary["candidate_evaluations"], 2)
            self.assertEqual(summary["budget"]["by_analysis_reserved"], {"dc": 2})

    def test_same_seed_reproduces_proposals_masks_and_front_not_timing(self):
        for name in ("a", "b"):
            self.assertEqual(self.invoke(self.args(name)), 0)
        def measurements(name):
            return [(r["submitted_parameters"], r["row"], r["observation"])
                    for r in json.loads((self.base / name / "evaluations.json").read_text())["records"]]
        self.assertEqual(measurements("a"), measurements("b"))
        self.assertEqual((self.base / "a/metrics_input.json").read_bytes(), (self.base / "b/metrics_input.json").read_bytes())
        with contextlib.redirect_stdout(io.StringIO()), patch.object(cli, "startup_settings") as startup:
            self.assertEqual(cli.main(["--replay", str(self.base / "a")]), 0)
        startup.assert_not_called()

    def test_interruption_returns_130_without_retry(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": "C:/native"}), \
             patch.object(cli, "find_ltspice", return_value=Path("fixture.exe")), \
             patch.object(cli, "startup_settings", return_value=object()), \
             patch.object(cli, "SpiceEvaluator"), patch.object(cli, "run_random", side_effect=KeyboardInterrupt) as run, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(self.args()), 130)
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
