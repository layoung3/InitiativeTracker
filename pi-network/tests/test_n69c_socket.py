import importlib.machinery
import importlib.util
import unittest
import json
import struct
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

p='pi-network/initiativetracker-network-socketd'
loader=importlib.machinery.SourceFileLoader('bridge_socketd',p)
spec=importlib.util.spec_from_loader(loader.name,loader)
module=importlib.util.module_from_spec(spec)
loader.exec_module(module)

class BridgeTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(module.parse_request('{"action":"status","uuid":null}')[-1], 'status')
        self.assertEqual(module.parse_request('{"action":"confirm-return","uuid":null}')[-1], 'confirm-return')
        self.assertEqual(module.parse_request('{"action":"begin-return","uuid":"c7ce4ffc-e066-3d85-8917-90322686badf"}')[-2], 'begin-return')
    def test_bad(self):
        for data in ('{"action":"exec","uuid":null}', '{"action":"status","uuid":"x"}', '{"action":"status"}', '[]', 'x'*257, '{"action":"status","uuid":null,"extra":1}'):
            with self.subTest(data=data):
                with self.assertRaises((ValueError, TypeError)):
                    module.parse_request(data)


class ResidentBridgeTests(unittest.TestCase):
    def client(self, payload=b'{"action":"status","uuid":null}\n', uid=1234):
        conn = MagicMock()
        conn.getsockopt.return_value = struct.pack('3i', 100, uid, 100)
        conn.recv.return_value = payload
        return conn

    def serve_clients(self, clients):
        server = Mock()
        server.accept.side_effect = [(conn, None) for conn in clients] + [KeyboardInterrupt()]
        with patch.object(module.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=1234)), \
             patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run:
            with self.assertRaises(KeyboardInterrupt):
                module.serve(server)
        self.assertEqual(server.accept.call_count, len(clients) + 1)
        for conn in clients:
            conn.__exit__.assert_called_once()
        return run

    def test_many_status_connections_share_one_listener(self):
        clients = [self.client() for _ in range(60)]
        run = self.serve_clients(clients)
        self.assertEqual(run.call_count, 60)
        for conn in clients:
            self.assertEqual(json.loads(conn.sendall.call_args.args[0]), {'ok': True})
        for call in run.call_args_list:
            self.assertEqual(call.args[0], [module.HELPER, 'status'])
            self.assertEqual(call.kwargs['timeout'], 38)

    def test_bad_client_and_disconnected_reply_do_not_poison_listener(self):
        clients = [
            self.client(uid=1235),
            self.client(b'{"action":"status","action":"begin-hotspot","uuid":null}\n'),
            self.client(b'{"action":[],"uuid":null}\n'),
            self.client(b'{"action":"status","uuid":null}\nextra'),
            self.client(b''),
            self.client(),
            self.client(),
        ]
        clients[-2].sendall.side_effect = BrokenPipeError('fixture disconnect')
        run = self.serve_clients(clients)
        self.assertEqual(run.call_count, 2)
        for conn in clients[:5]:
            self.assertEqual(json.loads(conn.sendall.call_args.args[0]), {'ok': False})
        self.assertEqual(json.loads(clients[-1].sendall.call_args.args[0]), {'ok': True})

    def test_partial_request_has_one_absolute_deadline(self):
        conn = self.client(b'{"action":')
        with patch.object(module.pwd, 'getpwnam', return_value=SimpleNamespace(pw_uid=1234)), \
             patch.object(module.time, 'monotonic', side_effect=[0, 1, 3.1]), \
             patch.object(module.subprocess, 'run') as run:
            module.serve_connection(conn)
        run.assert_not_called()
        self.assertEqual(json.loads(conn.sendall.call_args.args[0]), {'ok': False})

    def test_resident_transport_does_not_add_native_console_actions(self):
        for action in ('recover-hotspot', 'cancel-hotspot', 'cancel-return', 'stage-wifi', 'physical-status', 'restart-desktop'):
            with self.subTest(action=action), self.assertRaises(ValueError):
                module.parse_request(json.dumps({'action': action, 'uuid': None}))
        with self.assertRaises(ValueError):
            module.parse_request('{"action":"provision-wifi","uuid":{"ssid":"fixture","password":"one","password":"two"}}')

    def test_service_retains_existing_permission_boundary(self):
        directory = Path(__file__).resolve().parents[1] / 'systemd'
        service = (directory / 'initiativetracker-network-bridge.service').read_text()
        socket = (directory / 'initiativetracker-network-bridge.socket').read_text()
        self.assertIn('SocketGroup=initiativetracker\n', socket)
        self.assertIn('SocketMode=0660\n', socket)
        self.assertIn('ProtectSystem=strict\n', service)
        self.assertIn('ProtectHome=true\n', service)
        self.assertIn('RestrictAddressFamilies=AF_UNIX\n', service)
        self.assertNotIn('StartLimitIntervalSec=0', service)
        self.assertNotIn('RuntimeMaxSec=', service)


if __name__=='__main__': unittest.main()

