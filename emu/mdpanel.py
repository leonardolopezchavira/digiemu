"""The Model:Cycles and Model:Samples window.

The machinery is emu/dtpanel.py's -- the emulator thread, input, key LEDs,
audio controls, MIDI, LOAD SAMPLES, session save and shutdown -- and this
module places the Models' controls where the hardware has them:

- LEVEL/DATA and the screen at the top left; under them BACK, SETTINGS and
  TEMPO, then RECORD, PLAY and STOP, then FUNCTION and RETRIG, then
  PATTERN and TRACK.
- A column of four keys right of the screen: MACHINE, PUNCH, GATE and LFO
  (WAVE, LOOP, FLIP and LFO on the Model:Samples).
- Twelve parameter knobs in three rows of four, each with its LED, and a
  column of three right of them: VOLUME, REVERB SIZE and DELAY TIME.
- The six pads in a row with PAGE right of them, the four pattern-page LEDs
  over PAGE, and the sixteen trig keys along the bottom.

Under each key is what it does with FUNCTION held, as on the hardware: an
underlined amber legend is a FUNCTION combination (FUNCTION + RECORD is
COPY), and a grey one is another combination (PATTERN + T1 picks bank A).

The Models scan their own panel (emu/modelboard.py), so a key is not a wire
position on a panel MCU: devices/model-cycles.toml and model-samples.toml say
which scan column and bit each key is, which ADC channel each pad, which LED
each lights and what each is called. Both products have the same panel; the
Model:Cycles' MACHINE, PUNCH and GATE keys are the Model:Samples' WAVE, LOOP
and FLIP, and five of their knobs differ.

The LEDs: each key lights itself, as on the other windows. The knob LEDs
([panel] knob_leds, lit while the knob's parameter is locked on a trig) and
the page LEDs ([panel] page_leds) are drawn as their own squares. With
DIGIEMU_LED_PROBE=1 in the environment, every matrix LED that no key lights
is also drawn numbered along the bottom, and each change is printed: the
way to check or find the page and knob LEDs' ids by watching what lights.

A pad's velocity is where it is clicked: the top edge is 127, the bottom 30.
LEVEL/DATA pushes, as on the hardware: a click on the knob (a drag turns
it) presses the select switch, key code 32, which the device files name
PITCH (on the Model:Samples it opens a folder or picks a sample in the
sample browser). It has no key of its own on the panel.

VOLUME is an encoder the firmware reads, not the Digitakt's analog pot, so
this window has no software Master Volume: turning VOLUME sets the
firmware's own output level.

LOAD SAMPLES is on the Model:Samples only: its samples live on the +Drive's
ekFS volume, in the same format as the Digitakt's (emu/samples.py), and a
sample put in /incoming is in the sample browser after the rebuild.

    uv run python -m emu.mdpanel [snapshot] [--syx PATH]
                                 [--save-on-exit PATH] [--no-audio] [--app]
"""
import math
import os
import random
import sys

from emu import config, dtpanel
from emu import device as devices
from emu.dtpanel import AMBER, PLAY_C, REC_C
from emu.dtpanel import DigitaktPanel

# Legend styles: FUNC, a FUNCTION combination (underlined, amber); ALT,
# another combination or mode (grey); SEP, the ' / ' between them.
FUNC, ALT, SEP = 'func', 'alt', 'sep'
FUNC_C = '#c99a3e'                  # a dimmer AMBER: a legend, not a key

# The Model:Samples' names for the Model:Cycles' MACHINE, PUNCH and GATE.
SAME_PLACE = {'MACHINE': 'WAVE', 'PUNCH': 'LOOP', 'GATE': 'FLIP'}

# The key a label is drawn as, where the firmware's name is too long or not
# what the key says.
KEY_TEXT = {'FUNCTION': 'FUNC'}

