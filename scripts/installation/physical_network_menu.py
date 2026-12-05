"""Opt-in native touchscreen network menu; independent of the web application."""
from datetime import datetime, timezone
import math
import threading
from typing import NamedTuple
import uuid

HOTSPOT = 'InitiativeTracker-Recovery'
NO_CONNECTION = ('', '--', 'unknown', 'Unavailable')
HOTSPOT_FINAL = ('none', 'completed', 'recovered')
RETURN_FINAL = ('none', 'confirmed', 'rolled_back')


class Choice(NamedTuple):
    action: str
    identity: str | None
    label: str


class Snapshot(NamedTuple):
    identity: tuple
    text: str
    choices: tuple[Choice, ...]


class MenuError(RuntimeError):
    pass


def identifier(value):
    if not isinstance(value, str) or str(uuid.UUID(value)) != value:
        raise ValueError('invalid identity')
    return value


def display_text(value, limit=256):
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError('invalid network status')
    return value


def deadline_text(utc, epoch):
    if utc:
        value = datetime.fromisoformat(utc.replace('Z', '+00:00'))
        if value.tzinfo is None:
            raise ValueError('invalid deadline')
    elif epoch:
        seconds = float(epoch)
        if not math.isfinite(seconds):
            raise ValueError('invalid deadline')
        value = datetime.fromtimestamp(seconds, timezone.utc)
    else:
        return ''
    return value.astimezone().strftime('%H:%M:%S %Z')


class NetworkMenu:
    def __init__(self, request):
        self.request = request

    def snapshot(self):
        state = self.request('status', None)
        if state.get('ok') is not True:
            raise MenuError('Network status unavailable.')
        active = display_text(state['active'])
        h, r = state['hotspotState'], state['returnState']
        if h not in (*HOTSPOT_FINAL, 'pending', 'target_validated', 'restore_previous', 'activate_recovery') or r not in (*RETURN_FINAL, 'pending', 'failed'):
            raise ValueError('invalid transition state')
        he, re = state['hotspotEnabled'], state['returnEnabled']
        if type(he) is not bool or type(re) is not bool:
            raise ValueError('invalid controller gates')
        hid, rid = state['hotspotTransitionId'], state['returnTransitionId']
        for value, pending in ((hid, h == 'pending'), (rid, r == 'pending')):
            if value is not None:
                identifier(value)
                if not pending:
                    raise ValueError('unexpected transition identity')
        hd, rd = state['hotspotDeadlineUtc'], state['returnDeadlineEpoch']
        display_text(hd, 64)
        display_text(rd, 64)
        identity = (active, h, r, he, re, hid, rid, hd, rd)
        text = f'Connection: {active or "Disconnected"}\nHotspot: {h}\nSaved Wi-Fi return: {r}'
        choices = []
        if h == 'pending' or r == 'pending':
            deadline = deadline_text(hd if h == 'pending' else '', rd if r == 'pending' else '')
            if deadline:
                text += '\nConfirmation deadline: ' + deadline
            if he and h == 'pending' and hid and r in RETURN_FINAL:
                if active == HOTSPOT:
                    choices.append(Choice('confirm-hotspot', hid, 'Keep private hotspot'))
                choices.append(Choice('cancel-hotspot', hid, 'Cancel hotspot switch'))
            elif re and r == 'pending' and rid and h in HOTSPOT_FINAL:
                if active not in (*NO_CONNECTION, HOTSPOT):
                    choices.append(Choice('confirm-return', rid, 'Keep saved Wi-Fi'))
                choices.append(Choice('cancel-return', rid, 'Return to private hotspot'))
            else:
                text += '\nNo exact controllable transition. Refresh or allow recovery to finish.'
        elif h in HOTSPOT_FINAL and r in RETURN_FINAL:
            if active == HOTSPOT and re:
                result = self.request('list-saved', None)
                profiles = result.get('profiles')
                if result.get('ok') is not True or not isinstance(profiles, list) or len(profiles) > 64:
                    raise ValueError('invalid saved Wi-Fi response')
                seen = set()
                for profile in profiles:
                    uid = identifier(profile['uuid'])
                    name = display_text(profile['name'])
                    if not name or uid in seen:
                        raise ValueError('invalid saved Wi-Fi profile')
                    seen.add(uid)
                    label = name if len(name) <= 32 else name[:29] + '…'
                    choices.append(Choice('begin-return', uid, f'Connect: {label} ({uid[-8:]})'))
                if not choices:
                    text += '\nNo saved Wi-Fi networks available.'
            elif active not in (*NO_CONNECTION, HOTSPOT) and he:
                choices.append(Choice('begin-hotspot', None, 'Switch to private hotspot'))
            elif active in ('', '--', 'unknown') and he:
                text += '\nStart the private hotspot only when Wi-Fi is fully disconnected.'
                choices.append(Choice('recover-hotspot', None, 'Start private hotspot'))
            elif active in NO_CONNECTION:
                text += '\nDisconnected recovery is unavailable.'
        else:
            text += '\nRecovery is in progress or requires attention. Refresh status.'
        if not he or not re:
            text += '\nSome network controls are disabled.'
        return Snapshot(identity, text, tuple(choices))

    def apply(self, snapshot, choice):
        if choice not in snapshot.choices:
            raise MenuError('Choose an available operation first.')
        fresh = self.snapshot()
        if fresh.identity != snapshot.identity or choice not in fresh.choices:
            raise MenuError('The network or transition changed. Refresh and choose again.')
        result = self.request(choice.action, choice.identity)
        if result.get('ok') is not True:
            raise MenuError('The controller did not confirm this operation. Refresh status.')
        if choice.action.startswith('begin-'):
            if result.get('requested') is not True:
                raise MenuError('Switch receipt unavailable. Refresh status.')
            return 'Switch requested. Refresh to check the new connection and confirm it.'
        return 'Operation acknowledged. Refresh to verify the connection.'


