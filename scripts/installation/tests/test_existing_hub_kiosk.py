"""Existing hub preparation tests; never touch /etc/hosts or launch a browser."""
import importlib.util
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('existing_hub_kiosk', ROOT / 'scripts/installation/existing_hub_kiosk.py')
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

HOST = 'hub-12345678.owner-domain.org'
ID = '12345678-1234-1234-1234-123456789abc'


class ExistingKioskTests(unittest.TestCase):
    def test_hosts_plan_has_only_exact_loopbacks_and_rejects_conflicts(self):
        config = tool.settings(HOST, ID)
        self.assertEqual(config['hub_https_origin'], 'https://' + HOST)
        result = tool.hosts_block('127.0.0.1 localhost\n# ' + HOST, HOST)
        self.assertIn('127.0.0.1 ' + HOST + '\n', result)
        self.assertIn('::1 ' + HOST + '\n', result)
        for old in ('10.0.0.5 ' + HOST, '::1 ' + HOST.upper() + '.', result):
            with self.assertRaisesRegex(ValueError, 'already appears'):
                tool.hosts_block(old, HOST)
        for host in ('https://' + HOST, HOST + ':443', HOST + '/path', 'hub-deadbeef.owner-domain.org',
                     'hub-12345678.owner.local', HOST.upper()):
            with self.assertRaises(ValueError):
                tool.settings(host, ID)

    @unittest.skipUnless(os.name == 'posix', 'Linux kiosk file operations')
    def test_create_only_and_exact_rollback_preserves_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            lib = home / '.local/lib/initiativetracker-hub'
            cfg = home / '.config/initiativetracker-hub'
            lib.mkdir(parents=True)
            cfg.mkdir(parents=True)
            profile = cfg / 'chromium'
            profile.mkdir()
            (profile / 'Cookies').write_bytes(b'preserve')
            launcher = lib / 'initiativetracker-hub-launch'
            launcher.write_bytes((ROOT / 'hub-updater/runtime/initiativetracker-hub-launch').read_bytes())
            launcher.chmod(0o755)
            helper = (ROOT / 'scripts/installation/kiosk.py').read_bytes()
            settings = tool.settings(HOST, ID)
            # Test root only; the temporary parent /tmp is deliberately not
            # accepted by the production ancestry validator.
            with patch.object(tool, 'safe_directory'):
                tool.install(home, os.geteuid(), helper, settings)
                self.assertEqual((lib / 'kiosk.py').read_bytes(), helper)
                self.assertEqual((cfg / 'kiosk.json').read_bytes(), tool.encoded(settings))
                self.assertEqual((cfg / 'kiosk.json').stat().st_mode & 0o777, 0o600)
                self.assertEqual((lib / 'kiosk.py').stat().st_mode & 0o777, 0o755)
                with self.assertRaisesRegex(ValueError, 'already exists'):
                    tool.install(home, os.geteuid(), helper, settings)
                (cfg / 'kiosk.json').write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'changed'):
                    tool.remove(home, os.geteuid(), helper, settings)
                self.assertTrue((lib / 'kiosk.py').exists())
                (cfg / 'kiosk.json').write_bytes(tool.encoded(settings))
                tool.remove(home, os.geteuid(), helper, settings)
                self.assertFalse((cfg / 'kiosk.json').exists())
                self.assertFalse((lib / 'kiosk.py').exists())
                self.assertEqual((profile / 'Cookies').read_bytes(), b'preserve')
                (cfg / 'kiosk.json').symlink_to(home / 'absent')
                with self.assertRaisesRegex(ValueError, 'already exists'):
                    tool.install(home, os.geteuid(), helper, settings)
                self.assertFalse((lib / 'kiosk.py').exists())

    @unittest.skipUnless(os.name == 'posix', 'Linux kiosk file operations')
    def test_failure_of_config_creation_removes_new_helper_only(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            lib = home / '.local/lib/initiativetracker-hub'
            cfg = home / '.config/initiativetracker-hub'
            lib.mkdir(parents=True)
            cfg.mkdir(parents=True)
            launcher = lib / 'initiativetracker-hub-launch'
            launcher.write_bytes((ROOT / 'hub-updater/runtime/initiativetracker-hub-launch').read_bytes())
            launcher.chmod(0o755)
            actual = tool.create_absent
            def create(path, data, mode):
                if path.name == 'kiosk.json':
                    raise OSError('fixture failure')
                actual(path, data, mode)
            with patch.object(tool, 'safe_directory'), patch.object(tool, 'create_absent', side_effect=create):
                with self.assertRaisesRegex(OSError, 'fixture failure'):
                    tool.install(home, os.geteuid(), b'helper', tool.settings(HOST, ID))
            self.assertFalse((lib / 'kiosk.py').exists())
            self.assertFalse((cfg / 'kiosk.json').exists())


if __name__ == '__main__':
    unittest.main()
