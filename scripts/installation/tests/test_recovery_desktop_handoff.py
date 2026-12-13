"""Disposable desktop transaction and startup selection fixtures, no GUI/services."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

P = Path(__file__).resolve().parents[1] / 'recovery_desktop_handoff.py'
spec = importlib.util.spec_from_file_location('desktop_handoff', P)
handoff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handoff)
ID = '12345678-1234-1234-1234-123456789abc'
CANDIDATE = '1' * 40


class SelectionTests(unittest.TestCase):
    def test_unavailable_native_uses_legacy_once(self):
        fallback = Mock(return_value=23)
        def native(owned):
            raise ImportError('fixture missing layer shell')
        self.assertEqual(handoff.launch_selected(native, fallback), 23)
        fallback.assert_called_once_with()

    def test_early_return_falls_back_once(self):
        fallback = Mock(return_value=0)
        self.assertEqual(handoff.launch_selected(lambda owned: None, fallback), 0)
        fallback.assert_called_once_with()

    def test_post_start_failure_never_launches_another_browser_or_updater(self):
        fallback = Mock()
        def native(owned):
            owned()
            raise RuntimeError('fixture later failure')
        with self.assertRaisesRegex(handoff.HandoffError, 'do not start a second kiosk'):
            handoff.launch_selected(native, fallback)
        fallback.assert_not_called()
        self.assertEqual(handoff.launch_selected(lambda owned: owned(), fallback), 0)
        fallback.assert_not_called()

    def test_startup_replaces_only_one_known_command(self):
        launcher = Path('/home/fixture user/.local/lib/initiativetracker-hub/initiativetracker-hub-launch')
        config = Path('/home/fixture user/.config/initiativetracker-hub/kiosk.json')
        script = Path('/usr/local/libexec/initiativetracker/recovery_desktop_handoff.py')
        import shlex
        direct = shlex.quote(str(launcher)) + ' &'
        supervised = shlex.quote(str(launcher)) + ' --supervise ' + shlex.quote(str(config)) + ' &'
        prefix = '#!/bin/sh\n# preserve comment\nother-program &\n'
        expected = (prefix + '/usr/bin/python3 -I ' + str(script) + ' launch &\n').encode()
        for command in (direct, supervised):
            self.assertEqual(handoff.replace_startup((prefix + command + '\n').encode(), launcher, config, script), expected)
        for command in ('', direct + '\n' + direct, direct + '\n' + direct + ' # second', 'sudo ' + direct, direct + '\n' + str(script) + ' launch &'):
            with self.assertRaises(handoff.HandoffError):
                handoff.replace_startup((prefix + command + '\n').encode(), launcher, config, script)

    def test_config_requires_exact_pinned_hub_origin(self):
        valid = {'role': 'hub', 'hub_id': ID, 'hub_https_origin': 'https://hub-12345678.owner-domain.org'}
        self.assertEqual(handoff.config_valid(handoff.encoded(valid)), valid)
        for updates in ({'role': 'satellite'}, {'hub_id': 'invalid'},
                        {'hub_https_origin': 'http://hub-12345678.owner-domain.org'},
                        {'hub_https_origin': 'https://hub-12345678.owner-domain.org:443'},
                        {'hub_https_origin': 'https://hub-12345678.owner.local'},
                        {'hub_https_origin': 'https://hub-deadbeef.owner-domain.org'}):
            with self.assertRaises(ValueError):
                handoff.config_valid(handoff.encoded(dict(valid, **updates)))


@unittest.skipUnless(os.name == 'posix' and os.geteuid() == 0, 'root and ordinary-user metadata fixture')
class HandoffTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'home' / 'fixture'
        self.uid = os.getuid()
        self.quiet, self.running = Mock(), Mock(return_value=False)
        self.manager = handoff.Handoff(self.home, self.uid, self.root, self.quiet, self.running)
        for directory in (self.manager.config.parent, self.manager.launcher.parent, self.manager.autostart.parent,
                          self.manager.profile, self.manager.lib):
            directory.mkdir(parents=True, exist_ok=True)
        self.manager.launcher.write_bytes(b'fixture launcher')
        self.manager.launcher.chmod(0o755)
        p = patch.object(handoff, 'LEGACY_DIGEST', handoff.sha(b'fixture launcher'))
        p.start()
        self.addCleanup(p.stop)
        handoff.new_file(self.manager.config, handoff.encoded({'role': 'hub', 'hub_id': ID,
            'hub_https_origin': 'https://hub-12345678.owner-domain.org'}))
        self.original = ('#!/bin/sh\n# existing desktop\nother-program &\n' + str(self.manager.launcher) + ' &\n').encode()
        handoff.new_file(self.manager.autostart, self.original)
        self.manager.autostart.chmod(0o755)
        handoff.new_file(self.manager.profile / 'Cookies', b'preserve browser data')
        files = {}
        for name in handoff.RUNTIME:
            data = ('fixture runtime ' + name).encode()
            path = self.manager.lib / name
            handoff.new_file(path, data)
            path.chmod(0o755)
            files[name] = {'before': None, 'after': handoff.sha(data)}
        self.manifest = handoff.encoded({'format': 1, 'candidate': CANDIDATE, 'files': files})
        self.digest = handoff.sha(self.manifest)

    def test_inspection_roundtrip_and_preservation(self):
        before, after, mode, guards, candidate = self.manager.plan(self.manifest, self.digest)
        self.assertEqual(before, self.original)
        self.assertEqual(candidate, CANDIDATE)
        self.assertEqual(self.manager.autostart.read_bytes(), before)
        receipt = self.manager.apply(self.manifest, self.digest)
        self.assertEqual(self.manager.autostart.read_bytes(), after)
        self.assertEqual(self.manager.autostart.stat().st_mode & 0o777, mode)
        self.assertEqual(self.manager.originals()[0], guards)
        self.assertEqual(receipt.stat().st_mode & 0o777, 0o700)
        self.manager.rollback(receipt)
        self.manager.rollback(receipt)
        self.assertEqual(self.manager.autostart.read_bytes(), before)
        self.assertEqual((self.manager.profile / 'Cookies').read_bytes(), b'preserve browser data')
        self.assertEqual(self.manager.originals()[0], guards)

    def test_mismatched_manifest_or_runtime_refuses_install(self):
        with self.assertRaisesRegex(handoff.HandoffError, 'digest mismatch'):
            self.manager.apply(self.manifest, '0' * 64)
        (self.manager.lib / 'physical_network_menu.py').write_bytes(b'changed')
        with self.assertRaisesRegex(handoff.HandoffError, 'differs from reviewed bundle'):
            self.manager.apply(self.manifest, self.digest)
        self.assertEqual(self.manager.autostart.read_bytes(), self.original)
        self.assertFalse(self.manager.backups.exists())

    def test_no_change_when_desktop_or_profile_running(self):
        self.quiet.side_effect = handoff.HandoffError('desktop active')
        with self.assertRaisesRegex(handoff.HandoffError, 'desktop active'):
            self.manager.apply(self.manifest, self.digest)
        self.quiet.side_effect = None
        self.running.return_value = True
        with self.assertRaisesRegex(handoff.HandoffError, 'browser or updater is running'):
            self.manager.apply(self.manifest, self.digest)
        self.assertEqual(self.manager.autostart.read_bytes(), self.original)

    def test_rollback_refuses_changed_autostart_or_config(self):
        receipt = self.manager.apply(self.manifest, self.digest)
        after = self.manager.autostart.read_bytes()
        edited = after + b'# later administrator edit\n'
        self.manager.autostart.write_bytes(edited)
        with self.assertRaisesRegex(handoff.HandoffError, 'refusing rollback overwrite'):
            self.manager.rollback(receipt)
        self.assertEqual(self.manager.autostart.read_bytes(), edited)
        self.manager.autostart.write_bytes(after)
        self.manager.config.write_bytes(self.manager.config.read_bytes() + b' ')
        with self.assertRaisesRegex(handoff.HandoffError, 'configuration changed'):
            self.manager.rollback(receipt)
        self.assertEqual(self.manager.autostart.read_bytes(), after)

    def test_receipt_survives_interruption_before_or_after_replacement(self):
        with patch.object(self.manager, 'write', side_effect=OSError('fixture interruption')):
            with self.assertRaisesRegex(OSError, 'fixture interruption'):
                self.manager.apply(self.manifest, self.digest)
        receipt, = self.manager.backups.iterdir()
        self.manager.rollback(receipt)
        self.assertEqual(self.manager.autostart.read_bytes(), self.original)
        after = (receipt / 'after').read_bytes()
        self.manager.autostart.write_bytes(after)
        self.manager.rollback(receipt)
        self.assertEqual(self.manager.autostart.read_bytes(), self.original)

    def test_handoff_and_rollback_as_ordinary_desktop_uid(self):
        uid = 65534
        self.root.chmod(0o755)
        for path in (self.home, *self.home.rglob('*')):
            os.chown(path, uid, uid)
        manifest = self.home / 'manifest.json'
        handoff.new_file(manifest, self.manifest)
        os.chown(manifest, uid, uid)
        code = (
            'import importlib.util, os, sys; from pathlib import Path; '
            's=importlib.util.spec_from_file_location("handoff",sys.argv[1]); '
            'm=importlib.util.module_from_spec(s); s.loader.exec_module(m); '
            'm.LEGACY_DIGEST=m.sha(b"fixture launcher"); '
            'home,root=Path(sys.argv[2]),Path(sys.argv[3]); '
            'assert os.geteuid()==65534; '
            'h=m.Handoff(home,os.geteuid(),root,lambda:None,lambda:False); '
            'd=(home/"manifest.json").read_bytes(); '
            'original=h.autostart.read_bytes(); '
            'receipt=h.apply(d,m.sha(d)); '
            'assert h.autostart.stat().st_uid==os.geteuid(); '
            'assert h.autostart.stat().st_gid==os.getegid(); '
            'h.rollback(receipt); assert h.autostart.read_bytes()==original'
        )
        result = subprocess.run([sys.executable, '-I', '-B', '-c', code,
                                 str(P), str(self.home), str(self.root)],
                                user=uid, group=uid, extra_groups=[],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.manager.autostart.read_bytes(), self.original)
        self.assertEqual((self.manager.profile / 'Cookies').read_bytes(), b'preserve browser data')

    def test_active_kiosk_lock_prevents_concurrent_handoff(self):
        with self.manager.lock():
            with self.assertRaises(BlockingIOError):
                self.manager.apply(self.manifest, self.digest)
        self.assertEqual(self.manager.autostart.read_bytes(), self.original)

    def test_symlink_and_unknown_launcher_refusal(self):
        self.manager.launcher.write_bytes(b'unrecognized launcher')
        with self.assertRaisesRegex(handoff.HandoffError, 'Original launcher differs'):
            self.manager.plan(self.manifest, self.digest)
        self.manager.launcher.write_bytes(b'fixture launcher')
        self.manager.autostart.unlink()
        other = self.home / 'another-file'
        handoff.new_file(other, b'preserve')
        self.manager.autostart.symlink_to(other)
        with self.assertRaises(OSError):
            self.manager.plan(self.manifest, self.digest)
        self.assertEqual(other.read_bytes(), b'preserve')


if __name__ == '__main__':
    unittest.main()
