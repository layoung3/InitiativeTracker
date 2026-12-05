"""Disposable menu fixtures; no graphical session or network operations."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('network_menu', Path(__file__).resolve().parents[1] / 'physical_network_menu.py')
menu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(menu)
ID = 'a2345678-1234-1234-1234-123456789abc'
OTHER = 'b2345678-1234-1234-1234-123456789abc'


class NetworkMenuTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(ok=True, active='Fixture Wi-Fi', hotspotState='completed', returnState='none',
                          hotspotEnabled=True, returnEnabled=True, hotspotTransitionId=None,
                          returnTransitionId=None, hotspotDeadlineUtc='', returnDeadlineEpoch='')
        self.profiles = [{'uuid': ID, 'name': 'Saved Wi-Fi'}]
        self.reply = {'ok': True, 'requested': True}
        self.request = Mock(side_effect=self.respond)
        self.model = menu.NetworkMenu(self.request)

    def respond(self, action, identity):
        if action == 'status':
            return dict(self.state)
        if action == 'list-saved':
            return {'ok': True, 'profiles': self.profiles}
        return self.reply

    def test_refresh_never_mutates_and_apply_rechecks(self):
        snapshot = self.model.snapshot()
        self.request.assert_called_once_with('status', None)
        choice, = snapshot.choices
        self.assertEqual(choice.action, 'begin-hotspot')
        self.assertIn('Switch requested', self.model.apply(snapshot, choice))
        self.assertEqual([c.args for c in self.request.call_args_list], [
            ('status', None), ('status', None), ('begin-hotspot', None)])

    def test_saved_network_selected_by_exact_uuid_and_removed_profile_refused(self):
        self.state['active'] = menu.HOTSPOT
        snapshot = self.model.snapshot()
        choice, = snapshot.choices
        self.assertEqual(choice.identity, ID)
        self.profiles = [{'uuid': OTHER, 'name': 'Saved Wi-Fi'}]
        with self.assertRaisesRegex(menu.MenuError, 'changed'):
            self.model.apply(snapshot, choice)
        self.assertNotIn(('begin-return', ID), [c.args for c in self.request.call_args_list])

    def test_pending_confirm_and_cancel_are_bound_to_exact_id(self):
        self.state.update(active=menu.HOTSPOT, hotspotState='pending', hotspotTransitionId=ID,
                          hotspotDeadlineUtc='2026-12-05T20:00:00Z')
        snapshot = self.model.snapshot()
        self.assertIn('Confirmation deadline:', snapshot.text)
        confirm, cancel = snapshot.choices
        self.assertEqual((confirm.action, confirm.identity), ('confirm-hotspot', ID))
        self.assertEqual((cancel.action, cancel.identity), ('cancel-hotspot', ID))
        self.state['hotspotTransitionId'] = OTHER
        for choice in (confirm, cancel):
            with self.assertRaisesRegex(menu.MenuError, 'changed'):
                self.model.apply(snapshot, choice)
        self.assertTrue(all(c.args == ('status', None) for c in self.request.call_args_list))

    def test_saved_return_cancellation_passes_exact_id_once(self):
        self.state.update(returnState='pending', returnTransitionId=ID, returnDeadlineEpoch='1796500800')
        snapshot = self.model.snapshot()
        confirm, cancel = snapshot.choices
        self.assertEqual((confirm.action, confirm.identity), ('confirm-return', ID))
        self.reply = {'ok': True}
        self.assertIn('acknowledged', self.model.apply(snapshot, cancel))
        self.request.assert_called_with('cancel-return', ID)
        self.assertEqual(sum(c.args == ('cancel-return', ID) for c in self.request.call_args_list), 1)

    def test_legacy_pending_conflict_disabled_and_disconnected_have_no_actions(self):
        for changes in (
            {'returnState': 'pending'},
            {'hotspotState': 'pending', 'hotspotTransitionId': ID, 'returnState': 'pending', 'returnTransitionId': OTHER},
            {'hotspotEnabled': False},
            {'active': '--', 'hotspotEnabled': False},
            {'hotspotState': 'restore_previous'}):
            old = dict(self.state)
            self.state.update(changes)
            with self.subTest(changes=changes):
                self.assertEqual(self.model.snapshot().choices, ())
            self.state = old

    def test_disconnected_hotspot_is_explicit_and_rechecked(self):
        self.state['active'] = '--'
        snapshot = self.model.snapshot()
        choice, = snapshot.choices
        self.assertEqual((choice.action, choice.identity), ('recover-hotspot', None))
        self.request.assert_called_once_with('status', None)
        self.state['active'] = 'Fixture Wi-Fi'
        with self.assertRaisesRegex(menu.MenuError, 'changed'):
            self.model.apply(snapshot, choice)
        self.assertNotIn(('recover-hotspot', None), [c.args for c in self.request.call_args_list])
        self.state['active'] = '--'
        self.reply = {'ok': True}
        self.assertIn('acknowledged', self.model.apply(snapshot, choice))
        self.request.assert_called_with('recover-hotspot', None)

    def test_unacknowledged_operation_is_not_retried(self):
        snapshot = self.model.snapshot()
        self.reply = {'ok': False}
        with self.assertRaisesRegex(menu.MenuError, 'did not confirm'):
            self.model.apply(snapshot, snapshot.choices[0])
        self.assertEqual(sum(c.args[0] == 'begin-hotspot' for c in self.request.call_args_list), 1)

    def test_invalid_profile_and_gate_fail_closed(self):
        self.state['active'] = menu.HOTSPOT
        self.profiles *= 2
        with self.assertRaises(ValueError):
            self.model.snapshot()
        self.state['hotspotEnabled'] = 'true'
        with self.assertRaises(ValueError):
            self.model.snapshot()


if __name__ == '__main__':
    unittest.main()
