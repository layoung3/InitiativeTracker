#!/usr/bin/python3 -I
"""Opt-in, ordinary-user startup handoff for an already commissioned hub.

No service changes, profile migration, network commands or privilege elevation.
Apply/rollback only while the desktop is stopped, with explicit owner approval.
"""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import uuid
from urllib.parse import urlsplit

LIB = Path('/usr/local/libexec/initiativetracker')
LEGACY_DIGEST = '2f9e67527368d568adee1bccab9bc3b5ac101a8998e604989f2e318eb14983b9'
RUNTIME = ('physical_console_recovery.py', 'kiosk.py', 'physical_recovery_shell.py',
           'physical_network_menu.py', 'recovery_desktop_handoff.py')
LIMIT = 524288


class HandoffError(ValueError):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def new_file(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(path.parent)


def checked_dir(path, uid, root=Path('/')):
    for node in (path, *path.parents):
        info = node.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, uid) or info.st_mode & 0o022:
            raise HandoffError('Unsafe directory or ancestor: ' + str(node))
        if node == root:
            return
    raise HandoffError('Path outside expected root')


def checked_read(path, uid, modes, root=Path('/')):
    checked_dir(path.parent, uid, root)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        st = os.fstat(stream.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != uid or st.st_nlink != 1 or
                stat.S_IMODE(st.st_mode) not in modes or st.st_size > LIMIT or os.listxattr(stream.fileno())):
            raise HandoffError('Unexpected file metadata: ' + str(path))
        data = stream.read(LIMIT + 1)
        after, entry = os.fstat(stream.fileno()), path.lstat()
        if (len(data) > LIMIT or (st.st_size, st.st_mtime_ns, st.st_dev, st.st_ino) !=
                (after.st_size, after.st_mtime_ns, entry.st_dev, entry.st_ino)):
            raise HandoffError('File changed while reading')
        return data, stat.S_IMODE(st.st_mode)


def config_valid(data):
    settings = json.loads(data)
    if not isinstance(settings, dict) or settings.get('role') != 'hub':
        raise HandoffError('Expected commissioned hub configuration')
    ident = settings.get('hub_id')
    if not isinstance(ident, str) or str(uuid.UUID(ident)) != ident:
        raise HandoffError('Expected pinned hub identity')
    origin = settings.get('hub_https_origin', '')
    if not isinstance(origin, str):
        raise HandoffError('Expected canonical HTTPS origin')
    host = urlsplit(origin).hostname
    if (not host or origin != 'https://' + host or not host.startswith('hub-' + ident[:8] + '.') or
            len(host.split('.')) < 3 or host.split('.')[-1] in {'local', 'localhost', 'test', 'invalid', 'example', 'internal', 'lan', 'home', 'arpa', 'onion'} or host.split('.')[-1].isdigit() or not all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in host.split('.'))):
        raise HandoffError('Expected canonical HTTPS origin matching hub identity')
    return settings


def replace_startup(data, launcher, config, new_script):
    """Replace only one reviewed standalone command; preserve other bytes."""
    if b'\r' in data or b'\x00' in data:
        raise HandoffError('Unexpected autostart file encoding')
    old = shlex.quote(str(launcher))
    direct = old + ' &'
    supervised = old + ' --supervise ' + shlex.quote(str(config)) + ' &'
    new = '/usr/bin/python3 -I ' + shlex.quote(str(new_script)) + ' launch &'
    result, matches = [], 0
    for line in data.decode('utf-8').splitlines(keepends=True):
        plain = line.removesuffix('\n')
        if plain in (direct, supervised):
            matches += 1
            result.append(new + ('\n' if line.endswith('\n') else ''))
        elif not plain.lstrip().startswith('#') and ('initiativetracker-hub-launch' in plain or 'physical_recovery_shell.py' in plain or 'recovery_desktop_handoff.py' in plain):
            raise HandoffError('Unrecognized or duplicate kiosk command; preserve autostart')
        else:
            result.append(line)
    if matches != 1:
        raise HandoffError('Expected exactly one known hub autostart command')
    return ''.join(result).encode('utf-8')


def syntax(data):
    # Parse only; never run the existing or replacement startup file.
    result = subprocess.run(['/bin/sh', '-n'], input=data, capture_output=True, timeout=5)
    if result.returncode:
        raise HandoffError('Autostart shell syntax invalid')


def desktop_inactive():
    result = subprocess.run(['/usr/bin/systemctl', 'show', '-p', 'ActiveState', 'lightdm.service'],
                            capture_output=True, text=True, timeout=5)
    if result.returncode or result.stdout.strip() != 'ActiveState=inactive':
        raise HandoffError('Stop the desktop service before changing its startup file')


def profile_process_running(uid, profile):
    """Detect an already-running local profile/launcher; never terminate it."""
    prefix = ('--user-data-dir=' + str(profile)).encode()
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            args = (entry / 'cmdline').read_bytes().split(b'\0')
        except FileNotFoundError:
            continue
        except PermissionError:
            # Not being able to inspect a same-UID process is a refusal.
            raise HandoffError('Unable to verify that the previous desktop is stopped')
        if prefix in args or any(arg.endswith(b'/initiativetracker-hub-launch') or arg == b'/usr/local/bin/initiativetracker-check-update' for arg in args):
            return True
    return False


