#!/usr/bin/python3 -I
"""Draft CP15-R2A existing-hub recovery component bundle and offline file upgrade.

No service activation, package installs, app/data changes, desktop edits, or network
commands. Export from Git in development; apply only in approved local maintenance.
"""
import argparse
from contextlib import contextmanager, ExitStack
import ctypes
import fcntl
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

BASE = '43aea98541f65eb5ef987af9e4b7ef6f502f9e35'
LIB = '/usr/local/libexec/initiativetracker/'
UNIT = '/etc/systemd/system/initiativetracker-physical-console'
POLICY = '/etc/initiativetracker/network/physical-console.json'
BACKUPS = '/var/backups/initiativetracker-recovery-components'
CURRENT = '/opt/initiativetracker/current'
EXPECTED_RELEASE = '/opt/initiativetracker/releases/0.1.7-linux-arm64'
GUARDS = ('/etc/initiativetracker/updater.conf', '/etc/initiativetracker/appsettings.Production.json')
LIMIT = 524288
# Reviewed historical N6 component snapshot, c624fdbb84b741c08093456ca97074d61a17270b.
# The four core bodies are identical to BASE except for the Python shebang.
# The installed N7 fallback (29c23de05e1dcec1f6a3068817f5294c6c3604b8)
# already has the BASE shared-lock implementation; only its shebang differs.
CORE_PREDECESSORS = (
    'initiativetracker-network-control', 'initiativetracker-network-return',
    'initiativetracker-web-network-bridge', 'initiativetracker-wifi-provision',
)
# Exact (BASE manifest predecessor, historical installed predecessor) pairs.
LEGACY_PREDECESSORS = {
    'initiativetracker-network-control': (
        'cb2c6bdaca7246520f91f33b72d646ed1fada6f341b18fa17f5011df49bf4418',
        '6e2b616994c1ca11a364ce446301e7a85a26479f289f77e87b6874abc993d1fb'),
    'initiativetracker-network-return': (
        'cf3fd77d82071681e189f8bbed9af3ca1dad3ae8c8e1405992c1afe075e84f38',
        'cd6395c4d488ba9d13cf45fe9fb6c5eff32f623abd5a70ffc5ff5ddfe2b55ef4'),
    'initiativetracker-web-network-bridge': (
        'a2df546bc846830a1a14ea44352bf8e62ff099f7573b0ed9f5b5ff42648ff4e0',
        '7ce094f1334dbe2ae2f13b44e9ff9f86e0d5f5e82bf6b38fe5a8819eb1d26fc4'),
    'initiativetracker-wifi-provision': (
        '7a8b98334d4bb6b2aba806f4ff82589be7f83aea5b57345d3ad766f93f43ee84',
        'fba1bfa9e83db94dadb010c7fb6ebe11ff188936b0a3858ba220a9182cb20fd8'),
    'initiativetracker-boot-fallback': (
        '37abde14ede00bf40f63c31c0671d373440c8d5c31cdf830f71ce8b60b425f5e',
        'da1f8ee834c49cb2563ac0c77789ab837fc4ed2d7d4defd8b1a9e1bdc94ce859'),
}
# name: (Git source, target, predecessor exists, installed mode)
FILES = {
    name: ('pi-network/' + name, LIB + name, True, 0o755)
    for name in (*CORE_PREDECESSORS, 'initiativetracker-boot-fallback')
}
FILES.update({
    'physical_console_recovery.py': ('pi-network/physical_console_recovery.py', LIB + 'physical_console_recovery.py', False, 0o755),
    **{name: ('scripts/installation/' + name, LIB + name, False, 0o755)
       for name in ('kiosk.py', 'physical_recovery_shell.py', 'physical_network_menu.py',
                    'recovery_desktop_handoff.py')},
})
UNITS = ('initiativetracker.service', 'lightdm.service') + tuple(
    'initiativetracker-' + name for name in (
        'boot-fallback.timer', 'boot-fallback.service', 'network-recovery.timer',
        'network-recovery.service', 'network-return.timer', 'network-return.service',
        'network-observer.timer', 'network-observer.service', 'network-bridge.socket',
        'network-bridge.service', 'network-supervisor.service', 'network-watchdog.service',
        'prepare-startup.service', 'web-return.service', 'web-hotspot.service',
        'physical-console.socket', 'physical-console.service'))
