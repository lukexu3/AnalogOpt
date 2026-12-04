"""Part 3B OFFLINE synthetic tests. No fixture is a measured circuit result."""

import json
import math
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from benchmark import Experiment, LaunchLedger, SpiceEvaluator, metric_input, observation, replay, run_random
from random_search import BOUNDS, RandomSearch, candidate_key, validate_parameters
from run_optimization import BudgetExceeded, write_json
from run_random_search import main, plan
from run_smoke import ROOT


class FixtureEvaluator:
    evidence_kind = "synthetic_fixture"

    def __init__(self, outcome="valid", missing_metadata=False):
        self.outcome, self.missing_metadata = outcome, missing_metadata
        self.calls = []

    def executor(self, exe, directory, text, timeout, original):
        self.calls.append(directory.name)
        directory.mkdir()
        (directory / "circuit.raw").write_text("SYNTHETIC FIXTURE; not LTspice output", encoding="utf-8")
        if not self.missing_metadata:
            write_json(directory / "execution.json", {"return_code": 1 if self.outcome == "simulation_failed" else 0,
                                                      "failure": None})
        if self.outcome == "simulation_failed":
            raise RuntimeError("Injected synthetic simulator failure")
        return directory / "circuit.raw"

    def evaluate(self, candidate, budget, root):
        folder = root / candidate["id"]
        folder.mkdir()
        try:
            _, attempt = budget.execute("candidate", candidate["id"], "dc", "fixture", folder / "op", "", 1, None)
            if attempt["state"] != "completed":
                raise RuntimeError("Synthetic metadata failure")
            if self.outcome not in ("triode", "cutoff"):
                budget.execute("candidate", candidate["id"], "ac", "fixture", folder / "ac", "", 1, None)
        except RuntimeError as error:
            return {**candidate, "status": "budget_exhausted" if isinstance(error, BudgetExceeded) else "simulation_failed",
                    "reason": str(error)}
        rejected = self.outcome in ("triode", "cutoff")
        return {**candidate, "status": "invalid_region" if rejected else "valid", "reason": "synthetic fixture",
                "region": self.outcome if rejected else "saturation", "dc_validated": not rejected,
                "ac_validated": not rejected, "diagnostic_only": False,
                "bandwidth_status": "not_measured_dc_rejected" if rejected else
                                    "not_found_within_sweep" if self.outcome == "missing" else "found",
                "gain_magnitude_V_per_V": None if rejected else candidate["RD_ohm"] / 2000,
                "bandwidth_Hz": None if rejected or self.outcome == "missing" else 1e8 / candidate["RD_ohm"],
                "power_W": .003}


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / ".tmp")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.addCleanup(patch.stopall)
        patch("subprocess.Popen", side_effect=AssertionError("Offline tests must never launch a process")).start()

    def experiment(self, evaluator=None, limit=4, maximum=None, name="run"):
        return Experiment(self.base / name, evaluator or FixtureEvaluator(), limit, maximum)

    def row(self, rd=2000, bias=2):
        return {"RD_ohm": rd, "VBIAS_V": bias}

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_seed_prefix_reproducibility_without_global_rng_mutation(self):
        random.seed(71)
        before = random.getstate()
        a, b = RandomSearch(9), RandomSearch(9)
        long = [a.propose() for _ in range(64)]
        self.assertEqual(long[:20], [b.propose() for _ in range(20)])
        self.assertNotEqual(long[0], RandomSearch(10).propose())
        self.assertEqual(before, random.getstate())
        self.assertEqual(a.state()["proposals"], 64)

    def test_continuous_bounds_and_no_forced_grid_or_baseline(self):
        policy = RandomSearch(0)
        points = [policy.propose() for _ in range(64)]
        for point in points:
            self.assertEqual(validate_parameters(point), point)
        self.assertNotEqual(points[0], self.row())
        self.assertTrue(any(p["RD_ohm"] != round(p["RD_ohm"]) for p in points))

    def test_parameter_and_seed_validation(self):
        for point in (self.row(499), self.row(10001), self.row(bias=.79), self.row(bias=3.01),
                      self.row(float("nan")), self.row(True), {"RD_ohm": 500}):
            with self.assertRaises(ValueError):
                validate_parameters(point)
        for seed in (-1, True, 1.2):
            with self.assertRaises(ValueError):
                RandomSearch(seed)
        self.assertEqual(candidate_key(self.row(2000)), candidate_key(self.row(2000.0)))

    def test_submission_reservation_precedes_executor(self):
        class Inspect(FixtureEvaluator):
            def evaluate(inner, candidate, budget, root):
                records = self.read(root / "evaluations.json")["records"]
                self.assertEqual(records[-1]["row"]["status"], "pending")
                self.assertEqual(len(records), 1)
                return super().evaluate(candidate, budget, root)
        run = self.experiment(Inspect())
        self.assertEqual(run.manifest["method"], "candidate_evaluation")
        run.submit(self.row())

    def test_valid_evaluation_has_mask_and_separate_fixture_counts(self):
        run = self.experiment()
        record = run.submit(self.row())
        self.assertTrue(record["row"]["optimization_feasible"])
        self.assertTrue(all(record["observation"]["mask"].values()))
        totals = run.budget.totals()
        self.assertEqual(totals["reserved_attempts"], 2)
        self.assertEqual(totals["actual_spice_process_launches"], 0)
        self.assertEqual(totals["synthetic_executor_calls"], 2)
        self.assertGreaterEqual(record["elapsed_seconds"], 0)

    def test_duplicate_is_charged_without_spice_or_cached_objectives(self):
        run = self.experiment()
        run.submit(self.row())
        record = run.submit(self.row(2000.0))
        self.assertEqual(len(run.records), 2)
        self.assertEqual(record["duplicate_of"], "candidate_000")
        self.assertEqual(record["row"]["status"], "duplicate")
        self.assertFalse(any(record["observation"]["mask"].values()))
        self.assertEqual(run.budget.totals()["reserved_attempts"], 2)

    def test_retry_is_charged_and_blocked(self):
        run = self.experiment()
        run.submit(self.row())
        record = run.submit(self.row(), retry_of="candidate_000")
        self.assertEqual(record["row"]["status"], "retry_blocked")
        self.assertEqual(len(run.records), 2)
        self.assertEqual(run.budget.totals()["reserved_attempts"], 2)

    def test_bad_submission_is_charged_without_executor(self):
        run = self.experiment()
        record = run.submit(self.row(float("nan")))
        self.assertEqual(record["row"]["status"], "invalid_candidate")
        self.assertEqual(len(run.records), 1)
        self.assertEqual(run.budget.totals()["reserved_attempts"], 0)
        self.assertIn('"nan"', (run.root / "evaluations.json").read_text())

    def test_nonmapping_input_also_consumes_a_submission(self):
        run = self.experiment()
        record = run.submit(None)
        self.assertEqual(record["row"]["status"], "invalid_candidate")
        self.assertEqual(len(run.records), 1)
        self.assertEqual(run.budget.totals()["reserved_attempts"], 0)

    def test_cutoff_and_triode_only_reserve_dc(self):
        for region in ("cutoff", "triode"):
            run = self.experiment(FixtureEvaluator(region), name=region)
            row = run.submit(self.row())["row"]
            self.assertEqual(row["region"], region)
            self.assertFalse(row["optimization_feasible"])
            self.assertEqual(run.budget.totals()["by_analysis_reserved"], {"dc": 1})

    def test_missing_bandwidth_retains_other_measurements(self):
        run = self.experiment(FixtureEvaluator("missing"))
        record = run.submit(self.row())
        self.assertEqual(record["row"]["status"], "valid")
        self.assertIsNone(record["observation"]["values"]["bandwidth_Hz"])
        self.assertFalse(record["observation"]["mask"]["bandwidth_Hz"])
        self.assertTrue(record["observation"]["mask"]["power_W"])
        self.assertEqual(metric_input([record["row"]])["points"], [])

    def test_mask_availability_is_distinct_from_objective_validity(self):
        obs = observation({"power_W": 0, "bandwidth_Hz": None})
        self.assertTrue(obs["mask"]["power_W"])
        self.assertFalse(obs["mask"]["bandwidth_Hz"])

    def test_simulation_failure_stops_without_replacement(self):
        run = run_random(self.base / "failure", FixtureEvaluator("simulation_failed"), candidate_limit=4)
        self.assertEqual(len(run.records), 1)
        self.assertEqual(run.records[0]["row"]["status"], "simulation_failed")
        self.assertFalse(self.read(run.root / "summary.json")["completed"])
        self.assertFalse(replay(run.root)["completed"])

    def test_missing_execution_metadata_never_invents_launch_success(self):
        run = self.experiment(FixtureEvaluator(missing_metadata=True))
        run.submit(self.row())
        self.assertEqual(run.budget.totals()["unconfirmed_executor_attempts"], 1)
        self.assertEqual(run.budget.attempts[0]["state"], "failed")

    def test_live_unknown_actual_count_is_null(self):
        budget = LaunchLedger(self.base, 1, 2, FixtureEvaluator(missing_metadata=True).executor, "ltspice")
        budget.execute("candidate", "candidate_000", "dc", "unused", self.base / "op", "", 1, None)
        self.assertIsNone(budget.totals()["actual_spice_process_launches"])
        self.assertEqual(budget.totals()["confirmed_spice_by_analysis"], {"dc": 0, "ac": 0})

    def test_candidate_hard_cap_has_no_free_accepted_submission(self):
        run = self.experiment(limit=1)
        run.submit(self.row())
        with self.assertRaises(BudgetExceeded):
            run.submit(self.row(3000))
        self.assertEqual(len(run.records), 1)

    def test_launch_cap_preserves_failed_second_stage(self):
        run = self.experiment(limit=1, maximum=1)
        row = run.submit(self.row())["row"]
        self.assertEqual(row["status"], "budget_exhausted")
        self.assertEqual(run.budget.totals()["reserved_attempts"], 1)

    def test_same_analysis_retry_and_controls_are_rejected(self):
        budget = LaunchLedger(self.base, 1, 2, FixtureEvaluator().executor, "synthetic_fixture")
        args = ("candidate", "candidate_000", "dc", "fixture", self.base / "op", "", 1, None)
        budget.execute(*args)
        with self.assertRaises(BudgetExceeded):
            budget.execute(*args)
        with self.assertRaises(ValueError):
            budget.execute("repeat", "baseline", "dc", "fixture", self.base / "repeat", "", 1, None)
        self.assertEqual(len(budget.attempts), 1)

    def test_AC_cannot_precede_DC_and_invalid_budgets_do_not_create_directories(self):
        budget = LaunchLedger(self.base, 1, 2, FixtureEvaluator().executor, "synthetic_fixture")
        with self.assertRaises(ValueError):
            budget.execute("candidate", "candidate_000", "ac", "fixture", self.base / "ac", "", 1, None)
        self.assertEqual(budget.attempts, [])
        for limit, maximum in ((0, 2), (65, 130), (1, 0), (1, 3)):
            with self.assertRaises(ValueError):
                self.experiment(limit=limit, maximum=maximum, name="invalid")
            self.assertFalse((self.base / "invalid").exists())

    def test_per_analysis_cap_is_enforced_separately(self):
        budget = LaunchLedger(self.base, 1, 2, FixtureEvaluator().executor, "synthetic_fixture")
        budget.execute("candidate", "candidate_000", "dc", "fixture", self.base / "op", "", 1, None)
        with self.assertRaises(BudgetExceeded):
            budget.execute("candidate", "candidate_001", "dc", "fixture", self.base / "op2", "", 1, None)
        self.assertEqual(len(budget.attempts), 1)

    def test_unexpected_adapter_errors_and_identity_changes_are_preserved(self):
        class Broken(FixtureEvaluator):
            def evaluate(self, candidate, budget, root):
                raise ValueError("Injected adapter bug")
        run = self.experiment(Broken())
        record = run.submit(self.row())
        self.assertEqual(record["row"]["status"], "interface_failed")
        self.assertIn("Injected adapter bug", record["row"]["reason"])
        class Wrong(FixtureEvaluator):
            def evaluate(self, candidate, budget, root):
                return {**candidate, "id": "changed"}
        self.assertEqual(self.experiment(Wrong(), name="wrong").submit(self.row())["row"]["status"], "interface_failed")

    def test_nonfinite_adapter_objective_is_not_serialized_as_success(self):
        class Bad(FixtureEvaluator):
            def evaluate(self, candidate, budget, root):
                return {**candidate, "status": "valid", "power_W": float("inf")}
        run = self.experiment(Bad())
        self.assertEqual(run.submit(self.row())["row"]["status"], "interface_failed")
        self.assertNotIn("Infinity", (run.root / "evaluations.json").read_text())

    def test_valid_claim_without_any_execution_evidence_is_rejected(self):
        class Unsupported(FixtureEvaluator):
            def evaluate(self, candidate, budget, root):
                return {**candidate, "status": "valid", "region": "saturation", "dc_validated": True,
                        "ac_validated": True, "bandwidth_status": "found", "gain_magnitude_V_per_V": 2.,
                        "bandwidth_Hz": 1e6, "power_W": .001}
        record = self.experiment(Unsupported()).submit(self.row())
        self.assertEqual(record["row"]["status"], "interface_failed")
        self.assertFalse(record["row"]["optimization_feasible"])

    def test_malformed_execution_metadata_is_unknown_and_failed(self):
        def malformed(exe, directory, text, timeout, original):
            directory.mkdir()
            (directory / "execution.json").write_text("not JSON", encoding="utf-8")
            return directory / "circuit.raw"
        budget = LaunchLedger(self.base, 1, 2, malformed, "ltspice")
        _, attempt = budget.execute("candidate", "candidate_000", "dc", "unused", self.base / "bad", "", 1, None)
        self.assertEqual(attempt["state"], "failed")
        self.assertIsNone(budget.totals()["actual_spice_process_launches"])

    def test_keyboard_interruption_is_persisted_and_reraised(self):
        class Interrupted(FixtureEvaluator):
            def evaluate(self, candidate, budget, root):
                raise KeyboardInterrupt()
        run = self.experiment(Interrupted())
        with self.assertRaises(KeyboardInterrupt):
            run.submit(self.row())
        self.assertEqual(self.read(run.root / "evaluations.json")["records"][0]["row"]["status"], "interrupted")

    def test_existing_directory_and_external_path_are_not_modified(self):
        run = self.experiment()
        before = (run.root / "manifest.json").read_bytes()
        with self.assertRaises(FileExistsError):
            self.experiment()
        self.assertEqual(before, (run.root / "manifest.json").read_bytes())
        with self.assertRaises(ValueError):
            replay(ROOT.parent)

    def test_full_random_run_checkpoint_prefixes_and_replay(self):
        run = run_random(self.base / "full", FixtureEvaluator(), seed=4)
        summary = self.read(run.root / "summary.json")
        self.assertTrue(summary["completed"])
        self.assertEqual(summary["candidate_evaluations"], 64)
        self.assertEqual(summary["budget"]["reserved_attempts"], 128)
        self.assertEqual(summary["budget"]["actual_spice_process_launches"], 0)
        for n in (20, 40, 64):
            self.assertEqual(summary["checkpoints"][str(n)]["metrics"],
                             metric_input([r["row"] for r in run.records[:n]]))
        self.assertTrue(replay(run.root)["matches_saved"])
        self.assertIsNone(self.read(run.root / "metrics_input.json")["hypervolume"]["value"])

    def test_all_missing_bandwidth_is_completed_but_has_no_pareto(self):
        run = run_random(self.base / "missing", FixtureEvaluator("missing"), candidate_limit=2)
        self.assertTrue(self.read(run.root / "summary.json")["completed"])
        self.assertEqual(self.read(run.root / "metrics_input.json")["points"], [])
        self.assertTrue(replay(run.root)["completed"])

    def test_replay_detects_mask_proposal_and_ledger_tampering(self):
        run = run_random(self.base / "tampered", FixtureEvaluator(), candidate_limit=2)
        path = run.root / "evaluations.json"
        original = self.read(path)
        bad = self.read(path)
        bad["records"][0]["observation"]["mask"]["power_W"] = False
        write_json(path, bad)
        with self.assertRaises(ValueError):
            replay(run.root)
        write_json(path, original)
        bad = self.read(path)
        bad["records"][0]["submitted_parameters"]["RD_ohm"] += 1
        write_json(path, bad)
        with self.assertRaises(ValueError):
            replay(run.root)
        write_json(path, original)
        ledger_path = run.root / "launch_ledger.json"
        ledger = self.read(ledger_path)
        ledger["attempts"][0]["return_code"] = 10
        ledger["attempts"][0]["state"] = "failed"
        write_json(ledger_path, ledger)
        with self.assertRaises(ValueError):
            replay(run.root)

    def test_replay_detects_summary_checkpoint_and_rng_tampering(self):
        run = run_random(self.base / "metadata", FixtureEvaluator(), candidate_limit=2)
        for filename, modify in (
            ("summary.json", lambda d: d.update(completed=False)),
            ("summary.json", lambda d: d["checkpoints"].update({"20": {"status": "available"}})),
            ("random_state.json", lambda d: d.update(proposals=99)),
            ("manifest.json", lambda d: d.update(bounds={})),
        ):
            path = run.root / filename
            original = self.read(path)
            changed = self.read(path)
            modify(changed)
            write_json(path, changed)
            with self.assertRaises(ValueError):
                replay(run.root)
            write_json(path, original)

    def test_diagnostic_results_stay_excluded_even_with_complete_numbers(self):
        class Diagnostic(FixtureEvaluator):
            def evaluate(self, candidate, budget, root):
                row = super().evaluate(candidate, budget, root)
                row["diagnostic_only"] = True
                return row
        record = self.experiment(Diagnostic()).submit(self.row())
        self.assertTrue(all(record["observation"]["mask"].values()))
        self.assertFalse(record["row"]["optimization_feasible"])

    def test_completed_checkpoint_is_not_written_while_twentieth_point_pending(self):
        class Inspect(FixtureEvaluator):
            def evaluate(inner, candidate, budget, root):
                if candidate["id"] == "candidate_019":
                    self.assertEqual(self.read(root / "summary.json")["checkpoints"]["20"]["status"], "unavailable")
                return super().evaluate(candidate, budget, root)
        run = run_random(self.base / "pending", Inspect(), candidate_limit=20)
        self.assertEqual(self.read(run.root / "summary.json")["checkpoints"]["20"]["status"], "available")

    def test_plan_has_ten_seed_runs_and_never_calls_executor(self):
        result = plan()
        self.assertEqual([r["seed"] for r in result["runs"]], list(range(10)))
        self.assertEqual(len(result["runs"][0]["candidates"]), 64)
        self.assertEqual(result["runs"][0]["candidates"][:20], plan([0], 20)["runs"][0]["candidates"])
        self.assertEqual(result["status"], "plan_only_not_simulated")
        for seeds, count in (([0, 0], 64), ([], 64), ([1], 65)):
            with self.assertRaises(ValueError):
                plan(seeds, count)
        with patch.object(sys, "argv", ["run_random_search.py", "--execute"]), patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                main()

    def test_real_adapter_reuses_DC_and_AC_parsers_with_synthetic_RAW(self):
        def fake(exe, directory, text, timeout, original):
            directory.mkdir()
            (directory / "circuit.cir").write_text(text, encoding="utf-8")
            vd, cur = 3.921568612052672, .000539215693973664
            names = ("V(d)", "V(g)", "V(s)", "V(supply)", "Id(M1)", "I(VDD)")
            numbers = (vd, 2., 0., 5., cur, -cur)
            dc = ("Title: SYNTHETIC FIXTURE\nPlotname: Operating Point\nFlags: real\nNo. Variables: 6\nNo. Points: 1\nVariables:\n" +
                  "\n".join(f'{i} {name} voltage' for i, name in enumerate(names)) +
                  '\nValues:\n0\t' + '\n'.join(map(str, numbers)) + '\n')
            if directory.name == "op":
                data = dc
            else:
                (directory / "circuit.op.raw").write_text(dc, encoding="utf-8")
                points = []
                for i, f in enumerate((1., 3., 10., 1e7, 1e8, 1e10)):
                    s = 2j * math.pi * f
                    h = (-.001*(1+.02*vd)+s*1e-12)/(.00051+s*2e-12)
                    points.append(f'{i}\t{f},0\n1,0\n{h.real},{h.imag}')
                data = ('Title: SYNTHETIC FIXTURE\nPlotname: AC Analysis\nFlags: complex forward log\nNo. Variables: 3\nNo. Points: 6\nVariables:\n0 frequency frequency\n1 V(g) voltage\n2 V(d) voltage\nValues:\n' + '\n'.join(points) + '\n')
            raw = directory / "circuit.raw"
            raw.write_text(data, encoding="utf-8")
            (directory / "circuit.log").write_text("SYNTHETIC FIXTURE", encoding="utf-8")
            write_json(directory / "execution.json", {"return_code": 0, "failure": None})
            return raw
        adapter = SpiceEvaluator("fixture.exe", None, executor=fake, evidence_kind="synthetic_fixture")
        run = self.experiment(adapter)
        record = run.submit(self.row())
        self.assertEqual(record["row"]["status"], "valid")
        self.assertTrue(record["row"]["optimization_feasible"])
        self.assertAlmostEqual(record["row"]["power_W"], .0026960784698683202)
        self.assertEqual(run.budget.totals()["actual_spice_process_launches"], 0)
        self.assertTrue((run.root / "candidate_000" / "result.json").is_file())


if __name__ == "__main__":
    unittest.main()
