"""A Digitakt-shaped front panel: the Digitakt (mk1) window.

The machinery is emu/dtpanel.py's -- the emulator thread, multitouch input,
key LEDs, audio controls, Master Volume, LOAD SAMPLES, session save and
shutdown -- and this module places the Digitakt's controls where the
hardware has them, taken from a picture of the black Digitakt mk1's top
panel:

- Master Volume and LEVEL/DATA down the left, the screen right of them, and
  the eight encoders A..H in two rows of four at the right.
- Under the encoders, the five parameter pages TRIG, SRC, FLTR, AMP and LFO;
  under those, YES and NO with the cursor keys beside them, and PAGE at the
  right with the four pattern-page LEDs (1:4 .. 4:4) over it.
- Down the left, FUNC (orange), TRK with its small LED, PTN and BANK; right
  of FUNC the four menu keys SONG (the pattern menu), GLOBAL, SAMPLE and
  TEMPO, and under them RECORD, PLAY and STOP.
- The sixteen trig keys in two rows of eight, the track names under them
  (KICK .. CYMBAL, MIDI A .. MIDI H) and QUICK MUTE beside them.

A flat black case, as the hardware: under a key, in orange, is what it does
with FUNC held (FUNC + RECORD is Copy). The hardware prints icons on the
four menu keys and the transport; this window writes the firmware's names
instead.

Controls are placed by the measured names in devices/digitakt.toml, not by
the firmware's panel-test table (see the device file). Every encoder A..H
pushes: a click on a knob, without dragging, presses its push switch, as on
the Models' and the Digitone's windows (KNOB_PUSH). The knob's letter is
written under it.

    uv run python -m emu.dt1panel [snapshot] [--syx PATH]
                                  [--save-on-exit PATH] [--no-audio] [--app]
"""
import sys
import tkinter as tk

from emu import dtpanel
from emu.dtpanel import PLAY_C, REC_C, DigitaktPanel

FUNC = 'func'                        # a FUNC combination: orange
ALT = 'alt'                          # anything else written under a key


def _at(px, py):
    """-> the window's (x, y) for a point on the panel picture (1467 x 1200,
    the controls from x 50 and y 150)."""
    return 24 + (px - 50) * 0.8, 90 + (py - 150) * 0.65


def _key(px, py, w, h, legend=None, tint=None):
    """-> a BUTTONS entry centred where the picture has the key."""
    x, y = _at(px, py)
    if isinstance(legend, str):
        legend = ((legend, FUNC),)
    return (round(x - w / 2), round(y - h / 2), w, h, legend, tint)


_KW, _KH = 58, 40                    # a key
_WIDE = 92                           # FUNC, TRK, PTN, BANK, the transport, PAGE

# Label -> (x, y, w, h, legend, tint): the labels are devices/digitakt.toml's
# [panel.labels]; a legend is a tuple of (text, style) segments.
BUTTONS = {
    # the left column
    'FUNC': _key(135, 613, _WIDE, _KH),
    'TRK': _key(135, 723, _WIDE, _KH, 'Chromatic'),
    'PTN': _key(135, 926, _WIDE, _KH, 'Metronome'),
    'BANK': _key(135, 1081, _WIDE, _KH, 'Mute Mode'),
    # the four menu keys, then the transport under them. SONG is the key the
    # manual calls PATTERN MENU (see devices/digitakt.toml).
    'SONG': _key(305, 613, _KW, _KH, 'Imp/Exp'),
    'GLOBAL': _key(413, 613, _KW, _KH, 'Save Proj'),
    'SAMPLE': _key(523, 613, _KW, _KH, 'Direct'),
    'TEMPO': _key(634, 613, _KW, _KH, 'Tap Tempo'),
    'RECORD': _key(325, 723, _WIDE, _KH, 'Copy', REC_C),
    'PLAY': _key(470, 723, _WIDE, _KH, 'Clear', PLAY_C),
    'STOP': _key(612, 723, _WIDE, _KH, 'Paste'),
    # the five parameter pages under the encoders
    'TRIG': _key(832, 542, _KW, _KH, 'Quantize'),
    'SRC': _key(962, 542, _KW, _KH, 'Assign'),
    'FLTR': _key(1092, 542, _KW, _KH, 'Delay'),
    'AMP': _key(1222, 542, _KW, _KH, 'Reverb'),
    'LFO': _key(1352, 542, _KW, _KH, 'Master'),
    # confirm, the cursor keys and PAGE
    'YES': _key(832, 669, _KW, _KH, 'Save Ptn'),
    'NO': _key(832, 779, _KW, _KH, 'Reload Ptn'),
    'UP': _key(1051, 669, _KW, _KH, 'Rtrg/Oct+'),
    'LEFT': _key(941, 779, _KW, _KH, 'µTime-'),
    'DOWN': _key(1051, 779, _KW, _KH, 'Rtrg/Oct-'),
    'RIGHT': _key(1162, 779, _KW, _KH, 'µTime+'),
    'PAGE': _key(1330, 779, _WIDE, _KH, 'Fill/Scale'),
    # The encoders' push switches: a click on the knob (KNOB_PUSH), so they
    # are not drawn, but every key has a place.
    **{k: dtpanel.BUTTONS[k][:4] + (None, None) for k in 'ABCDEFGH'},
    'LEVEL/DATA': dtpanel.BUTTONS['LEVEL/DATA'][:4] + (None, None),
}
# Sixteen trig keys, two rows of eight, each with its track's name under it.
TRACKS = ('KICK', 'SNARE', 'TOM', 'CLAP', 'COWBELL', 'CLOSED HAT',
          'OPEN HAT', 'CYMBAL') + tuple('MIDI ' + c for c in 'ABCDEFGH')
