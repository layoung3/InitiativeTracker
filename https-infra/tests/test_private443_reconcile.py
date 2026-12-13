from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1]))
from private443_reconcile import plan_bindings


WIFI = 'ddae7300-1111-4111-8111-111111111111'
AP = 'ddae7300-2222-4222-8222-222222222222'
WIRED = 'ddae7300-3333-4333-8333-333333333333'
UNKNOWN = 'ddae7300-4444-4444-8444-444444444444'


def approval(interface, profile, ula=False):
    return {'interface': interface, 'profile': profile, 'allow_ula': ula}


class ReconcileTests(unittest.TestCase):
    def test_changed_dhcp_address_replaces_old_binding(self):
        policy = [approval('wlan0', WIFI)]
        for address in ('192.168.1.5', '172.20.0.22'):
            self.assertEqual([{'interface': 'wlan0', 'address': address}],
                             plan_bindings(policy, {'wlan0': WIFI}, {'wlan0': [address]}))

    def test_profile_transition_and_disconnection(self):
        policy = [approval('wlan0', WIFI), approval('wlan0', AP)]
        self.assertEqual([{'interface': 'wlan0', 'address': '10.84.0.1'}],
                         plan_bindings(policy, {'wlan0': AP}, {'wlan0': ['10.84.0.1']}))
        self.assertEqual([], plan_bindings(policy, {}, {'wlan0': ['192.168.1.5']}))
        self.assertEqual([], plan_bindings(policy, {'wlan0': UNKNOWN}, {'wlan0': ['192.168.1.5']}))
        self.assertEqual([], plan_bindings(policy, {'wlan0': WIFI}, {}))

    def test_public_link_local_and_unapproved_interfaces_are_excluded(self):
        policy = [approval('wlan0', WIFI)]
        assigned = {'wlan0': ['8.8.8.8', '100.64.0.1', '169.254.1.2', 'fe80::1', '2001:db8::1', 'fd12::1', '192.168.1.5'],
                    'eth0': ['10.0.0.4'], 'lo': ['127.0.0.1', '::1']}
        self.assertEqual([{'interface': 'wlan0', 'address': '192.168.1.5'}],
                         plan_bindings(policy, {'wlan0': WIFI, 'eth0': WIRED}, assigned))

    def test_ula_opt_in_and_deterministic_canonicalization(self):
        policy = [approval('wlan0', WIFI, True), approval('eth0', WIRED)]
        active = {'wlan0': WIFI, 'eth0': WIRED}
        assigned = {'wlan0': ['fd12:0:0::1', 'fd12::1', '192.168.1.10', '192.168.1.2'], 'eth0': ['10.0.0.1']}
        self.assertEqual([{'interface': 'eth0', 'address': '10.0.0.1'},
                          {'interface': 'wlan0', 'address': '192.168.1.2'},
                          {'interface': 'wlan0', 'address': '192.168.1.10'},
                          {'interface': 'wlan0', 'address': 'fd12::1'}], plan_bindings(policy, active, assigned))

    def test_ambiguous_address_and_excess_bindings_fail_closed(self):
        policy = [approval('wlan0', WIFI)]
        for assigned in ({'wlan0': ['10.0.0.1'], 'eth0': ['10.0.0.1']},
                         {'wlan0': [f'10.0.0.{i}' for i in range(1, 18)]}):
            with self.subTest(assigned=assigned), self.assertRaises(ValueError):
                plan_bindings(policy, {'wlan0': WIFI}, assigned)

    def test_malformed_snapshot_or_policy_is_not_silently_admitted(self):
        policy = [approval('wlan0', WIFI)]
        for invalid in ([], policy * 2, [approval('lo', WIFI)], [approval('wlan0', 'invalid')],
                        [approval('wlan0', WIFI, 'yes')], [{**policy[0], 'extra': True}]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                plan_bindings(invalid, {}, {})
        for active, assigned in (({'wlan0': 'invalid'}, {}), ({}, {'wlan0': ['fd12::1%wlan0']}),
                                 ({}, {'wlan0': '10.0.0.1'}), ({}, {'wlan0': ['bad']})):
            with self.subTest(active=active, assigned=assigned), self.assertRaises(ValueError):
                plan_bindings(policy, active, assigned)


if __name__ == '__main__':
    unittest.main()
