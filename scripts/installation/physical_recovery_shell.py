#!/usr/bin/python3 -I
"""Draft independent touchscreen Home/recovery shell; not a commissioned launcher.

No privilege elevation, browser debugging API or web server.
The default prototype is read-only; optional network controls use the separate
restricted broker and are not commissioned by this source increment.
"""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import queue
import signal
import socket
import stat
import struct
import subprocess
import threading
import time
import uuid

HTTP_SETUP = 'http://127.0.0.1:5000/setup'
CHECKER = '/usr/local/bin/initiativetracker-check-update'
SOCKET = '/run/initiativetracker/physical-console.sock'


class RecoverySession:
    """One owner of browser/update processes, with injectable disposable fixtures."""
    def __init__(self, probe, browser_args, spawn, stop, checker=CHECKER):
        self.probe = probe
        self.browser_args = browser_args
        self.spawn = spawn
        self.stop = stop
        self.checker = checker
        self.update_started = False
        self.updater = None
        self.browser = None
        self.active_url = None
        self.failures = 0

    def close_browser(self):
        if self.browser is not None:
            self.stop(self.browser)
            self.browser = None
        self.active_url = None
        self.failures = 0

    def step(self, home=False):
        # Never terminate or restart an active installer to recover navigation.
        if self.updater is not None:
            if self.updater.poll() is None:
                return 'Update in progress; finish the update prompt.'
            self.updater = None
        target = self.probe()
        if not self.update_started and target:
            self.update_started = True
            self.updater = self.spawn([self.checker])
            return 'Checking for updates.'
        if self.browser is not None and self.browser.poll() is not None:
            self.close_browser()
        if home:
            self.close_browser()
        elif self.browser is not None:
            unavailable = not target or (self.active_url != HTTP_SETUP and target != self.active_url)
            self.failures = self.failures + 1 if unavailable else 0
            if self.failures < 3:
                if unavailable:
                    return 'Checking hub connection.'
                return self.ready_message()
            self.close_browser()
        if not target:
            return 'Hub unavailable. Home will retry when the application is healthy.'
        self.browser = self.spawn(self.browser_args(target))
        self.active_url = target
        self.failures = 0
        return self.ready_message()

    def ready_message(self):
        return ('Local HTTP recovery only; secure access unavailable.'
                if self.active_url == HTTP_SETUP else 'Hub ready.')

    def close(self):
        self.close_browser()
        # An installer may be transacting independently. Never kill it here.


def read_console(action, path=SOCKET, timeout=35):
    """Keep the original read-only surface distinct from the opt-in menu."""
    if action not in ('status', 'list-saved'):
        raise ValueError('unsupported read-only request')
    return console_request(action, None, path, timeout)


def console_request(action, identity, path=SOCKET, timeout=None):
    """Fixed native broker protocol; no HTTP fallback or caller-supplied argv."""
    if action == 'stage-wifi':
        if not isinstance(identity, dict) or set(identity) != {'ssid', 'password'} or not all(isinstance(v, str) for v in identity.values()):
            raise ValueError('invalid credential request')
        request = {'action': action, 'credentials': identity}
    else:
        request = {'action': action, 'uuid': identity}
    if action in ('status', 'list-saved', 'begin-hotspot', 'recover-hotspot'):
        if identity is not None:
            raise ValueError('unexpected identity')
    elif action in ('begin-return', 'confirm-hotspot', 'confirm-return', 'cancel-hotspot', 'cancel-return'):
        if not isinstance(identity, str) or str(uuid.UUID(identity)) != identity:
            raise ValueError('invalid identity')
    elif action != 'stage-wifi':
        raise ValueError('unsupported network request')
    raw = (json.dumps(request) + '\n').encode()
    if len(raw) > 1025:
        raise ValueError('oversized recovery request')
    if timeout is None:
        timeout = 35 if action in ('status', 'list-saved') else 125
    deadline = time.monotonic() + timeout
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(path)
        _, uid, _ = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize('3i')))
        if uid != 0:
            raise PermissionError('untrusted recovery broker')
        conn.sendall(raw)
        data = bytearray()
        while b'\n' not in data:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('recovery response timed out')
            conn.settimeout(remaining)
            chunk = conn.recv(4096)
            if not chunk:
                raise ValueError('incomplete recovery response')
            data.extend(chunk)
            if len(data) > 32768:
                raise ValueError('oversized recovery response')
        if data.index(b'\n') != len(data) - 1:
            raise ValueError('extra recovery response data')
    reply = json.loads(data[:-1])
    if not isinstance(reply, dict) or reply.get('ok') is not True:
        raise RuntimeError('recovery broker refused request')
    return reply


def network_readout(reader=read_console):
    try:
        state = reader('status')
        active = state['active']
        if not isinstance(active, str) or len(active) > 256:
            raise ValueError('invalid active connection')
        return (f'Connection: {active}\nHotspot: {state["hotspotState"]}\n'
                f'Saved Wi-Fi return: {state["returnState"]}\n'
                'Network changes are not enabled in this prototype.')
    except (OSError, KeyError, ValueError, RuntimeError):
        return 'Independent network status unavailable. No network change was attempted.'


