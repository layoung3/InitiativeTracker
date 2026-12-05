"""Offline file transaction fixtures; never access systemd, radios or the real root."""
import importlib.util
import json
import os
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

P = Path(__file__).resolve().parents[1] / 'recovery_component_upgrade.py'
spec = importlib.util.spec_from_file_location('recovery_upgrade', P)
upgrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upgrade)
CANDIDATE = '1' * 40


@unittest.skipUnless(os.name == 'posix' and os.geteuid() == 0, 'root-owned disposable filesystem fixture')
class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.quiescent = Mock()
        self.manager = upgrade.Upgrade(1000, self.root, self.quiescent)
        self.bundle = self.root / 'bundle'
        self.bundle.mkdir(mode=0o700)
        entries = {}
        self.initial = {}
        for name, (_, path, old, mode) in upgrade.FILES.items():
            data = ('candidate ' + name).encode()
            upgrade.new_file(self.bundle / name, data)
            target = self.manager.path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            previous = ('previous ' + name).encode() if old else None
            if previous is not None:
                upgrade.new_file(target, previous, mode)
            self.initial[name] = previous
            entries[name] = {'before': upgrade.sha(previous) if old else None, 'after': upgrade.sha(data)}
        for name, (path, mode, _) in upgrade.generated(1000).items():
            self.manager.path(path).parent.mkdir(parents=True, exist_ok=True)
            self.initial[name] = None
        self.manifest = upgrade.encoded({'format': 1, 'base': upgrade.BASE, 'candidate': CANDIDATE, 'files': entries})
        upgrade.new_file(self.bundle / 'manifest.json', self.manifest)
        self.digest = upgrade.sha(self.manifest)
        for path in upgrade.GUARDS:
            target = self.manager.path(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            upgrade.new_file(target, b'preserve configuration')
        current = self.manager.path(upgrade.CURRENT)
        current.parent.mkdir(parents=True, exist_ok=True)
        current.symlink_to(upgrade.EXPECTED_RELEASE)
        for path in upgrade.LOCKS:
            self.manager.path(path).parent.mkdir(parents=True, exist_ok=True)
        self.manager.path(upgrade.BACKUPS).parent.mkdir(parents=True, exist_ok=True)
        app_config = self.manager.path(upgrade.GUARDS[1])
        os.chown(app_config, 0, 1234)
        app_config.chmod(0o640)
        self.original_guards = self.manager.guards()

    def state(self):
        return {name: self.manager.read(self.manager.path(path), mode, missing=True)
                for name, (path, mode) in self.manager.targets.items()}

    def test_inspection_and_roundtrip_preserve_original_guards(self):
        _, guards, snapshots = self.manager.plan(self.bundle, self.digest)
        self.assertEqual(guards, self.original_guards)
        self.assertEqual(self.state(), self.initial)
        directory = self.manager.apply(self.bundle, self.digest)
        self.assertEqual(self.state(), {name: new for name, (_, new) in snapshots.items()})
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.manager.rollback(directory)
        self.assertEqual(self.state(), self.initial)
        self.assertEqual(self.manager.guards(), self.original_guards)
        self.manager.rollback(directory)  # idempotent exact predecessor
        self.assertEqual(self.state(), self.initial)

    def test_bad_manifest_and_unknown_predecessor_fail_closed(self):
        with self.assertRaisesRegex(upgrade.UpgradeError, 'digest mismatch'):
            self.manager.plan(self.bundle, '0' * 64)
        name = next(iter(upgrade.FILES))
        path, _ = self.manager.targets[name]
        self.manager.path(path).write_bytes(b'unknown installed component')
        with self.assertRaisesRegex(upgrade.UpgradeError, 'Unrecognized'):
            self.manager.apply(self.bundle, self.digest)
        self.assertFalse(self.manager.path(upgrade.BACKUPS).exists())

    def test_new_target_and_symlink_not_overwritten(self):
        path, mode = self.manager.targets['console-policy']
        target = self.manager.path(path)
        upgrade.new_file(target, b'prior policy', mode)
        with self.assertRaises(upgrade.UpgradeError):
            self.manager.plan(self.bundle, self.digest)
        self.assertEqual(target.read_bytes(), b'prior policy')
        target.unlink()
        other = self.root / 'elsewhere'
        upgrade.new_file(other, b'not a component')
        target.symlink_to(other)
        with self.assertRaises(OSError):
            self.manager.plan(self.bundle, self.digest)
        self.assertEqual(other.read_bytes(), b'not a component')

    def test_failure_during_write_restores_all_exact_predecessors(self):
        original = self.manager.write
        count = 0
        def fail_once(*args):
            nonlocal count
            count += 1
            if count == 3:
                raise OSError('fixture write failure')
            return original(*args)
        with patch.object(self.manager, 'write', side_effect=fail_once):
            with self.assertRaisesRegex(OSError, 'fixture write failure'):
                self.manager.apply(self.bundle, self.digest)
        self.assertEqual(self.state(), self.initial)
        backups = list(self.manager.path(upgrade.BACKUPS).iterdir())
        self.assertEqual(len(backups), 1)
        self.manager.rollback(backups[0])

    def test_partial_transaction_receipt_can_restore_exact_mixture(self):
        candidate, guards, snapshots = self.manager.plan(self.bundle, self.digest)
        directory = self.manager.backup(candidate, guards, snapshots)
        for name in (next(iter(upgrade.FILES)), 'console-policy'):
            path, mode = self.manager.targets[name]
            old, new = snapshots[name]
            self.manager.write(self.manager.path(path), new, mode, old)
        self.manager.rollback(directory)
        self.assertEqual(self.state(), self.initial)

    def test_changed_installed_file_or_configuration_blocks_rollback(self):
        directory = self.manager.apply(self.bundle, self.digest)
        path, _ = self.manager.targets['physical_network_menu.py']
        target = self.manager.path(path)
        original = target.read_bytes()
        target.write_bytes(b'other administrator edit')
        before = self.state()
        with self.assertRaisesRegex(upgrade.UpgradeError, 'Unexpected installed'):
            self.manager.rollback(directory)
        self.assertEqual(self.state(), before)
        target.write_bytes(original)
        self.manager.path(upgrade.GUARDS[0]).write_bytes(b'other configuration')
        with self.assertRaisesRegex(upgrade.UpgradeError, 'configuration changed'):
            self.manager.rollback(directory)
        self.assertEqual(target.read_bytes(), original)

    def test_pending_transition_and_active_service_prevent_apply(self):
        journal = self.manager.path('/var/lib/initiativetracker-network/transition.json')
        upgrade.new_file(journal, upgrade.encoded({'state': 'pending'}))
        with self.assertRaisesRegex(upgrade.UpgradeError, 'Pending network transition'):
            self.manager.apply(self.bundle, self.digest)
        journal.unlink()
        self.quiescent.side_effect = upgrade.UpgradeError('maintenance required')
        with self.assertRaisesRegex(upgrade.UpgradeError, 'maintenance required'):
            self.manager.apply(self.bundle, self.digest)
        self.assertEqual(self.state(), self.initial)

    def test_corrupt_backup_refuses_all_restoration(self):
        directory = self.manager.apply(self.bundle, self.digest)
        (directory / 'new-console-policy').write_bytes(b'corrupt')
        before = self.state()
        with self.assertRaisesRegex(upgrade.UpgradeError, 'Backup content hash mismatch'):
            self.manager.rollback(directory)
        self.assertEqual(self.state(), before)


    def test_historical_core_set_and_fallback_restore_exact_installed_bytes(self):
        pairs = {}
        for name in (*upgrade.CORE_PREDECESSORS, 'initiativetracker-boot-fallback'):
            path, _ = self.manager.targets[name]
            previous = self.initial[name]
            old = ('historical ' + name).encode()
            pairs[name] = (upgrade.sha(previous), upgrade.sha(old))
            self.manager.path(path).write_bytes(old)
            self.initial[name] = old
        with patch.object(upgrade, 'LEGACY_PREDECESSORS', pairs):
            directory = self.manager.apply(self.bundle, self.digest)
            self.manager.rollback(directory)
        self.assertEqual(self.state(), self.initial)

    def test_mixed_historical_core_refused_before_any_replacement(self):
        name = upgrade.CORE_PREDECESSORS[0]
        path, _ = self.manager.targets[name]
        old = b'historical fixture'
        pair = (upgrade.sha(self.initial[name]), upgrade.sha(old))
        self.manager.path(path).write_bytes(old)
        with patch.object(upgrade, 'LEGACY_PREDECESSORS', {name: pair}):
            with self.assertRaisesRegex(upgrade.UpgradeError, 'Mixed historical'):
                self.manager.apply(self.bundle, self.digest)
        self.assertFalse(self.manager.path(upgrade.BACKUPS).exists())

    def test_historical_digest_requires_exact_reviewed_manifest_predecessor(self):
        name = upgrade.CORE_PREDECESSORS[0]
        path, _ = self.manager.targets[name]
        old = b'historical fixture'
        self.manager.path(path).write_bytes(old)
        with patch.object(upgrade, 'LEGACY_PREDECESSORS', {name: ('0' * 64, upgrade.sha(old))}):
            with self.assertRaisesRegex(upgrade.UpgradeError, 'Unrecognized installed'):
                self.manager.apply(self.bundle, self.digest)
        self.assertFalse(self.manager.path(upgrade.BACKUPS).exists())

    def test_known_fallback_can_upgrade_independently_of_core_generation(self):
        name = 'initiativetracker-boot-fallback'
        path, _ = self.manager.targets[name]
        old = b'historical fallback'
        pair = (upgrade.sha(self.initial[name]), upgrade.sha(old))
        self.manager.path(path).write_bytes(old)
        self.initial[name] = old
        with patch.object(upgrade, 'LEGACY_PREDECESSORS', {name: pair}):
            directory = self.manager.apply(self.bundle, self.digest)
            self.manager.rollback(directory)
        self.assertEqual(self.state(), self.initial)

    def test_socket_and_policy_bind_only_selected_uid(self):
        values = upgrade.generated(1000)
        self.assertEqual(json.loads(values['console-policy'][2]), {'enabled': True, 'uid': 1000})
        self.assertIn(b'SocketUser=1000\n', values['console-socket'][2])
        self.assertIn(b'SocketMode=0600\n', values['console-socket'][2])
        self.assertIn(b'ProtectHome=true\n', values['console-service'][2])
        self.assertIn(b'RestrictAddressFamilies=AF_UNIX\n', values['console-service'][2])
        self.assertNotIn(b'RuntimeMaxSec=', values['console-service'][2])
        self.assertNotIn(b'StartLimitIntervalSec=0', values['console-service'][2])


class BundleTests(unittest.TestCase):
    def test_reviewed_fallback_pair_matches_owner_hardware_preflight(self):
        self.assertEqual(upgrade.LEGACY_PREDECESSORS['initiativetracker-boot-fallback'], (
            '37abde14ede00bf40f63c31c0671d373440c8d5c31cdf830f71ce8b60b425f5e',
            'da1f8ee834c49cb2563ac0c77789ab837fc4ed2d7d4defd8b1a9e1bdc94ce859'))
        self.assertNotIn('7f14f9a3a170e1bd99774daae29caa995a7d9cdb81687ffe24e6c8e44c7d9630',
                         upgrade.LEGACY_PREDECESSORS['initiativetracker-boot-fallback'])


    def test_export_uses_exact_commits_not_worktree(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / 'repo'
            repo.mkdir()
            def git(*args):
                return subprocess.check_output(['git', '-C', str(repo), *args], stderr=subprocess.DEVNULL).decode().strip()
            git('init')
            git('config', 'user.name', 'Fixture')
            git('config', 'user.email', 'fixture@example.invalid')
            for name, (source, _, old, _) in upgrade.FILES.items():
                path = repo / source
                path.parent.mkdir(parents=True, exist_ok=True)
                if old:
                    path.write_bytes(('previous ' + name).encode())
            git('add', '.')
            git('commit', '-m', 'baseline')
            base = git('rev-parse', 'HEAD')
            for name, (source, _, _, _) in upgrade.FILES.items():
                (repo / source).write_bytes(('candidate ' + name).encode())
            git('add', '.')
            git('commit', '-m', 'candidate')
            candidate = git('rev-parse', 'HEAD')
            for source, _, _, _ in upgrade.FILES.values():
                (repo / source).write_bytes(b'uncommitted changes')
            output = root / 'bundle'
            with patch.object(upgrade, 'BASE', base):
                digest = upgrade.export_bundle(repo, candidate, output)
                with self.assertRaises(FileExistsError):
                    upgrade.export_bundle(repo, candidate, output)
            manifest = (output / 'manifest.json').read_bytes()
            self.assertEqual(upgrade.sha(manifest), digest)
            for name in upgrade.FILES:
                self.assertEqual((output / name).read_bytes(), ('candidate ' + name).encode())


if __name__ == '__main__':
    unittest.main()