# Keys, by the Model:Cycles' names: label -> (x, y, w, h, legend, tint).
# A legend is a tuple of (text, style) segments.
_KW, _KH = 64, 40                    # a function key
_COL = (50, 160, 270)                # the left block's three columns
_ROW = (278, 362, 452, 553)          # ... and its four rows
_MID_X, _MID_Y = 448, (118, 203, 288, 373)    # the column right of the screen
BUTTONS = {
    'BACK': (_COL[0], _ROW[0], _KW, _KH, (('PAD MENU', FUNC),), None),
    'SETTINGS': (_COL[1], _ROW[0], _KW, _KH, (('TEMP SAVE', FUNC),), None),
    'TEMPO': (_COL[2], _ROW[0], _KW, _KH, (('TAP BPM', FUNC),), None),
    'RECORD': (_COL[0], _ROW[1], _KW, _KH, (('COPY', FUNC),), REC_C),
    'PLAY': (_COL[1], _ROW[1], _KW, _KH, (('CLEAR', FUNC),), PLAY_C),
    'STOP': (_COL[2], _ROW[1], _KW, _KH, (('PASTE', FUNC),), None),
    'FUNCTION': (46, _ROW[2], 76, _KH, None, AMBER),
    'RETRIG': (252, _ROW[2], 76, _KH, (('RETRIG MENU', FUNC),), None),
    'PATTERN': (46, _ROW[3], 76, _KH, (('RELOAD PTN', FUNC),), None),
    'TRACK': (252, _ROW[3], 76, _KH,
              (('CTRL ALL', ALT), (' / ', SEP), ('TRK MENU', FUNC)), None),
    'MACHINE': (_MID_X, _MID_Y[0], _KW, _KH, (('PRESET MENU', FUNC),), None),
    'PUNCH': (_MID_X, _MID_Y[1], _KW, _KH, (('QUANTIZE', FUNC),), None),
    'GATE': (_MID_X, _MID_Y[2], _KW, _KH, (('CLICK', FUNC),), None),
    'LFO': (_MID_X, _MID_Y[3], _KW, _KH, (('LFO SETUP', FUNC),), None),
}
# The Model:Samples' keys in the same places. What FUNCTION does with them
# is not known here, so they carry no legend.
for _new, _old in SAME_PLACE.items():
    BUTTONS[_old] = BUTTONS[_new][:4] + (None, None)

# The six pads, big enough to aim a velocity at, with PAGE right of them.
PADS = tuple('T%d' % (i + 1) for i in range(6))
PAD_X, PAD_DX, PAD_W = 438, 100, 84
PAD_Y, PAD_H = 532, 82
for _i, _label in enumerate(PADS):
    BUTTONS[_label] = (PAD_X + _i * PAD_DX, PAD_Y, PAD_W, PAD_H,
                       (('BANK %s' % 'ABCDEF'[_i], ALT), (' / ', SEP),
                        ('MUTE', FUNC)), None)
BUTTONS['PAGE'] = (1051, _ROW[3], 70, _KH,
                   (('FILL', ALT), (' / ', SEP), ('SCALE', FUNC)), None)

# Sixteen trig keys in one row; 1, 5, 9 and 13 are marked, as on the
# hardware, to count the beats by.
TRIG_X, TRIG_DX, TRIG_Y, TRIG_W, TRIG_H = 42, 68, 660, 56, 50
for _i in range(16):
    BUTTONS[str(_i + 1)] = (TRIG_X + _i * TRIG_DX, TRIG_Y, TRIG_W, TRIG_H,
                            None, None)
BEAT_TRIGS = ('1', '5', '9', '13')

# The knobs: three rows of four track-parameter knobs, then the column right
# of them, top to bottom. Index i of a product's tuple is the same place on
# both products.
KNOBS = {
    'Model:Cycles': ('PITCH', 'DECAY', 'COLOR', 'SHAPE',
                     'SWEEP', 'CONTOUR', 'DELAY SEND', 'REVERB SEND',
                     'LFO SPEED', 'VOL+DIST', 'SWING', 'CHANCE',
                     'VOLUME', 'REVERB SIZE', 'DELAY TIME'),
    'Model:Samples': ('PITCH', 'DECAY', 'SMPL START', 'SMPL LENGTH',
                      'CUTOFF', 'RESONANCE', 'DELAY SEND', 'REVERB SEND',
                      'LFO SPEED', 'VOL+DIST', 'SWING/NUDGE', 'CHANCE/COND',
                      'VOLUME', 'REVERB SIZE', 'DELAY TIME'),
}
KNOB_X = (600, 722, 844, 966)
KNOB_RIGHT_X = 1086
KNOB_Y = (140, 268, 396)
KNOB_R = 27
LEVEL_DATA = (82, 150, 30)

