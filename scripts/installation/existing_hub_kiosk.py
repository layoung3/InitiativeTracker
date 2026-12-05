#!/usr/bin/python3 -I
"""Bounded preparation of the existing direct-launch hub's HTTPS kiosk.

Hosts changes remain a separately approved administrator edit. The kiosk
operation runs as the desktop account, never root, and only creates two absent
files. It never runs the launcher, updater, Chromium, or application.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import tempfile
import uuid

LAUNCHER = '2f9e67527368d568adee1bccab9bc3b5ac101a8998e604989f2e318eb14983b9'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def settings(host, hub_id):
    identity = str(uuid.UUID(hub_id))
    if (host != host.lower() or len(host) > 253 or
            not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.')) or
            len(host.split('.')) < 3 or host.split('.')[-1].isdigit() or
            host.split('.')[0] != 'hub-' + identity[:8] or
            host.split('.')[-1] in {'local', 'localhost', 'test', 'invalid', 'example', 'internal', 'lan', 'home', 'arpa', 'onion'}):
        raise ValueError('Expected approved canonical hostname matching the existing full hub identity')
    return {'role': 'hub', 'hub_https_origin': 'https://' + host, 'hub_id': identity}


def hosts_block(existing, host):
    # Never overwrite a pre-existing alias, including case/trailing dot forms.
    for line in existing.splitlines():
        fields = line.split('#', 1)[0].split()
        if any(name.lower().rstrip('.') == host for name in fields[1:]):
            raise ValueError('Hostname already appears in hosts; inspect rather than duplicating it')
    return (f'# BEGIN InitiativeTracker physical hub {host}\n'
            f'127.0.0.1 {host}\n::1 {host}\n'
            f'# END InitiativeTracker physical hub {host}\n')


def encoded(config):
    return (json.dumps(config, indent=2) + '\n').encode()


def safe_directory(path, uid):
    for node in (path, *path.parents):
        info = node.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (uid, 0) or info.st_mode & 0o022:
            raise ValueError('Unsafe kiosk directory or ancestry: ' + str(node))
    if path.stat().st_uid != uid:
        raise ValueError('Kiosk directory must already belong to the desktop user')


def targets(home, uid):
    lib = home / '.local/lib/initiativetracker-hub'
    config = home / '.config/initiativetracker-hub'
    for directory in (home, lib, config):
        safe_directory(directory, uid)
    return lib / 'kiosk.py', config / 'kiosk.json'


def read_owned(path, uid, mode):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or
                stat.S_IMODE(info.st_mode) != mode or info.st_nlink != 1 or
                os.listxattr(stream.fileno())):
            raise ValueError('Unexpected kiosk file ownership/type/mode/metadata: ' + str(path))
        return stream.read()


def create_absent(path, data, mode):
    # Exclusive creation never follows a link or overwrites an existing file.
    # Config is installed last, so an interruption cannot enable partial code.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink()
        raise


def check_absent(paths):
    if any(os.path.lexists(path) for path in paths):
        raise ValueError('Kiosk helper/config already exists; no existing file will be replaced')


def install(home, uid, helper, config):
    helper_path, config_path = targets(home, uid)
    check_absent((helper_path, config_path))
    launcher = helper_path.with_name('initiativetracker-hub-launch')
    if digest(read_owned(launcher, uid, 0o755)) != LAUNCHER:
        raise ValueError('Install the reviewed HTTPS-capable launcher first')
    create_absent(helper_path, helper, 0o755)
    try:
        create_absent(config_path, encoded(config), 0o600)
    except BaseException:
        if read_owned(helper_path, uid, 0o755) == helper:
            helper_path.unlink()
        raise


def remove(home, uid, helper, config):
    helper_path, config_path = targets(home, uid)
    # Both receipts must match before removing either; config first disables opt-in.
    if (read_owned(helper_path, uid, 0o755) != helper or
            read_owned(config_path, uid, 0o600) != encoded(config)):
        raise ValueError('Kiosk files changed since provisioning; preserve and inspect them')
    config_path.unlink()
    helper_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('hosts-plan', 'inspect', 'install', 'remove'))
    parser.add_argument('--host', required=True)
    parser.add_argument('--hub-id', required=True)
    parser.add_argument('--helper-sha256')
    args = parser.parse_args()
    config = settings(args.host, args.hub_id)
    if args.action == 'hosts-plan':
        print(hosts_block(Path('/etc/hosts').read_text(), args.host), end='')
        return 0
    uid = os.geteuid()
    if uid == 0 or uid < 1000:
        raise ValueError('Run as the actual ordinary desktop account, not root')
    home = Path(pwd.getpwuid(uid).pw_dir)
    paths = targets(home, uid)
    source = Path(__file__).with_name('kiosk.py')
    helper = source.read_bytes()
    if not args.helper_sha256 or digest(helper) != args.helper_sha256.lower():
        raise ValueError('Reviewed source helper SHA-256 is required')
    if args.action == 'inspect':
        check_absent(paths)
        print('Both kiosk targets absent; no files changed. Home: ' + str(home))
        return 0
    token = 'INSTALL-KIOSK' if args.action == 'install' else 'REMOVE-NEW-KIOSK'
    if not sys.stdin.isatty() or input('Type ' + token + ' after separate approval: ').strip() != token:
        raise ValueError('Interactive approval required')
    if args.action == 'install':
        # Execute only the reviewed selector in a temporary private file. It
        # validates loopback-only DNS, TLS, no redirected success and hub ID.
        with tempfile.TemporaryDirectory(prefix='it-kiosk-probe-') as temp:
            cfg = Path(temp) / 'config.json'
            create_absent(cfg, encoded(config), 0o600)
            selected = subprocess.check_output(
                ['/usr/bin/python3', '-I', str(source), '--hub-target', str(cfg)],
                text=True, timeout=20).strip()
            if selected != config['hub_https_origin'] + '/setup':
                raise ValueError('Trusted HTTPS kiosk preflight failed; no files installed')
        install(home, uid, helper, config)
        print('Installed only the missing kiosk helper/config; no process restarted.')
    else:
        remove(home, uid, helper, config)
        print('Removed only the exact provisioned kiosk files; no process restarted.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print('STOP: ' + str(exc), file=sys.stderr)
        sys.exit(1)
