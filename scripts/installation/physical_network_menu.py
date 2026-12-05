"""Opt-in native touchscreen network menu; independent of the web application."""
from datetime import datetime, timezone
import math
import re
import string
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


def validate_credentials(credentials):
    if not isinstance(credentials, dict) or set(credentials) != {'ssid', 'password'}:
        raise ValueError('Enter a network name and password.')
    ssid, password = credentials['ssid'], credentials['password']
    if not isinstance(ssid, str) or not ssid.isprintable() or not 1 <= len(ssid.encode('utf-8')) <= 32:
        raise ValueError('Enter a network name of 1–32 UTF-8 bytes.')
    if not isinstance(password, str) or not (
        (8 <= len(password) <= 63 and all(32 <= ord(c) <= 126 for c in password)) or
        re.fullmatch(r'[0-9a-fA-F]{64}', password)
    ):
        raise ValueError('Enter an 8–63 character WPA-Personal password or a 64-digit hexadecimal key.')
    return dict(credentials)


def keyboard_rows(mode):
    if mode == 'symbols':
        return tuple(string.punctuation[i:i + 10] for i in range(0, len(string.punctuation), 10))
    rows = ('1234567890', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm')
    return tuple(row.upper() for row in rows) if mode == 'upper' else rows


class TouchCredentials:
    """ASCII touchscreen input; password is never included in display/status text."""
    def __init__(self):
        self.clear()

    def clear(self):
        self.values = {'ssid': '', 'password': ''}
        self.field = 'ssid'

    def select(self, field):
        if field not in self.values:
            raise ValueError('invalid credential field')
        self.field = field

    def press(self, key):
        value = self.values[self.field]
        if key == 'Backspace':
            self.values[self.field] = value[:-1]
        elif key == 'Clear':
            self.values[self.field] = ''
        elif len(key) == 1 and 32 <= ord(key) <= 126:
            limit = 32 if self.field == 'ssid' else 64
            if len(value) < limit:
                self.values[self.field] += key
        else:
            raise ValueError('invalid touch key')

    def take(self):
        result = validate_credentials(self.values)
        self.clear()
        return result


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

    @staticmethod
    def can_stage(snapshot):
        return bool(snapshot and snapshot.identity[0] == HOTSPOT
                    and snapshot.identity[1] in HOTSPOT_FINAL
                    and snapshot.identity[2] in RETURN_FINAL
                    and snapshot.identity[4])

    def stage_wifi(self, snapshot, credentials):
        credentials = validate_credentials(credentials)
        if not self.can_stage(snapshot):
            raise MenuError('Confirm the private hotspot before adding Wi-Fi.')
        fresh = self.snapshot()
        if fresh.identity != snapshot.identity or not self.can_stage(fresh):
            raise MenuError('The network or transition changed. Refresh and enter credentials again.')
        result = self.request('stage-wifi', credentials)
        if result.get('ok') is not True or result.get('saved') is not True:
            raise MenuError('Profile creation was not acknowledged. Refresh saved networks before retrying.')
        identifier(result.get('uuid'))
        return 'Network saved. Refresh, select the new saved network, and connect when ready.'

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


def attach(Gtk, GLib, parent, toggle, menu, apply, finished, stage):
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
    add = Gtk.Button(label='Add Wi-Fi network')
    notice = Gtk.Label(xalign=0)
    notice.set_line_wrap(True)
    notice.set_max_width_chars(42)
    controls = (status, refresh, combo, review, notice, execute, add)
    for widget in (refresh, combo, review, notice, execute, add):
        panel.pack_start(widget, False, False, 0)
        if widget is not notice:
            widget.set_size_request(-1, 48)
    parent.pack_start(panel, False, False, 0)
    state = {'busy': False, 'snapshot': None, 'reviewed': None, 'editing': False}

    def selected():
        snap, index = state['snapshot'], combo.get_active()
        return snap.choices[index] if snap and 0 <= index < len(snap.choices) else None

    def buttons():
        available = not state['busy'] and not state['editing']
        refresh.set_sensitive(available)
        combo.set_sensitive(available and bool(state['snapshot'] and state['snapshot'].choices))
        review.set_sensitive(available and selected() is not None)
        execute.set_sensitive(available and selected() is not None and state['reviewed'] == selected())
        add.set_sensitive(available and menu.can_stage(state['snapshot']))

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
        if state['busy'] or state['editing'] or finished.is_set():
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

    entry = TouchCredentials()
    form = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    form.set_no_show_all(True)
    form.pack_start(Gtk.Label(label='Add WPA-Personal Wi-Fi (save only)', xalign=0), False, False, 0)
    fields = Gtk.Box(spacing=4)
    entries = {}
    for field, label in (('ssid', 'Network name'), ('password', 'Password')):
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        select_field = Gtk.Button(label=label)
        value = Gtk.Entry()
        value.set_editable(False)
        value.set_can_focus(False)
        value.set_width_chars(15)
        if field == 'password':
            value.set_visibility(False)
            value.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        column.pack_start(select_field, False, False, 0)
        column.pack_start(value, False, False, 0)
        fields.pack_start(column, True, True, 0)
        entries[field] = value
        select_field.connect('clicked', lambda _button, f=field: select(f))
    form.pack_start(fields, False, False, 0)
    field_status = Gtk.Label(label='Entering network name', xalign=0)
    form.pack_start(field_status, False, False, 0)
    grid = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, column_spacing=2, row_spacing=2)
    form.pack_start(grid, False, False, 0)
    form_notice = Gtk.Label(xalign=0)
    form_notice.set_line_wrap(True)
    form_notice.set_max_width_chars(45)
    form.pack_start(form_notice, False, False, 0)
    key_controls = Gtk.Box(spacing=3)
    mode = {'value': 'lower'}

    def redraw_fields():
        for field, widget in entries.items():
            widget.set_text(entry.values[field])
        field_status.set_text('Entering ' + ('network name' if entry.field == 'ssid' else 'password'))

    def select(field):
        entry.select(field)
        redraw_fields()

    def key(key_value):
        entry.press(key_value)
        redraw_fields()

    def keyboard(new_mode):
        mode['value'] = new_mode
        for child in grid.get_children():
            grid.remove(child)
        for row, keys in enumerate(keyboard_rows(new_mode)):
            for col, char in enumerate(keys):
                button = Gtk.Button(label=char, use_underline=False)
                button.set_size_request(36, 38)
                button.connect('clicked', lambda _button, c=char: key(c))
                grid.attach(button, col, row, 1, 1)
        grid.show_all()

    for label, action in (
        ('abc', lambda: keyboard('lower')), ('ABC', lambda: keyboard('upper')),
        ('Symbols', lambda: keyboard('symbols')), ('Space', lambda: key(' ')),
        ('Back', lambda: key('Backspace')), ('Clear', lambda: key('Clear'))
    ):
        button = Gtk.Button(label=label)
        button.set_size_request(-1, 42)
        button.connect('clicked', lambda _button, callback=action: callback())
        key_controls.pack_start(button, True, True, 0)
    form.pack_start(key_controls, False, False, 0)
    finish_row = Gtk.Box(spacing=4)
    save = Gtk.Button(label='Save network')
    cancel = Gtk.Button(label='Cancel')
    for button in (save, cancel):
        button.set_size_request(-1, 48)
        finish_row.pack_start(button, True, True, 0)
    form.pack_start(finish_row, False, False, 0)
    panel.pack_start(form, False, False, 0)

    def close_entry(*_):
        entry.clear()
        redraw_fields()
        form_notice.set_text('')
        form.hide()
        state['editing'] = False
        for widget in controls:
            widget.show()
        buttons()

    def open_entry(*_):
        if state['busy'] or state['editing'] or not menu.can_stage(state['snapshot']):
            return
        state['editing'] = True
        state['reviewed'] = None
        entry.clear()
        redraw_fields()
        keyboard('lower')
        form_notice.set_text('')
        for widget in controls:
            widget.hide()
        form.set_no_show_all(False)
        form.show_all()
        form.set_no_show_all(True)

    def save_entry(*_):
        if state['busy'] or not state['editing']:
            return
        snapshot = state['snapshot']
        try:
            credentials = entry.take()
        except ValueError as exc:
            form_notice.set_text(str(exc))
            return
        close_entry()
        work(lambda: stage(snapshot, credentials), False)

    add.connect('clicked', open_entry)
    cancel.connect('clicked', close_entry)
    save.connect('clicked', save_entry)

    def toggle_panel(*_):
        if panel.get_visible():
            if state['editing']:
                close_entry()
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