# What is written under a knob: its name, and its legend.
KNOB_NAME = {'VOL+DIST': 'VOLUME + DIST', 'VOLUME': 'MAIN VOLUME',
             'LEVEL/DATA': 'LEVEL / DATA', 'SWING/NUDGE': 'SWING / NUDGE',
             'CHANCE/COND': 'CHANCE / COND'}
# A knob that pushes: clicking it (without turning it) presses this key,
# as pushing LEVEL/DATA makes a selection on the hardware. The push switch
# is key code 32, which the device files name PITCH.
KNOB_PUSH = {'LEVEL/DATA': 'PITCH'}
PUSH_SLOP = 3                        # px a click may move and stay a click

KNOB_LEGEND = {
    'LEVEL/DATA': (('TRIG', ALT), (' / ', SEP), ('PAN', FUNC)),
    'SWING': (('NUDGE', ALT),),
    'CHANCE': (('COND', ALT),),
    'REVERB SIZE': (('REV TONE', FUNC),),
    'DELAY TIME': (('DEL FEEDBACK', FUNC),),
}

# The screen, at the hardware's proportions beside the knobs.
SCREEN_SCALE = 2
SCREEN_X, SCREEN_Y = 162, 104

# The 1:4 .. 4:4 page LEDs over PAGE, and a knob's LED left of its top.
PAGE_LED_Y = 506
PAGE_LED_S = 10
KNOB_LED_S = 9

# The Model:Cycles' coloured knobs, as on the hardware: LEVEL/DATA blue,
# MAIN VOLUME white, REVERB SIZE and DELAY TIME a greyish rose; the rest are
# CYCLES_THEME's KNOB_C. (fill, outline, mark), as DigitaktPanel.KNOB_COLORS.
CYCLES_KNOB_COLORS = {
    'LEVEL/DATA': ('#4f86a8', '#6f9fc0', '#e8f1fa'),
    'VOLUME': ('#e6e4df', '#f5f4f0', '#55585b'),
    'REVERB SIZE': ('#a08f8d', '#b3a4a2', '#5d5352'),
    'DELAY TIME': ('#a08f8d', '#b3a4a2', '#5d5352'),
}

GRAIN_TILE = 160          # px; Tk repeats it over the case, no seam shows
KNURLS = 28               # ridges round a knob's rim


def grain_ppm(base, size=GRAIN_TILE, seed=7):
    """A square of powder-coat grain around the colour base ('#rrggbb'),
    as binary PPM: fine noise plus the odd darker fleck. Seeded, so every
    window looks the same."""
    rgb = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    rnd = random.Random(seed)
    out = bytearray(b'P6 %d %d 255\n' % (size, size))
    for _ in range(size * size):
        d = rnd.randint(-5, 5)
        if rnd.random() < 0.02:
            d -= 12
        out += bytes(max(0, min(255, v + d)) for v in rgb)
    return bytes(out)


# The Model:Cycles' light grey case, colours taken from a photo of the
# hardware: DigitaktPanel's panel colours (its dialogs stay dark).
CYCLES_THEME = {
    'BG_C': '#979893', 'FACE_C': '#a3a6a9', 'EDGE_C': '#6e7173',
    'TEXT_C': '#2e2f2c', 'DIM_C': '#5a5b57',
    'LIT_C': '#bfc2c5', 'LIT_EDGE_C': '#55585b', 'LIT_TEXT_C': '#1d1e1c',
    'LED_OFF_C': '#2c2d28', 'HEADER_C': '#8b8c88', 'WORDMARK_C': '#2a2b29',
    'KNOB_C': ('#6d6f71', '#55585a', '#a6a8aa'),
    'FUNC_LEGEND_C': '#3f403c',
    'TEXTURE': True,
    # The Digitakt's bright amber and green wash out on grey: darker shades.
    'AUDIO_C': '#2e2f2c',
    'TINT_C': {AMBER: '#7a4a00', PLAY_C: '#13652d'},
}

