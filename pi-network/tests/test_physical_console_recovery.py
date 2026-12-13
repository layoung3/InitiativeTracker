"""No real NetworkManager, systemd, privileged paths, or Wi-Fi mutations."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import unittest
from unittest.mock import MagicMock, Mock

spec = importlib.util.spec_from_file_location('console', Path(__file__).resolve().parents[1] / 'physical_console_recovery.py')
console = importlib.util.module_from_spec(spec)
spec.loader.exec_module(console)
UID = '12345678-1234-1234-1234-123456789abc'
TRANSITION = 'a2345678-1234-1234-1234-123456789abc'


class ConsoleTests(unittest.TestCase):
    def runner(self, active='Fixture Wi-Fi', recovery='completed', returning='none', timer='active', confirmation='CONFIRMED'):
        def execute(argv, timeout=15):
            if argv == [console.CONTROL, 'status']:
                return f'ACTIVE_PROFILE={active}\nJOURNAL_STATE={recovery}\nN64C_LIVE_ENABLED=true\nTRANSITION_ID={TRANSITION}'
            if argv == [console.RETURN, 'status']:
                return f'ACTIVE_PROFILE={active}\nRETURN_JOURNAL_STATE={returning}\nRETURN_SWITCH_ENABLED=true\nRETURN_TRANSITION_ID={TRANSITION}'
            if argv == [console.RETURN, 'list-saved']:
                return 'SAVED_WIFI=' + json.dumps([{'uuid': UID, 'name': 'Fixture Wi-Fi'}])
            if argv[:2] == ['/usr/bin/systemctl', 'is-active']:
                return timer
            if argv == [console.RETURN, 'confirm', '--transition-id', TRANSITION]:
                return 'RETURN_ACTION=' + confirmation
            if argv == [console.RETURN, 'cancel', '--transition-id', TRANSITION]:
                return 'RETURN_ACTION=ROLLED_BACK_TO_PRIVATE_HOTSPOT'
            if argv == [console.CONTROL, 'recover-hotspot', '--execute', 'CONFIRM_RECOVERY']:
                return 'EXECUTED_ACTION=HOTSPOT_RECOVERED'
            if argv == [console.CONTROL, 'confirm', '--transition-id', TRANSITION]:
                return 'EXECUTED_ACTION=CONFIRMED'
            if argv == [console.CONTROL, 'cancel', '--transition-id', TRANSITION]:
                return 'EXECUTED_ACTION=ALREADY_RECOVERED'
            if argv == [console.BRIDGE, 'begin-hotspot'] or argv == [
                '/usr/bin/systemd-run', '--unit=initiativetracker-web-return', '--collect',
                '--property=Type=oneshot', console.RETURN, 'begin', '--uuid', UID, '--seconds', '180']:
                return 'REQUEST_ACCEPTED'
            raise AssertionError(argv)
        return Mock(side_effect=execute)

    def test_parser_rejects_shell_unknown_fields_duplicate_fields_and_bad_uuid(self):
        for raw in (b'{"action":"status","uuid":null,"cmd":"sh"}',
                    b'{"action":"status","action":"begin-hotspot","uuid":null}',
                    b'{"action":"begin-return","uuid":"--help"}',
                    b'{"action":"provision-wifi","uuid":null}',
                    b'{"action":"status","uuid":true}', b'x' * 1025):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                console.parse_request(raw)
        self.assertEqual(console.parse_request(json.dumps({'action':'begin-return','uuid':UID}).encode()), ('begin-return', UID))

    def test_status_and_saved_list_are_read_only(self):
        runner = self.runner()
        self.assertEqual(console.dispatch('status', None, runner)['active'], 'Fixture Wi-Fi')
        self.assertEqual(console.dispatch('list-saved', None, runner)['profiles'][0]['uuid'], UID)
        self.assertFalse(any(call.args[0][0] == console.BRIDGE for call in runner.call_args_list))

    def test_begin_actions_use_fixed_bridge_commands(self):
        runner = self.runner()
        self.assertTrue(console.dispatch('begin-hotspot', None, runner)['requested'])
        runner.assert_any_call([console.BRIDGE, 'begin-hotspot'])
        runner = self.runner(active=console.HOTSPOT)
        self.assertTrue(console.dispatch('begin-return', UID, runner)['requested'])
        runner.assert_any_call(['/usr/bin/systemd-run', '--unit=initiativetracker-web-return',
                                '--collect', '--property=Type=oneshot', console.RETURN, 'begin',
                                '--uuid', UID, '--seconds', '180'])

    def test_pending_transition_missing_timer_or_unknown_uuid_refuses_switch(self):
        for runner, action, uuid in ((self.runner(returning='pending'), 'begin-hotspot', None),
                                     (self.runner(timer='inactive'), 'begin-hotspot', None),
                                     (self.runner(active=console.HOTSPOT), 'begin-return', '00000000-0000-0000-0000-000000000001')):
            with self.assertRaises(RuntimeError):
                console.dispatch(action, uuid, runner)
            self.assertFalse(any(call.args[0][0] == console.BRIDGE for call in runner.call_args_list))

    def test_expired_return_rollback_is_not_reported_as_confirmation(self):
        runner = self.runner(returning='pending', confirmation='ROLLED_BACK_TO_PRIVATE_HOTSPOT')
        self.assertFalse(console.dispatch('confirm-return', TRANSITION, runner)['ok'])
        runner = self.runner(active=console.HOTSPOT, recovery='pending')
        self.assertTrue(console.dispatch('confirm-hotspot', TRANSITION, runner)['ok'])

    def test_exact_identity_required_for_confirmation_and_cancellation(self):
        for action, runner in (
            ('confirm-hotspot', self.runner(active=console.HOTSPOT, recovery='pending')),
            ('cancel-hotspot', self.runner(active=console.HOTSPOT, recovery='pending')),
            ('confirm-return', self.runner(returning='pending')),
            ('cancel-return', self.runner(returning='pending'))):
            with self.subTest(action=action):
                for wrong in (None, UID):
                    with self.assertRaises(RuntimeError):
                        console.dispatch(action, wrong, runner)
                self.assertTrue(all(call.args[0][1] == 'status' for call in runner.call_args_list))
                self.assertTrue(console.dispatch(action, TRANSITION, runner)['ok'])
        for action in ('confirm-hotspot', 'confirm-return', 'cancel-hotspot', 'cancel-return'):
            with self.assertRaises(ValueError):
                console.parse_request(json.dumps({'action': action, 'uuid': None}).encode())
            self.assertEqual(console.parse_request(json.dumps({'action': action, 'uuid': TRANSITION}).encode()),
                             (action, TRANSITION))

    def test_disconnected_recovery_is_explicit_and_checks_controller_receipt(self):
        runner = self.runner(active='--')
        self.assertEqual(console.parse_request(b'{"action":"recover-hotspot","uuid":null}'), ('recover-hotspot', None))
        self.assertTrue(console.dispatch('recover-hotspot', None, runner)['ok'])
        runner.assert_any_call([console.CONTROL, 'recover-hotspot', '--execute', 'CONFIRM_RECOVERY'], timeout=80)
        for runner in (self.runner(), self.runner(active='--', returning='pending'), self.runner(active='--', timer='inactive')):
            with self.assertRaises(RuntimeError):
                console.dispatch('recover-hotspot', None, runner)
            self.assertFalse(any(call.args[0][1:2] == ['recover-hotspot'] for call in runner.call_args_list))

    def test_stage_wifi_requires_stable_hotspot_and_passes_only_stdin(self):
        credentials = {'ssid': 'Fixture Wi-Fi', 'password': 'fixture passphrase'}
        request = json.dumps({'action': 'stage-wifi', 'credentials': credentials}).encode()
        self.assertEqual(console.parse_request(request), ('stage-wifi', credentials))
        runner = self.runner(active=console.HOTSPOT)
        original = runner.side_effect
        def run(argv, timeout=15, input_data=None):
            if argv == [console.PROVISION]:
                self.assertEqual(json.loads(input_data), credentials)
                return json.dumps({'uuid': UID, 'saved': True})
            self.assertIsNone(input_data)
            return original(argv, timeout)
        runner.side_effect = run
        self.assertEqual(console.dispatch('stage-wifi', credentials, runner),
                         {'ok': True, 'saved': True, 'uuid': UID})
        runner.assert_any_call([console.PROVISION], timeout=30, input_data=json.dumps(credentials))
        for refused in (self.runner(), self.runner(active=console.HOTSPOT, recovery='pending'),
                        self.runner(active=console.HOTSPOT, returning='pending')):
            with self.assertRaises(RuntimeError):
                console.dispatch('stage-wifi', credentials, refused)
            self.assertFalse(any(c.args[0] == [console.PROVISION] for c in refused.call_args_list))

    def test_native_credentials_reject_invalid_or_unexpected_fields(self):
        for value in ({'ssid': 'Fixture', 'password': 'short'},
                      {'ssid': 'Fixture', 'password': 'password00', 'extra': 1},
                      {'ssid': 'x\ninvalid', 'password': 'password00'},
                      {'ssid': 'x' * 33, 'password': 'password00'},
                      {'ssid': 'Fixture', 'password': 'z' * 64}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                console.parse_request(json.dumps({'action': 'stage-wifi', 'credentials': value}).encode())

    def test_peer_and_framing_checks(self):
        runner = self.runner()
        left, right = socket.socketpair()
        with left, right:
            right.sendall(b'{"action":"status","uuid":null}\n')
            with self.assertRaises(PermissionError):
                console.handle(left, os.getuid() + 10000, runner)
        runner.assert_not_called()
        if os.getuid() >= 1000:
            left, right = socket.socketpair()
            with left, right:
                right.sendall(b'{"action":"status","uuid":null}\nextra')
                with self.assertRaises(ValueError):
                    console.handle(left, os.getuid(), runner)
            runner.assert_not_called()
            left, right = socket.socketpair()
            with left, right:
                right.sendall(b'{"action":"status","uuid":null}\n')
                self.assertTrue(console.handle(left, os.getuid(), runner)['ok'])


    def test_resident_listener_serves_24_requests_with_one_activation(self):
        runner = self.runner()
        server = Mock()
        policy = Mock(return_value=1000)
        clients = [MagicMock() for _ in range(24)]
        for client in clients:
            client.getsockopt.return_value = struct.pack('3i', 123, 1000, 1000)
            client.recv.return_value = b'{"action":"status","uuid":null}\n'
        server.accept.side_effect = [(client, None) for client in clients] + [KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            console.serve(server, policy, runner)
        self.assertEqual(policy.call_count, 24)
        self.assertEqual(server.accept.call_count, 25)
        for client in clients:
            reply = json.loads(client.sendall.call_args.args[0])
            self.assertIs(reply['ok'], True)
            self.assertEqual(reply['active'], 'Fixture Wi-Fi')
            client.__exit__.assert_called_once()
        self.assertEqual(runner.call_count, 48)

    def test_resident_listener_survives_denial_invalid_input_and_disconnect(self):
        runner = self.runner()
        server = Mock()
        policy = Mock(side_effect=[PermissionError('fixture policy revoked'), 1000, 1000, 1000, 1000])
        clients = [MagicMock() for _ in range(5)]
        for client in clients:
            client.getsockopt.return_value = struct.pack('3i', 123, 1000, 1000)
            client.recv.return_value = b'{"action":"status","uuid":null}\n'
        clients[1].getsockopt.return_value = struct.pack('3i', 123, 1001, 1001)
        clients[2].recv.return_value = b'not JSON\n'
        clients[3].sendall.side_effect = BrokenPipeError('fixture disconnect')
        server.accept.side_effect = [(client, None) for client in clients] + [KeyboardInterrupt()]
        with self.assertRaises(KeyboardInterrupt):
            console.serve(server, policy, runner)
        self.assertEqual(policy.call_count, 5)
        for client in clients[:3]:
            self.assertEqual(json.loads(client.sendall.call_args.args[0]), {'ok': False})
        self.assertIs(json.loads(clients[-1].sendall.call_args.args[0])['ok'], True)
        self.assertEqual(runner.call_count, 4)
        for client in clients:
            client.__exit__.assert_called_once()


if __name__ == '__main__':
    unittest.main()
