"""G03 offline lifecycle contracts. Popen is always replaced; no real child starts."""
import configparser
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import run_common_source_ac as launcher
from benchmark import Experiment, LaunchLedger, SpiceEvaluator
from run_smoke import ROOT


class FakeProcess:
    def __init__(self, code=None, kill_error=False, wait_error=False):
        self.code = code
        self.pid = 123456
        self.kill_error = kill_error
        self.wait_error = wait_error
        self.events = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        # Deliberately no implicit cleanup: tests require explicit launcher ownership.
        self.events.append('context_exit')

    def poll(self):
        return self.code

    def kill(self):
        self.events.append('kill')
        if self.kill_error:
            raise OSError('injected kill failure')
        self.code = 1

    def wait(self, timeout=None):
        self.events.append(('wait', timeout))
        if self.wait_error or self.code is None:
            raise subprocess.TimeoutExpired('fake', timeout)
        return self.code


class LauncherLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT / '.tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.streams = []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.popen = self.stack.enter_context(patch('subprocess.Popen', side_effect=self.start))
        self.dialogs = self.stack.enter_context(patch.object(launcher, 'visible_dialogs', return_value=[]))
        self.sleep = self.stack.enter_context(patch.object(launcher.time, 'sleep', return_value=None))
        self.process = FakeProcess(0)

    def start(self, command, **kwargs):
        self.streams.extend([kwargs['stdout'], kwargs['stderr']])
        for suffix in ('raw', 'log'):
            (kwargs['cwd'] / ('circuit.' + suffix)).write_text('SYNTHETIC ONLY')
        return self.process

    def run_launch(self):
        return launcher.launch('FAKE_ONLY.exe', self.root / 'op', 'synthetic', 1,
                               configparser.ConfigParser())

    def evidence(self):
        self.assertTrue(all(s.closed for s in self.streams))
        return json.loads((self.root / 'op/execution.json').read_text())

    def test_normal_exit(self):
        self.run_launch()
        e = self.evidence()
        self.assertEqual(e['return_code'], 0)
        self.assertIsNone(e['failure'])
        self.assertNotIn('kill', self.process.events)

    def test_nonzero_exit_is_recorded_failure(self):
        self.process.code = 7
        with self.assertRaises(RuntimeError):
            self.run_launch()
        e = self.evidence()
        self.assertEqual(e['return_code'], 7)
        self.assertTrue(e['failure'])

    def test_start_failure_known_not_started_and_charged_reservation(self):
        self.popen.side_effect = OSError('injected start failure')
        ledger = LaunchLedger(self.root, 1, 1, launcher.launch, 'synthetic_fixture')
        with self.assertRaises(OSError):
            ledger.execute('candidate', 'candidate_000', 'dc', 'FAKE_ONLY.exe',
                           self.root / 'op', '', 1, configparser.ConfigParser())
        e = self.evidence()
        self.assertIs(e['process_started'], False)
        self.assertIsNone(e['return_code'])
        self.assertIs(ledger.attempts[0]['process_started'], False)
        self.assertEqual(ledger.totals()['reserved_attempts'], 1)
        self.assertEqual(ledger.totals()['unconfirmed_executor_attempts'], 0)

    def test_timeout_kills_and_waits(self):
        self.process.code = None
        with patch.object(launcher.time, 'monotonic', side_effect=[0, 2, 3]):
            with self.assertRaises(RuntimeError):
                self.run_launch()
        self.assertIn('kill', self.process.events)
        self.assertTrue(any(isinstance(e, tuple) and e[0] == 'wait' for e in self.process.events))
        self.assertIn('Timeout', self.evidence()['failure'])

    def test_dialog_kills_and_preserves_text(self):
        self.process.code = None
        self.dialogs.return_value = ['injected dialog']
        with self.assertRaises(RuntimeError):
            self.run_launch()
        self.assertIn('kill', self.process.events)
        self.assertIn('injected dialog', self.evidence()['failure'])

    def test_active_interrupt_cleans_records_and_reraises(self):
        self.process.code = None
        self.sleep.side_effect = KeyboardInterrupt('injected interrupt')
        ledger = LaunchLedger(self.root, 1, 1, launcher.launch, 'synthetic_fixture')
        with self.assertRaises(KeyboardInterrupt):
            ledger.execute('candidate', 'candidate_000', 'dc', 'FAKE_ONLY.exe',
                           self.root / 'op', '', 1, configparser.ConfigParser())
        self.assertIn('kill', self.process.events)
        e = self.evidence()
        self.assertTrue(e['process_started'])
        self.assertTrue(e['process_terminated'])
        self.assertIn('KeyboardInterrupt', e['failure'])
        self.assertTrue(ledger.attempts[0]['process_started'])
        self.assertEqual(ledger.attempts[0]['state'], 'failed')
        self.assertEqual(self.popen.call_count, 1)

    def test_monitor_exception_cleans_and_preserves_cause(self):
        self.process.code = None
        self.dialogs.side_effect = ValueError('injected monitor failure')
        with self.assertRaisesRegex(ValueError, 'monitor failure'):
            self.run_launch()
        self.assertIn('kill', self.process.events)
        self.assertIn('monitor failure', self.evidence()['failure'])

    def test_cleanup_failure_is_bounded_and_does_not_mask_interrupt(self):
        self.process = FakeProcess(None, kill_error=True, wait_error=True)
        self.sleep.side_effect = KeyboardInterrupt('original interrupt')
        ledger = LaunchLedger(self.root, 1, 1, launcher.launch, 'synthetic_fixture')
        with self.assertRaisesRegex(KeyboardInterrupt, 'original interrupt'):
            ledger.execute('candidate', 'candidate_000', 'dc', 'FAKE_ONLY.exe',
                           self.root / 'op', '', 1, configparser.ConfigParser())
        e = self.evidence()
        self.assertTrue(e['process_started'])
        self.assertFalse(e['process_terminated'])
        self.assertIsNone(e['return_code'])
        self.assertEqual(len(e['cleanup_errors']), 2)
        self.assertTrue(ledger.attempts[0]['process_started'])
        waits = [x[1] for x in self.process.events if isinstance(x, tuple)]
        self.assertTrue(waits and all(x is not None and 0 < x <= 5 for x in waits))
        self.assertEqual(self.popen.call_count, 1)

    def test_interruption_inside_popen_keeps_start_unknown(self):
        self.popen.side_effect = KeyboardInterrupt('inside Popen')
        with self.assertRaises(KeyboardInterrupt):
            self.run_launch()
        e = self.evidence()
        self.assertIsNone(e['process_started'])
        self.assertIsNone(e['return_code'])
        self.assertFalse(e['process_terminated'])

    def test_metadata_write_failure_preserves_interrupt_and_closes_streams(self):
        self.process.code = None
        self.sleep.side_effect = KeyboardInterrupt('primary interrupt')
        original = Path.write_text

        def write(path, *args, **kwargs):
            if path.name == 'execution.json':
                raise OSError('injected disk error')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'write_text', write):
            with self.assertRaisesRegex(KeyboardInterrupt, 'primary interrupt') as caught:
                self.run_launch()
        self.assertEqual(self.process.code, 1)
        self.assertTrue(all(s.closed for s in self.streams))
        self.assertIn('metadata write failed', caught.exception.__notes__[0])
        self.assertFalse((self.root / 'op/execution.json').exists())

    def test_zero_exit_missing_raw_is_not_success(self):
        def start_without_outputs(command, **kwargs):
            self.streams.extend([kwargs['stdout'], kwargs['stderr']])
            return self.process
        self.popen.side_effect = start_without_outputs
        with self.assertRaises(RuntimeError):
            self.run_launch()
        e = self.evidence()
        self.assertEqual(e['return_code'], 0)
        self.assertIn('missing output', e['failure'])

    def test_interrupted_candidate_preserves_budget_mask_and_no_ac(self):
        self.process.code = None
        self.sleep.side_effect = KeyboardInterrupt('candidate interruption')
        evaluator = SpiceEvaluator(Path('FAKE_ONLY.exe'), configparser.ConfigParser(),
                                   executor=launcher.launch, evidence_kind='synthetic_fixture')
        run = Experiment(self.root / 'experiment', evaluator, candidate_limit=1, launch_limit=2)
        with self.assertRaises(KeyboardInterrupt):
            run.submit({'RD_ohm': 2000, 'VBIAS_V': 2})
        record = json.loads((run.root / 'evaluations.json').read_text())['records'][0]
        self.assertEqual(record['row']['status'], 'interrupted')
        self.assertFalse(any(record['observation']['mask'].values()))
        self.assertFalse(record['row']['optimization_feasible'])
        self.assertEqual(len(run.records), 1)
        self.assertEqual(run.budget.totals()['reserved_attempts'], 1)
        self.assertEqual(run.budget.totals()['actual_spice_process_launches'], 0)
        self.assertTrue(run.budget.attempts[0]['process_started'])
        self.assertFalse((run.root / 'candidate_000/ac').exists())
        self.assertEqual(self.process.code, 1)
        self.assertTrue(all(s.closed for s in self.streams))

    def test_start_failure_candidate_is_failed_not_free_or_valid(self):
        self.popen.side_effect = OSError('candidate start failure')
        evaluator = SpiceEvaluator(Path('FAKE_ONLY.exe'), configparser.ConfigParser(),
                                   executor=launcher.launch, evidence_kind='synthetic_fixture')
        run = Experiment(self.root / 'experiment', evaluator, candidate_limit=1, launch_limit=2)
        record = run.submit({'RD_ohm': 2000, 'VBIAS_V': 2})
        self.assertEqual(record['row']['status'], 'simulation_failed')
        self.assertFalse(any(record['observation']['mask'].values()))
        self.assertFalse(record['row']['analyses']['dc']['executed'])
        self.assertEqual(len(run.records), 1)
        self.assertEqual(run.budget.totals()['reserved_attempts'], 1)
        self.assertFalse(run.budget.attempts[0]['process_started'])
        self.assertEqual(self.popen.call_count, 1)


if __name__ == '__main__':
    unittest.main()