def load_kiosk():
    path = Path(__file__).with_name('kiosk.py')
    spec = importlib.util.spec_from_file_location('it_recovery_kiosk', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def start_child(argv):
    return subprocess.Popen(argv, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_panel(settings, home, native_controls=False, on_started=lambda: None):
    # Optional, separately reviewed Debian desktop dependency; no install here.
    import gi
    gi.require_version('Gtk', '3.0')
    gi.require_version('GtkLayerShell', '0.1')
    from gi.repository import Gtk, GtkLayerShell, GLib

    if not Gtk.init_check(None)[0] or not GtkLayerShell.is_supported():
        raise RuntimeError('Wayland layer-shell is required; preserve the existing launcher.')
    kiosk = load_kiosk()
    def probe():
        if not kiosk.local_hub_reachable():
            return None
        return kiosk.hub_target(settings)
    def browser_args(target):
        args = kiosk.hub_resume_command(home)
        args[-1] = target  # already validated by the local probe; same profile
        return args
    session = RecoverySession(probe, browser_args, start_child, kiosk.stop_child)
    window = Gtk.Window()
    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, 'initiativetracker-recovery')
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.OVERLAY)
    GtkLayerShell.set_anchor(window, GtkLayerShell.Edge.TOP, True)
    GtkLayerShell.set_anchor(window, GtkLayerShell.Edge.LEFT, True)
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.NONE)
    GtkLayerShell.set_exclusive_zone(window, 0)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.set_border_width(8)
    row = Gtk.Box(spacing=8)
    home_button = Gtk.Button(label='Home / Recover')
    home_button.set_size_request(156, 48)
    network_button = Gtk.Button(label='Network status')
    network_button.set_size_request(136, 48)
    row.pack_start(home_button, False, False, 0)
    row.pack_start(network_button, False, False, 0)
    box.pack_start(row, False, False, 0)
    message = Gtk.Label(label='Starting local recovery shell…', xalign=0)
    message.set_line_wrap(True)
    message.set_max_width_chars(42)
    box.pack_start(message, False, False, 0)
    details = Gtk.Label(xalign=0)
    details.set_line_wrap(True)
    details.set_max_width_chars(42)
    details.set_no_show_all(True)
    box.pack_start(details, False, False, 0)
    window.add(box)
    requests = queue.Queue(maxsize=1)
    finished = threading.Event()
    network_busy = threading.Event()
    lifecycle_lock = threading.Lock()
    def enqueue(action):
        try:
            requests.put_nowait(action)
        except queue.Full:
            pass
    home_button.connect('clicked', lambda *_: enqueue('home'))
    def network(*_):
        if details.get_visible():
            details.hide()
        else:
            details.set_text('Checking independent network status…')
            details.show()
            if not network_busy.is_set():
                network_busy.set()
                threading.Thread(target=read_network, name='network-readout', daemon=True).start()
    if native_controls:
        menu_path = Path(__file__).with_name('physical_network_menu.py')
        spec = importlib.util.spec_from_file_location('it_network_menu', menu_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        menu = module.NetworkMenu(console_request)
        def mutate(operation):
            # Serialize mutations with the browser/update lifecycle.
            with lifecycle_lock:
                if session.updater is not None and session.updater.poll() is None:
                    raise module.MenuError('Finish the update prompt before changing networks.')
                if finished.is_set():
                    raise module.MenuError('Recovery shell is closing.')
                return operation()
        def apply(snapshot, choice):
            return mutate(lambda: menu.apply(snapshot, choice))
        def stage(snapshot, credentials):
            return mutate(lambda: menu.stage_wifi(snapshot, credentials))
        network_button.set_label('Network')
        module.attach(Gtk, GLib, box, network_button, menu, apply, finished, stage)
    else:
        network_button.connect('clicked', network)
    def update_label(label, text):
        if not finished.is_set():
            label.set_text(text)
        return False
    def read_network():
        try:
            GLib.idle_add(update_label, details, network_readout())
        finally:
            network_busy.clear()
    def worker():
        try:
            action = None
            while not finished.is_set():
                try:
                    with lifecycle_lock:
                        result = session.step(home=action == 'home')
                    GLib.idle_add(update_label, message, result)
                except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                    GLib.idle_add(update_label, message, 'Recovery failed; use Home to retry.')
                try:
                    action = requests.get(timeout=3)
                except queue.Empty:
                    action = None
        finally:
            session.close()
    thread = threading.Thread(target=worker, name='physical-recovery', daemon=False)
    window.connect('delete-event', lambda *_: True)
    def quit_panel():
        Gtk.main_quit()
        return True
    signal_sources = [GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signum, quit_panel)
                      for signum in (signal.SIGTERM, signal.SIGINT)]
    window.show_all()
    # Once marked, no startup wrapper may launch a second updater/browser,
    # even if a later initialization step or the native event loop fails.
    on_started()
    thread.start()
    try:
        Gtk.main()
    finally:
        finished.set()
        enqueue('exit')
        thread.join()
        for source in signal_sources:
            GLib.source_remove(source)
        window.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path)
    parser.add_argument('--prototype', action='store_true', required=True)
    parser.add_argument('--prototype-network-controls', action='store_true')
    args = parser.parse_args()
    if os.geteuid() < 1000:
        raise SystemExit('Run only as the commissioned ordinary desktop user.')
    home = Path.home()
    config = home / '.config/initiativetracker-hub/kiosk.json'
    if args.config != config:
        raise SystemExit('Expected the existing hub kiosk configuration.')
    with os.fdopen(os.open(config, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise SystemExit('Unsafe kiosk configuration.')
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise SystemExit('Oversized kiosk configuration.')
    settings = json.loads(raw)
    if not isinstance(settings, dict) or settings.get('role') != 'hub' or not settings.get('hub_id'):
        raise SystemExit('Expected a hub configuration with a pinned identity.')
    # Same lock as the optional existing kiosk supervisor. The direct launcher
    # is not locked: commissioning must replace its autostart and quiesce it.
    state = home / '.local/state/initiativetracker-hub'
    os.umask(0o077)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / 'kiosk.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_panel(settings, home, args.prototype_network_controls)


if __name__ == '__main__':
    main()