for _i in range(16):
    BUTTONS[str(_i + 1)] = _key(325 + (_i % 8) * 144.1, 920 + (_i // 8) * 156,
                                82, 58, ((TRACKS[_i], ALT),))

# Written right of the trig keys, between the two rows, as on the hardware.
QUICK_MUTE = 'Quick\nMute'

# FUNC's orange: label -> (face, edge, text).
KEY_FACES = {'FUNC': ('#d9824e', '#a95e32', '#fbe3d2')}

# Encoder label -> (centre x, centre y, radius).
ENCODERS = {label: _at(px, py) + (30,) for label, (px, py) in {
    'A': (836, 213), 'B': (1006, 213), 'C': (1177, 213), 'D': (1347, 213),
    'E': (836, 388), 'F': (1006, 388), 'G': (1177, 388), 'H': (1347, 388),
    'LEVEL/DATA': (110, 388)}.items()}
MASTER_VOLUME = _at(110, 215) + (30,)

# Each knob pushes its own switch, which the device file names after it:
# A..H, and LEVEL/DATA (code 48, which enters a menu item as YES does).
KNOB_PUSH = {label: label for label in tuple('ABCDEFGH') + ('LEVEL/DATA',)}

# What is written under a knob: its name, then a legend.
KNOB_NAME = {'LEVEL/DATA': 'Level/Data'}
KNOB_LEGEND = {'LEVEL/DATA': (('Sound Browser', FUNC),)}

# The screen, centred where the picture's is.
SCREEN_SCALE = 3
SCREEN_X, SCREEN_Y = 175, 106

# The four pattern-page LEDs over PAGE: the gap between them, and their
# names over them.
PAGE_LED_GAP = 24
PAGE_LED_NAMES = ('1:4', '2:4', '3:4', '4:4')
# The small LED under TRK, which the firmware lights in TRK's place (its
# LED id is TRK's in devices/digitakt.toml).
TRK_LED_LABEL = 'TRK'

# The black case: flat, as the hardware. Dark keys with light names, dark
# knobs, white names and orange legends.
BLACK_THEME = {
    'BG_C': '#1e1e20', 'FACE_C': '#2c2c2f', 'EDGE_C': '#0f0f10',
    'TEXT_C': '#e6e6e6', 'DIM_C': '#9a9a9e', 'KEY_TEXT_C': '#e6e6e6',
    'LIT_C': '#4a4a50', 'LIT_EDGE_C': '#8a8a90', 'LIT_TEXT_C': '#1b1b1c',
    'LED_OFF_C': '#3a3530', 'HEADER_C': '#151517', 'WORDMARK_C': '#f2f2f2',
    'KNOB_C': ('#2f2f32', '#141416', '#d8d8d8'),
    'AUDIO_C': '#9a9a9e',
    'TINT_C': {PLAY_C: '#5fd17f', REC_C: '#f0675c'},
}
LEGEND_C = '#f29a3c'                 # the orange FUNC legends
NAME_C = '#d0d0d0'                   # the track names under the trigs
# Master Volume's mark: white, as the hardware's dot.
MASTER_VOLUME_MARK = '#f4f4f4'
TRIG_FONT = ('Helvetica', 15)        # the trig keys' numbers
# The OLED's yellow-green, taken from the picture's screen.
SCREEN_ON = (228, 243, 100)


def page_led_centres(page, n):
    """-> [(x, y)]: the centres of `n` page LEDs over the PAGE key `page`
    (a BUTTONS entry), page 1 on the left."""
    x, y, w = page[:3]
    left = x + w / 2 - PAGE_LED_GAP * (n - 1) / 2
    return [(left + i * PAGE_LED_GAP, y - 12) for i in range(n)]


def trk_led_centre(trk):
    """-> (x, y): the small LED under the TRK key `trk`'s legend."""
    x, y, w, h = trk[:4]
    return x + w / 2, y + h + 26


class DigitaktMk1Panel(DigitaktPanel):
    BUTTONS = BUTTONS
    ENCODERS = ENCODERS
    SCREEN_X, SCREEN_Y = SCREEN_X, SCREEN_Y
    SCREEN_SCALE = SCREEN_SCALE
    SCREEN_ON = SCREEN_ON
    MASTER_VOLUME = MASTER_VOLUME
    MASTER_VOLUME_LABEL = 'Master Volume'
    KEY_FACES = KEY_FACES
    KNOB_PUSH = KNOB_PUSH
    UNDRAWN_KEYS = tuple(KNOB_PUSH.values())
    locals().update(BLACK_THEME)

    def _draw_legend(self, cx, top, legend):
        """Draw `legend`'s segments centred on `cx`, their tops at `top`:
        FUNC combinations in orange, the rest light grey, none underlined
        (the hardware prints them plain)."""
        import tkinter.font as tkfont
        c = self.canvas
        font = tkfont.Font(root=self, family='Helvetica', size=8)
        x = cx - sum(font.measure(text) for text, _s in legend) / 2
        for text, style in legend:
            c.create_text(x, top, text=text, anchor='nw', font=font,
                          fill=LEGEND_C if style == FUNC else NAME_C)
            x += font.measure(text)

    def _draw_caption(self, x, y, w, h, sub):
        if isinstance(sub, str):
            sub = ((sub, FUNC),)
        self._draw_legend(x + w / 2, y + h + 4, sub)

    def _draw_master_volume(self):
        super()._draw_master_volume()
        self.canvas.itemconfigure(self._mv_mark, fill=MASTER_VOLUME_MARK)
        # Its name in white, as the knobs' (the base draws it dim).
        for item in self.canvas.find_overlapping(*self._mv_label_box()):
            if self.canvas.type(item) == 'text':
                self.canvas.itemconfigure(item, fill=self.TEXT_C)

    def _mv_label_box(self):
        x, y, r = self.MASTER_VOLUME
        return x - 2, y + r + 9, x + 2, y + r + 13

    def _draw_page_leds(self, dev):
        """The 1:4 .. 4:4 LEDs over PAGE, each named over it."""
        leds = tuple(getattr(dev, 'page_leds', ()) or ())
        c = self.canvas
        for i, (led, (cx, cy)) in enumerate(zip(
                leds, page_led_centres(self.BUTTONS['PAGE'], len(leds)))):
            dot = c.create_oval(cx - 5, cy - 5, cx + 5, cy + 5,
                                fill=self.LED_OFF_C, outline=self.EDGE_C)
            if i < len(PAGE_LED_NAMES):
                c.create_text(cx, cy - 8, text=PAGE_LED_NAMES[i],
                              fill=self.TEXT_C, font=('Helvetica', 7),
                              anchor='s')
            self.page_items.append((led, dot))

    def _draw_trk_led(self):
        """TRK's LED is the small one under its legend, not the key."""
        code = self.codes.get(TRK_LED_LABEL)
        led = self.led_of.pop(code, None)
        if led is None:
            return
        cx, cy = trk_led_centre(self.BUTTONS[TRK_LED_LABEL])
        dot = self.canvas.create_oval(cx - 4, cy - 4, cx + 4, cy + 4,
                                      fill=self.LED_OFF_C, outline=self.EDGE_C)
        self.page_items.append((led, dot))

    def _build_controls(self):
        super()._build_controls()
        c = self.canvas
        self._draw_trk_led()
        # The trig keys' numbers large, as printed on the hardware.
        for i in range(16):
            code = self.codes.get(str(i + 1))
            if code in self.items:
                c.itemconfigure(self.items[code][1], font=TRIG_FONT)
        # The knobs' push switches are not drawn, so each knob's name is
        # written under it, and a legend under that.
        for label, (x, y, r) in self.ENCODERS.items():
            if label not in self.enc_codes:
                continue
            c.create_text(x, y + r + 4, text=KNOB_NAME.get(label, label),
                          fill=self.TEXT_C, font=('Helvetica', 9),
                          anchor='n')
            legend = KNOB_LEGEND.get(label)
            if legend:
                self._draw_legend(x, y + r + 18, legend)
        # QUICK MUTE right of the trig keys, between the rows.
        x, y, w, h = self.BUTTONS['8'][:4]
        y2 = self.BUTTONS['16'][1]
        c.create_text(x + w + 22, (y + y2 + h) / 2, text=QUICK_MUTE,
                      fill=LEGEND_C, font=('Helvetica', 8), justify='center')
        self._bind_knob_pushes()


def main(argv):
    """Run the Digitakt panel until its window closes. -> the process exit
    code, as emu.dtpanel.main documents."""
    return dtpanel.run(argv, DigitaktMk1Panel, prog='python -m emu.dt1panel',
                       description='The Digitakt mk1 front panel.')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
