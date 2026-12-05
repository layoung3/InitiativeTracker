"""Pure process/state fixtures: no graphical session, network changes or updater."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('shell', Path(__file__).resolve().parents[1] / 'physical_recovery_shell.py')
shell = importlib.util.module_from_spec(spec)
spec.loader.exec_module(shell)
HTTPS = 'https://hub-fixture.owner-domain.org/setup'


class RecoveryShellTests(unittest.TestCase):
    def setUp(self):
        self.probe = Mock(return_value=HTTPS)
        self.updater = Mock()
        self.updater.poll.return_value = None
        self.browser = Mock()
        self.browser.poll.return_value = None
        self.spawn = Mock(side_effect=[self.updater, self.browser] + [self.browser] * 8)
        self.stop = Mock()
        self.args = Mock(side_effect=lambda target: ['fixture-chromium', target])
        self.session = shell.RecoverySession(self.probe, self.args, self.spawn, self.stop)

    def ready(self):
        self.session.step()
        self.updater.poll.return_value = 0
        self.session.step()

    def test_offline_start_then_single_update_before_browser(self):
        self.probe.return_value = None
        self.session.step(home=True)
        self.spawn.assert_not_called()
        self.probe.return_value = HTTPS
        self.ready()
        self.assertEqual(self.spawn.call_args_list[0].args[0], [shell.CHECKER])
        self.assertEqual(self.spawn.call_args_list[1].args[0], ['fixture-chromium', HTTPS])
        self.session.step(home=True)
        self.stop.assert_called_once_with(self.browser)
        self.assertEqual(self.spawn.call_count, 3)

    def test_home_never_interrupts_updater(self):
        self.session.step()
        self.probe.return_value = None
        self.session.step(home=True)
        self.stop.assert_not_called()
        self.spawn.assert_called_once_with([shell.CHECKER])
        self.session.close()
        self.stop.assert_not_called()

    def test_transient_failure_keeps_browser_sustained_failure_recovers(self):
        self.ready()
        self.probe.return_value = None
        self.session.step()
        self.probe.return_value = HTTPS
        self.session.step()
        self.stop.assert_not_called()
        self.probe.return_value = None
        for _ in range(3):
            self.session.step()
        self.stop.assert_called_once_with(self.browser)
        self.assertIsNone(self.session.browser)
        self.probe.return_value = HTTPS
        self.session.step()
        self.assertEqual(self.spawn.call_count, 3)

    def test_tls_outage_uses_read_only_local_target_and_explicit_home_restores_tls(self):
        self.ready()
        self.probe.return_value = shell.HTTP_SETUP
        for _ in range(3):
            result = self.session.step()
        self.assertIn('HTTP recovery only', result)
        self.args.assert_called_with(shell.HTTP_SETUP)
        self.probe.return_value = HTTPS
        self.assertIn('HTTP recovery only', self.session.step())
        self.assertEqual(self.spawn.call_count, 3)
        self.session.step(home=True)
        self.args.assert_called_with(HTTPS)
        self.assertEqual(self.spawn.call_count, 4)

    def test_crashed_browser_is_reopened_without_rechecking_updates(self):
        self.ready()
        self.browser.poll.return_value = 1
        self.session.step()
        self.assertEqual(self.spawn.call_count, 3)
        self.assertEqual(sum(c.args[0] == [shell.CHECKER] for c in self.spawn.call_args_list), 1)

    def test_network_status_is_independent_and_no_mutation_is_accepted(self):
        reader = Mock(return_value={'active': 'Fixture Wi-Fi', 'hotspotState': 'completed', 'returnState': 'none'})
        self.assertIn('Fixture Wi-Fi', shell.network_readout(reader))
        reader.assert_called_once_with('status')
        reader.side_effect = OSError('unavailable')
        self.assertIn('No network change was attempted', shell.network_readout(reader))
        with self.assertRaises(ValueError):
            shell.read_console('begin-hotspot', '/does-not-exist')


    def test_native_client_rejects_unknown_action_or_invalid_identity_before_connection(self):
        for action, identity in (('other', None), ('begin-hotspot', 'unexpected'),
                                 ('confirm-return', None), ('cancel-hotspot', 'not-a-uuid'),
                                 ('begin-return', 'A2345678-1234-1234-1234-123456789ABC')):
            with self.subTest(action=action), self.assertRaises(ValueError):
                shell.console_request(action, identity, '/does-not-exist')


if __name__ == '__main__':
    unittest.main()
