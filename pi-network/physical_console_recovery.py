#!/usr/bin/python3 -I
"""Draft independent console broker; not part of the installed web socket."""
import json
import os
import pwd
import re
import socket
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path

POLICY = Path('/etc/initiativetracker/network/physical-console.json')
ROOT = '/usr/local/libexec/initiativetracker/'
CONTROL = ROOT + 'initiativetracker-network-control'
RETURN = ROOT + 'initiativetracker-network-return'
BRIDGE = ROOT + 'initiativetracker-web-network-bridge'
PROVISION = ROOT + 'initiativetracker-wifi-provision'
HOTSPOT = 'InitiativeTracker-Recovery'
DISCONNECTED = ('', '--', 'unknown')
UUID = re.compile(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z')
RECOVERY_FINAL = ('none', 'recovered', 'completed')
RETURN_FINAL = ('none', 'confirmed', 'rolled_back')
IDENTITY_ACTIONS = ('begin-return', 'confirm-hotspot', 'confirm-return', 'cancel-hotspot', 'cancel-return')


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique_fields)


def read_policy(path=POLICY):
    for parent in path.parents:
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise PermissionError('unsafe policy ancestry')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1:
            raise PermissionError('unsafe policy file')
        raw = stream.read(513)
    if len(raw) > 512:
        raise ValueError('oversized policy')
    policy = decode(raw)
    if not isinstance(policy, dict) or set(policy) != {'enabled', 'uid'} or policy['enabled'] is not True:
        raise PermissionError('console recovery disabled')
    uid = policy['uid']
    if type(uid) is not int or uid < 1000 or uid == pwd.getpwnam('initiativetracker').pw_uid:
        raise PermissionError('invalid console identity')
    pwd.getpwuid(uid)
    return uid


def validate_credentials(value):
    if not isinstance(value, dict) or set(value) != {'ssid', 'password'}:
        raise ValueError('invalid credential request')
    ssid, password = value['ssid'], value['password']
    if not isinstance(ssid, str) or not ssid.isprintable() or not 1 <= len(ssid.encode('utf-8')) <= 32:
        raise ValueError('invalid network name')
    if not isinstance(password, str) or not (
        (8 <= len(password) <= 63 and all(32 <= ord(c) <= 126 for c in password)) or
        re.fullmatch(r'[0-9a-fA-F]{64}', password)
    ):
        raise ValueError('invalid WPA-Personal credentials')
    return {'ssid': ssid, 'password': password}


def parse_request(raw):
    if len(raw) > 1024:
        raise ValueError('oversized request')
    request = decode(raw)
    if isinstance(request, dict) and set(request) == {'action', 'credentials'} and request['action'] == 'stage-wifi':
        return 'stage-wifi', validate_credentials(request['credentials'])
    if not isinstance(request, dict) or set(request) != {'action', 'uuid'}:
        raise ValueError('unexpected request fields')
    action, value = request['action'], request['uuid']
    if action in IDENTITY_ACTIONS and isinstance(value, str) and UUID.fullmatch(value):
        return action, value.lower()
    if action in ('status', 'list-saved', 'begin-hotspot', 'recover-hotspot') and value is None:
        return action, None
    raise ValueError('unsupported console request')


