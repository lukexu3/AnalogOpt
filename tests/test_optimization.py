"""Phase 2B offline synthetic fixtures. These tests never execute LTspice."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ac_analysis import extract_response
from optimization import feasibility, grid_candidates, pareto_front
from run_common_source import ROOT, circuit_parameters
from run_optimization import (BudgetExceeded, CAPS, LaunchBudget, execute_plan, measure_design,
                              replay, write_json)
from run_sweeps import DEFAULT_RD, DEFAULT_VBIAS, parameterize


def policy_row(name, gain=2, bandwidth=10, power=1, rd=2000):
    return {"id": name, "RD_ohm": rd, "VBIAS_V": 2, "status": "valid", "region": "saturation",
            "diagnostic_only": False, "dc_validated": True, "ac_validated": True,
            "gain_magnitude_V_per_V": gain, "bandwidth_Hz": bandwidth, "power_W": power,
            "bandwidth_status": "found"}


class ParetoPolicyTests(unittest.TestCase):
    def test_grid_is_joint_unique_and_baseline_is_first(self):
        rows = grid_candidates(DEFAULT_RD, DEFAULT_VBIAS)
        self.assertEqual(len(rows), 64)
        self.assertEqual((rows[0]["RD_ohm"], rows[0]["VBIAS_V"]), (2000, 2))
        self.assertEqual(len({(r["RD_ohm"], r["VBIAS_V"]) for r in rows}), 64)
        with self.assertRaises(ValueError):
            grid_candidates([2000, 2000], [2])

    def test_pareto_directions_tradeoffs_equality_and_order(self):
        rows = [policy_row("a"), policy_row("dominated", gain=1, bandwidth=9, power=2),
                policy_row("gain_tradeoff", gain=3, bandwidth=8), policy_row("power_tradeoff", power=.5),
                policy_row("equal_power_tradeoff", power=.5)]
        ids = [r["id"] for r in pareto_front(rows)]
        self.assertEqual(ids, ["equal_power_tradeoff", "gain_tradeoff", "power_tradeoff"])
        self.assertEqual(ids, [r["id"] for r in pareto_front(list(reversed(rows)))])

    def test_missing_bandwidth_and_diagnostics_never_become_objectives(self):
        for changes in ({"bandwidth_Hz": None, "bandwidth_status": "not_found_within_sweep"},
                        {"bandwidth_Hz": 0}, {"bandwidth_Hz": float("inf")},
                        {"diagnostic_only": True}, {"region": "triode"}, {"status": "simulation_failed"},
                        {"dc_validated": False}, {"ac_validated": False}):
            row = dict(policy_row("bad"), **changes)
            self.assertFalse(feasibility(row)["optimization_feasible"])
            self.assertIsNone(feasibility(row)["objectives"])
            self.assertEqual(pareto_front([row]), [])


class StagedExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="public_synthetic_")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace_patch = patch("run_optimization.ROOT", self.root)
        self.workspace_patch.start(); self.addCleanup(self.workspace_patch.stop)
        self.source = (ROOT / "circuits/common_source_op.cir").read_text()
        self.params = circuit_parameters(ROOT / "circuits/common_source_op.cir")
        self.candidate = {"id": "candidate_000", "RD_ohm": 2000, "VBIAS_V": 2}
        self.calls = []

    def executor(self, exe, directory, text, timeout, original):
        self.calls.append(directory.name)
        directory.mkdir()
        (directory / "circuit.cir").write_text(text)
        (directory / "circuit.raw").write_text("synthetic fixture")
        write_json(directory / "execution.json", {"return_code": 0, "failure": None})
        return directory / "circuit.raw"

    def values(self, vd=None, vg=2):
        current = .0005*1.1/1.02
        vd = 5-2000*current if vd is None else vd
        return {"v(d)": vd, "v(g)": vg, "v(s)": 0, "v(supply)": 5,
                "id(m1)": current, "i(vdd)": -current}

    def response(self, crossing=True):
        v = self.values()
        gm = .001*(1+.02*v['v(d)'])
        points = []
        for f in (1, 3, 10, 1e7, 1e8, 1e10):
            s = 2j*3.141592653589793*f
            h = (-gm+s*1e-12)/(.00051+s*2e-12) if crossing else complex(-gm/.00051, 0)
            points.append({"frequency_Hz": f, "values": {"v(g)": 1+0j, "v(d)": h}})
        return points

    def measure(self, dc=None, executor=None, diagnostic=False, crossing=True, parse_error=None):
        budget = LaunchBudget(self.root, executor or self.executor)
        with patch('run_optimization.parse_op_raw', return_value=dc or self.values()), \
             patch('run_optimization.parse_ac_raw', return_value=self.response(crossing), side_effect=parse_error):
            # Flat artificial response deliberately bypasses only the unrelated analytical check.
            with patch('run_optimization.analytical_check', return_value={"agrees": True}):
                row = measure_design(self.root, self.candidate, self.source, self.params, budget, "fixture.exe", None,
                                     diagnostic_ac=diagnostic, diagnostic_note="synthetic diagnostics" if diagnostic else None)
        return row, budget

    def test_valid_design_runs_dc_then_ac_and_is_feasible(self):
        row, budget = self.measure()
        self.assertEqual(self.calls, ['op', 'ac'])
        self.assertTrue(row['optimization_feasible'])
        self.assertEqual(budget.totals()['actual_process_launches'], 2)
        self.assertEqual(row['analyses']['dc']['return_code'], 0)
        self.assertEqual(row['analyses']['ac']['measurement_status'], 'valid')

    def test_triode_and_cutoff_skip_ac_and_retain_actual_dc(self):
        for name, values, region in [('triode', self.values(.5), 'triode'), ('cutoff', self.values(5, .8), 'cutoff')]:
            with self.subTest(region=region):
                self.candidate['id'] = name
                self.calls = []
                row, budget = self.measure(values)
                self.assertEqual(self.calls, ['op'])
                self.assertEqual(row['region'], region)
                self.assertEqual(row['VG_V'], values['v(g)'])
                self.assertFalse(row['analyses']['ac']['executed'])
                self.assertIsNone(row['analyses']['ac']['return_code'])
                self.assertIsNone(row['bandwidth_Hz'])
                self.assertIn('DC-invalid', row['analyses']['ac']['skip_reason'])
                self.assertEqual(budget.totals()['actual_process_launches'], 1)
                self.assertTrue((self.root / name / 'dc.json').exists())
                self.assertFalse((self.root / name / 'ac').exists())

    def test_diagnostic_ac_requires_justification_and_is_excluded(self):
        row, _ = self.measure(self.values(.5), diagnostic=True)
        self.assertEqual(self.calls, ['op', 'ac'])
        self.assertTrue(row['diagnostic_only'])
        self.assertEqual(row['analyses']['ac']['measurement_status'], 'diagnostic_only')
        self.assertFalse(row['optimization_feasible'])
        self.assertEqual(pareto_front([row]), [])
        with self.assertRaises(ValueError):
            measure_design(self.root, self.candidate, self.source, self.params, LaunchBudget(self.root),
                           'fixture.exe', None, diagnostic_ac=True)

    def test_no_crossing_is_valid_measurement_but_not_rankable(self):
        row, _ = self.measure(crossing=False)
        self.assertEqual(row['status'], 'valid')
        self.assertEqual(row['bandwidth_status'], 'not_found_within_sweep')
        self.assertIsNone(row['bandwidth_Hz'])
        self.assertFalse(row['optimization_feasible'])

    def test_failed_dc_is_preserved_and_never_retried(self):
        def failure(*args):
            self.executor(*args)
            write_json(args[1] / 'execution.json', {"return_code": 9, "failure": "synthetic solver failure"})
            raise RuntimeError('synthetic solver failure')
        row, budget = self.measure(executor=failure)
        self.assertEqual(row['status'], 'simulation_failed')
        self.assertEqual(self.calls, ['op'])
        self.assertEqual(row['analyses']['dc']['return_code'], 9)
        self.assertEqual(budget.totals()['failed_attempts'], 1)
        with self.assertRaises(BudgetExceeded):
            budget.execute('candidate', self.candidate['id'], 'dc', 'fixture.exe', self.root/'another', '', 1, None)
        self.assertEqual(len(budget.attempts), 1)

    def test_ac_parse_failure_is_not_reported_as_success(self):
        row, budget = self.measure(parse_error=ValueError('synthetic truncated AC'))
        self.assertEqual(row['status'], 'measurement_failed')
        self.assertEqual(row['analyses']['ac']['measurement_status'], 'failed')
        self.assertEqual(budget.totals()['actual_process_launches'], 2)
        self.assertFalse(row['optimization_feasible'])

    def test_failed_start_without_execution_metadata_has_unknown_actual_count(self):
        def fail(*args):
            raise OSError('synthetic start failure')
        row, budget = self.measure(executor=fail)
        self.assertEqual(row['status'], 'simulation_failed')
        self.assertEqual(budget.totals()['reserved_attempts'], 1)
        self.assertIsNone(budget.totals()['actual_process_launches'])
        self.assertEqual(budget.totals()['unconfirmed_attempts'], 1)

    def test_budget_caps_candidate_calls_and_reserves_final_repeat(self):
        budget = LaunchBudget(self.root, self.executor)
        for i in range(64):
            for kind in ('dc', 'ac'):
                budget.execute('candidate', str(i), kind, 'fixture.exe', self.root/(str(i)+kind), '', 1, None)
        with self.assertRaises(BudgetExceeded):
            budget.execute('candidate', '65th', 'dc', 'fixture.exe', self.root/'forbidden', '', 1, None)
        for kind in ('dc', 'ac'):
            budget.execute('repeat', 'baseline_repeat', kind, 'fixture.exe', self.root/('repeat'+kind), '', 1, None)
        self.assertEqual(budget.totals()['actual_process_launches'], 130)
        with self.assertRaises(BudgetExceeded):
            budget.execute('repeat', 'extra_repeat', 'ac', 'fixture.exe', self.root/'extra', '', 1, None)
        self.assertEqual(len(self.calls), 130)

    def test_joint_parameterization_changes_only_rd_and_bias(self):
        result = parameterize(self.source, {'RD': 8000, 'VBIAS': .8})
        self.assertIn('RD=8000', result)
        self.assertIn('VBIAS=0.80000000000000004', result)
        self.assertEqual(parameterize(result, {'RD': 2000, 'VBIAS': 2}), self.source)

    def test_baseline_failure_stops_grid_before_next_candidate(self):
        candidates = grid_candidates(DEFAULT_RD, DEFAULT_VBIAS)
        calls = []
        def evaluator(candidate, scope):
            calls.append(candidate['id'])
            row = dict(policy_row(candidate['id']), reason='synthetic preflight failure', status='simulation_failed')
            row.update(feasibility(row));row['analyses']={kind:{'executed':False,'skip_reason':None} for kind in ('dc','ac')}
            return row
        summary = execute_plan(self.root, candidates, evaluator, {}, LaunchBudget(self.root))
        self.assertEqual(len(calls), 1)
        self.assertFalse(summary['execution_success'])
        self.assertFalse(summary['completed'])

    def test_baseline_mismatch_stops_grid(self):
        candidate = self.candidate
        def evaluator(candidate, scope):
            row = dict(policy_row(candidate['id']), reason='')
            row.update(feasibility(row));row['analyses']={kind:{'executed':False,'skip_reason':None} for kind in ('dc','ac')}
            return row
        with patch('run_optimization.compare_baseline', return_value={'matches':False}):
            summary = execute_plan(self.root, [candidate, dict(candidate,id='other')], evaluator, {}, LaunchBudget(self.root))
        self.assertEqual(summary['candidate_count'], 1)
        self.assertIn('Initial baseline differs', summary['failure'])

    def test_empty_feasible_set_never_invents_best_and_replay_is_deterministic(self):
        candidate = self.candidate
        def evaluator(candidate, scope):
            row = dict(policy_row(candidate['id']), reason='', bandwidth_Hz=None, bandwidth_status='not_found_within_sweep')
            row.update(feasibility(row));row['analyses']={kind:{'executed':False,'skip_reason':None} for kind in ('dc','ac')}
            folder=self.root/candidate['id'];folder.mkdir();write_json(folder/'result.json', {'summary':row})
            return row
        write_json(self.root/'manifest.json', {'candidates':[candidate]})
        with patch('run_optimization.compare_baseline', return_value={'matches':True}):
            summary = execute_plan(self.root, [candidate], evaluator, {}, LaunchBudget(self.root))
        self.assertEqual(summary['pareto_ids'], [])
        self.assertFalse(summary['execution_success'])
        self.assertIn('No feasible', summary['failure'])
        self.assertTrue(replay(self.root)['matches_saved'])

    def test_full_schedule_repeats_baseline_and_replays_nonempty_pareto(self):
        candidates = grid_candidates(DEFAULT_RD, DEFAULT_VBIAS)[:3]
        calls = []
        def evaluator(candidate, scope):
            calls.append((candidate['id'], scope))
            row = dict(policy_row(candidate['id']), **candidate, reason='')
            row.update(feasibility(row));row['analyses']={kind:{'executed':True,'skip_reason':None} for kind in ('dc','ac')}
            folder=self.root/candidate['id'];folder.mkdir();write_json(folder/'result.json', {'summary':row})
            return row
        write_json(self.root/'manifest.json', {'candidates':candidates})
        with patch('run_optimization.compare_baseline', return_value={'matches':True}) as comparison:
            summary=execute_plan(self.root,candidates,evaluator,{},LaunchBudget(self.root))
        self.assertTrue(summary['execution_success'])
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[-1], ('baseline_repeat','repeat'))
        self.assertEqual(comparison.call_count,2)
        self.assertNotIn('baseline_repeat',summary['pareto_ids'])
        self.assertEqual(replay(self.root),replay(self.root))
        self.assertTrue(replay(self.root)['matches_saved'])
        self.assertTrue(replay(self.root)['complete'])

    def test_replay_rejects_modified_feasibility_and_path_escape(self):
        candidate=self.candidate
        write_json(self.root/'manifest.json', {'candidates':[candidate]})
        folder=self.root/candidate['id'];folder.mkdir()
        row=policy_row(candidate['id']);row.update(feasibility(row));row['optimization_feasible']=False
        write_json(folder/'result.json', {'summary':row})
        with self.assertRaisesRegex(ValueError,'feasibility'):
            replay(self.root)
        write_json(self.root/'manifest.json', {'candidates':[dict(candidate,id='../../outside')]})
        with self.assertRaisesRegex(ValueError,'Invalid candidate ID'):
            replay(self.root)




class ExplicitGridBaselineTests(unittest.TestCase):
    def test_live_missing_baseline_fails_before_simulator_discovery(self):
        import run_optimization as target
        from types import SimpleNamespace
        args = SimpleNamespace(replay=None, diagnostic_ac=False, timeout=60, baseline_result=None)
        with patch.object(target, "find_ltspice", side_effect=AssertionError("No discovery")):
            with self.assertRaisesRegex(ValueError, "--baseline-result"):
                target.run(args)

    def test_replay_does_not_require_live_baseline(self):
        import run_optimization as target
        from types import SimpleNamespace
        args = SimpleNamespace(replay=Path("synthetic_record"))
        with patch.object(target, "replay", return_value={"matches_saved":True,"complete":True}) as read:
            self.assertEqual(target.run(args), 0)
            read.assert_called_once_with(args.replay)

if __name__ == '__main__':
    unittest.main()
