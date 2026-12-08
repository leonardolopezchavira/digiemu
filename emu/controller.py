"""A MIDI controller as a second front panel.

A controller's knobs, pads and buttons can play the emulated panel itself:
an endless encoder turns a knob the way the knob's own encoder does, a pad
plays a pad with its velocity, and a button presses a key for as long as it
is held. This goes in through the window's input (the same queue a mouse
click goes in by), not through MIDI, so it works whatever the firmware's
MIDI settings are -- INPUT FROM, channels, CC receive -- and an endless
encoder moves a parameter from where it is, as on the hardware, rather than
jumping it to the controller's absolute value.

Only the device input chosen in the MIDI window is read this way (emu/midi.py
HostMidi's `device_sink`); the virtual port a DAW plays is left alone.
Whatever the controller sends that no binding claims -- the keyboard's notes,
pitch bend, clock -- goes on to the DIN port as before.

Bindings live in controller.json beside midi.json:

    {"version": 1,
     "bindings": [
       {"source": "cc", "channel": 1, "number": 21, "target": "PITCH",
        "mode": "twos", "scale": 1.0},
       {"source": "note", "channel": 10, "number": 36, "target": "T1"},
       {"source": "cc", "channel": 1, "number": 64, "target": "FUNCTION"}]}

`source` is "cc" or "note"; `channel` is 1..16, or null for any; `target` is
a control's name as the window labels it (an encoder, a key or a pad).

How an encoder binding reads a CC's value, `mode`:

- "twos": relative, two's complement -- 1..63 clockwise, 127..65 back
  (most endless-encoder controllers, Elektron's own "relative").
- "offset64": relative, offset -- 65 is one step clockwise, 63 one back.
- "signmag": relative, sign and magnitude -- 1..63 clockwise, 65..127 back.
- "auto": relative, either "offset64" (a value from 33 to 95) or "twos"
  (any other), told apart per message -- the Arturia BeatStep Pro's
  "Relative #1" and "Relative #2" both read right.
- "absolute": 0..127; the change from the last value is turned.

`scale` multiplies the steps (0.5 for half speed, fractions carry over).
`tap`: true makes a key binding press and let go of the key at once on any
non-zero value, for a button that sends no release (a transport button's CC).
`learn` binds the next control that moves, and guesses `mode` from the
values it sends.

    uv run python -m emu.controller --monitor [PORT]

lists the inputs and prints what a controller sends, decoded, to find out
what its knobs send before binding them.
"""
import json
import os
import threading
import time

from emu import midi

ENCODER, KEY, PAD = 'encoder', 'key', 'pad'
CC, NOTE = 'cc', 'note'
MODES = ('twos', 'offset64', 'signmag', 'auto', 'absolute')
MAX_STEPS = 16              # per message: an accelerated spin, clamped
LEARN_SAMPLES = 6           # values the mode guess looks at


def relative_steps(value, mode):
    """-> the steps a CC value means in a relative `mode` (not absolute)."""
    value &= 0x7F
    if mode == 'twos':
        return value - 128 if value >= 64 else value
    if mode == 'offset64':
        return value - 64
    if mode == 'signmag':
        return -(value - 64) if value >= 64 else value
    if mode == 'auto':
        return value - 64 if 33 <= value <= 95 else \
            relative_steps(value, 'twos')
    raise ValueError('not a relative mode: %r' % (mode,))


def guess_mode(values):
    """-> the encoder mode a run of CC values from one knob most likely
    is (see the module docstring), for learn."""
    values = [v & 0x7F for v in values]
    if not values:
        return 'absolute'
    if len(set(values)) >= 4:           # a sweep through values: absolute
        return 'absolute'
    low = any(1 <= v <= 15 for v in values)
    top = any(113 <= v <= 127 for v in values)
    under = any(48 <= v < 64 for v in values)
    over = any(64 < v <= 80 for v in values)
    if top:
        return 'twos'
    if low and over:
        return 'signmag'
    if low:
        return 'twos'
    if under or over:
        return 'offset64'
    return 'absolute'