def attach(Gtk, GLib, parent, toggle, menu, apply, finished):
    """Only explicit review + Apply invokes a command. No auto retry or auto confirm."""
    panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    panel.set_no_show_all(True)
    status = Gtk.Label(xalign=0)
    status.set_line_wrap(True)
    status.set_max_width_chars(42)
    panel.pack_start(status, False, False, 0)
    refresh = Gtk.Button(label='Refresh network status')
    combo = Gtk.ComboBoxText()
    review = Gtk.Button(label='Review selected operation')
    execute = Gtk.Button(label='Apply selected operation')
    notice = Gtk.Label(xalign=0)
    notice.set_line_wrap(True)
    notice.set_max_width_chars(42)
    for widget in (refresh, combo, review, notice, execute):
        panel.pack_start(widget, False, False, 0)
        if widget is not notice:
            widget.set_size_request(-1, 48)
    parent.pack_start(panel, False, False, 0)
    state = {'busy': False, 'snapshot': None, 'reviewed': None}

    def selected():
        snap, index = state['snapshot'], combo.get_active()
        return snap.choices[index] if snap and 0 <= index < len(snap.choices) else None

    def buttons():
        available = not state['busy']
        refresh.set_sensitive(available)
        combo.set_sensitive(available and bool(state['snapshot'] and state['snapshot'].choices))
        review.set_sensitive(available and selected() is not None)
        execute.set_sensitive(available and selected() is not None and state['reviewed'] == selected())

    def changed(*_):
        state['reviewed'] = None
        notice.set_text('Select an operation and review it before applying.')
        buttons()

    def complete(snapshot, message):
        if finished.is_set():
            return False
        state['busy'] = False
        state['snapshot'] = snapshot
        state['reviewed'] = None
        combo.remove_all()
        if snapshot:
            status.set_text(snapshot.text)
            for choice in snapshot.choices:
                combo.append_text(choice.label)
        else:
            status.set_text('Refresh to obtain current network status.')
        notice.set_text(message)
        buttons()
        return False

    def work(operation, is_refresh):
        if state['busy'] or finished.is_set():
            return
        state.update(busy=True, snapshot=None, reviewed=None)
        combo.remove_all()
        notice.set_text('Checking network…' if is_refresh else 'Applying operation; do not repeat it.')
        buttons()
        def background():
            try:
                result = operation()
                outcome = (result, 'Select an available operation.') if is_refresh else (None, result)
            except MenuError as exc:
                outcome = (None, str(exc))
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError):
                outcome = (None, 'Network result unavailable. Refresh before trying another operation.')
            GLib.idle_add(complete, *outcome)
        threading.Thread(target=background, name='native-network-menu', daemon=True).start()

    def refresh_now(*_):
        work(menu.snapshot, True)

    def review_now(*_):
        choice = selected()
        if not state['busy'] and choice is not None:
            state['reviewed'] = choice
            notice.set_text(choice.label + '. This can disconnect game devices. Apply to proceed.')
            buttons()

    def execute_now(*_):
        snapshot, choice = state['snapshot'], selected()
        if not state['busy'] and choice is not None and state['reviewed'] == choice:
            work(lambda: apply(snapshot, choice), False)

    def toggle_panel(*_):
        if panel.get_visible():
            panel.hide()
        else:
            panel.set_no_show_all(False)
            panel.show_all()
            panel.set_no_show_all(True)
            if not state['busy']:
                refresh_now()

    combo.connect('changed', changed)
    refresh.connect('clicked', refresh_now)
    review.connect('clicked', review_now)
    execute.connect('clicked', execute_now)
    toggle.connect('clicked', toggle_panel)
    buttons()
    return panel
