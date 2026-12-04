"""F1 offline compatibility checks; all process starts are Fake/Mock only."""
import configparser
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import run_common_source_ac as launcher
from run_smoke import ROOT
from run_common_source import circuit_parameters
from run_optimization import LaunchBudget, BudgetExceeded, measure_design
from benchmark import LaunchLedger
from test_launcher_lifecycle import FakeProcess


class GridLaunchBudgetCompatibilityTests(unittest.TestCase):
    def setUp(self):
        evidence = os.environ.get('ANALOGOPT_F1_EVIDENCE_DIR')
        if evidence:
            parent = Path(evidence).resolve()
            if not parent.is_relative_to(ROOT / 'outputs'):
                raise ValueError('F1 evidence must remain in workspace outputs')
            self.root = parent / self._testMethodName
            self.root.mkdir(parents=True, exist_ok=False)
        else:
            (ROOT / '.tmp').mkdir(exist_ok=True)
            temp = tempfile.TemporaryDirectory(dir=ROOT / '.tmp')
            self.addCleanup(temp.cleanup)
            self.root = Path(temp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.process = FakeProcess(0)
        self.streams = []
        self.popen = self.stack.enter_context(patch('subprocess.Popen', side_effect=self.start))
        self.stack.enter_context(patch.object(launcher, 'visible_dialogs', return_value=[]))
        self.sleep = self.stack.enter_context(patch.object(launcher.time, 'sleep', return_value=None))

    def start(self, command, **kwargs):
        self.streams.extend((kwargs['stdout'], kwargs['stderr']))
        for suffix in ('raw', 'log'):
            (kwargs['cwd'] / ('circuit.' + suffix)).write_text('SYNTHETIC F1 FIXTURE ONLY')
        return self.process

    def save(self, name, value):
        (self.root / name).write_text(json.dumps(value, indent=2), encoding='utf-8')

    def run_case(self, mode, *, random_ledger=False):
        directory = self.root / ('random' if random_ledger else 'grid')
        directory.mkdir()
        self.process = FakeProcess(0)
        self.popen.side_effect = self.start
        self.sleep.side_effect = None
        expected_error = None
        if mode == 'not_started':
            expected_error = OSError('F1 injected pre-start failure')
            self.popen.side_effect = expected_error
        elif mode == 'unknown':
            expected_error = KeyboardInterrupt('F1 injected inside Popen')
            self.popen.side_effect = expected_error
        elif mode == 'nonzero':
            self.process.code = 7
        elif mode == 'timeout':
            self.process.code = None
            self.stack.enter_context(patch.object(launcher.time, 'monotonic', side_effect=[0, 2, 3]))
        elif mode in ('interrupt', 'cleanup_failure'):
            self.process = FakeProcess(None, kill_error=mode == 'cleanup_failure', wait_error=mode == 'cleanup_failure')
            expected_error = KeyboardInterrupt('F1 injected active interruption')
            self.sleep.side_effect = expected_error
        budget = (LaunchLedger(directory, 1, 1, launcher.launch, 'synthetic_fixture') if random_ledger
                  else LaunchBudget(directory, launcher.launch))
        caught = None
        try:
            budget.execute('candidate', 'candidate_000', 'dc', 'FAKE_ONLY.exe', directory / 'op',
                           '* SYNTHETIC F1', 1, configparser.ConfigParser())
        except BaseException as error:
            caught = error
        execution = json.loads((directory / 'op/execution.json').read_text())
        self.save(directory.name + '_observed.json', {
            'evidence_kind': 'offline_fake_process', 'real_ltspice_launches': 0,
            'mode': mode, 'caught_type': type(caught).__name__ if caught else None,
            'caught_message': str(caught) if caught else None, 'execution': execution,
            'ledger': json.loads((directory / 'launch_ledger.json').read_text()),
            'fake_process_events': self.process.events,
            'streams_closed': all(stream.closed for stream in self.streams)})
        if expected_error is not None:
            self.assertIs(caught, expected_error, 'Original exception must not be replaced')
        return budget, execution, caught

    def check_grid(self, mode, started, code, exception_type):
        budget, execution, caught = self.run_case(mode)
        self.assertIs(execution['process_started'], started)
        self.assertEqual(execution['return_code'], code)
        self.assertIs(budget.attempts[0]['process_started'], started)
        totals = budget.totals()
        self.assertEqual(totals['reserved_attempts'], 1)
        self.assertEqual(totals['confirmed_process_launches'], int(started is True))
        self.assertEqual(totals['unconfirmed_attempts'], int(started is None))
        self.assertEqual(totals['actual_process_launches'], None if started is None else int(started))
        self.assertEqual(totals['failed_attempts'], int(exception_type is not None))
        self.assertEqual(self.popen.call_count, 1)
        self.assertTrue(all(stream.closed for stream in self.streams))
        if exception_type:
            self.assertIsInstance(caught, exception_type)
            self.assertTrue(budget.attempts[0].get('failure') or budget.attempts[0].get('simulator_failure'))
        else:
            self.assertIsNone(caught)
            self.assertEqual(budget.attempts[0]['state'], 'completed')
        return budget

    def test_clear_start_failure_is_not_confirmed(self):
        self.check_grid('not_started', False, None, OSError)

    def test_normal_start_and_exit_is_confirmed(self):
        self.check_grid('normal', True, 0, None)

    def test_nonzero_after_start_remains_confirmed(self):
        self.check_grid('nonzero', True, 7, RuntimeError)

    def test_timeout_after_start_remains_confirmed(self):
        self.check_grid('timeout', True, 1, RuntimeError)
        self.assertEqual(self.process.events, ['kill', ('wait', 5)])

    def test_active_interrupt_remains_confirmed_and_propagates(self):
        self.check_grid('interrupt', True, 1, KeyboardInterrupt)
        self.assertEqual(self.process.events, ['kill', ('wait', 5)])

    def test_popen_interruption_retains_unknown_actual_count(self):
        self.check_grid('unknown', None, None, KeyboardInterrupt)

    def test_started_without_confirmed_exit_still_counts_start(self):
        self.check_grid('cleanup_failure', True, None, KeyboardInterrupt)

    def test_grid_measurement_failure_does_not_claim_dc_executed(self):
        self.popen.side_effect = OSError('F1 DC pre-start failure')
        budget = LaunchBudget(self.root, launcher.launch)
        circuit = ROOT / 'circuits/common_source_op.cir'
        row = measure_design(self.root, {'id': 'candidate_000', 'RD_ohm': 2000, 'VBIAS_V': 2},
                             circuit.read_text(), circuit_parameters(circuit), budget, 'FAKE_ONLY.exe',
                             configparser.ConfigParser())
        self.save('observed_row.json', row)
        self.assertEqual(row['status'], 'simulation_failed')
        self.assertIs(row['analyses']['dc']['executed'], False)
        self.assertEqual(row['analyses']['dc']['measurement_status'], 'not_run')
        self.assertFalse(row['analyses']['ac']['attempted'])
        self.assertIsNone(row['gain_magnitude_V_per_V'])
        self.assertIsNone(row['power_W'])
        self.assertFalse(row['optimization_feasible'])
        self.assertEqual(self.popen.call_count, 1)

    def metadata_case(self, label, metadata, error=None, raw_text=None):
        root = self.root / label
        root.mkdir()
        def executor(exe, directory, text, timeout, original):
            directory.mkdir()
            if raw_text is not None:
                (directory / 'execution.json').write_text(raw_text)
            elif metadata is not None:
                (directory / 'execution.json').write_text(json.dumps(metadata))
            if error is not None:
                raise error
            return directory / 'circuit.raw'
        budget = LaunchBudget(root, executor)
        caught = None
        try:
            budget.execute('candidate', 'candidate_000', 'dc', 'FAKE_ONLY', root / 'op', '', 1, None)
        except BaseException as exception:
            caught = exception
        self.save(label + '_observed.json', {'evidence_kind': 'synthetic_metadata_only',
            'real_ltspice_launches': 0, 'attempts': budget.attempts, 'totals': budget.totals(),
            'caught_type': type(caught).__name__ if caught else None})
        return budget, caught

    def test_legacy_integer_return_codes_remain_supported(self):
        for code in (0, 7):
            with self.subTest(code=code):
                budget, caught = self.metadata_case(str(code), {'return_code': code, 'failure': None})
                self.assertIsNone(caught)
                self.assertEqual(budget.totals()['actual_process_launches'], 1)
                self.assertEqual(budget.attempts[0]['state'], 'completed' if code == 0 else 'failed')

    def test_legacy_unknown_return_code_is_not_a_confirmed_start(self):
        budget, _ = self.metadata_case('legacy_unknown', {'return_code': None, 'failure': 'unknown'})
        self.assertIsNone(budget.totals()['actual_process_launches'])
        self.assertEqual(budget.totals()['unconfirmed_attempts'], 1)
        self.assertEqual(budget.attempts[0]['state'], 'failed')

    def test_missing_metadata_preserves_unknown(self):
        budget, _ = self.metadata_case('missing', None)
        self.assertIsNone(budget.totals()['actual_process_launches'])
        self.assertEqual(budget.attempts[0]['state'], 'failed')

    def test_contradictory_or_bad_types_fail_closed(self):
        cases = [{'process_started': False, 'return_code': 0},
                 {'process_started': None, 'return_code': 0},
                 {'process_started': 'false', 'return_code': None},
                 {'process_started': True, 'return_code': False},
                 {'return_code': False}, []]
        for index, metadata in enumerate(cases):
            with self.subTest(index=index):
                budget, caught = self.metadata_case(str(index), metadata)
                self.assertIsNone(caught)
                self.assertIsNone(budget.totals()['actual_process_launches'])
                self.assertEqual(budget.attempts[0]['state'], 'failed')

    def test_corrupt_metadata_does_not_mask_original_error_or_skip_ledger(self):
        original = OSError('F1 original executor error')
        budget, caught = self.metadata_case('corrupt', None, original, '{truncated')
        self.assertIs(caught, original)
        self.assertIsNone(budget.totals()['actual_process_launches'])
        saved = json.loads((self.root / 'corrupt/launch_ledger.json').read_text())
        self.assertEqual(saved['attempts'][0]['state'], 'failed')
        self.assertIn('F1 original executor error', saved['attempts'][0]['failure'])

    def test_failed_and_unknown_reservations_cannot_free_130_slot_cap(self):
        calls = []
        def executor(exe, directory, text, timeout, original):
            calls.append(directory)
            directory.mkdir()
            (directory / 'execution.json').write_text(json.dumps({
                'process_started': False if len(calls) % 2 else None,
                'return_code': None, 'failure': 'F1 synthetic failure'}))
            raise OSError('F1 synthetic failure')
        budget = LaunchBudget(self.root, executor)
        for index in range(64):
            for analysis in ('dc', 'ac'):
                with self.assertRaises(OSError):
                    budget.execute('candidate', str(index), analysis, 'FAKE_ONLY',
                                   self.root / (str(index) + analysis), '', 1, None)
        with self.assertRaises(BudgetExceeded):
            budget.execute('candidate', 'extra', 'dc', '', self.root / 'extra', '', 1, None)
        with self.assertRaises(BudgetExceeded):
            budget.execute('candidate', '0', 'dc', '', self.root / 'retry', '', 1, None)
        for analysis in ('dc', 'ac'):
            with self.assertRaises(OSError):
                budget.execute('repeat', 'baseline_repeat', analysis, '', self.root / analysis, '', 1, None)
        with self.assertRaises(BudgetExceeded):
            budget.execute('repeat', 'extra', 'ac', '', self.root / 'overcap', '', 1, None)
        self.save('cap_observed.json', {'fake_executor_calls': len(calls),
            'real_ltspice_launches': 0, 'totals': budget.totals()})
        self.assertEqual(len(calls), 130)
        self.assertEqual(budget.totals()['reserved_attempts'], 130)
        self.assertEqual(budget.totals()['unused_budget_slots'], 0)
        self.assertEqual(budget.totals()['confirmed_process_launches'], 0)
        self.assertEqual(budget.totals()['unconfirmed_attempts'], 65)
        self.assertIsNone(budget.totals()['actual_process_launches'])
        self.assertEqual(self.popen.call_count, 0)

    def test_grid_and_random_agree_on_false_and_unknown_launch_evidence(self):
        # Only the ledger interpretation is compared; no random proposals or search.
        for mode in ('not_started', 'unknown'):
            with self.subTest(mode=mode):
                original_root = self.root
                self.root = original_root / mode
                self.root.mkdir()
                try:
                    grid, _, _ = self.run_case(mode)
                    random, _, _ = self.run_case(mode, random_ledger=True)
                    self.assertIs(grid.attempts[0]['process_started'], random.attempts[0]['process_started'])
                    self.assertEqual(grid.totals()['confirmed_process_launches'], random.totals()['confirmed_executor_launches'])
                    self.assertEqual(grid.totals()['unconfirmed_attempts'], random.totals()['unconfirmed_executor_attempts'])
                finally:
                    self.root = original_root


if __name__ == '__main__':
    unittest.main()
