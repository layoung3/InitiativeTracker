"""CP15-R2A controller transaction tests. All network operations are mocked."""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / filename))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


control = load('r2a_control', 'initiativetracker-network-control')
returning = load('r2a_return', 'initiativetracker-network-return')
IDENTITY = 'a2345678-1234-1234-1234-123456789abc'
OTHER = 'b2345678-1234-1234-1234-123456789abc'
TARGET = 'c2345678-1234-1234-1234-123456789abc'


class TransitionIdentityTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.hotspot_journal = self.root / 'transition.json'
        self.return_journal = self.root / 'return-transition.json'
        for module, values in (
            (control, {'STATE': self.root}),
            (returning, {'ROOT': self.root, 'JOURNAL': self.return_journal,
                         'LOCK': self.root / 'return-transition.lock',
                         'RECOVERY_JOURNAL': self.hotspot_journal})):
            for name, value in values.items():
                self.stack.enter_context(patch.object(module, name, value))
        self.stack.enter_context(patch.object(os, 'geteuid', return_value=0))
        self.stack.enter_context(patch.object(control, 'enabled', return_value=True))
        self.stack.enter_context(patch.object(returning, 'enabled', return_value=True))
        self.current = self.stack.enter_context(patch.object(control, 'current', return_value=control.RECOVERY))
        self.active = self.stack.enter_context(patch.object(returning, 'active', return_value='saved-wifi'))
        self.saved = self.stack.enter_context(patch.object(returning, 'saved', return_value=[
            {'uuid': TARGET, 'name': 'saved-wifi'}]))
        self.active_uuid = self.stack.enter_context(patch.object(returning, 'active_uuid', return_value=TARGET))
        self.nm = self.stack.enter_context(patch.object(returning, 'nm'))
        self.recover = self.stack.enter_context(patch.object(control, 'recover', return_value='RECOVERY_FAILED_RETRY_NEXT_TIMER'))
        self.rollback = self.stack.enter_context(patch.object(returning, 'rollback'))

    def write_hotspot(self):
        now = datetime.now(timezone.utc)
        control.save(self.hotspot_journal, {
            'format': 1, 'id': IDENTITY, 'previous': 'saved-wifi', 'target': control.RECOVERY,
            'created_utc': control.stamp(now), 'deadline_utc': control.stamp(now + timedelta(seconds=180)),
            'state': 'pending', 'events': []})

    def write_return(self, identity=IDENTITY, seconds=180):
        now = time.time()
        document = {'state': 'pending', 'target_uuid': TARGET, 'target_name': 'saved-wifi',
                    'previous': returning.HOTSPOT, 'deadline': now + seconds, 'created_at': now}
        if identity is not None:
            document['id'] = identity
        returning.write(document)

    def hotspot(self, action, identity='', **kwargs):
        return control.run(SimpleNamespace(action=action, transition_id=identity, **kwargs))

    def saved_wifi(self, action, identity='', **kwargs):
        return returning.run(SimpleNamespace(command=action, transition_id=identity, **kwargs))

    def test_stale_hotspot_confirmation_and_cancellation_leave_journal_intact(self):
        self.write_hotspot()
        before = self.hotspot_journal.read_bytes()
        for action in ('confirm', 'cancel'):
            with self.assertRaisesRegex(ValueError, 'transition changed'):
                self.hotspot(action, OTHER)
            self.assertEqual(self.hotspot_journal.read_bytes(), before)
        self.recover.assert_not_called()
        self.hotspot('confirm', IDENTITY)
        self.assertEqual(control.load(self.hotspot_journal)['state'], 'completed')

    def test_hotspot_cancel_fences_recovery_before_retry(self):
        self.write_hotspot()
        self.hotspot('cancel', IDENTITY)
        self.recover.assert_called_once()
        document = control.load(self.hotspot_journal)
        self.assertEqual(document['state'], 'restore_previous')
        self.assertEqual(control.determine(document, control.RECOVERY, datetime.now(timezone.utc)), 'RECOVER')

    def test_stale_saved_wifi_confirmation_and_cancellation_leave_journal_intact(self):
        self.write_return()
        before = self.return_journal.read_bytes()
        for action in ('confirm', 'cancel'):
            with self.assertRaisesRegex(ValueError, 'transition changed'):
                self.saved_wifi(action, OTHER)
            self.assertEqual(self.return_journal.read_bytes(), before)
        self.rollback.assert_not_called()
        self.active_uuid.assert_not_called()

    def test_same_profile_name_cannot_substitute_for_active_uuid(self):
        self.write_return()
        self.active_uuid.return_value = OTHER
        with self.assertRaisesRegex(RuntimeError, 'Exact target'):
            self.saved_wifi('confirm', IDENTITY)
        self.assertEqual(returning.read()['state'], 'pending')
        self.active_uuid.return_value = TARGET
        self.saved_wifi('confirm', IDENTITY)
        self.assertEqual(returning.read()['state'], 'confirmed')

    def test_saved_wifi_cancel_persists_elapsed_deadline_before_rollback(self):
        self.write_return()
        self.rollback.side_effect = RuntimeError('fixture recovery failure')
        with self.assertRaisesRegex(RuntimeError, 'fixture recovery failure'):
            self.saved_wifi('cancel', IDENTITY)
        document = returning.read()
        self.assertEqual(document['state'], 'pending')
        self.assertLessEqual(document['deadline'], time.time())
        self.rollback.reset_mock(side_effect=True)
        self.saved_wifi('tick')
        self.rollback.assert_called_once()

    def test_legacy_pending_journal_is_not_given_a_false_identity(self):
        self.write_return(identity=None, seconds=-1)
        with self.assertRaisesRegex(ValueError, 'transition changed'):
            self.saved_wifi('confirm', IDENTITY)
        with self.assertRaisesRegex(ValueError, 'transition changed'):
            self.saved_wifi('cancel', IDENTITY)
        self.rollback.assert_not_called()
        self.saved_wifi('tick')
        self.rollback.assert_called_once()

    def test_new_switches_refuse_conflicting_pending_journal(self):
        self.write_return()
        with patch.object(control, 'begin') as begin:
            with self.assertRaisesRegex(ValueError, 'return pending'):
                self.hotspot('begin', target=control.RECOVERY, seconds=180, execute='CONFIRM_DISCONNECT')
            begin.assert_not_called()
        self.return_journal.unlink()
        self.write_hotspot()
        self.active.return_value = returning.HOTSPOT
        with self.assertRaisesRegex(RuntimeError, 'Independent recovery transition pending'):
            self.saved_wifi('begin', uuid=TARGET, seconds=180)
        self.nm.assert_not_called()
        self.assertFalse(self.return_journal.exists())

    def test_both_controllers_use_same_lock_order(self):
        observed = []
        original = control.fcntl.flock

        def trace(file, flags):
            observed.append(Path(os.readlink('/proc/self/fd/' + str(file.fileno()))).name)
            return original(file, flags)

        with patch.object(control.fcntl, 'flock', side_effect=trace):
            self.hotspot('status')
            self.saved_wifi('status')
        self.assertEqual(observed, ['control.lock', 'return-transition.lock'] * 2)


if __name__ == '__main__':
    unittest.main()
