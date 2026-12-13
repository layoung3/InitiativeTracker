"""Disconnected hotspot recovery tests; all NetworkManager calls are fixtures."""
import importlib.machinery
import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('r2a_disconnected', str(ROOT / 'initiativetracker-network-control'))
spec = importlib.util.spec_from_loader(loader.name, loader)
control = importlib.util.module_from_spec(spec)
loader.exec_module(control)
AP = 'a2345678-1234-1234-1234-123456789abc'
OTHER = 'b2345678-1234-1234-1234-123456789abc'
FIELDS = '\n'.join([control.RECOVERY, control.DEVICE, 'ap', 'shared', '10.84.0.1/24', 'disabled'])


class DisconnectedRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.active = '--'
        self.device_state = '30 (disconnected)'
        self.profile_rows = AP + ':' + control.RECOVERY
        self.profile_fields = FIELDS
        self.activated_uuid = AP
        self.enabled = True
        self.pending = False
        self.patches = [
            patch.object(control, 'enabled', side_effect=lambda: self.enabled),
            patch.object(control, 'pending_return', side_effect=lambda: self.pending),
            patch.object(control, 'command', side_effect=self.command)
        ]
        for fixture in self.patches:
            fixture.start()
            self.addCleanup(fixture.stop)

    def command(self, *args, **kwargs):
        self.calls.append(args)
        if args == ('-t', '-f', 'UUID,NAME', 'connection', 'show'):
            return self.profile_rows
        if args[:3] == ('--escape', 'no', '-g'):
            self.assertEqual(args[-2:], ('uuid', AP))
            return self.profile_fields
        if args == ('-g', 'GENERAL.CONNECTION', 'device', 'show', control.DEVICE):
            return self.active
        if args == ('-g', 'GENERAL.STATE', 'device', 'show', control.DEVICE):
            return self.device_state
        if args[:4] == ('--wait', '25', 'connection', 'up'):
            self.assertEqual(args[4:], ('uuid', AP, 'ifname', control.DEVICE))
            self.active = control.RECOVERY
            self.device_state = '100 (connected)'
            return ''
        if args == ('-t', '-f', 'UUID,DEVICE', 'connection', 'show', '--active'):
            return self.activated_uuid + ':' + control.DEVICE
        raise AssertionError(args)

    def activated(self):
        return any(call[:4] == ('--wait', '25', 'connection', 'up') for call in self.calls)

    def test_fully_disconnected_recovery_checks_exact_profile_and_active_uuid(self):
        with redirect_stdout(io.StringIO()) as stdout:
            control.disconnected_hotspot(None)
        self.assertTrue(self.activated())
        self.assertIn('EXECUTED_ACTION=HOTSPOT_RECOVERED', stdout.getvalue())

    def test_active_or_associating_connection_is_never_interrupted(self):
        for active, device in [('Saved network', '100 (connected)'), ('--', '50 (config)'), ('--', '20 (unavailable)')]:
            with self.subTest(active=active, device=device):
                self.active, self.device_state = active, device
                self.calls.clear()
                with self.assertRaisesRegex(ValueError, 'not fully disconnected'):
                    control.disconnected_hotspot(None)
                self.assertFalse(self.activated())

    def test_gates_and_pending_journals_refuse_recovery(self):
        self.enabled = False
        with self.assertRaises(PermissionError):
            control.disconnected_hotspot(None)
        self.enabled = True
        self.pending = True
        with self.assertRaisesRegex(ValueError, 'another transition'):
            control.disconnected_hotspot(None)
        self.pending = False
        with self.assertRaisesRegex(ValueError, 'another transition'):
            control.disconnected_hotspot({'state': 'pending'})
        self.assertEqual(self.calls, [])

    def test_missing_duplicate_or_changed_hotspot_profile_refused(self):
        for rows, fields in [('', FIELDS), (self.profile_rows + '\n' + OTHER + ':' + control.RECOVERY, FIELDS),
                             (self.profile_rows, FIELDS.replace('shared', 'auto'))]:
            with self.subTest(rows=rows, fields=fields):
                self.profile_rows, self.profile_fields = rows, fields
                self.calls.clear()
                with self.assertRaises(ValueError):
                    control.disconnected_hotspot(None)
                self.assertFalse(self.activated())

    def test_unverified_activation_never_reports_success(self):
        self.activated_uuid = OTHER
        with redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaisesRegex(RuntimeError, 'not verified'):
                control.disconnected_hotspot(None)
        self.assertTrue(self.activated())
        self.assertNotIn('HOTSPOT_RECOVERED', stdout.getvalue())

    def test_empty_connection_readout(self):
        self.active = ''
        self.assertEqual(control.current(), '')


if __name__ == '__main__':
    unittest.main()