# DIGIEMU_LED_PROBE: the unclaimed matrix LEDs, numbered, along the bottom.
PROBE_Y = 740


def encoders_for(order):
    """-> {label: (x, y, r)}: LEVEL/DATA at the top left, `order` (KNOBS) in
    the grid of twelve and the column of three."""
    out = {'LEVEL/DATA': LEVEL_DATA}
    for i, label in enumerate(order):
        if i < 12:
            out[label] = (KNOB_X[i % 4], KNOB_Y[i // 4], KNOB_R)
        else:
            out[label] = (KNOB_RIGHT_X, KNOB_Y[i - 12], KNOB_R)
    return out


def knob_label_lines(label):
    """-> the lines a knob's name is drawn in: one line, as on the
    hardware (the knobs are 122 px apart)."""
    return [KNOB_NAME.get(label, label)]


def legend_text(legend):
    """-> a legend's segments as one string."""
    return ''.join(text for text, _style in legend or ())


def layout(name):
    """-> (buttons, encoders) for the Model called `name` (a device file's
    [device] name): its knobs in KNOBS order. The select switch has no key
    (KNOB_PUSH)."""
    encoders = encoders_for(KNOBS.get(name, KNOBS['Model:Samples']))
    return dict(BUTTONS), encoders


def page_led_boxes(n=4):
    """-> [(x0, y0, x1, y1)] of the `n` page LEDs, page 1 first, centred
    over PAGE; each one's 'k:4' is written under it."""
    x, _y, w, _h, _sub, _tint = BUTTONS['PAGE']
    step = 22
    left = x + w / 2 - step * (n - 1) / 2
    s = PAGE_LED_S / 2
    return [(left + i * step - s, PAGE_LED_Y - s, left + i * step + s,
             PAGE_LED_Y + s) for i in range(n)]


def knob_led_box(spec):
    """-> (x0, y0, x1, y1) of the LED of the knob at `spec` (x, y, r): left
    of its top, as on the hardware."""
    x, y, r = spec
    x1 = x - r - 6
    y0 = y - r + 2
    return (x1 - KNOB_LED_S, y0, x1, y0 + KNOB_LED_S)


def _product(syx):
    """-> the device the firmware is, or None: decided before the window is
    drawn, since LOAD SAMPLES is drawn with it."""
    try:
        return devices.identify(config.firmware(syx))[0]
    except BaseException:                          # noqa: BLE001
        return None


class ModelPanel(DigitaktPanel):
    PRODUCT = 'Model'
    TITLE = 'digiemu — Elektron Model emulator (unofficial)'
    SUBTITLE = ('Elektron Model emulator · unofficial, not affiliated with '
                'Elektron')
    BUTTONS = BUTTONS
    ENCODERS = {}
    SAMPLES = False
    SCREEN_X, SCREEN_Y = SCREEN_X, SCREEN_Y
    SCREEN_SCALE = SCREEN_SCALE
    UNDRAWN_KEYS = tuple(KNOB_PUSH.values())
    FUNC_LEGEND_C = FUNC_C

    def __init__(self, snapshot, syx=None, **kw):
        dev = _product(syx)
        name = getattr(dev, 'name', None)
        if name:
            self.PRODUCT = name
            self.TITLE = 'digiemu — %s emulator (unofficial)' % name
            self.SUBTITLE = ('%s emulator · unofficial, not affiliated with '
                             'Elektron' % name)
            self.SAMPLES = getattr(dev, 'short', None) == 'ms'
            if getattr(dev, 'short', None) == 'mc':
                self.KNOB_COLORS = CYCLES_KNOB_COLORS
                for attr, value in CYCLES_THEME.items():
                    setattr(self, attr, value)
        self.BUTTONS, self.ENCODERS = layout(name)
        super().__init__(snapshot, syx=syx, **kw)

    TEXTURE = False         # draw CYCLES_THEME's case grain and knurls

    def _draw_master_volume(self):
        # VOLUME is the firmware's own encoder (see the module docstring).
        pass

    def _draw_chrome(self):
        if self.TEXTURE:
            self._draw_grain()
        super()._draw_chrome()

    def _draw_grain(self):
        """The case's grain: one photo image under everything, drawn once.
        Nothing redraws it on purpose; Tk only repaints the strip under a
        key, knob or LED that changes, as it does over the flat colour."""
        import tkinter as tk
        tile = tk.PhotoImage(master=self, data=grain_ppm(self.BG_C),
                             format='ppm')
        self._grain = tk.PhotoImage(master=self, width=self.PANEL_W,
                                    height=self.PANEL_H)
        # Tk's copy tiles the source over a larger -to box.
        self.tk.call(self._grain, 'copy', tile, '-to', 0, 0,
                     self.PANEL_W, self.PANEL_H)
        item = self.canvas.create_image(0, 0, image=self._grain, anchor='nw',
                                        state='disabled')
        self.canvas.tag_lower(item)

    def _draw_knurls(self):
        """Ridges round each knob's rim, like the hardware's grip. They
        are disabled items: the mouse goes through them to the knob."""
        c = self.canvas
        for label, code in self.enc_codes.items():
            spec = self.ENCODERS.get(label)
            state = self.enc_items.get(code)
            if spec is None or not state:
                continue
            x, y, r = spec
            edge = self.KNOB_COLORS.get(label, self.KNOB_C)[1]
            for i in range(KNURLS):
                a = 2 * math.pi * i / KNURLS
                ca, sa = math.cos(a), math.sin(a)
                c.create_line(x + (r - 4) * ca, y + (r - 4) * sa,
                              x + (r - 1) * ca, y + (r - 1) * sa,
                              fill=edge, width=1, state='disabled')
            c.tag_raise(state[1])          # the pointer mark stays on top

    # -- legends -------------------------------------------------------------
    def _button_text(self, label):
        return KEY_TEXT.get(label, label)[:13]

    def _draw_legend(self, cx, top, legend):
        """Draw `legend`'s segments centred on `cx`, their tops at `top`:
        FUNCTION combinations underlined in amber, the rest grey."""
        import tkinter.font as tkfont
        c = self.canvas
        font = tkfont.Font(root=self, family='Helvetica', size=8)
        under = tkfont.Font(root=self, family='Helvetica', size=8,
                            underline=True)
        fonts = [(text, style, under if style == FUNC else font)
                 for text, style in legend]
        x = cx - sum(f.measure(text) for text, _s, f in fonts) / 2
        for text, style, f in fonts:
            c.create_text(x, top, text=text, anchor='nw', font=f,
                          fill=(self.FUNC_LEGEND_C if style == FUNC
                                else self.DIM_C))
            x += f.measure(text)

    def _draw_caption(self, x, y, w, h, sub):
        if isinstance(sub, str):
            sub = ((sub, ALT),)
        self._draw_legend(x + w / 2, y + h + 4, sub)

    # -- controls ------------------------------------------------------------
    def _build_controls(self):
        super()._build_controls()
        c = self.canvas
        # The knobs have no push switches to carry their names, so the
        # names are written under each knob, and a legend under that.
        for label, (x, y, r) in self.ENCODERS.items():
            if label not in self.enc_codes:
                continue
            if label in self.BUTTONS:         # a key under it carries its name
                below = y + r + 26
            else:
                c.create_text(x, y + r + 4,
                              text='\n'.join(knob_label_lines(label)),
                              fill=self.TEXT_C,
                              font=('Helvetica', 8, 'bold'),
                              justify='center', anchor='n')
                below = y + r + 18
            legend = KNOB_LEGEND.get(label)
            if legend:
                self._draw_legend(x, below, legend)
        # The beat marks under trigs 1, 5, 9 and 13.
        for label in BEAT_TRIGS:
            spec = self.BUTTONS.get(label)
            if spec and label in self.codes:
                x, y, w, h = spec[:4]
                line = c.create_line(x + w / 2 - 7, y + h - 12,
                                     x + w / 2 + 7, y + h - 12,
                                     fill=self.DIM_C,
                                     width=2)
                self._bind_button(line, self.codes[label])
        if self.TEXTURE:
            self._draw_knurls()
        self._draw_knob_leds()
        self._draw_led_probe()
        self._bind_knob_pushes()

    def _bind_knob_pushes(self):
        """KNOB_PUSH: a click on the knob, not a drag, is a push. Shift-click
        latches it, as on a key."""
        c = self.canvas
        for knob, key in KNOB_PUSH.items():
            enc, code = self.enc_codes.get(knob), self.codes.get(key)
            state = self.enc_items.get(enc)
            if code is None or not state:
                continue
            for item in state[:2]:
                c.tag_bind(item, '<ButtonPress-1>',
                           lambda e: setattr(self, '_push_at', (e.x, e.y)),
                           add='+')
                c.tag_bind(item, '<ButtonRelease-1>',
                           lambda e, k=code: self._knob_click(k, e))

    def _knob_click(self, code, event):
        """The mouse came up on a pushable knob: a push if it hardly moved."""
        x0, y0 = getattr(self, '_push_at', (event.x, event.y))
        self._push_at = None
        if abs(event.x - x0) > PUSH_SLOP or abs(event.y - y0) > PUSH_SLOP:
            return                            # it was a turn
        self.press(code, event)
        self.after(120, lambda: self.release(code))

    def _draw_page_leds(self, dev):
        """The 1:4 .. 4:4 LEDs over PAGE."""
        leds = tuple(getattr(dev, 'page_leds', ()) or ())
        c = self.canvas
        for i, (led, box) in enumerate(zip(leds, page_led_boxes(len(leds)))):
            sq = c.create_rectangle(*box, fill=self.LED_OFF_C, outline=self.EDGE_C)
            c.create_text((box[0] + box[2]) / 2, box[3] + 2,
                          text='%d:%d' % (i + 1, len(leds)), anchor='n',
                          fill=self.DIM_C, font=('Helvetica', 7))
            self.page_items.append((led, sq))

    def _draw_knob_leds(self):
        """Each track-parameter knob's LED, lit while its parameter is
        locked on a trig."""
        dev = getattr(self.emu, 'device', None)
        names = {code: label for label, code in self.enc_codes.items()}
        for led, code in (getattr(dev, 'knob_leds', None) or {}).items():
            spec = self.ENCODERS.get(names.get(code))
            if spec is None:
                continue
            sq = self.canvas.create_rectangle(*knob_led_box(spec),
                                              fill=self.LED_OFF_C, outline=self.EDGE_C)
            self.page_items.append((led, sq))

    def _draw_led_probe(self):
        """DIGIEMU_LED_PROBE=1: every matrix LED no key lights, numbered by
        id, so what lights can be watched."""
        if not os.environ.get('DIGIEMU_LED_PROBE'):
            return
        dev = getattr(self.emu, 'device', None)
        if dev is None:
            return
        from emu.modelboard import LED_ROWS
        # The page and knob LEDs are drawn here too, numbered, since their
        # ids are what the probe checks.
        claimed = set(getattr(dev, 'leds', {}))
        free = [led for led in range(LED_ROWS * 8) if led not in claimed]
        c = self.canvas
        c.create_text(24, PROBE_Y, text='LED probe', anchor='w', fill=self.DIM_C,
                      font=('Helvetica', 8))
        for i, led in enumerate(free):
            x = 100 + i * 30
            sq = c.create_rectangle(x, PROBE_Y - 6, x + 12, PROBE_Y + 6,
                                    fill=self.LED_OFF_C, outline=self.EDGE_C)
            c.create_text(x + 6, PROBE_Y + 8, text=str(led), anchor='n',
                          fill=self.DIM_C, font=('Helvetica', 7))
            self.page_items.append((led, sq))

    def press(self, code, event=None):
        """A pad press carries its velocity: where on the pad it was."""
        dev = getattr(self.emu, 'device', None)
        if event is None or code not in getattr(dev, 'pads', {}):
            return super().press(code, event)
        y = self.canvas.canvasy(event.y)
        frac = min(1.0, max(0.0, (y - PAD_Y) / float(PAD_H)))
        velocity = int(round(127 - frac * 97))
        self.held.add(code)
        self.emu.inbox.append(('press', code, velocity))
        self._paint(code)


def main(argv):
    """Run a Model's panel until its window closes. -> the process exit
    code, as emu.dtpanel.main documents."""
    return dtpanel.run(argv, ModelPanel, prog='python -m emu.mdpanel',
                       description='The Model:Cycles and Model:Samples '
                                   'front panel.')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
