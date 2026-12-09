"""A Digitone-shaped front panel: the Digitone (mk1) window.

The machinery is emu/dtpanel.py's -- the emulator thread, multitouch input,
key LEDs, audio controls and Master Volume, session save and shutdown -- and
this module places the Digitone's controls where the hardware has them,
taken from a photo of the silver Digitone mk1's top panel:

- MAIN VOLUME and LEVEL/DATA down the left, the screen right of them, and
  the eight encoders A..H in two rows of four at the right.
- Under the encoders, the six parameter pages TRIG, SYN1, SYN2, FLTR, AMP
  and LFO; under those, YES and NO with the cursor keys beside them, and
  PAGE at the right with the four pattern-page LEDs over it.
- Down the left, FUNC (teal), MIDI, KEYBOARD, PTN and BANK; right of FUNC
  the four menu keys SONG, GLOBAL, VOICE and TEMPO, and under them RECORD,
  PLAY and STOP.
- The sixteen trig keys in two rows of eight, and the four track keys T1..T4
  right of them in their own colours: red, yellow, green and magenta.

Under a key is what it does with FUNC held, underlined as on the hardware
(FUNC + RECORD is COPY). The hardware prints icons on the four menu keys;
this window writes the firmware's names for them instead.

Controls are placed by the measured names in devices/digitone.toml, not by
the firmware's panel-test tables: the Digitone builds those at run time, and
on this product (as on the Digitakt) they label the test screen, not the keys
(see the device file for how each code was identified). Every encoder
pushes: a click on a knob, without dragging, presses its push switch, as on
the Models' window (KNOB_PUSH). The knob's letter is written under it.

No LOAD SAMPLES: the Digitone has no sample engine and its +Drive no sample
volume.

Sound: the Digitone's FM voices are rendered by its second CPU, which the
firmware calls the DSP. emu/dsplink.py runs that CPU's own code on a second
engine, on its own thread while audio is live, and the main OS mixes its
voices with the effects and plays them as on the Digitakt.

    uv run python -m emu.dnpanel [snapshot] [--syx PATH]
                                 [--save-on-exit PATH] [--no-audio] [--app]
"""
import math
import random
import sys
import tkinter as tk

from emu import dtpanel, mdpanel
from emu.dtpanel import AMBER, PLAY_C, REC_C, DigitaktPanel

FUNC = mdpanel.FUNC                  # a FUNC combination: underlined
ALT = mdpanel.ALT                    # anything else written under a key


def _at(px, py):
    """-> the window's (x, y) for a point on the panel photo (1600 px
    square, the panel's controls from x 75 and y 310)."""
    return 24 + (px - 75) * 0.76, 90 + (py - 310) * 0.615


def _key(px, py, w, h, legend=None, tint=None):
    """-> a BUTTONS entry centred where the photo has the key."""
    x, y = _at(px, py)
    if isinstance(legend, str):
        legend = ((legend, FUNC),)
    return (round(x - w / 2), round(y - h / 2), w, h, legend, tint)


_KW, _KH = 62, 44                    # a key
_WIDE = 96                           # FUNC, MIDI, PTN, BANK, the transport

