"""Pure R2B binding planner. No command execution, DNS or firewall writes."""
import ipaddress
import re
import uuid


PRIVATE_V4 = tuple(map(ipaddress.ip_network, ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16')))
ULA = ipaddress.ip_network('fc00::/7')


def profile_id(value):
    if not isinstance(value, str):
        raise ValueError('Invalid profile identity')
    parsed = uuid.UUID(value)
    if not parsed.int or str(parsed) != value:
        raise ValueError('Invalid profile identity')
    return value


def interface_name(value):
    if not isinstance(value, str) or value == 'lo' or not re.fullmatch(r'[a-zA-Z0-9_.-]{1,15}', value):
        raise ValueError('Invalid approved interface')
    return value


def plan_bindings(approved, active, assigned):
    """Return exact bindings from one trusted snapshot, never apply them.

    approved: list of {interface, profile, allow_ula} records.
    active: interface -> active NetworkManager profile UUID.
    assigned: interface -> current globally scoped address strings.
    An empty result means no eligible remote ingress, NOT retain stale rules.
    The future caller must obtain and revalidate the snapshot independently.
    """
    if not isinstance(approved, list) or not 1 <= len(approved) <= 16:
        raise ValueError('Invalid approval inventory')
    if not isinstance(active, dict) or not isinstance(assigned, dict):
        raise ValueError('Invalid network snapshot')
    policies = {}
    for item in approved:
        if not isinstance(item, dict) or set(item) != {'interface', 'profile', 'allow_ula'} or type(item['allow_ula']) is not bool:
            raise ValueError('Invalid approval record')
        key = (interface_name(item['interface']), profile_id(item['profile']))
        if key in policies:
            raise ValueError('Duplicate approval')
        policies[key] = item['allow_ula']
    for interface, profile in active.items():
        interface_name(interface)
        profile_id(profile)
    owners = {}
    current = {}
    for interface, values in assigned.items():
        if interface != 'lo':
            interface_name(interface)
        if not isinstance(values, list):
            raise ValueError('Invalid assigned addresses')
        current[interface] = set()
        for value in values:
            if not isinstance(value, str) or '%' in value:
                raise ValueError('Invalid assigned address')
            address = ipaddress.ip_address(value)
            current[interface].add(address)
            owners.setdefault(address, set()).add(interface)
    selected = []
    for interface, profile in sorted(active.items()):
        key = (interface, profile)
        if key not in policies:
            continue
        for address in sorted(current.get(interface, ()), key=lambda a: (a.version, int(a))):
            eligible = (address.version == 4 and any(address in net for net in PRIVATE_V4)
                        or address.version == 6 and policies[key] and address in ULA)
            if not eligible:
                continue
            if len(owners[address]) != 1:
                raise ValueError('Ambiguous assigned ingress address')
            selected.append({'interface': interface, 'address': str(address)})
    if len(selected) > 16:
        raise ValueError('Too many eligible ingress addresses')
    return selected