REALTIME_TRANSPORT = (0xFA, 0xFB, 0xFC)      # START, CONTINUE, STOP
_DATA_BYTES = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1,
               0xE0: 2}


def split(msg):
    """-> the channel messages in `msg`, one bytes each, in order. SysEx and
    system messages are left out, a SysEx that a status byte cuts short
    included; a channel message's data bytes after its first carry its
    status on (running status)."""
    out, status, cur, in_sysex = [], None, None, False
    for byte in msg:
        if byte >= 0xF8:                      # real-time: anywhere, alone
            continue
        if byte == 0xF0:
            in_sysex, status, cur = True, None, None
            continue
        if byte >= 0x80:
            in_sysex = False
            if byte >= 0xF0:                  # F7 and system common
                status, cur = None, None
                continue
            status, cur = byte, [byte]
            continue
        if in_sysex or status is None:
            continue
        if cur is None:
            cur = [status]
        cur.append(byte)
        if len(cur) == 1 + _DATA_BYTES[status & 0xF0]:
            out.append(bytes(cur))
            cur = None
    return out


def parse(msg):
    """-> (source, channel 1..16, number, value) for a CC, note-on or
    note-off (a note-off's value is 0), or None for anything else."""
    if len(msg) < 3:
        return None
    status, a, b = msg[0], msg[1] & 0x7F, msg[2] & 0x7F
    kind, channel = status & 0xF0, (status & 0x0F) + 1
    if kind == 0xB0:
        return (CC, channel, a, b)
    if kind == 0x90:
        return (NOTE, channel, a, b)
    if kind == 0x80:
        return (NOTE, channel, a, 0)
    return None


class Binding:
    """One controller control -> one panel control."""

    def __init__(self, source, channel, number, target, mode=None,
                 scale=1.0, tap=False):
        if source not in (CC, NOTE):
            raise ValueError('source must be "cc" or "note", not %r'
                             % (source,))
        if channel is not None and not 1 <= int(channel) <= 16:
            raise ValueError('channel must be 1..16 or null')
        if mode is not None and mode not in MODES:
            raise ValueError('mode must be one of %s' % ', '.join(MODES))
        self.source = source
        self.channel = None if channel is None else int(channel)
        self.number = int(number) & 0x7F
        self.target = str(target)
        self.mode = mode
        self.scale = float(scale)
        self.tap = bool(tap)
        self._last = None             # absolute: the last value
        self._carry = 0.0             # scale's fraction

    def matches(self, source, channel, number):
        return (source == self.source and number == self.number
                and self.channel in (None, channel))

    def steps(self, value):
        """-> whole encoder steps for one CC value (an encoder binding)."""
        mode = self.mode or 'twos'
        if mode == 'absolute':
            last, self._last = self._last, value
            raw = 0 if last is None else value - last
        else:
            raw = relative_steps(value, mode)
        self._carry += raw * self.scale
        whole = int(self._carry)
        self._carry -= whole
        return max(-MAX_STEPS, min(MAX_STEPS, whole))

    def to_json(self):
        out = {'source': self.source, 'channel': self.channel,
               'number': self.number, 'target': self.target}
        if self.mode:
            out['mode'] = self.mode
        if self.scale != 1.0:
            out['scale'] = self.scale
        if self.tap:
            out['tap'] = True
        return out

    @classmethod
    def from_json(cls, d):
        return cls(d['source'], d.get('channel'), d['number'], d['target'],
                   d.get('mode'), d.get('scale', 1.0), d.get('tap', False))

    def describe(self):
        ch = 'any channel' if self.channel is None else 'ch %d' % self.channel
        what = 'CC %d' % self.number if self.source == CC else \
            'note %d' % self.number
        mode = ' (%s)' % self.mode if self.mode else ''
        tap = ' (tap)' if self.tap else ''
        return '%s, %s%s%s' % (what, ch, mode, tap)