# Label -> (x, y, w, h, legend, tint): the labels are devices/digitone.toml's
# [panel.labels]; a legend is mdpanel's (text, style) segments.
BUTTONS = {
    # the left column
    'FUNC': _key(150, 812, _WIDE, _KH),
    'MIDI': _key(150, 930, _WIDE, _KH, 'MIDI CONFIG'),
    'KEYBOARD': _key(150, 1065, _WIDE, _KH, 'ADD NOTES/ARP'),
    'PTN': _key(150, 1198, _WIDE, _KH, 'METRONOME'),
    'BANK': _key(150, 1320, _WIDE, _KH, 'MUTE MODE'),
    # the four menu keys, then the transport under them
    'SONG': _key(330, 812, _KW, _KH, 'IMP/EXP'),
    'GLOBAL': _key(450, 812, _KW, _KH, 'SAVE PROJ'),
    'VOICE': _key(568, 812, _KW, _KH, 'UNISON'),
    'TEMPO': _key(687, 812, _KW, _KH, 'TAP TEMPO'),
    'RECORD': _key(350, 930, _WIDE, _KH, 'COPY', REC_C),
    'PLAY': _key(510, 930, _WIDE, _KH, 'CLEAR', PLAY_C),
    'STOP': _key(665, 930, _WIDE, _KH, 'PASTE'),
    # the six parameter pages under the encoders
    'TRIG': _key(880, 735, _KW, _KH, 'SETUP'),
    'SYN1': _key(998, 735, _KW, _KH, 'ARP MENU'),
    'SYN2': _key(1117, 735, _KW, _KH, 'CHORUS'),
    'FLTR': _key(1235, 735, _KW, _KH, 'DELAY'),
    'AMP': _key(1355, 735, _KW, _KH, 'REVERB'),
    'LFO': _key(1474, 735, _KW, _KH, 'MIXER'),
    # confirm, the cursor keys and PAGE
    'YES': _key(880, 870, _KW, _KH, 'SAVE PTN'),
    'NO': _key(880, 990, _KW, _KH, 'RELOAD PTN'),
    'UP': _key(1117, 870, _KW, _KH, 'NOTE/OCT+'),
    'LEFT': _key(998, 990, _KW, _KH, '\u00b5TIME-'),
    'DOWN': _key(1117, 990, _KW, _KH, 'NOTE/OCT-'),
    'RIGHT': _key(1237, 990, _KW, _KH, '\u00b5TIME+'),
    'PAGE': _key(1450, 990, _WIDE, _KH, 'FILL/SCALE'),
    # the four track keys, in two rows right of the trig keys
    'T1': _key(1320, 1152, _KW, _KH),
    'T2': _key(1473, 1152, _KW, _KH),
    'T3': _key(1320, 1317, _KW, _KH),
    'T4': _key(1473, 1317, _KW, _KH),
    # The encoders' push switches: a click on the knob (KNOB_PUSH), so they
    # are not drawn, but every key has a place.
    **{k: dtpanel.BUTTONS[k][:4] + (None, None) for k in 'ABCDEFGH'},
    'LEVEL/DATA': dtpanel.BUTTONS['LEVEL/DATA'][:4] + (None, None),
}
# sixteen trig keys, two rows of eight
for _i in range(16):
    BUTTONS[str(_i + 1)] = _key(330 + (_i % 8) * 119.6,
                                1148 + (_i // 8) * 167, _KW, 72)

# The track keys' own colours, and FUNC's teal: label -> (face, edge, text).
KEY_FACES = {
    'FUNC': ('#1f6f78', '#0f4a51', '#c4e9ed'),
    'T1': ('#cf3a30', '#8f2119', '#fde6e2'),
    'T2': ('#e4b22c', '#a77e12', '#4a3a08'),
    'T3': ('#2f8a45', '#1b5a2a', '#e0f4e5'),
    'T4': ('#c4479d', '#87276a', '#fbe4f3'),
}

# Encoder label -> (centre x, centre y, radius).
ENCODERS = {label: _at(px, py) + (34,) for label, (px, py) in {
    'A': (883, 385), 'B': (1080, 385), 'C': (1275, 385), 'D': (1470, 385),
    'E': (883, 570), 'F': (1080, 570), 'G': (1275, 570), 'H': (1470, 570),
    'LEVEL/DATA': (128, 570)}.items()}
MASTER_VOLUME = _at(128, 385) + (34,)

# Each knob pushes its own switch, which the device file names after it.
KNOB_PUSH = {label: label for label in ENCODERS}

# What is written under a knob: its name, then a legend.
KNOB_NAME = {'LEVEL/DATA': 'LEVEL/DATA'}
KNOB_LEGEND = {'LEVEL/DATA': (('SOUND BROWSER', FUNC),)}

# Written under the track keys, between the two rows, as on the hardware.
TRACK_MUTE = 'TRACK/MUTE'

# The screen, at the size the hardware's bezel leaves it.
SCREEN_SCALE = 3
SCREEN_X, SCREEN_Y = 159, 102

# The brushed aluminium under the controls: grey levels (0..255) of the
# streaks, a sheen that is lightest a third of the way down, and how much a
# streak may differ from its neighbours.
METAL_BASE = 196
METAL_SHEEN = 14
METAL_GRAIN = 7
METAL_SEED = 1998                    # the same grain on every start
# The screws in the corners, (x, y), as on the hardware.
SCREWS = ((14, 86), (1146, 86), (14, 752), (1146, 752))


def metal_rows(width, height, seed=METAL_SEED):
    """-> [(y, x0, x1, grey)]: the brushed metal's streaks, a few to a row
    of pixels, each its own shade of grey around the sheen."""
    rng = random.Random(seed)
    out = []
    for y in range(height):
        # The sheen: a soft light band, as a brushed plate catches the light.
        t = y / float(max(1, height - 1))
        sheen = METAL_SHEEN * math.cos((t - 0.33) * math.pi)
        x = 0
        while x < width:
            run = rng.randint(width // 6, width // 2)
            grey = METAL_BASE + sheen + rng.uniform(-METAL_GRAIN, METAL_GRAIN)
            grey = int(max(0, min(255, round(grey))))
            out.append((y, x, min(width, x + run), grey))
            x += run
    return out


def metal_ppm(width, height, seed=METAL_SEED):
    """-> the brushed metal (metal_rows) as a binary PPM, for a PhotoImage."""
    pix = bytearray(width * height * 3)
    for y, x0, x1, grey in metal_rows(width, height, seed):
        at = (y * width + x0) * 3
        pix[at:at + (x1 - x0) * 3] = bytes((grey, grey, min(255, grey + 2))) * (x1 - x0)
    return b'P6\n%d %d\n255\n' % (width, height) + bytes(pix)


# The silver case, colours taken from the photo: light grey keys with dark
# names, dark grey knobs, and the legends in black.
SILVER_THEME = {
    'BG_C': '#c4c5c7', 'FACE_C': '#b3b4b6', 'EDGE_C': '#5d5f62',
    'TEXT_C': '#2a2b2d', 'DIM_C': '#505255', 'KEY_TEXT_C': '#45474a',
    'LIT_C': '#dcdde0', 'LIT_EDGE_C': '#36383b', 'LIT_TEXT_C': '#1d1e1c',
    # The header is the metal itself, framed: '' leaves the polygon empty.
    'LED_OFF_C': '#7d7072', 'HEADER_C': '', 'WORDMARK_C': '#2a2b2d',
    'KNOB_C': ('#6b6d70', '#4b4d50', '#d3d5d8'),
    'AUDIO_C': '#2a2b2d',
    'TINT_C': {PLAY_C: '#17803a', REC_C: '#c0322a'},
}


class DigitonePanel(DigitaktPanel):
    PRODUCT = 'Digitone'
    TITLE = 'digiemu — Digitone mk1 emulator (unofficial)'
    SUBTITLE = ('Digitone mk1 emulator · unofficial, not affiliated with '
                'Elektron')
    BUTTONS = BUTTONS
    ENCODERS = ENCODERS
    SAMPLES = False
    SCREEN_X, SCREEN_Y = SCREEN_X, SCREEN_Y
    SCREEN_SCALE = SCREEN_SCALE
    MASTER_VOLUME = MASTER_VOLUME
    MASTER_VOLUME_LABEL = 'MAIN VOLUME'
    KEY_FACES = KEY_FACES
    KNOB_PUSH = KNOB_PUSH
    UNDRAWN_KEYS = tuple(KNOB_PUSH.values())
    FUNC_LEGEND_C = SILVER_THEME['TEXT_C']
    locals().update(SILVER_THEME)

    # The legends are drawn as on the Models' window.
    _draw_legend = mdpanel.ModelPanel._draw_legend
    _draw_caption = mdpanel.ModelPanel._draw_caption

    def _draw_chrome(self):
        """The brushed aluminium first, so everything else sits on it."""
        self._draw_metal()
        super()._draw_chrome()

    def _draw_metal(self):
        # One image, not a line per streak: the canvas redraws whatever lies
        # under the screen on every frame, and one image is one item.
        c = self.canvas
        self._metal = tk.PhotoImage(width=self.PANEL_W, height=self.PANEL_H)
        self._metal.put(metal_ppm(self.PANEL_W, self.PANEL_H))
        c.create_image(0, 0, image=self._metal, anchor='nw')
        # A darker edge round the plate, and its screws.
        c.create_rectangle(1, 1, self.PANEL_W - 2, self.PANEL_H - 2,
                           outline='#8c8e91', width=2)
        for x, y in SCREWS:
            c.create_oval(x - 7, y - 7, x + 7, y + 7, fill='#a9abae',
                          outline='#6d6f72', width=1)
            c.create_line(x - 4, y + 3, x + 4, y - 3, fill='#55575a', width=2)

    def _build_controls(self):
        super()._build_controls()
        c = self.canvas
        # The knobs' push switches are not drawn, so each knob's name is
        # written under it, and a legend under that.
        for label, (x, y, r) in self.ENCODERS.items():
            if label not in self.enc_codes:
                continue
            c.create_text(x, y + r + 4, text=KNOB_NAME.get(label, label),
                          fill=self.TEXT_C, font=('Helvetica', 8, 'bold'),
                          anchor='n')
            legend = KNOB_LEGEND.get(label)
            if legend:
                self._draw_legend(x, y + r + 17, legend)
        # TRACK/MUTE between the two rows of track keys.
        x1, y1, w, h = self.BUTTONS['T1'][:4]
        x2 = self.BUTTONS['T2'][0] + self.BUTTONS['T2'][2]
        y3 = self.BUTTONS['T3'][1]
        c.create_text((x1 + x2) / 2, (y1 + h + y3) / 2, text=TRACK_MUTE,
                      fill=self.TEXT_C, font=('Helvetica', 8))
        self._bind_knob_pushes()


def main(argv):
    """Run the Digitone panel until its window closes. -> the process exit
    code, as emu.dtpanel.main documents (SAMPLES_ADDED never happens here)."""
    return dtpanel.run(argv, DigitonePanel, prog='python -m emu.dnpanel',
                       description='The Digitone mk1 front panel.')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
