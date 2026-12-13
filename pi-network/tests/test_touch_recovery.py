"""Pure policy fixtures; never touch real USB, systemd, or network settings."""
import importlib.machinery
import importlib.util
from pathlib import Path
import unittest
from contextlib import contextmanager
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / 'initiativetracker-touch-recovery'
loader = importlib.machinery.SourceFileLoader('touch_recovery', str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)


class TouchRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.policy = {'usb_port': '1-2', 'vendor': '0712', 'product': '000a',
                       'uid': 1000, 'enabled': False}
        self.state = None

    def sample(self, t, generation='a', desktop='10:100', boot='one'):
        self.state, decision = mod.observe(self.state, boot=boot, policy=self.policy,
                                          generation=generation, desktop=desktop, now=t)
        return decision

    def baseline(self):
        self.assertEqual(self.sample(0), 'WAIT_STABLE')
        self.assertEqual(self.sample(10), 'WAIT_STABLE')
        self.assertEqual(self.sample(20), 'BASELINE')

    def change(self, t, generation, desktop='10:100'):
        self.assertEqual(self.sample(t, generation, desktop), 'WAIT_STABLE')
        self.assertEqual(self.sample(t + 10, generation, desktop), 'WAIT_STABLE')
        return self.sample(t + 20, generation, desktop)

    def test_default_observes_and_never_requests_restart(self):
        self.baseline()
        self.assertEqual(self.change(30, 'b'), 'WOULD_RESTART')
        self.assertEqual(self.sample(60, 'b'), 'WOULD_RESTART')
        self.assertEqual(self.state['attempts'], [])

    def test_armed_new_generation_one_attempt(self):
        self.policy['enabled'] = True
        self.baseline()
        self.assertEqual(self.change(30, 'b'), 'RESTART_READY')
        self.state = mod.consume(self.state, 50)
        self.assertEqual(self.sample(60, 'b'), 'HEALTHY_GENERATION')
        self.assertEqual(self.state['attempts'], [50])

    def test_missing_or_flapping_device_does_not_restart(self):
        self.policy['enabled'] = True
        self.baseline()
        self.assertEqual(self.sample(30, None), 'WAIT_DEVICE_OR_DESKTOP')
        self.assertEqual(self.sample(40, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(50, None), 'WAIT_DEVICE_OR_DESKTOP')
        self.assertEqual(self.sample(60, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(70, 'a'), 'WAIT_STABLE')
        self.assertEqual(self.sample(80, 'a'), 'WAIT_STABLE')
        self.assertEqual(self.sample(90, 'a'), 'HEALTHY_GENERATION')

    def test_manual_desktop_restart_establishes_new_baseline(self):
        self.policy['enabled'] = True
        self.baseline()
        self.assertEqual(self.change(30, 'b', '11:200'), 'BASELINE')

    def test_long_sampling_gap_requires_fresh_stability(self):
        self.policy['enabled'] = True
        self.baseline()
        self.assertEqual(self.sample(30, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(100, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(110, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(120, 'b'), 'RESTART_READY')

    def test_cooldown_and_per_boot_cap(self):
        self.policy['enabled'] = True
        self.baseline()
        self.assertEqual(self.change(30, 'b'), 'RESTART_READY')
        self.state = mod.consume(self.state, 50)
        self.assertEqual(self.change(60, 'c'), 'COOLDOWN')
        for t in range(90, 350, 10):
            self.assertEqual(self.sample(t, 'c'), 'COOLDOWN')
        self.assertEqual(self.sample(350, 'c'), 'RESTART_READY')
        self.state = mod.consume(self.state, 350)
        self.assertEqual(self.change(360, 'd'), 'BOOT_LIMIT')
        self.assertEqual(self.sample(0, 'd', boot='two'), 'WAIT_STABLE')
        self.assertEqual(self.state['attempts'], [])

    def test_arming_discards_observe_only_pending_incident(self):
        self.baseline()
        self.assertEqual(self.change(30, 'b'), 'WOULD_RESTART')
        self.policy['enabled'] = True
        self.assertEqual(self.sample(60, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(70, 'b'), 'WAIT_STABLE')
        self.assertEqual(self.sample(80, 'b'), 'BASELINE')

    def test_no_desktop_is_not_proof_of_usb_recovery(self):
        self.policy['enabled'] = True
        self.baseline()
        self.assertEqual(self.sample(30, 'b', None), 'WAIT_DEVICE_OR_DESKTOP')
        self.assertEqual(self.sample(40, 'b', None), 'WAIT_DEVICE_OR_DESKTOP')
        self.assertEqual(self.change(50, 'b'), 'RESTART_READY')

    def test_invalid_state_fails_closed(self):
        self.baseline()
        self.state['attempts'] = [9999]
        with self.assertRaises(ValueError):
            self.sample(30)

    def test_tick_only_schedules_fixed_desktop_job_after_guard_and_receipt(self):
        state = {'candidate': 'b', 'desktop': '10:100', 'baseline': 'a', 'attempts': []}
        self.policy['enabled'] = True
        for permitted, changed in ((False, False), (True, True), (True, False)):
            @contextmanager
            def guard():
                yield permitted
            with patch.object(mod, 'load_policy', return_value=self.policy), \
                 patch.object(mod.Path, 'read_text', return_value='fixture-boot'), \
                 patch.object(mod, 'read_json', return_value=None), \
                 patch.object(mod, 'observe', return_value=(state, 'RESTART_READY')), \
                 patch.object(mod, 'device_generation', return_value='c' if changed else 'b'), \
                 patch.object(mod, 'desktop_epoch', return_value='10:100'), \
                 patch.object(mod, 'updater_running', return_value=False), \
                 patch.object(mod, 'recovery_guards', guard), \
                 patch.object(mod, 'write_state') as write, \
                 patch.object(mod, 'command') as command:
                mod.tick()
                if not permitted or changed:
                    command.assert_not_called()
                    self.assertEqual(write.call_count, 1)
                else:
                    command.assert_called_once_with('/usr/bin/systemctl', '--no-block', 'restart', mod.LIGHTDM)
                    self.assertEqual(write.call_count, 2)
                    self.assertEqual(write.call_args.args[0]['baseline'], 'b')
                    self.assertEqual(len(write.call_args.args[0]['attempts']), 1)


if __name__ == '__main__':
    unittest.main()