def run(argv, timeout=15, input_data=None):
    completed = subprocess.run(argv, input=input_data, capture_output=True, text=True, timeout=timeout,
                               env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LANG': 'C'})
    if completed.returncode or len(completed.stdout) > 32768:
        raise RuntimeError('controller unavailable or refused operation')
    return completed.stdout.strip()


def fields(output):
    return unique_fields(line.split('=', 1) for line in output.splitlines() if '=' in line)


def status(runner=run):
    recovery = fields(runner([CONTROL, 'status']))
    returning = fields(runner([RETURN, 'status']))
    active = recovery['ACTIVE_PROFILE']
    rstate, sstate = recovery['JOURNAL_STATE'], returning['RETURN_JOURNAL_STATE']
    if active != returning['ACTIVE_PROFILE'] or len(active) > 256 or any(ord(c) < 32 for c in active):
        raise ValueError('connection state changed; refresh')
    if rstate not in (*RECOVERY_FINAL, 'pending', 'target_validated', 'restore_previous', 'activate_recovery') or sstate not in (*RETURN_FINAL, 'pending', 'failed'):
        raise ValueError('unknown controller state')
    def identity(values, key, state):
        value = values.get(key, '')
        return value.lower() if state == 'pending' and UUID.fullmatch(value) else None
    return {'active': active, 'hotspotState': rstate, 'returnState': sstate,
            'hotspotEnabled': recovery['N64C_LIVE_ENABLED'] == 'true',
            'returnEnabled': returning['RETURN_SWITCH_ENABLED'] == 'true',
            'hotspotTransitionId': identity(recovery, 'TRANSITION_ID', rstate),
            'returnTransitionId': identity(returning, 'RETURN_TRANSITION_ID', sstate),
            'hotspotDeadlineUtc': recovery.get('TRANSITION_DEADLINE_UTC', '') if rstate == 'pending' else '',
            'returnDeadlineEpoch': returning.get('RETURN_DEADLINE_EPOCH', '') if sstate == 'pending' else ''}


def saved(runner=run):
    data = decode(fields(runner([RETURN, 'list-saved']))['SAVED_WIFI'])
    if not isinstance(data, list) or len(data) > 64:
        raise ValueError('invalid saved profiles')
    result = []
    for item in data:
        if not isinstance(item, dict) or set(item) != {'uuid', 'name'}:
            raise ValueError('invalid saved profile')
        uid, name = item['uuid'], item['name']
        if not isinstance(uid, str) or not UUID.fullmatch(uid) or not isinstance(name, str) or not name or len(name) > 256 or any(ord(c) < 32 for c in name):
            raise ValueError('invalid saved profile')
        result.append({'uuid': uid.lower(), 'name': name})
    return result


def dispatch(action, uuid, runner=run):
    if action == 'status':
        return {'ok': True, **status(runner)}
    if action == 'list-saved':
        return {'ok': True, 'profiles': saved(runner)}
    state = status(runner)
    if action == 'stage-wifi':
        credentials = validate_credentials(uuid)
        if (state['active'] != HOTSPOT or not state['returnEnabled']
                or state['hotspotState'] not in RECOVERY_FINAL or state['returnState'] not in RETURN_FINAL):
            raise RuntimeError('confirm the private hotspot before saving new Wi-Fi')
        # The existing provisioner creates an inactive, unique root-owned
        # profile. It receives credentials only via stdin, never process argv.
        receipt = decode(runner([PROVISION], timeout=30, input_data=json.dumps(credentials)))
        if (not isinstance(receipt, dict) or set(receipt) != {'uuid', 'saved'}
                or receipt['saved'] is not True or not isinstance(receipt['uuid'], str)
                or not UUID.fullmatch(receipt['uuid'])):
            raise RuntimeError('profile creation receipt unavailable')
        return {'ok': True, 'saved': True, 'uuid': receipt['uuid'].lower()}
    if action.startswith('begin-') or action == 'recover-hotspot':
        if state['hotspotState'] not in RECOVERY_FINAL or state['returnState'] not in RETURN_FINAL:
            raise RuntimeError('existing transition requires recovery')
        for name in ('network-recovery', 'network-return'):
            if runner(['/usr/bin/systemctl', 'is-active', 'initiativetracker-' + name + '.timer']) != 'active':
                raise RuntimeError('recovery timer unavailable')
        if action == 'recover-hotspot' and state['hotspotEnabled'] and state['active'] in DISCONNECTED:
            result = fields(runner([CONTROL, 'recover-hotspot', '--execute', 'CONFIRM_RECOVERY'], timeout=80))
            return {'ok': result.get('EXECUTED_ACTION') == 'HOTSPOT_RECOVERED'}
        if action == 'begin-hotspot' and state['hotspotEnabled'] and state['active'] not in (*DISCONNECTED, HOTSPOT):
            runner([BRIDGE, action])
        elif action == 'begin-return' and state['returnEnabled'] and state['active'] == HOTSPOT and any(p['uuid'] == uuid for p in saved(runner)):
            # Native recovery never implicitly confirms a hotspot transition.
            # Use the same detached worker identity; the return controller
            # rechecks both journals under the common lock order.
            runner(['/usr/bin/systemd-run', '--unit=initiativetracker-web-return',
                    '--collect', '--property=Type=oneshot', RETURN, 'begin',
                    '--uuid', uuid, '--seconds', '180'])
        else:
            raise RuntimeError('ineligible transition')
        return {'ok': True, 'requested': True}
    if action in ('confirm-hotspot', 'cancel-hotspot'):
        if (not uuid or not state['hotspotEnabled'] or state['hotspotState'] != 'pending'
                or state['hotspotTransitionId'] != uuid or state['returnState'] not in RETURN_FINAL):
            raise RuntimeError('transition changed or unavailable')
        if action == 'confirm-hotspot':
            if state['active'] != HOTSPOT:
                raise RuntimeError('target not active')
            result = fields(runner([CONTROL, 'confirm', '--transition-id', uuid]))
            return {'ok': result.get('EXECUTED_ACTION') == 'CONFIRMED'}
        result = fields(runner([CONTROL, 'cancel', '--transition-id', uuid], timeout=80))
        receipt = result.get('EXECUTED_ACTION', '')
        return {'ok': receipt == 'ALREADY_RECOVERED' or receipt.startswith('RECOVERED_')}
    if action in ('confirm-return', 'cancel-return'):
        if (not uuid or not state['returnEnabled'] or state['returnState'] != 'pending'
                or state['returnTransitionId'] != uuid or state['hotspotState'] not in RECOVERY_FINAL):
            raise RuntimeError('transition changed or unavailable')
        if action == 'confirm-return' and state['active'] in ('', '--', HOTSPOT):
            raise RuntimeError('target not active')
        verb = 'confirm' if action == 'confirm-return' else 'cancel'
        result = fields(runner([RETURN, verb, '--transition-id', uuid], timeout=60))
        expected = 'CONFIRMED' if verb == 'confirm' else 'ROLLED_BACK_TO_PRIVATE_HOTSPOT'
        return {'ok': result.get('RETURN_ACTION') == expected}
    raise RuntimeError('ineligible transition operation')


def handle(conn, approved_uid, runner=run):
    deadline = time.monotonic() + 3
    _, uid, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
    if uid != approved_uid or uid < 1000:
        raise PermissionError('unauthorized local peer')
    data = bytearray()
    while b'\n' not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('request deadline exceeded')
        conn.settimeout(remaining)
        chunk = conn.recv(128)
        if not chunk:
            raise ValueError('incomplete request')
        data.extend(chunk)
        if len(data) > 1025:
            raise ValueError('oversized request')
    if data.index(b'\n') != len(data) - 1:
        raise ValueError('extra request data')
    action, uuid = parse_request(data[:-1])
    return dispatch(action, uuid, runner)


def serve_connection(conn, policy_reader=read_policy, runner=run):
    """One bounded request; a rejected/disconnected client cannot end the listener."""
    try:
        # A resident process must not cache a revoked or replaced UID.
        reply = handle(conn, policy_reader(), runner)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        # Never log credentials, requests, controller output or exception messages.
        print('PHYSICAL_CONSOLE_REFUSED=' + type(exc).__name__, file=sys.stderr, flush=True)
        reply = {'ok': False}
    try:
        conn.settimeout(3)
        conn.sendall((json.dumps(reply) + '\n').encode('utf-8'))
    except OSError:
        pass


def serve(server, policy_reader=read_policy, runner=run):
    """Keep one socket-activated listener resident across ordinary UI refreshes.

    Requests remain serial and individually bounded, with the original peer
    checks, operation allowlist, controller deadlines and independent rollback.
    Unexpected listener failures still terminate the process; systemd retains
    its normal start-rate protection.
    """
    while True:
        conn, _ = server.accept()
        with conn:
            serve_connection(conn, policy_reader, runner)


def main():
    if os.geteuid() != 0 or os.environ.get('LISTEN_FDS') != '1' or os.environ.get('LISTEN_PID') != str(os.getpid()):
        raise SystemExit('root socket activation required')
    read_policy()
    with socket.socket(fileno=3) as server:
        serve(server)


if __name__ == '__main__':
    main()