class Controller:
    """Turns a controller's messages into panel input.

    `send(kind, code, arg)` is the panel's input: ('encoder', code, steps),
    ('press', code, velocity) and ('release', code, 0), as the window sends
    them. `controls()` -> {name: (kind, code)} for the device's panel: who
    a target names. Both are looked up per message, so the device can be
    identified after this is made.
    """

    def __init__(self, send, controls, path=None):
        self._send = send
        self._controls = controls
        self.path = path
        self.bindings = []
        self._lock = threading.Lock()
        self._learning = None         # target name while learning
        self._learn_vals = []
        self._learnt = None           # the binding learn made, refining
        self.on_change = None         # called (from any thread) on a change
        self.last = None              # the last message seen, decoded
        if path:
            self.load()

    # -- bindings -------------------------------------------------------------
    def load(self):
        try:
            with open(self.path) as f:
                raw = json.load(f)
        except (OSError, ValueError):
            return False
        bindings = []
        for d in raw.get('bindings', ()):
            try:
                bindings.append(Binding.from_json(d))
            except (KeyError, TypeError, ValueError) as exc:
                print('[controller] binding %r skipped: %s' % (d, exc),
                      flush=True)
        with self._lock:
            self.bindings = bindings
        return True

    def save(self):
        if not self.path:
            return
        with self._lock:
            data = {'version': 1,
                    'bindings': [b.to_json() for b in self.bindings]}
        tmp = self.path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.path)

    def bind(self, binding):
        """Add `binding`, replacing any for the same source or target."""
        with self._lock:
            self.bindings = [
                b for b in self.bindings
                if b.target != binding.target
                and not b.matches(binding.source, binding.channel,
                                  binding.number)]
            self.bindings.append(binding)
        self._changed()

    def replace_all(self, bindings):
        """Use `bindings` in place of every binding there is (a ready-made
        layout, emu/beatsteppro.py)."""
        with self._lock:
            self.bindings = list(bindings)
            self._learning = self._learnt = None
        self._changed()

    def unbind(self, target):
        with self._lock:
            self.bindings = [b for b in self.bindings if b.target != target]
        self._changed()

    def binding_for(self, target):
        with self._lock:
            return next((b for b in self.bindings if b.target == target),
                        None)

    def learn(self, target):
        """Bind the next control that moves to `target` (None: stop)."""
        with self._lock:
            self._learning = target
            self._learn_vals = []
            self._learnt = None
        self._changed()

    @property
    def learning(self):
        return self._learning

    def _changed(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception:                         # noqa: BLE001
                pass

    # -- messages -------------------------------------------------------------
    def handle(self, msg):
        """One message from the controller. -> True if a binding (or learn)
        took it, False to let it go on to the DIN port.

        A packet holding several messages (macOS can hand over a transport
        button's MMC, real-time byte and CC as one, the CC inside a broken
        SysEx) is split, and each message in it is played; such a packet
        goes no further. START, CONTINUE and STOP are dropped while a
        binding taps a key (a transport button bound to PLAY or STOP), so
        the firmware is not started twice by one press."""
        msg = bytes(msg)
        if len(msg) == 1 and msg[0] in REALTIME_TRANSPORT:
            with self._lock:
                return any(b.tap for b in self.bindings)
        parts = split(msg)
        if len(parts) > 1 or (parts and parts[0] != msg):
            for part in parts:
                self._handle_one(part)
            return True
        return self._handle_one(msg)

    def _handle_one(self, msg):
        ev = parse(msg)
        if ev is None:
            return False
        source, channel, number, value = ev
        self.last = ev
        if self._learn(source, channel, number, value):
            return True
        with self._lock:
            hit = next((b for b in self.bindings
                        if b.matches(source, channel, number)), None)
        if hit is None:
            return False
        control = (self._controls() or {}).get(hit.target)
        if control is None:
            return True               # bound to a control this device lacks
        kind, code = control
        if kind == ENCODER:
            if source == CC:
                steps = hit.steps(value)
            else:                     # a note: one step per press
                steps = 1 if value else 0
            if steps:
                self._send('encoder', code, steps)
        elif kind == PAD:
            if value:
                self._send('press', code, value)
            else:
                self._send('release', code, 0)
        elif hit.tap:
            if value:
                self._send('press', code, 0)
                self._send('release', code, 0)
        else:
            self._send('press' if value else 'release', code, 0)
        return True

    def _learn(self, source, channel, number, value):
        """Learn's share of a message. -> True if learn took it.

        The first control to move is bound at once. A knob on a CC stays in
        learn for its next few values, which refine the guess at its mode;
        any other control ends learn and acts as usual."""
        new, took = None, True
        with self._lock:
            target, learnt = self._learning, self._learnt
            if target is None:
                return False
            if learnt is None:
                if source == NOTE and not value:
                    return True                   # a key let go is no move
                kind = ((self._controls() or {}).get(target) or (None,))[0]
                relative = kind == ENCODER and source == CC
                new = Binding(source, channel, number, target,
                              guess_mode([value]) if relative else None)
                self._learn_vals = [value]
                if relative:
                    self._learnt = new
                else:
                    self._learning = None
            elif learnt.matches(source, channel, number):
                self._learn_vals.append(value)
                learnt.mode = guess_mode(self._learn_vals)
                if len(self._learn_vals) >= LEARN_SAMPLES:
                    self._learning = self._learnt = None
            else:
                self._learning = self._learnt = None
                took = False
        if new is not None:
            self.bind(new)
        else:
            self._changed()
        return took

    def finish_learn(self):
        """Stop learning, keeping what was learnt."""
        with self._lock:
            self._learning = self._learnt = None
        self._changed()


# A key named as a knob is that knob's push switch. The Models' firmware
# calls the LEVEL/DATA knob's push "PITCH" (emu/mdpanel.py KNOB_PUSH).
KEY_ALIASES = {'model': {'PITCH': 'DATA PUSH'}}


def panel_controls(device):
    """-> {name: (kind, code)} for `device`'s window: its encoders, its pads
    and its other keys, by the names the window shows."""
    if device is None:
        return {}
    out = {}
    knobs = set((getattr(device, 'encoder_labels', None) or {}).values())
    aliases = KEY_ALIASES.get(getattr(device, 'panel_kind', None), {})
    for code, name in (getattr(device, 'labels', None) or {}).items():
        if name in knobs:             # a knob's push switch, named as it
            name = aliases.get(name, name + ' PUSH')
        out[name] = (PAD if code in (getattr(device, 'pads', None) or {})
                     else KEY, code)
    for code, name in (getattr(device, 'encoder_labels', None) or {}).items():
        out[name] = (ENCODER, code)
    return out


def translate(bindings, source_device, device):
    """-> (`bindings` made for `source_device`'s window, retargeted to the
    control in the same place on `device`'s, skipped: the targets with no
    counterpart). A place is the control's kind and code, so the
    Model:Cycles' COLOR becomes the Model:Samples' SMPL START and MACHINE
    becomes WAVE; a binding to a control `device` also has is kept as is."""
    src = panel_controls(source_device)
    by_place = {place: name for name, place in panel_controls(device).items()}
    out, skipped = [], []
    for b in bindings:
        name = by_place.get(src.get(b.target))
        if name is None:
            skipped.append(b.target)
            continue
        out.append(Binding(b.source, b.channel, b.number, name, b.mode,
                           b.scale, b.tap))
    return out, skipped


def copy_from_sibling(path, device, devices=None):
    """Seed a firmware folder's first controller.json from another product
    with the same panel: the Model:Samples starts with the bindings made on
    the Model:Cycles (and the other way round), moved to the same knobs and
    keys by place (translate). Only when `path` does not exist yet, so a
    product's own bindings are never touched.

    The other folders are `path`'s firmware folder's siblings (the portable
    app's firmware/<name>/), each named by its firmware.json; the most
    recently changed controller.json wins. -> (the product it came from,
    bindings copied) or None."""
    if not path or device is None or os.path.exists(path):
        return None
    here = os.path.dirname(os.path.abspath(path))
    root = os.path.dirname(here)
    if devices is None:
        from emu import device as devmod
        try:
            devices = devmod.load_all()
        except Exception:                             # noqa: BLE001
            return None
    by_name = {d.name: d for d in devices}
    found = []
    try:
        names = os.listdir(root)
    except OSError:
        return None
    for name in names:
        folder = os.path.join(root, name)
        other = os.path.join(folder, 'controller.json')
        if folder == here or not os.path.isfile(other):
            continue
        try:
            with open(os.path.join(folder, 'firmware.json')) as f:
                release = json.load(f).get('release') or {}
        except (OSError, ValueError, AttributeError):
            continue
        source = by_name.get(release.get('device_name'))
        if (source is None or source.name == device.name
                or getattr(source, 'panel_kind', None)
                != getattr(device, 'panel_kind', None)):
            continue
        found.append((os.path.getmtime(other), other, source))
    if not found:
        return None
    _t, other, source = max(found, key=lambda f: f[0])
    loaded = Controller(lambda *a: None, lambda: {}, other)
    bindings, _skipped = translate(loaded.bindings, source, device)
    if not bindings:
        return None
    seeded = Controller(lambda *a: None, lambda: {})
    seeded.path = path
    seeded.bindings = bindings
    seeded.save()
    return source.name, len(bindings)


def settings_path(midi_json):
    """-> controller.json beside the window's midi.json."""
    if not midi_json:
        return None
    return os.path.join(os.path.dirname(midi_json), 'controller.json')


def _describe(ev):
    source, channel, number, value = ev
    if source == CC:
        hints = []
        if value not in (0, 127):
            for mode in ('twos', 'offset64', 'signmag'):
                hints.append('%s %+d' % (mode, relative_steps(value, mode)))
        return 'CC %3d  ch %2d  value %3d   %s' % (number, channel, value,
                                                   ', '.join(hints))
    return 'note %3d  ch %2d  velocity %3d' % (number, channel, value)


def monitor(port=None):
    """Print what a controller sends (see the module docstring)."""
    rt = midi._rtmidi()
    probe = rt.MidiIn(name='digiemu controller monitor')
    names = probe.get_ports()
    if port is None:
        print('MIDI inputs:')
        for i, name in enumerate(names):
            print('  %d: %s' % (i, name))
        print('Run again with --monitor NAME (or a part of it).')
        return 0
    hit = next((i for i, n in enumerate(names) if port in n), None)
    if hit is None:
        print('no input matching %r' % port)
        return 1
    probe.ignore_types(sysex=False, timing=True, active_sense=True)
    probe.set_callback(lambda event, _d: _print(event[0]))
    probe.open_port(hit)
    print('listening to %s: turn each knob slowly both ways, press each '
          'pad and button. Ctrl-C ends.' % names[hit])
    try:
        while True:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    probe.close_port()
    return 0


def _print(msg):
    ev = parse(bytes(msg))
    print(_describe(ev) if ev else ' '.join('%02x' % b for b in msg),
          flush=True)


def main(argv):
    import argparse
    p = argparse.ArgumentParser(prog='python -m emu.controller')
    p.add_argument('--monitor', nargs='?', const='', metavar='PORT',
                   help='list MIDI inputs, or print what PORT sends')
    args = p.parse_args(argv)
    if args.monitor is not None:
        return monitor(args.monitor or None)
    p.print_help()
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(main(sys.argv[1:]))