LOCKS = ('/run/lock/initiativetracker-updater.lock',) + tuple(
    '/var/lib/initiativetracker-network/' + name for name in
    ('boot-fallback.lock', 'control.lock', 'return-transition.lock'))
JOURNALS = {'transition.json': ('completed', 'recovered'),
            'return-transition.json': ('confirmed', 'rolled_back', 'failed')}


class UpgradeError(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def digest(value, length=64):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{' + str(length) + '}', value):
        raise UpgradeError('Expected exact lowercase digest')
    return value


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def new_file(path, data, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, 'wb') as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(path.parent)


def rename_absent(source, target):
    """Linux atomic no-replace rename. Unsupported filesystems fail closed."""
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        rename = libc.renameat2
    except AttributeError as exc:
        raise UpgradeError('Atomic create-only rename unavailable') from exc
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def export_bundle(repo, candidate, destination):
    digest(candidate, 40)
    def git(*args):
        return subprocess.check_output(['/usr/bin/git', '-C', str(repo), *args], timeout=20)
    if git('rev-parse', candidate + '^{commit}').decode().strip() != candidate:
        raise UpgradeError('Candidate must be an exact commit')
    git('merge-base', '--is-ancestor', BASE, candidate)
    entries = {}
    payloads = {}
    for name, (source, _, existing, _) in FILES.items():
        data = git('show', candidate + ':' + source)
        before = git('show', BASE + ':' + source) if existing else None
        if not data or len(data) > LIMIT or (before is not None and len(before) > LIMIT):
            raise UpgradeError('Unexpected component size')
        entries[name] = {'before': sha(before) if before is not None else None, 'after': sha(data)}
        payloads[name] = data
    destination.mkdir(mode=0o700)  # exclusive, never reuse a bundle
    for name, data in payloads.items():
        new_file(destination / name, data)
    manifest = encoded({'format': 1, 'base': BASE, 'candidate': candidate, 'files': entries})
    new_file(destination / 'manifest.json', manifest)
    return sha(manifest)


def generated(uid):
    """Candidate units are installed inactive; no daemon reload or enable here."""
    socket_unit = f'''[Unit]
Description=InitiativeTracker physical recovery console socket
[Socket]
ListenStream=/run/initiativetracker/physical-console.sock
SocketUser={uid}
SocketGroup=root
SocketMode=0600
DirectoryMode=0755
RemoveOnStop=true
[Install]
WantedBy=sockets.target
'''.encode()
    service_unit = f'''[Unit]
Description=InitiativeTracker restricted physical recovery console broker
Requires=initiativetracker-physical-console.socket
After=NetworkManager.service
[Service]
Type=exec
User=root
Group=root
ExecStart={LIB}physical_console_recovery.py
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=/var/lib/initiativetracker-network /etc/NetworkManager/system-connections
RestrictAddressFamilies=AF_UNIX
TimeoutStartSec=150s
RuntimeMaxSec=150s
'''.encode()
    return {'console-policy': (POLICY, 0o600, encoded({'enabled': True, 'uid': uid})),
            'console-socket': (UNIT + '.socket', 0o644, socket_unit),
            'console-service': (UNIT + '.service', 0o644, service_unit)}


class Upgrade:
    """Alternate root and quiescence callback exist only for isolated Python tests."""
    def __init__(self, uid, root=Path('/'), quiescence=None):
        if type(uid) is not int or uid < 1000:
            raise UpgradeError('Select an ordinary, separately approved desktop UID')
        self.uid, self.root = uid, root
        self.quiescence = quiescence or self.inactive_units
        self.targets = {name: (target, mode) for name, (_, target, _, mode) in FILES.items()}
        self.targets.update({name: (path, mode) for name, (path, mode, _) in generated(uid).items()})

    def path(self, path):
        return self.root / path.lstrip('/')

    def directory(self, path, sticky=False):
        for node in (path, *path.parents):
            info = node.lstat()
            allow_sticky = sticky and node == self.path('/run/lock') and stat.S_IMODE(info.st_mode) == 0o1777
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or (info.st_mode & 0o022 and not allow_sticky):
                raise UpgradeError('Untrusted directory: ' + str(node))
            if node == self.root:
                return
        raise UpgradeError('Path outside managed root')

    def read(self, path, mode=None, missing=False, root_group=True):
        self.directory(path.parent)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if missing:
                return None
            raise
        with os.fdopen(fd, 'rb') as stream:
            st = os.fstat(stream.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or (root_group and st.st_gid != 0)
                    or st.st_nlink != 1 or st.st_size > LIMIT or st.st_mode & 0o022
                    or (mode is not None and stat.S_IMODE(st.st_mode) != mode)
                    or os.listxattr(stream.fileno())):
                raise UpgradeError('Unsafe file metadata: ' + str(path))
            data = stream.read(LIMIT + 1)
            after = os.fstat(stream.fileno())
            entry = path.lstat()
            if len(data) > LIMIT or (st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev) != (after.st_size, after.st_mtime_ns, entry.st_ino, entry.st_dev):
                raise UpgradeError('File changed while being read: ' + str(path))
            return data

    def guards(self):
        current = self.path(CURRENT)
        self.directory(current.parent)
        info = current.lstat()
        if not stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or os.readlink(current) != EXPECTED_RELEASE:
            raise UpgradeError('Expected the installed 0.1.7 ARM64 release; inspect locally')
        guards = {'current': EXPECTED_RELEASE}
        for path in GUARDS:
            target = self.path(path)
            data = self.read(target, root_group=False)
            meta = target.lstat()
            guards[path] = {'sha256': sha(data), 'uid': meta.st_uid, 'gid': meta.st_gid,
                            'mode': stat.S_IMODE(meta.st_mode)}
        return guards

    def plan(self, bundle, manifest_sha):
        digest(manifest_sha)
        manifest_data = self.read(bundle / 'manifest.json', 0o600)
        if sha(manifest_data) != manifest_sha:
            raise UpgradeError('Reviewed manifest digest mismatch')
        m = json.loads(manifest_data)
        if set(m) != {'format', 'base', 'candidate', 'files'} or m['format'] != 1 or m['base'] != BASE or set(m['files']) != set(FILES):
            raise UpgradeError('Unexpected manifest inventory or baseline')
        digest(m['candidate'], 40)
        records = {}
        for name, (_, _, existing, _) in FILES.items():
            row = m['files'][name]
            if set(row) != {'before', 'after'} or (existing and row['before'] is None) or (not existing and row['before'] is not None):
                raise UpgradeError('Unexpected component predecessor')
            if existing:
                digest(row['before'])
            data = self.read(bundle / name, 0o600)
            if sha(data) != digest(row['after']):
                raise UpgradeError('Component hash mismatch: ' + name)
            records[name] = (row['before'], data)
        for name, (_, _, data) in generated(self.uid).items():
            records[name] = (None, data)
        snapshots = {}
        legacy_core = set()
        for name, (before, data) in records.items():
            path, mode = self.targets[name]
            old = self.read(self.path(path), mode, missing=True)
            observed = sha(old) if old is not None else None
            if observed != before:
                if before is None or observed is None or LEGACY_PREDECESSORS.get(name) != (before, observed):
                    raise UpgradeError('Unrecognized installed predecessor or existing new target: ' + name)
                if name in CORE_PREDECESSORS:
                    legacy_core.add(name)
            snapshots[name] = (old, data)
        if legacy_core and legacy_core != set(CORE_PREDECESSORS):
            raise UpgradeError('Mixed historical core component set; inspect before replacement')
        return m['candidate'], self.guards(), snapshots

    def inactive_units(self):
        for unit in UNITS:
            p = subprocess.run(['/usr/bin/systemctl', 'show', '-p', 'LoadState', '-p', 'ActiveState', unit],
                               capture_output=True, text=True, timeout=5)
            fields = dict(line.split('=', 1) for line in p.stdout.splitlines() if '=' in line)
            if fields.get('ActiveState') != 'inactive' or fields.get('LoadState') not in ('loaded', 'masked', 'not-found') or (p.returncode and fields.get('LoadState') != 'not-found'):
                raise UpgradeError('Maintenance required: stop and verify ' + unit)

    @contextmanager
    def maintenance(self):
        # Never stop services ourselves. These locks coordinate existing actors;
        # they do not prevent an administrator from manually starting services.
        self.quiescence()
        with ExitStack() as stack:
            for path in LOCKS:
                target = self.path(path)
                self.directory(target.parent, sticky=True)
                fd = os.open(target, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
                stream = stack.enter_context(os.fdopen(fd, 'r+b'))
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or (st.st_uid, st.st_gid) != (0, 0) or st.st_nlink != 1 or st.st_mode & 0o022:
                    raise UpgradeError('Unsafe maintenance lock')
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                entry = target.lstat()
                if (entry.st_dev, entry.st_ino) != (st.st_dev, st.st_ino):
                    raise UpgradeError('Maintenance lock identity changed')
            self.quiescence()
            for name, final in JOURNALS.items():
                data = self.read(self.path('/var/lib/initiativetracker-network/' + name), 0o600, missing=True)
                if data is not None and json.loads(data).get('state') not in final:
                    raise UpgradeError('Pending network transition; recover it before maintenance')
            yield

    def backup(self, candidate, guards, snapshots):
        base = self.path(BACKUPS)
        self.directory(base.parent)
        base.mkdir(mode=0o700, exist_ok=True)
        self.directory(base)
        if stat.S_IMODE(base.stat().st_mode) != 0o700:
            raise UpgradeError('Expected a private backup directory')
        directory = Path(tempfile.mkdtemp(prefix='r2a-', dir=base))
        records = {}
        for name, (old, new) in snapshots.items():
            if old is not None:
                new_file(directory / ('old-' + name), old)
            new_file(directory / ('new-' + name), new)
            records[name] = {'old': sha(old) if old is not None else None, 'new': sha(new)}
        new_file(directory / 'receipt.json', encoded({'format': 1, 'uid': self.uid, 'candidate': candidate, 'guards': guards, 'files': records}))
        sync_dir(base)
        return directory

    def receipt(self, directory):
        if directory.parent != self.path(BACKUPS) or not directory.name.startswith('r2a-'):
            raise UpgradeError('Select a direct private recovery backup directory')
        self.directory(directory)
        if stat.S_IMODE(directory.stat().st_mode) != 0o700:
            raise UpgradeError('Unsafe backup permissions')
        r = json.loads(self.read(directory / 'receipt.json', 0o600))
        if set(r) != {'format', 'uid', 'candidate', 'guards', 'files'} or r['format'] != 1 or r['uid'] != self.uid or set(r['files']) != set(self.targets):
            raise UpgradeError('Unexpected rollback receipt')
        digest(r['candidate'], 40)
        if self.guards() != r['guards']:
            raise UpgradeError('Release/configuration changed; review recovery locally')
        result = {}
        for name, row in r['files'].items():
            if set(row) != {'old', 'new'}:
                raise UpgradeError('Invalid rollback record')
            old = self.read(directory / ('old-' + name), 0o600) if row['old'] is not None else None
            new = self.read(directory / ('new-' + name), 0o600)
            if (sha(old) if old is not None else None) != row['old'] or sha(new) != digest(row['new']):
                raise UpgradeError('Backup content hash mismatch: ' + name)
            result[name] = (old, new)
        return result

    def write(self, path, data, mode, expected):
        if self.read(path, mode, missing=True) != expected:
            raise UpgradeError('Component changed during transaction')
        if expected == data:
            return
        if data is None:
            path.unlink()
            sync_dir(path.parent)
            return
        fd, tmp = tempfile.mkstemp(prefix='.it-r2a-', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if expected is None:
                rename_absent(tmp, path)
            else:
                os.replace(tmp, path)
            sync_dir(path.parent)
        finally:
            if os.path.lexists(tmp):
                os.unlink(tmp)
                sync_dir(path.parent)

    def restore(self, directory):
        snapshots = self.receipt(directory)
        observed = {}
        for name, (old, new) in snapshots.items():
            path, mode = self.targets[name]
            now = self.read(self.path(path), mode, missing=True)
            if now not in (old, new):
                raise UpgradeError('Unexpected installed content; preserve it: ' + name)
            observed[name] = now
        for name in reversed(tuple(snapshots)):
            path, mode = self.targets[name]
            self.write(self.path(path), snapshots[name][0], mode, observed[name])
        for name, (old, _) in snapshots.items():
            path, mode = self.targets[name]
            if self.read(self.path(path), mode, missing=True) != old:
                raise UpgradeError('Restored component verification failed: ' + name)

    def apply(self, bundle, manifest_sha):
        with self.maintenance():
            candidate, guards, snapshots = self.plan(bundle, manifest_sha)
            directory = self.backup(candidate, guards, snapshots)
            print('Private recovery backup: ' + str(directory), flush=True)
            try:
                for name, (old, new) in snapshots.items():
                    path, mode = self.targets[name]
                    self.write(self.path(path), new, mode, old)
                for name, (_, new) in snapshots.items():
                    path, mode = self.targets[name]
                    if self.read(self.path(path), mode) != new:
                        raise UpgradeError('Installed component verification failed: ' + name)
                if self.guards() != guards:
                    raise UpgradeError('Guarded configuration changed')
                self.quiescence()
            except BaseException:
                # A complete durable receipt precedes every write. After a
                # process/power interruption the same restore method handles
                # any mixture of exact predecessor and candidate bytes.
                self.quiescence()
                self.restore(directory)
                raise
            return directory

    def rollback(self, directory):
        with self.maintenance():
            self.restore(directory)
            self.quiescence()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    export = commands.add_parser('export')
    export.add_argument('--repo', type=Path, required=True)
    export.add_argument('--candidate', required=True)
    export.add_argument('--destination', type=Path, required=True)
    for action in ('inspect', 'apply-offline', 'rollback-offline'):
        cmd = commands.add_parser(action)
        cmd.add_argument('--desktop-user', required=True)
        if action == 'rollback-offline':
            cmd.add_argument('--backup', type=Path, required=True)
        else:
            cmd.add_argument('--bundle', type=Path, required=True)
            cmd.add_argument('--manifest-sha256', required=True)
    args = parser.parse_args()
    if args.action == 'export':
        print('Manifest SHA-256: ' + export_bundle(args.repo, args.candidate, args.destination))
        return
    if os.geteuid() != 0:
        raise UpgradeError('Protected component inspection/maintenance requires root')
    desktop = pwd.getpwnam(args.desktop_user)
    if desktop.pw_uid == pwd.getpwnam('initiativetracker').pw_uid:
        raise UpgradeError('The application service UID cannot be the physical console UID')
    manager = Upgrade(desktop.pw_uid)
    if args.action == 'inspect':
        candidate, _, records = manager.plan(args.bundle, args.manifest_sha256)
        print('Reviewed source commit: ' + candidate)
        for name, (old, new) in records.items():
            print(name + ': ' + ('absent' if old is None else sha(old)) + ' -> ' + sha(new))
        print('Inspection only; no changes.')
        return
    token = 'ROLLBACK-RECOVERY' if args.action == 'rollback-offline' else 'INSTALL-RECOVERY-OFFLINE'
    if not sys.stdin.isatty() or input('Type ' + token + ' after separate maintenance approval: ') != token:
        raise UpgradeError('Explicit interactive approval required')
    if args.action == 'rollback-offline':
        manager.rollback(args.backup)
    else:
        manager.apply(args.bundle, args.manifest_sha256)
    print('Files only. No service activation, desktop change or application update performed.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, EOFError) as exc:
        print('RECOVERY COMPONENT MAINTENANCE STOPPED: ' + str(exc), file=sys.stderr)
        sys.exit(1)