def launch_selected(native, fallback):
    """Fallback only before the native panel owns the browser/update lifecycle."""
    started = False
    def owned():
        nonlocal started
        started = True
    try:
        native(owned)
    except Exception:
        if started:
            raise HandoffError('Native recovery stopped after startup; do not start a second kiosk') from None
        return fallback()
    if not started:
        return fallback()
    return 0


class Handoff:
    # Alternate root and process callbacks are fixture-only, never CLI inputs.
    def __init__(self, home, uid, root=Path('/'), quiet=None, running=None):
        self.home, self.uid, self.root = home, uid, root
        self.config = home / '.config/initiativetracker-hub/kiosk.json'
        self.launcher = home / '.local/lib/initiativetracker-hub/initiativetracker-hub-launch'
        self.profile = self.config.parent / 'chromium'
        self.autostart = home / '.config/labwc/autostart'
        self.backups = self.config.parent / 'r2a-desktop-backups'
        self.lib = root / str(LIB).lstrip('/')
        self.quiet = quiet or desktop_inactive
        self.running = running or (lambda: profile_process_running(uid, self.profile))

    def read(self, path, modes):
        return checked_read(path, self.uid, modes, self.root)

    def originals(self):
        launcher, _ = self.read(self.launcher, (0o755,))
        if sha(launcher) != LEGACY_DIGEST:
            raise HandoffError('Original launcher differs from the reviewed 0.1.7 launcher')
        config, _ = self.read(self.config, (0o600,))
        settings = config_valid(config)
        return {'launcher': sha(launcher), 'config': sha(config)}, settings

    def verify_runtime(self, manifest_data, expected):
        if sha(manifest_data) != expected:
            raise HandoffError('Reviewed manifest digest mismatch')
        m = json.loads(manifest_data)
        if (not isinstance(m, dict) or m.get('format') != 1 or not re.fullmatch(r'[0-9a-f]{40}', m.get('candidate', ''))):
            raise HandoffError('Invalid component receipt')
        for name in RUNTIME:
            data, _ = checked_read(self.lib / name, 0, (0o755,), self.root)
            row = m['files'][name]
            if row.get('before') is not None or row.get('after') != sha(data):
                raise HandoffError('Installed runtime differs from reviewed bundle: ' + name)
        return m['candidate']

    def plan(self, manifest_data, expected):
        candidate = self.verify_runtime(manifest_data, expected)
        guards, _ = self.originals()
        before, mode = self.read(self.autostart, (0o600, 0o644, 0o700, 0o755))
        after = replace_startup(before, self.launcher, self.config, self.lib / 'recovery_desktop_handoff.py')
        syntax(before)
        syntax(after)
        return before, after, mode, guards, candidate

    @contextmanager
    def lock(self):
        checked_dir(self.config.parent, self.uid, self.root)
        state = self.home / '.local/state'
        # Existing direct-launch hubs may not yet have the supervisor state.
        checked_dir(state.parent, self.uid, self.root)
        state.mkdir(mode=0o700, exist_ok=True)
        checked_dir(state, self.uid, self.root)
        directory = state / 'initiativetracker-hub'
        directory.mkdir(mode=0o700, exist_ok=True)
        checked_dir(directory, self.uid, self.root)
        if directory.stat().st_uid != self.uid:
            raise HandoffError('Desktop state directory must belong to selected user')
        with os.fdopen(os.open(directory / 'kiosk.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), 'r+b') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
                raise HandoffError('Unsafe kiosk lock')
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            entry = (directory / 'kiosk.lock').lstat()
            if (entry.st_dev, entry.st_ino) != (info.st_dev, info.st_ino):
                raise HandoffError('Kiosk lock changed')
            yield

    def maintenance(self):
        self.quiet()
        if self.running():
            raise HandoffError('Existing browser or updater is running; do not replace startup')

    def write(self, expected, candidate, mode):
        if self.read(self.autostart, (mode,)) != (expected, mode):
            raise HandoffError('Autostart changed; preserve it')
        if expected == candidate:
            return
        fd, temp = tempfile.mkstemp(prefix='.it-autostart-', dir=self.autostart.parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                os.fchown(stream.fileno(), self.uid, self.autostart.stat().st_gid)
                os.fchmod(stream.fileno(), mode)
                stream.write(candidate)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, self.autostart)
            sync_dir(self.autostart.parent)
        finally:
            if os.path.lexists(temp):
                os.unlink(temp)

    def apply(self, manifest_data, expected):
        self.maintenance()
        with self.lock():
            self.maintenance()
            before, after, mode, guards, candidate = self.plan(manifest_data, expected)
            self.backups.mkdir(mode=0o700, exist_ok=True)
            checked_dir(self.backups, self.uid, self.root)
            if self.backups.stat().st_uid != self.uid or stat.S_IMODE(self.backups.stat().st_mode) != 0o700:
                raise HandoffError('Expected private desktop backup directory')
            directory = Path(tempfile.mkdtemp(prefix='handoff-', dir=self.backups))
            new_file(directory / 'before', before)
            new_file(directory / 'after', after)
            new_file(directory / 'receipt.json', encoded({'format': 1, 'uid': self.uid, 'candidate': candidate,
                'mode': mode, 'guards': guards, 'before': sha(before), 'after': sha(after)}))
            sync_dir(self.backups)
            print('Desktop backup: ' + str(directory), flush=True)
            self.maintenance()
            self.write(before, after, mode)
            if self.read(self.autostart, (mode,)) != (after, mode):
                raise HandoffError('Startup verification failed; use the retained receipt')
            return directory

    def rollback(self, directory):
        self.maintenance()
        with self.lock():
            self.maintenance()
            if directory.parent != self.backups or not directory.name.startswith('handoff-'):
                raise HandoffError('Select a direct desktop handoff backup')
            checked_dir(directory, self.uid, self.root)
            if directory.stat().st_uid != self.uid or stat.S_IMODE(directory.stat().st_mode) != 0o700:
                raise HandoffError('Unsafe desktop backup')
            receipt = json.loads(self.read(directory / 'receipt.json', (0o600,))[0])
            if set(receipt) != {'format', 'uid', 'candidate', 'mode', 'guards', 'before', 'after'} or receipt['format'] != 1 or receipt['uid'] != self.uid or receipt['mode'] not in (0o600, 0o644, 0o700, 0o755):
                raise HandoffError('Unexpected desktop receipt')
            before = self.read(directory / 'before', (0o600,))[0]
            after = self.read(directory / 'after', (0o600,))[0]
            if sha(before) != receipt['before'] or sha(after) != receipt['after'] or self.originals()[0] != receipt['guards']:
                raise HandoffError('Backup or guarded launcher/configuration changed')
            if replace_startup(before, self.launcher, self.config, self.lib / 'recovery_desktop_handoff.py') != after:
                raise HandoffError('Unexpected backup startup commands')
            now, mode = self.read(self.autostart, (receipt['mode'],))
            if now not in (before, after):
                raise HandoffError('Autostart changed; refusing rollback overwrite')
            self.write(now, before, mode)

    def launch(self):
        # Check the original launcher and pinned config before owning any browser.
        _, settings = self.originals()
        with self.lock():
            if self.running():
                raise HandoffError('Existing kiosk process is already running')
            def native(owned):
                for name in RUNTIME:
                    checked_read(self.lib / name, 0, (0o755,), self.root)
                spec = importlib.util.spec_from_file_location('it_physical_recovery', self.lib / 'physical_recovery_shell.py')
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                module.run_panel(settings, self.home, True, on_started=owned)
            def fallback():
                print('Native recovery unavailable before startup; using original launcher.', file=sys.stderr, flush=True)
                # Hold the shared kiosk lock for the lifetime of the original
                # launcher. Do not invoke a second updater after native startup.
                return subprocess.call([str(self.launcher)])
            return launch_selected(native, fallback)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('inspect', 'apply'):
        cmd = commands.add_parser(action)
        cmd.add_argument('--manifest', type=Path, required=True)
        cmd.add_argument('--manifest-sha256', required=True)
    rollback = commands.add_parser('rollback')
    rollback.add_argument('--backup', type=Path, required=True)
    commands.add_parser('launch')
    args = parser.parse_args()
    uid = os.geteuid()
    if uid < 1000 or uid == pwd.getpwnam('initiativetracker').pw_uid:
        raise HandoffError('Run as the commissioned ordinary desktop account')
    home = Path(pwd.getpwuid(uid).pw_dir)
    os.umask(0o077)
    manager = Handoff(home, uid)
    if args.action == 'launch':
        return manager.launch()
    if args.action != 'rollback':
        if not re.fullmatch(r'[0-9a-f]{64}', args.manifest_sha256):
            raise HandoffError('Expected reviewed manifest SHA-256')
        manifest = manager.read(args.manifest, (0o600,))[0]
        if args.action == 'inspect':
            before, after, _, _, candidate = manager.plan(manifest, args.manifest_sha256)
            print('Desktop startup inspection only: ' + candidate)
            print('Original SHA-256: ' + sha(before) + '\nCandidate SHA-256: ' + sha(after))
            return 0
    token = 'ENABLE-RECOVERY-DESKTOP' if args.action == 'apply' else 'RESTORE-ORIGINAL-DESKTOP'
    if not sys.stdin.isatty() or input('Type ' + token + ' after separate maintenance approval: ') != token:
        raise HandoffError('Explicit interactive approval required')
    if args.action == 'apply':
        manager.apply(manifest, args.manifest_sha256)
    else:
        manager.rollback(args.backup)
    print('Startup file only. No desktop restarted or network changed.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError, EOFError) as exc:
        print('DESKTOP HANDOFF STOPPED: ' + str(exc), file=sys.stderr)
        sys.exit(1)
