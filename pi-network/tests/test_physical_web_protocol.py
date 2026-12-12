"""Exact-state protocol fixtures; no live NetworkManager/systemd, credentials or root files."""
import hashlib
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('physical_web_socketd', str(ROOT / 'initiativetracker-network-socketd'))
spec = importlib.util.spec_from_loader(loader.name, loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)
TRANSITION = '12345678-1234-1234-1234-123456789abc'


class PhysicalWebTests(unittest.TestCase):
    def raw(self, action, value=None):
        return json.dumps({'action': action, 'uuid': value})

    def conn(self, action, value=None, uid=1234):
        conn = MagicMock()
        conn.getsockopt.return_value = struct.pack('3i', 101, uid, 100)
        conn.recv.return_value = (self.raw(action, value) + '\n').encode()
        return conn

    def handle(self, conn):
        with patch.object(mod.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=1234)):
            return mod.handle(conn)

    def test_exact_allowlist_and_canonical_uuid(self):
        for action in mod.PHYSICAL_NO_ID:
            self.assertEqual(mod.parse_physical_request(self.raw(mod.PHYSICAL_PREFIX + action)), (action, None))
            with self.assertRaises(ValueError):
                mod.parse_physical_request(self.raw(mod.PHYSICAL_PREFIX + action, TRANSITION))
        for action in mod.PHYSICAL_ID:
            self.assertEqual(mod.parse_physical_request(self.raw(mod.PHYSICAL_PREFIX + action, TRANSITION)), (action, TRANSITION))
            for bad in (None, 'bad-uuid', TRANSITION.upper(), {'id': TRANSITION}):
                with self.assertRaises(ValueError):
                    mod.parse_physical_request(self.raw(mod.PHYSICAL_PREFIX + action, bad))

    def test_no_generic_dispatch_or_client_asserted_physical_authority(self):
        for action in ('exec', 'stage-wifi', 'rotate-hotspot-password', 'restart-desktop', 'read-file'):
            with self.assertRaises(ValueError):
                mod.parse_physical_request(self.raw(mod.PHYSICAL_PREFIX + action))
        for raw in (
            '{"action":"physical-v1-snapshot","uuid":null,"physical":true}',
            '{"action":"physical-v1-snapshot","uuid":null,"uuid":null}',
        ):
            with self.assertRaises(ValueError):
                mod.parse_physical_request(raw)

    def test_gate_absent_and_malformed_refuse_physical_before_module_load(self):
        for value, exc in ((None, PermissionError), (b'bad', PermissionError)):
            with patch.object(mod, 'protected_read', return_value=value), \
                 patch.object(mod, 'verified_physical_module') as native:
                with self.assertRaises(exc):
                    self.handle(self.conn('physical-v1-snapshot'))
                native.assert_not_called()

    def test_gate_armed_legacy_mutations_rejected_but_reads_preserved(self):
        with patch.object(mod, 'physical_gate_armed', return_value=True), \
             patch.object(mod.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run, \
             patch.object(mod, 'private_hotspot_payload', return_value='fixture') as qr:
            for action, value in (
                ('begin-return', TRANSITION), ('begin-hotspot', None),
                ('confirm-hotspot', None), ('confirm-return', None),
                ('provision-wifi', {'ssid': 'fixture', 'password': 'fixturepassword'}),
                ('rotate-hotspot-password', {'password': 'fixturepassword'}),
            ):
                with self.assertRaises(PermissionError):
                    self.handle(self.conn(action, value))
            run.assert_not_called()
            self.assertEqual(self.handle(self.conn('status')), {'ok': True})
            self.assertEqual(self.handle(self.conn('hotspot-join-qr')), {'ok': True, 'wifiQr': 'fixture'})
            run.assert_called_once()
            qr.assert_called_once()

    def test_gate_absent_preserves_existing_legacy_action(self):
        with patch.object(mod, 'physical_gate_armed', return_value=False), \
             patch.object(mod.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(self.handle(self.conn('confirm-return')), {'ok': True})
            self.assertEqual(run.call_args.args[0], [mod.HELPER, 'confirm-return'])

    def test_wrong_peer_rejected_before_gate_or_native_dispatch(self):
        with patch.object(mod, 'physical_gate_armed') as gate:
            with self.assertRaises(PermissionError):
                self.handle(self.conn('physical-v1-snapshot', uid=1235))
            gate.assert_not_called()

    def test_snapshot_uses_read_only_native_state_and_profiles(self):
        native = Mock()
        native.status.return_value = {'active': 'Fixture', 'hotspotState': 'completed'}
        native.saved.return_value = [{'uuid': TRANSITION, 'name': 'Fixture'}]
        with patch.object(mod, 'physical_gate_armed', return_value=True), \
             patch.object(mod, 'verified_physical_module', return_value=native):
            self.assertEqual(self.handle(self.conn('physical-v1-snapshot')), {
                'ok': True, 'state': native.status.return_value, 'profiles': native.saved.return_value})
        native.status.assert_called_once_with()
        native.saved.assert_called_once_with()
        native.dispatch.assert_not_called()

    def test_mutations_use_exact_native_dispatch_and_keep_refusal(self):
        native = Mock()
        native.dispatch.return_value = {'ok': False}
        with patch.object(mod, 'physical_gate_armed', return_value=True), \
             patch.object(mod, 'verified_physical_module', return_value=native):
            for action in mod.PHYSICAL_ID:
                self.assertEqual(self.handle(self.conn(mod.PHYSICAL_PREFIX + action, TRANSITION)), {'ok': False})
                native.dispatch.assert_called_with(action, TRANSITION)
            for action in mod.PHYSICAL_NO_ID[1:]:
                self.assertEqual(self.handle(self.conn(mod.PHYSICAL_PREFIX + action)), {'ok': False})
                native.dispatch.assert_called_with(action, None)
        native.status.assert_not_called()
        native.saved.assert_not_called()

    def test_version_pin_and_independent_console_policy(self):
        source = (ROOT / 'physical_console_recovery.py').read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), mod.PHYSICAL_SHA256)
        with patch.object(mod, 'protected_read', return_value=b'unknown'):
            with self.assertRaises(PermissionError):
                mod.verified_physical_module()
        # Only the reviewed module is loaded; its main/socket loop is not run.
        with patch.object(mod, 'protected_read', return_value=source), \
             patch.object(mod.types, 'ModuleType', wraps=mod.types.ModuleType) as factory, \
             patch('builtins.exec') as execute:
            native = MagicMock()
            factory.return_value = native
            self.assertIs(mod.verified_physical_module(), native)
            execute.assert_called_once()
            native.read_policy.assert_called_once_with()

    def test_stage_wifi_exact_shape_and_native_dispatch(self):
        credentials = {'ssid': 'Fixture Wi-Fi', 'password': 'fixture passphrase'}
        native = Mock()
        native.validate_credentials.return_value = credentials
        native.dispatch.return_value = {'ok': True, 'saved': True, 'uuid': TRANSITION}
        with patch.object(mod, 'physical_gate_armed', return_value=True), \
             patch.object(mod, 'verified_physical_module', return_value=native):
            self.assertEqual(self.handle(self.conn('physical-v1-stage-wifi', credentials)), native.dispatch.return_value)
            native.validate_credentials.assert_called_once_with(credentials)
            native.dispatch.assert_called_once_with('stage-wifi', credentials)
        with patch.object(mod, 'physical_gate_armed', return_value=False), \
             patch.object(mod, 'verified_physical_module') as loader:
            with self.assertRaises(PermissionError):
                self.handle(self.conn('physical-v1-stage-wifi', credentials))
            loader.assert_not_called()

    def test_stage_wifi_rejects_bad_fields_and_credentials(self):
        for payload in (
            None, {}, {'ssid': 'x', 'password': 'short'},
            {'ssid': 'x', 'password': 'a' * 64, 'activate': True},
            {'ssid': 'x' * 33, 'password': 'password00'},
            {'ssid': 'x', 'password': 'z' * 64},
            {'ssid': 'x\n', 'password': 'password00'},
            {'ssid': 'x', 'password': 'password\n'},
        ):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                mod.parse_physical_request(self.raw('physical-v1-stage-wifi', payload))
        valid = {'ssid': 'Fixture', 'password': 'a' * 64}
        self.assertEqual(mod.parse_physical_request(self.raw('physical-v1-stage-wifi', valid)),
                         ('stage-wifi', valid))

    def test_bounded_response_is_refused_not_truncated(self):
        conn = self.conn('physical-v1-snapshot')
        with patch.object(mod, 'handle', return_value={'ok': True, 'data': 'a' * mod.MAX_REPLY}):
            mod.serve_connection(conn)
        self.assertEqual(json.loads(conn.sendall.call_args.args[0]), {'ok': False})


if __name__ == '__main__':
    unittest.main()
