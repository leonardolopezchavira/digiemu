"""A Digitakt-shaped front panel, drawn to look like the hardware.

emu/gui.py lays controls out automatically from the device file's groups,
which draws any product correctly but looks like a debugger. This draws the
mk1's actual faceplate: the OLED at its real aspect, eight encoders in two
rows, the page column down the right, the function column down the left and
sixteen trig keys across the bottom.

Positions live here because they are a fact about the plastic, not about the
image. Everything else still comes from the firmware: a control is placed by
looking up its own NAME in the image's control table, so a code that moves
between builds follows its label rather than silently landing in the wrong
hole. A label this layout does not mention is drawn in an overflow row
instead of being dropped.

MULTITOUCH. The wire carries an 8-bit STATE BITMASK per channel, not press
and release events, so simultaneous presses are what the hardware natively
expresses -- see emu/panelin.py. A plain click is momentary: press on down,
release on up. Shift-click LATCHES, so the button stays asserted while you
click others, which is how chords like FUNC+SRC, or holding a trig while
turning an encoder, are formed. Latched keys are drawn lit; "clear latched"
or Escape releases them all.

AUDIO. With the accelerated Unicorn (patches/README.md) the firmware's
render runs faster than real time and plays LIVE (MUTE silences it). Without
it the emulator records at a slow audio clock and PLAY plays the recording
back at 48 kHz afterwards. Either way the output is recorded: PLAY replays
it (silent ends trimmed), SAVE WAV writes it out. --no-audio skips the audio
model.

SESSIONS. --save-on-exit PATH saves the machine to PATH when the window is
closed: the emulator stops at a step boundary, the +Drive image is flushed,
and the snapshot is written to PATH.tmp and renamed over PATH. Closing waits
for that however long it takes; a save abandoned half way is a lost session.

SAMPLES. LOAD SAMPLES opens a file dialog for one or more WAV files and puts
them in the +Drive's /incoming (emu/samples.py). The firmware indexes the card
only when it boots, so the running session cannot see them: once the files
check out, the session is saved and closed, the samples are written, and the
panel returns SAMPLES_ADDED. Under the portable app (--app) the app then
rebuilds from the cold boot (~15 s) and reopens the panel; run on its own,
the snapshots have to be rebuilt by hand.

MIDI. The DIN ports (emu/midi.py) appear as a virtual input and output named
after the product, for a DAW. The MIDI button picks a device to take input
from and one to send to as well; the choice is kept in midi.json in the
firmware's folder and made again on the next start.

FAILURES are shown, not swallowed: a snapshot that will not open, an
unrecognised firmware, a halt -- the emulator's `error` is drawn over the
screen and on the status line, and main() says so in its return code. A
snapshot made by a different build (its build manifest does not match) is
its own case, INCOMPATIBLE: nothing failed, the snapshot has to be made
again, and the portable app offers that instead of reporting a crash.

    uv run python -m emu.dtpanel [snapshot] [--syx PATH]
                                 [--save-on-exit PATH] [--no-audio] [--app]
"""
import argparse
import json
import math
import os
import sys
import time
import tkinter as tk

from emu import audioout, beatsteppro, config, controller, macactivity
from emu.gui import ON, OFF, Emulator, H, W

# RGB for each framebuffer byte value: zero is off, anything else on.
_PIXEL = [ON if v else OFF for v in range(256)]


def screen_pixels(on=None):
    """-> _PIXEL with a lit pixel drawn in `on` (r, g, b) instead of ON."""
    if on is None:
        return _PIXEL
    lit = bytes(on)
    return [lit if v else OFF for v in range(256)]


def _midi_settings_path(snapshot):
    """-> where the MIDI menu's choice is kept: the firmware's folder under
    the portable app (firmware/<name>/snapshots/<build>/x.snap), else next
    to the snapshot."""
    if not snapshot:
        return None
    here = os.path.dirname(os.path.abspath(snapshot))
    folder = os.path.dirname(os.path.dirname(here))
    if os.path.isfile(os.path.join(folder, 'firmware.json')):
        return os.path.join(folder, 'midi.json')
    return os.path.join(here, 'midi.json')

SCALE = 4
BG, FACE, EDGE = '#0b0d10', '#1c2027', '#2c323b'
TEXT, DIM, AMBER = '#c9d3e0', '#6b7789', '#ffb638'
LIT, REC_C, PLAY_C = '#3f4b5c', '#e2483d', '#3fbf6a'
ERR = '#ff8f8f'                   # emu/gui.py's App uses the same for errors
# The OLED's top-left on the canvas, right of the Master Volume and
# LEVEL/DATA knobs.
SCREEN_X, SCREEN_Y = 168, 102

# main()'s return codes, besides 0 (closed cleanly, session saved if asked),
# 1 (the emulator failed or halted) and 2 (the session was not saved).
# 4: the snapshot was made by a different build of the emulator or firmware
# (emu.gui's Emulator.incompatible) -- rebuild needed, nothing is broken.
INCOMPATIBLE = 4
# 5: the snapshot (or what it needs: the firmware, the device files) could
# not be opened at all, for another reason -- a truncated or damaged file,
# say. Distinct from 1 so a launcher can stop offering that snapshot.
LOAD_FAILED = 5
# 6: LOAD SAMPLES wrote samples to the card, so every snapshot predates it:
# rebuild from the cold boot (the portable app does, then reopens).
SAMPLES_ADDED = 6
# For arguments it cannot parse. 2 is argparse's usual choice, but here 2
# already means "the session was not saved".
USAGE_ERROR = 64


def _first_line(text, limit=160):
    """The first non-blank line of `text`, cut to `limit` characters."""
    line = next((s.strip() for s in str(text).splitlines() if s.strip()), '')
    return line if len(line) <= limit else line[:limit - 3] + '...'

# Key LEDs. An unlit key is still sent a colour -- palette 02, (1,1,1) of 31,
# the backlight glow -- so anything this dim is drawn as off. A lit key's face
# is the LED colour mixed into the key colour, like a backlit key cap.
LED_OFF = '#20252c'
LED_DARK = 24          # of 255: brighter than this counts as lit
LED_MIX = 0.6


def _mix(face, rgb, t):
    base = [int(face[i:i + 2], 16) for i in (1, 3, 5)]
    return tuple(round(b + (c - b) * t) for b, c in zip(base, rgb))


def _hex(rgb):
    return '#%02x%02x%02x' % tuple(rgb)


def _luma(rgb):
    r, g, b = rgb
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255

# Firmware label -> (x, y, w, h, secondary caption, tint).
BUTTONS = {
    # LEFT column: FUNC on top (yellow modifier), then BANK, PTN, TRK
    # vertically. The 100px width leaves room for the secondary caption
    # below each label.
    'FUNC': (30, 400, 100, 40, None, AMBER),
    'BANK': (30, 460, 100, 40, 'Mute Mode', None),
    'PTN': (30, 540, 100, 40, 'Pattern Settings', None),
    'TRK': (30, 620, 100, 40, 'Track Settings', None),
    # Function menu row at y=400. 10 items in one row:
    # SONG / GLOBAL / SAMPLE / TEMPO (the four firmware menu items) and
    # TRIG / SRC / FLTR / AMP / LFO (the five page buttons), with PAGE at
    # the far right. 92 wide each, 8px gaps.
    # The key the panel-test table calls PATTERN MENU is SONG on OS 1.5x:
    # held, the firmware shows "SONG MODE OFF". Named for what it does.
    'SONG': (140, 400, 92, 40, None, None),
    'GLOBAL': (240, 400, 92, 40, None, None),
    'SAMPLE': (340, 400, 92, 40, None, None),
    'TEMPO': (440, 400, 92, 40, None, None),
    'TRIG': (540, 400, 92, 40, 'Quantize', None),
    'SRC': (640, 400, 92, 40, 'Assign', None),
    'FLTR': (740, 400, 92, 40, 'Fltr Setup', None),
    'AMP': (840, 400, 92, 40, 'Amp Env', None),
    'LFO': (940, 400, 92, 40, 'LFO Setup', None),
    'PAGE': (1040, 400, 92, 40, None, None),
    # transport (under the function menu row, left half)
    'STOP': (150, 460, 76, 46, None, None),
    'PLAY': (236, 460, 76, 46, None, PLAY_C),
    'RECORD': (322, 460, 76, 46, None, REC_C),
    # confirm (stacked vertically, to the right of the transport cluster),
    # far enough apart that YES's caption clears NO
    'YES': (600, 460, 76, 40, 'Reload', None),
    'NO': (600, 526, 76, 40, 'tTime', None),
    # cursor arrows: UP aligned with the transport row; LEFT/DOWN/RIGHT in
    # a row below it (a +/- cross shape). The cluster sits over trig key 7
    # (DOWN centered at x=847 = trig 7's center), with LEFT over trig 6
    # and RIGHT over trig 8.
    'UP': (819, 464, 56, 40, None, None),
    'LEFT': (763, 510, 56, 40, None, None),
    'DOWN': (819, 510, 56, 40, None, None),
    'RIGHT': (875, 510, 56, 40, None, None),
    # The encoder PUSH switches. Shifted right by 130 with the encoders so
    # they sit under each one and double as its label rather than being
    # exiled to an overflow row.
    'A': (726, 190, 48, 18, None, None),
    'B': (830, 190, 48, 18, None, None),
    'C': (934, 190, 48, 18, None, None),
    'D': (1038, 190, 48, 18, None, None),
    'E': (726, 312, 48, 18, None, None),
    'F': (830, 312, 48, 18, None, None),
    'G': (934, 312, 48, 18, None, None),
    'H': (1038, 312, 48, 18, None, None),
    # LEVEL/DATA push: under the top-left Level/Data knob.
    'LEVEL/DATA': (54, 312, 72, 18, 'Sound Browser', None),
}
# sixteen trig keys, two rows of eight
for _i in range(16):
    BUTTONS[str(_i + 1)] = (150 + (_i % 8) * 108, 598 + (_i // 8) * 82,
                            98, 72, None, None)

# Firmware label -> (centre x, centre y, radius).
# Shifted right by 130 (same shift as the screen) so the encoder area sits
# clear of the Master Volume and Level/Data knobs at the top-left.
ENCODERS = {
    'A': (750, 150, 34), 'B': (854, 150, 34),
    'C': (958, 150, 34), 'D': (1062, 150, 34),
    'E': (750, 272, 34), 'F': (854, 272, 34),
    'G': (958, 272, 34), 'H': (1062, 272, 34),
    # Top-left, under Master Volume. Slightly smaller than the A-H knobs.
    'LEVEL/DATA': (90, 280, 28),
}

# Master Volume: the top-left knob, (centre x, centre y, radius). The
# hardware's volume pot is analog, not a control the firmware reads, so the
# panel turns it into a software gain on the live output instead
# (_turn_master_volume).
MASTER_VOLUME = (90, 195, 36)

# A click on a pushable knob may move this many px and stay a click (a push)
# rather than a turn (DigitaktPanel.KNOB_PUSH).
PUSH_SLOP = 3

# The shortest time between two wheel notches on one knob, on Tk 8.6 on
# macOS, where a trackpad swipe is a stream of events (DigitaktPanel._wheel).
# DIGIEMU_WHEEL_MS sets it; 0 lets every event through.
try:
    WHEEL_GAP_MS = float(os.environ.get('DIGIEMU_WHEEL_MS', '100'))
except ValueError:
    WHEEL_GAP_MS = 100.0


PANEL_W, PANEL_H = 1160, 790      # the drawn control surface


def master_volume_angle(value, top):
    """-> the Master Volume indicator's angle in radians, clockwise from 12
    o'clock, for a gain of `value` on a knob that reaches `top`. The whole
    300-degree sweep is used: 0 points at 7 o'clock and `top` at 5 o'clock,
    so every position past unity still reads as louder."""
    value = max(0.0, min(top, value))
    return -5 * math.pi / 6 + (value / top) * (5 * math.pi / 3)


class DigitaktPanel(tk.Tk):
    # How long closing waits for the emulator to reach a step boundary. A
    # step is well under a second, so this only ever expires on a worker
    # stuck inside Unicorn. It does NOT bound a flush or save in progress,
    # nor a snapshot still loading (which goes straight on to them): see
    # _wait_for_worker.
    STOP_TIMEOUT = 5.0

    # A knob drawn in its own colours: label -> (fill, outline, mark). The
    # rest are KNOB_C.
    KNOB_COLORS = {}

    # The panel's colours (the dialogs keep the module's dark ones): a
    # product whose hardware is not dark overrides them (emu/mdpanel.py).
    BG_C, FACE_C, EDGE_C = BG, FACE, EDGE
    TEXT_C, DIM_C, LIT_C, LIT_EDGE_C = TEXT, DIM, LIT, '#5b6779'
    LED_OFF_C = LED_OFF
    LIT_TEXT_C = BG                  # on a key lit brighter than LED_MIX
    KEY_TEXT_C = TEXT                # a key's name (TEXT_C: on the panel)
    HEADER_C, WORDMARK_C = '#101318', '#f2f5f9'
    KNOB_C = ('#171b21', '#3c444f', TEXT)
    AUDIO_C = DIM                    # the AUDIO status line in the header
    TINT_C = {}                      # a key's tint -> this panel's own shade

    # What makes this the Digitakt's window rather than another product's.
    # emu/dnpanel.py's DigitonePanel overrides these and nothing else of the
    # machinery: the emulator thread, input, LEDs, audio and shutdown are
    # shared.
    PRODUCT = 'Digitakt'
    TITLE = 'emutron — Digitakt mk1 emulator (unofficial)'
    SUBTITLE = ('Digitakt mk1 emulator · unofficial, not affiliated with '
                'Elektron')
    BUTTONS = BUTTONS
    ENCODERS = ENCODERS
    PANEL_W, PANEL_H = PANEL_W, PANEL_H
    SCREEN_X, SCREEN_Y = SCREEN_X, SCREEN_Y
    # The colour of a lit OLED pixel, (r, g, b), or None for the default
    # (emu/gui.py's ON). The Digitakt's screen is yellow-green.
    SCREEN_ON = None
    # The OLED's zoom: 128x64 drawn SCREEN_SCALE times over. The Models'
    # window draws it smaller, at the hardware's proportions.
    SCREEN_SCALE = SCALE
    # Keys with no key of their own on the panel: pressed some other way
    # (the Models' select switch is a click on LEVEL/DATA), so neither
    # placed nor sent to the overflow row.
    UNDRAWN_KEYS = ()
    SAMPLES = True                       # the LOAD SAMPLES button
    # Where the Master Volume knob sits, (x, y, r), and what is written
    # under it.
    MASTER_VOLUME = MASTER_VOLUME
    MASTER_VOLUME_LABEL = 'Master Volume'
    # A key drawn in its own colours: label -> (face, edge, text). The rest
    # are FACE_C, EDGE_C and their tint or KEY_TEXT_C.
    KEY_FACES = {}
    # A knob that pushes when clicked (not dragged): knob label -> the key
    # label the push presses. That key is usually in UNDRAWN_KEYS too.
    KNOB_PUSH = {}

    def __init__(self, snapshot, syx=None, audio=True, save_on_exit=None,
                 app=False):
        super().__init__()
        self.app = app                   # run by the portable app
        self.samples_added = []          # names LOAD SAMPLES wrote
        self.title(self.TITLE)
        self.configure(bg=self.BG_C)
        self.canvas = tk.Canvas(self, width=self.PANEL_W,
                                height=self.PANEL_H, bg=self.BG_C,
                                highlightthickness=0)
        self.canvas.pack(fill='both', expand=True)

        self.emu = Emulator(snapshot, syx=syx, audio=audio,
                            save_on_exit=save_on_exit,
                            midi_name='%s (digiemu)' % self.PRODUCT)
        self._midi_json = _midi_settings_path(snapshot)
        self._midi_win = None
        self._ctl_win = None
        ctl = getattr(self.emu, 'controller', None)
        if ctl is not None:
            ctl.path = controller.settings_path(self._midi_json)
            if ctl.path:
                # A product's first controller window starts with the
                # bindings made on one with the same panel (the Model:Cycles'
                # for the Model:Samples), moved to the same places.
                seeded = controller.copy_from_sibling(
                    ctl.path, getattr(self, 'DEVICE', None))
                if seeded:
                    print('[controller] %d bindings copied from the %s'
                          % (seeded[1], seeded[0]), flush=True)
                ctl.load()
        self._apply_saved_midi()
        self._error_shown = None          # the failure currently drawn
        self.player = audioout.Player()
        self._audio_note = ('', 0.0)     # (message, shown until)
        self.held = set()        # codes currently asserted
        self.latched = set()     # subset of held that survives mouse-up
        self.codes = {}          # firmware label -> button code
        self.enc_codes = {}      # firmware label -> encoder code
        self.items = {}          # code -> (rect, text)
        self.text_fill = {}      # code -> the caption's own colour
        self.face_of = {}        # code -> (face, edge): KEY_FACES' keys
        self.enc_items = {}      # code -> [ring, mark, angle]
        self._wheel_acc = {}     # code -> wheel delta not yet a notch
        self._wheel_last = {}    # code -> (time, step) of the last notch
        self._named = False
        self.led_of = {}         # button code -> LED id
        self.page_items = []     # (LED id, oval) for the pattern-page LEDs
        self._leds = {}          # LED id -> (r, g, b), as last drawn
        self._led_version = -1

        self.screen = tk.PhotoImage(width=W, height=H)
        self.big = tk.PhotoImage(width=W * self.SCREEN_SCALE,
                                  height=H * self.SCREEN_SCALE)
        self._draw_chrome()
        self.draw_screen(bytearray(W * H))

        self.bind('<Escape>', lambda _e: self.clear_latched())

        # Closing the window has to stop the worker BEFORE the interpreter
        # tears down. The worker sits inside uc_emu_start; if the main thread
        # exits first, weakref finalizers call Unicorn's release_handle and
        # free the handle out from under the running thread, and the process
        # dies -- SIGSEGV here, 'malloc(): unsorted double linked list
        # corrupted' on a longer run. Both arrived after billions of
        # instructions of clean operation, so they read as random instability
        # rather than as a shutdown bug. emu/gui.py's quit_all has carried
        # this fix for the other GUI all along; this one never got it.
        self.protocol('WM_DELETE_WINDOW', self.quit_all)

        # Ask for the front. A window manager opens a new window BEHIND the
        # focused one, so launched from a maximised editor this window is
        # created, mapped and on-screen but never seen -- which is
        # indistinguishable from "it didn't launch". Topmost is dropped again
        # straight away so the window behaves normally once it has been seen.
        # Place the window explicitly. Left to itself, Weston (WSLg) has put
        # it at +4368+1022 on a 5120x1440 desktop -- 1160x790 from there hangs
        # off the bottom-right corner, leaving a sliver under the taskbar --
        # and at +4082+215 on the launch before that. A window you cannot find
        # is indistinguishable from one that never opened, which is exactly
        # how this was reported. Clamp it fully on-screen.
        self.update_idletasks()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        pw, ph = self.PANEL_W, self.PANEL_H
        x = max(0, min(80, sw - pw))
        y = max(0, min(60, sh - ph))
        self.geometry('%dx%d+%d+%d' % (pw, ph, x, y))
        print('[dtpanel] %s window %dx%d at +%d+%d on a %dx%d desktop'
              % (self.PRODUCT, pw, ph, x, y, sw, sh), flush=True)

        self.lift()
        self.attributes('-topmost', True)
        self.after(500, lambda: self.attributes('-topmost', False))
        try:
            self.focus_force()
        except tk.TclError:          # no WM, or focus refused: not fatal
            pass

        self.emu.start()
        self.after(50, self.tick)

    # ---------------------------------------------------------------- chrome
    def _rr(self, x, y, w, h, r, **kw):
        """A rounded rectangle; Tk's canvas has no primitive for one."""
        pts = [x + r, y, x + w - r, y, x + w, y, x + w, y + r,
               x + w, y + h - r, x + w, y + h, x + w - r, y + h, x + r, y + h,
               x, y + h, x, y + h - r, x, y + r, x, y]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _draw_chrome(self):
        c = self.canvas
        self._rr(16, 14, 1128, 58, 10, fill=self.HEADER_C, outline=self.EDGE_C)
        # The project's own name, not the product's branding: no logo mark,
        # wordmark or tagline from the hardware.
        # The subtitle sits UNDER the wordmark: beside it, Windows' wider
        # Helvetica ran it into the AUDIO status at x=536.
        c.create_text(46, 35, text='emutron', fill=self.WORDMARK_C,
                      font=('Helvetica', 20, 'bold'), anchor='w')
        c.create_text(48, 60, text=self.SUBTITLE, fill=self.DIM_C,
                      font=('Helvetica', 9), anchor='w')
        sx, sy, zoom = self.SCREEN_X, self.SCREEN_Y, self.SCREEN_SCALE
        self._rr(sx - 14, sy - 14, W * zoom + 28, H * zoom + 28, 8,
                 fill='#05070a', outline='#39414d')
        c.create_image(sx, sy, image=self.big, anchor='nw')
        # Covers the screen when the emulator fails; see _show_failure.
        self.err_box = c.create_rectangle(
            sx, sy, sx + W * zoom, sy + H * zoom,
            fill='#05070a', outline='', state='hidden')
        self.err_text = c.create_text(
            sx + 14, sy + 14, text='', fill=ERR,
            font=('Helvetica', 10), anchor='nw', width=W * zoom - 28,
            state='hidden')
        self.status = c.create_text(24, 768, text='booting...', fill=self.DIM_C,
                                    font=('Helvetica', 10), anchor='w')
        clear = c.create_text(1144, 768, text='clear latched', fill=self.DIM_C,
                              font=('Helvetica', 10), anchor='e')
        c.tag_bind(clear, '<Button-1>', lambda _e: self.clear_latched())
        self._draw_audio_controls()

    # ----------------------------------------------------------------- audio
    # The emulator records the audio output as it renders it -- far slower
    # than real time (see [audio] in devices/digitakt.toml) -- and these play
    # the recording back at the right rate: trigger a sound, let it render,
    # then PLAY.
    def _draw_audio_controls(self):
        c = self.canvas
        # From x=240, past the wordmark: at 536 the live status ('AUDIO
        # LIVE · 110 ms buffered · ...') ran under the MUTE button.
        self.audio_text = c.create_text(240, 36, text='AUDIO  starting',
                                        fill=self.AUDIO_C, font=('Helvetica', 10),
                                        anchor='w')
        self.audio_btns = {}
        for name, x, w, fn in (('MUTE', 708, 58, self.audio_toggle_mute),
                               ('PLAY', 772, 58, self.audio_play),
                               ('CLEAR', 836, 58, self.audio_clear),
                               ('SAVE WAV', 900, 72, self.audio_save)):
            rect = self._rr(x, 30, w, 26, 6, fill=FACE, outline=EDGE)
            txt = c.create_text(x + w / 2, 43, text=name, fill=TEXT,
                                font=('Helvetica', 9, 'bold'))
            for item in (rect, txt):
                c.tag_bind(item, '<Button-1>', lambda _e, f=fn: f())
            self.audio_btns[name] = (rect, txt)
        # Every product has the knob and MIDI; only the Digitakt has LOAD
        # SAMPLES.
        self._draw_master_volume()
        x, w = 1000, 56
        rect = self._rr(x, 30, w, 26, 6, fill=FACE, outline=EDGE)
        txt = c.create_text(x + w / 2, 43, text='MIDI', fill=TEXT,
                            font=('Helvetica', 9, 'bold'))
        for item in (rect, txt):
            c.tag_bind(item, '<Button-1>', lambda _e: self.midi_menu())
        if not self.SAMPLES:
            return
        x, w = 1062, 94
        rect = self._rr(x, 30, w, 26, 6, fill=FACE, outline=EDGE)
        txt = c.create_text(x + w / 2, 43, text='LOAD SAMPLES', fill=TEXT,
                            font=('Helvetica', 9, 'bold'))
        for item in (rect, txt):
            c.tag_bind(item, '<Button-1>', lambda _e: self.load_samples())

    def _draw_master_volume(self):
        """Master Volume: the top-left knob. The hardware's volume pot is
        analog (not in the firmware's code table), so the emulator applies
        the knob position as a software gain before the samples reach the
        host device."""
        c = self.canvas
        mv_x, mv_y, mv_r = self.MASTER_VOLUME
        fill, edge, tick = self.KNOB_C
        self._mv_oval = c.create_oval(
            mv_x - mv_r, mv_y - mv_r, mv_x + mv_r, mv_y + mv_r,
            fill=fill, outline=edge, width=2)
        # Indicator line (stored so it can be redrawn as the knob turns).
        self._mv_mark = c.create_line(
            mv_x, mv_y - mv_r + 6, mv_x, mv_y - 4,
            fill=tick, width=3)
        c.create_text(mv_x, mv_y + mv_r + 11, text=self.MASTER_VOLUME_LABEL,
                      fill=self.DIM_C, font=('Helvetica', 8))
        # 0.0 (silent) to 1.0 (unity); the knob goes a bit past unity with
        # clipping at the host.
        self._mv_value = 1.0
        self._paint_master_volume()
        for item in (self._mv_oval, self._mv_mark):
            try:
                c.tag_bind(item, '<MouseWheel>',
                           lambda e: self._turn_master_volume(
                               1 if e.delta > 0 else -1, e))
            except tk.TclError:
                pass
            c.tag_bind(item, '<Button-4>',
                       lambda e: self._turn_master_volume(1, e))
            c.tag_bind(item, '<Button-5>',
                       lambda e: self._turn_master_volume(-1, e))
            c.tag_bind(item, '<ButtonPress-1>',
                       lambda e: self._mv_drag_start(e))
            c.tag_bind(item, '<B1-Motion>',
                       lambda e: self._mv_drag(e))

    def _note(self, msg, secs=4.0):
        self._audio_note = (msg, time.time() + secs)

    # -- MIDI devices ------------------------------------------------------
    def _apply_saved_midi(self):
        """Connect the devices chosen last time, if they are plugged in."""
        host = self.emu.midi_host
        if host is None or not self._midi_json:
            return
        try:
            with open(self._midi_json) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        for key, pick in (('input', host.set_input),
                          ('output', host.set_output)):
            name = saved.get(key)
            if name:
                try:
                    pick(name)
                    print('[midi] %s: %s' % (key, name), flush=True)
                except OSError as exc:
                    print('[midi] %s %r: %s' % (key, name, exc), flush=True)

    def _save_midi(self):
        host = self.emu.midi_host
        if host is None or not self._midi_json:
            return
        try:
            with open(self._midi_json, 'w') as f:
                json.dump({'input': host.input, 'output': host.output}, f)
        except OSError as exc:
            self._note('MIDI choice not saved: %s' % exc)

    def midi_menu(self):
        """MIDI: a small window to pick the device input and output."""
        host = self.emu.midi_host
        if host is None:
            self._note('MIDI is not available: %s'
                       % (self.emu.midi_error or 'no MIDI ports'), 6.0)
            return
        if self._midi_win is not None and self._midi_win.winfo_exists():
            self._midi_win.lift()
            return
        from tkinter import ttk
        win = self._midi_win = tk.Toplevel(self)
        win.title('%s MIDI' % self.PRODUCT)
        win.configure(bg=BG, padx=14, pady=12)
        win.transient(self)
        win.resizable(False, False)
        none = '(none)'
        rows = {}

        def refresh():
            for key, (box, ports, current) in rows.items():
                values = [none] + ports()
                name = current()
                if name and name not in values:
                    values.append(name)             # chosen, now unplugged
                box['values'] = values
                box.set(name or none)

        def chosen(key, pick):
            box = rows[key][0]
            name = box.get()
            try:
                pick(None if name == none else name)
            except OSError as exc:
                self._note('MIDI %s: %s' % (key, exc), 6.0)
            refresh()
            self._save_midi()

        for row, (key, label, ports, pick, current) in enumerate((
                ('input', 'MIDI IN from', host.inputs, host.set_input,
                 lambda: host.input),
                ('output', 'MIDI OUT to', host.outputs, host.set_output,
                 lambda: host.output))):
            tk.Label(win, text=label, bg=BG, fg=TEXT,
                     font=('Helvetica', 10)).grid(row=row, column=0,
                                                  sticky='w', pady=4)
            box = ttk.Combobox(win, state='readonly', width=40)
            box.grid(row=row, column=1, padx=(10, 0), pady=4)
            box.bind('<<ComboboxSelected>>',
                     lambda _e, k=key, p=pick: chosen(k, p))
            rows[key] = (box, ports, current)
        if host.virtual:
            hint = ("Also always there: the virtual ports '%s', for a DAW."
                    % host.name)
        else:
            # Windows: RtMidi's WinMM backend has no virtual ports.
            hint = ('There are no virtual MIDI ports here (Windows has none). '
                    'To reach a DAW, make a loopback port, with loopMIDI for '
                    'example, press Refresh and pick it above.')
        tk.Label(win, text=hint, bg=BG, fg=DIM, font=('Helvetica', 9),
                 justify='left', wraplength=420).grid(
            row=2, column=0, columnspan=2, sticky='w', pady=(8, 0))
        buttons = tk.Frame(win, bg=BG)
        buttons.grid(row=3, column=0, columnspan=2, sticky='e', pady=(10, 0))
        ttk.Button(buttons, text='Controller...',
                   command=self.controller_menu).pack(side='left',
                                                      padx=(0, 6))
        ttk.Button(buttons, text='Refresh', command=refresh).pack(
            side='left', padx=(0, 6))
        ttk.Button(buttons, text='Close', command=win.destroy).pack(
            side='left')
        refresh()

    def controller_menu(self):
        """Controller: bind the MIDI IN device's knobs, pads and buttons to
        this panel's controls (emu/controller.py)."""
        ctl = getattr(self.emu, 'controller', None)
        if ctl is None:
            return
        if self._ctl_win is not None and self._ctl_win.winfo_exists():
            self._ctl_win.lift()
            return
        from tkinter import ttk
        win = self._ctl_win = tk.Toplevel(self)
        win.title('%s controller' % self.PRODUCT)
        win.configure(bg=BG, padx=14, pady=12)
        win.transient(self)
        host = self.emu.midi_host
        source = getattr(host, 'input', None)
        tk.Label(win, text=('Controller: %s' % source) if source else
                 'Pick the controller as MIDI IN first (MIDI window).',
                 bg=BG, fg=TEXT, font=('Helvetica', 10)).grid(
            row=0, column=0, columnspan=2, sticky='w')
        last = tk.Label(win, text='', bg=BG, fg=DIM, font=('Courier', 9))
        last.grid(row=1, column=0, columnspan=2, sticky='w', pady=(2, 6))
        tree = ttk.Treeview(win, columns=('kind', 'bound'), height=18,
                            selectmode='browse')
        tree.heading('#0', text='Control')
        tree.heading('kind', text='')
        tree.heading('bound', text='Bound to')
        tree.column('#0', width=150)
        tree.column('kind', width=72)
        tree.column('bound', width=230)
        tree.grid(row=2, column=0, rowspan=6, sticky='nsew')
        order = {controller.ENCODER: 0, controller.PAD: 1, controller.KEY: 2}

        def fill():
            controls = controller.panel_controls(self.emu.device)
            sel = tree.selection()
            tree.delete(*tree.get_children())
            for name, (kind, _code) in sorted(
                    controls.items(), key=lambda kv: (order[kv[1][0]],
                                                      kv[1][1])):
                b = ctl.binding_for(name)
                tree.insert('', 'end', iid=name, text=name, values=(
                    kind, b.describe() if b else ''))
            if sel and tree.exists(sel[0]):
                tree.selection_set(sel[0])

        def selected():
            sel = tree.selection()
            return sel[0] if sel else None

        side = tk.Frame(win, bg=BG)
        side.grid(row=2, column=1, sticky='n', padx=(10, 0))
        status = tk.Label(side, text='', bg=BG, fg=AMBER,
                          font=('Helvetica', 9), wraplength=200,
                          justify='left')
        mode = ttk.Combobox(side, state='readonly', width=12,
                            values=controller.MODES)
        note = {'text': ''}           # shown while not learning

        def learn():
            name = selected()
            if name:
                ctl.learn(name)

        def clear():
            name = selected()
            if name:
                ctl.unbind(name)

        def set_mode(_e=None):
            b = ctl.binding_for(selected() or '')
            if b is not None and b.source == controller.CC:
                b.mode = mode.get()
                ctl._changed()

        def show_selected(_e=None):
            b = ctl.binding_for(selected() or '')
            mode.set(b.mode if b is not None and b.mode else '')

        ttk.Button(side, text='Learn', command=learn).pack(fill='x')
        ttk.Button(side, text='Stop learning',
                   command=ctl.finish_learn).pack(fill='x', pady=(4, 0))
        ttk.Button(side, text='Clear', command=clear).pack(fill='x',
                                                          pady=(4, 0))
        if getattr(self.emu.device, 'panel_kind', None) == 'model':

            def beatstep():
                n = beatsteppro.apply(ctl, self.emu.device)
                note['text'] = ('BeatStep Pro layout: %d bindings. Load '
                                'its MCC project and press CNTRL.' % n)

            ttk.Button(side, text='BeatStep Pro layout',
                       command=beatstep).pack(fill='x', pady=(4, 0))
        tk.Label(side, text='Knob mode', bg=BG, fg=DIM,
                 font=('Helvetica', 9)).pack(anchor='w', pady=(12, 0))
        mode.pack(fill='x')
        mode.bind('<<ComboboxSelected>>', set_mode)
        status.pack(anchor='w', pady=(12, 0))
        tk.Label(side, text=('Pick a control, press Learn, then move the '
                             'controller\'s knob, pad or button. Turn a '
                             'knob a few clicks both ways so its mode can '
                             'be told. Anything unbound still goes to the '
                             'MIDI port.'), bg=BG, fg=DIM,
                 font=('Helvetica', 9), wraplength=200,
                 justify='left').pack(anchor='w', pady=(12, 0))
        ttk.Button(side, text='Close', command=win.destroy).pack(
            fill='x', pady=(12, 0))
        tree.bind('<<TreeviewSelect>>', show_selected)

        changed = {'flag': True}
        ctl.on_change = lambda: changed.__setitem__('flag', True)

        def poll():
            if not win.winfo_exists():
                ctl.on_change = None
                return
            if changed['flag']:
                changed['flag'] = False
                fill()
                show_selected()
                try:
                    ctl.save()
                except OSError as exc:
                    self._note('Controller bindings not saved: %s' % exc)
            status['text'] = ('Learning %s: move a control...' % ctl.learning
                              if ctl.learning else note['text'])
            if ctl.last:
                last['text'] = 'Last: ' + controller._describe(ctl.last)
            win.after(150, poll)
        poll()

    def _recording(self):
        """The recording with its silent ends trimmed, or b''."""
        emu = self.emu
        return audioout.trim_silence(emu.audio_take(),
                                     rate=emu.audio_cfg['rate'])

    def audio_play(self):
        emu = self.emu
        if not emu.audio_on:
            self._note('audio is off')
            return
        if self.player.playing:
            self.player.stop()
            self._note('stopped')
            return
        pcm = self._recording()
        if not pcm:
            self._note('only silence recorded so far')
            return
        rate = emu.audio_cfg['rate']
        if self.player.rate != rate:
            self.player = audioout.Player(rate=rate)
        self.player.gain = getattr(self, '_mv_value', 1.0)
        self.player.play(pcm)
        self._note('playing %.2f s' % (len(pcm) / 4 / rate), 1.0)

    def audio_clear(self):
        self.player.stop()
        self.emu.audio_clear()
        self._note('recording cleared')

    def audio_toggle_mute(self):
        emu = self.emu
        if not emu.audio_live:
            self._note('no live audio: PLAY plays the recording')
            return
        emu.audio_mute(not emu.audio_muted)
        self._note('muted' if emu.audio_muted else 'live')

    def audio_save(self):
        emu = self.emu
        if not emu.audio_on:
            self._note('audio is off')
            return
        pcm = self._recording()
        if not pcm:
            self._note('only silence recorded so far')
            return
        from tkinter import filedialog
        path = filedialog.asksaveasfilename(
            parent=self, defaultextension='.wav',
            filetypes=[('WAV audio', '*.wav')],
            initialfile=time.strftime(self.PRODUCT.lower()
                                      + '-%Y%m%d-%H%M%S.wav'))
        if not path:
            return
        audioout.write_wav(path, pcm, rate=emu.audio_cfg['rate'])
        self._note('saved %s' % os.path.basename(path))

    def _draw_audio_status(self):
        emu = self.emu
        playing = self.player.playing
        msg, until = self._audio_note
        if msg and time.time() < until:
            text = 'AUDIO  ' + msg
        elif playing:
            text = 'AUDIO  playing  (PLAY again stops)'
        elif emu.audio_on and emu.audio_live:
            if emu.audio_muted:
                text = 'AUDIO  LIVE, muted'
            elif emu._live_error:
                text = 'AUDIO  no output device'
            else:
                # In 20 ms steps: the exact figure moves every tick, and
                # each change is a redraw.
                text = 'AUDIO  LIVE  ·  %d ms buffered' % (
                    emu.live_latency_ms() // 20 * 20)
                if emu.live_underruns:
                    text += '  ·  %d dropouts' % emu.live_underruns
        elif emu.audio_on:
            text = 'AUDIO  %.2f s recorded  ·  rendering at %.0f%%' % (
                emu.audio_seconds(), emu.audio_speed * 100)
        elif emu.audio_error:
            text = 'AUDIO  off: not set up in this snapshot'
        elif emu.ready.is_set():
            text = 'AUDIO  off'
        else:
            text = 'AUDIO  starting'
        if self.player.error:
            text = 'AUDIO  no output device: %s' % self.player.error
        self._set_text(self.audio_text, text)
        self._set_text(self.audio_btns['PLAY'][1],
                       'STOP' if playing else 'PLAY')
        self._set_text(self.audio_btns['MUTE'][1],
                       'UNMUTE' if emu.audio_muted else 'MUTE')

    def _set_text(self, item, text, **kw):
        """Set a canvas item's text only when it changes. Every
        itemconfigure redraws the item, and these run 25 times a second:
        a redraw is the window's time, not the emulator's, but on a host
        with little to spare that is the difference."""
        c = self.canvas
        # Read back from the item, not a cache: other paths (failures,
        # notes) configure these items directly.
        if (c.itemcget(item, 'text') == text
                and all(c.itemcget(item, k) == v for k, v in kw.items())):
            return
        c.itemconfigure(item, text=text, **kw)

    def draw_screen(self, fb):
        # Unchanged since the last refresh: nothing to do. Building the image
        # is a Python loop over every pixel, run on this thread while the
        # emulator thread waits for the interpreter lock, so skipping it on a
        # still screen buys emulation time.
        frame = bytes(fb)
        if frame == getattr(self, '_last_frame', None):
            return
        self._last_frame = frame
        pixels = getattr(self, '_pixels', None)
        if pixels is None:
            pixels = self._pixels = screen_pixels(self.SCREEN_ON)
        body = b''.join(map(pixels.__getitem__, frame))
        self.screen.put(b'P6\n%d %d\n255\n' % (W, H) + body, to=(0, 0, W, H))
        # copy -zoom writes into the existing image; PhotoImage.zoom would
        # allocate a new one on every refresh.
        self.tk.call(self.big, 'copy', self.screen, '-zoom', self.SCREEN_SCALE,
                     self.SCREEN_SCALE)

    # --------------------------------------------------------------- widgets
    def _bind_button(self, item, code):
        self.canvas.tag_bind(item, '<ButtonPress-1>',
                             lambda e, k=code: self.press(k, e))
        self.canvas.tag_bind(item, '<ButtonRelease-1>',
                             lambda _e, k=code: self.release(k))

    def _build_controls(self):
        """Draw every control, once the firmware's own names are known."""
        c = self.canvas
        overflow = []
        for label, code in sorted(self.codes.items()):
            if label in self.UNDRAWN_KEYS:
                continue
            spec = self.BUTTONS.get(label)
            if spec is None:
                overflow.append((label, code))
                continue
            x, y, w, h, sub, tint = spec
            tint = self.TINT_C.get(tint, tint)
            face, edge, own_text = self.KEY_FACES.get(
                label, (self.FACE_C, self.EDGE_C, None))
            rect = self._rr(x, y, w, h, 7, fill=face, outline=edge)
            text = own_text or tint or self.KEY_TEXT_C
            txt = c.create_text(x + w / 2, y + h / 2,
                                text=self._button_text(label),
                                fill=text,
                                font=('Helvetica', 10, 'bold'))
            if sub:
                self._draw_caption(x, y, w, h, sub)
            self.items[code] = (rect, txt)
            self.text_fill[code] = text
            if label in self.KEY_FACES:
                self.face_of[code] = (face, edge)
            self._bind_button(rect, code)
            self._bind_button(txt, code)

        # Anything the faceplate map does not mention still gets a key, so a
        # build with an extra control is usable rather than silently short.
        # Placed in the empty block right of the transport, NOT at y=700:
        # that is where the second row of trig keys sits, and a ten-wide row
        # there drew straight over trigs 9-16 and made them unclickable.
        for i, (label, code) in enumerate(overflow):
            x, y = 352 + (i % 5) * 112, 458 + (i // 5) * 34
            rect = self._rr(x, y, 102, 30, 6, fill=self.FACE_C, outline=self.EDGE_C)
            txt = c.create_text(x + 51, y + 15, text=label[:14], fill=self.TEXT_C,
                                font=('Helvetica', 8))
            self.items[code] = (rect, txt)
            self.text_fill[code] = TEXT
            self._bind_button(rect, code)
            self._bind_button(txt, code)

        # Key LEDs light the key itself; the four pattern-page LEDs have no
        # key and sit in a row under PAGE, page 1 on the left.
        dev = getattr(self.emu, 'device', None)
        self.led_of = {code: led for led, code in
                       (getattr(dev, 'leds', None) or {}).items()}
        self._draw_page_leds(dev)
        self._led_version = -1

        for label, code in self.enc_codes.items():
            spec = self.ENCODERS.get(label)
            if spec is None:
                continue
            x, y, r = spec
            fill, edge, tick = self.KNOB_COLORS.get(label, self.KNOB_C)
            ring = c.create_oval(x - r, y - r, x + r, y + r, fill=fill,
                                 outline=edge, width=2)
            mark = c.create_line(x, y - r + 6, x, y - 4, fill=tick, width=3)
            # No label drawn here: the push-switch button below the knob
            # carries the firmware's own name for it, so drawing one too
            # would print it twice.
            self.enc_items[code] = [ring, mark, 0.0]
            for item in (ring, mark):
                # Tk reports the wheel differently per platform: a signed
                # delta on Windows and macOS, buttons 4 and 5 on X11. A
                # canvas tag_bind is stricter than a widget bind and REFUSES
                # <MouseWheel> outright on X11 ("requested illegal events"),
                # so it is attempted rather than assumed.
                try:
                    c.tag_bind(item, '<MouseWheel>',
                               lambda e, k=code: self._wheel(k, e))
                except tk.TclError:
                    pass
                c.tag_bind(item, '<Button-4>',
                           lambda e, k=code: self.turn(k, 1, e))
                c.tag_bind(item, '<Button-5>',
                           lambda e, k=code: self.turn(k, -1, e))
                # Dragging works everywhere and needs no wheel at all.
                c.tag_bind(item, '<ButtonPress-1>',
                           lambda e, k=code: self._drag_start(k, e))
                c.tag_bind(item, '<B1-Motion>',
                           lambda e, k=code: self._drag(k, e))

    def _bind_knob_pushes(self):
        """KNOB_PUSH: a click on the knob, not a drag, is a push. Shift-click
        latches it, as on a key."""
        c = self.canvas
        for knob, key in self.KNOB_PUSH.items():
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
        x0, y0 = getattr(self, '_push_at', None) or (event.x, event.y)
        self._push_at = None
        if abs(event.x - x0) > PUSH_SLOP or abs(event.y - y0) > PUSH_SLOP:
            return                            # it was a turn
        self.press(code, event)
        self.after(120, lambda: self.release(code))

    def _button_text(self, label):
        """-> the text drawn on the key the firmware calls `label`."""
        return label[:13]

    def _draw_caption(self, x, y, w, h, sub):
        """The secondary caption under the key at (x, y, w, h)."""
        self.canvas.create_text(x + w / 2, y + h + 11, text=sub, fill=self.DIM_C,
                                font=('Helvetica', 8))

    def _draw_page_leds(self, dev):
        """The pattern-page LEDs: they have no key of their own, and sit in
        a row over PAGE, page 1 on the left. Each goes in page_items, which
        _draw_leds lights in the LED's own colour."""
        page = self.BUTTONS['PAGE']
        for i, led in enumerate(getattr(dev, 'page_leds', ()) or ()):
            # The 1/4..4/4 dots sit just above PAGE (not below, as before):
            # the picture places them there, with PAGE under them.
            cx, cy = page[0] + 13 + i * 22, page[1] - 12
            dot = self.canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5,
                                          fill=self.LED_OFF_C, outline=self.EDGE_C)
            self.page_items.append((led, dot))

    # ----------------------------------------------------------------- input
    def press(self, code, event=None):
        if event is not None and event.state & 0x0001:      # shift: latch
            if code in self.latched:
                self.latched.discard(code)
                self.held.discard(code)
                self.emu.inbox.append(('release', code, 0))
            else:
                self.latched.add(code)
                self.held.add(code)
                self.emu.inbox.append(('press', code, 0))
        else:
            self.held.add(code)
            self.emu.inbox.append(('press', code, 0))
        self._paint(code)

    def release(self, code):
        if code in self.latched:        # a latched key ignores mouse-up
            return
        self.held.discard(code)
        self.emu.inbox.append(('release', code, 0))
        self._paint(code)

    def clear_latched(self):
        for code in list(self.latched):
            self.latched.discard(code)
            self.held.discard(code)
            self.emu.inbox.append(('release', code, 0))
            self._paint(code)

    def _drag_start(self, code, event):
        self._drag_y = event.y
        self._drag_acc = 0.0

    def _drag(self, code, event):
        """Vertical drag turns an encoder: up is clockwise, 6px per detent."""
        dy = getattr(self, '_drag_y', event.y) - event.y
        self._drag_y = event.y
        self._drag_acc = getattr(self, '_drag_acc', 0.0) + dy / 6.0
        step = int(self._drag_acc)
        if step:
            self._drag_acc -= step
            self.turn(code, step)

    def _wheel(self, code, event):
        """A <MouseWheel> event on an encoder -> notches.

        Windows, and Tk 9 everywhere, report 120 per notch, and a touchpad
        sends parts of one: they are added up, and each whole 120 is a
        notch. Tk 8.6 on macOS reports every event as at least one line,
        and a trackpad or a Magic Mouse sends a smooth stream of them:
        about 40 in half a second for one swipe, each of which was a notch.
        There, on a panel whose notch is several wire counts (the mk1
        Digitakt and Digitone), a notch is let through at most once every
        WHEEL_GAP_MS on each knob, and the rest of the stream is dropped.
        """
        delta = event.delta
        if not delta:
            return
        if sys.platform == 'win32' or tk.TkVersion >= 9:
            acc = self._wheel_acc.get(code, 0) + delta
            steps = int(acc / 120)
            self._wheel_acc[code] = acc - steps * 120
            if steps:
                self.turn(code, steps, event)
            return
        step = 1 if delta > 0 else -1
        if (WHEEL_GAP_MS > 0
                and getattr(self.emu.device, 'encoder_counts', 1) > 1):
            now = time.monotonic()
            last_at, last_step = self._wheel_last.get(code, (None, 0))
            if (last_at is not None and last_step == step
                    and now - last_at < WHEEL_GAP_MS / 1000.0):
                return
            self._wheel_last[code] = (now, step)
        self.turn(code, step, event)

    def turn(self, code, step, event=None):
        if event is not None and event.state & 0x0001:
            step *= 10
        self.emu.inbox.append(('encoder', code, step))
        state = self.enc_items.get(code)
        if not state:
            return
        ring, mark, angle = state
        # A Digitakt encoder has 24 detents per turn: 15 degrees each. The
        # firmware's own step per detent is velocity-scaled, so the ring is
        # a record of detents sent, not of the value.
        state[2] = angle + step * (2 * math.pi / 24)
        x0, y0, x1, y1 = self.canvas.coords(ring)
        cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2
        a = state[2] - math.pi / 2
        self.canvas.coords(mark,
                           cx + math.cos(a) * (r - 22),
                           cy + math.sin(a) * (r - 22),
                           cx + math.cos(a) * (r - 6),
                           cy + math.sin(a) * (r - 6))

    # ------------------------------------------------------ Master Volume knob
    # The hardware's volume pot is analog (not in the firmware's code
    # table), so the knob is purely a panel-side control. Turning it applies
    # a software gain to the live output and to PLAY's replay; SAVE WAV
    # writes the recording as the firmware made it.
    _MV_STEP = 1.0 / 20        # 20 wheel clicks from silent to unity
    _MV_MAX = 1.5              # can push a little past unity; clipped at host

    def _paint_master_volume(self):
        """Redraw the knob's indicator line for the current value."""
        mv_x, mv_y, mv_r = self.MASTER_VOLUME
        a = master_volume_angle(self._mv_value, self._MV_MAX) - math.pi / 2
        self.canvas.coords(
            self._mv_mark,
            mv_x + math.cos(a) * (mv_r - 22),
            mv_y + math.sin(a) * (mv_r - 22),
            mv_x + math.cos(a) * (mv_r - 6),
            mv_y + math.sin(a) * (mv_r - 6))

    def _turn_master_volume(self, step, event=None):
        if event is not None and event.state & 0x0001:
            step *= 10
        self._mv_value = max(0.0, min(self._MV_MAX,
                                      self._mv_value + step * self._MV_STEP))
        self._paint_master_volume()
        self.emu.set_volume(self._mv_value)
        self.player.gain = self._mv_value

    def _mv_drag_start(self, event):
        self._mv_drag_y = event.y
        self._mv_drag_acc = 0.0

    def _mv_drag(self, event):
        """Vertical drag on the knob: up turns it up, 6px per step."""
        dy = getattr(self, '_mv_drag_y', event.y) - event.y
        self._mv_drag_y = event.y
        self._mv_drag_acc = getattr(self, '_mv_drag_acc', 0.0) + dy / 6.0
        step = int(self._mv_drag_acc)
        if step:
            self._mv_drag_acc -= step
            self._turn_master_volume(step)

    def _led_rgb(self, led):
        """The LED's colour, or None when it is dark (or not defined yet)."""
        rgb = self._leds.get(led)
        if rgb is None or max(rgb) < LED_DARK:
            return None
        return rgb

    def _paint(self, code):
        item = self.items.get(code)
        if not item:
            return
        rect, txt = item
        text = self.text_fill.get(code, self.TEXT_C)
        face_c, edge_c = self.face_of.get(code, (self.FACE_C, self.EDGE_C))
        rgb = self._led_rgb(self.led_of.get(code))
        if code in self.latched:
            self.canvas.itemconfigure(rect, fill=AMBER, outline=AMBER)
        elif code in self.held:
            self.canvas.itemconfigure(rect, fill=self.LIT_C,
                                      outline=self.LIT_EDGE_C)
        elif rgb is not None:
            face = _mix(face_c, rgb, LED_MIX)
            self.canvas.itemconfigure(rect, fill=_hex(face),
                                      outline=_hex(rgb))
            if _luma(face) > 0.45:
                text = self.LIT_TEXT_C
        else:
            self.canvas.itemconfigure(rect, fill=face_c, outline=edge_c)
        self.canvas.itemconfigure(txt, fill=text)

    def _draw_leds(self):
        """Repaint whatever the firmware's LED stream changed."""
        emu = self.emu
        version = getattr(emu, 'led_version', 0)
        if version == self._led_version:
            return
        self._led_version = version
        old, self._leds = self._leds, dict(getattr(emu, 'leds', {}) or {})
        for code, led in self.led_of.items():
            if old.get(led) != self._leds.get(led):
                self._paint(code)
        for led, dot in self.page_items:
            rgb = self._led_rgb(led)
            self.canvas.itemconfigure(
                dot, fill=_hex(rgb) if rgb else self.LED_OFF_C)
        if os.environ.get('DIGIEMU_LED_PROBE'):
            # The probe's record: every change in which of these LEDs are
            # lit, so a check can be read from the terminal.
            lit = sorted({led for led, _dot in self.page_items
                          if self._led_rgb(led)})
            if lit != getattr(self, '_probe_lit', None):
                self._probe_lit = lit
                print('LED probe: lit %s' % lit, flush=True)

    # --------------------------------------------------------------- samples
    def load_samples(self):
        """LOAD SAMPLES: WAV files into the +Drive's /incoming. See SAMPLES
        in the module docstring. Nothing is stopped until the files have
        been checked and the user has confirmed; a file that cannot go on
        the card is named and left out."""
        from tkinter import filedialog, messagebox
        from emu import samples
        title = 'Load samples'
        emu = self.emu
        card = os.environ.get('DT2_PLUSDRIVE')
        if not card:
            messagebox.showinfo(title, 'This session has no +Drive image to '
                                'load samples onto.', parent=self)
            return
        if not emu.ready.is_set() or self._failure() or not emu.is_alive():
            messagebox.showinfo(title, 'Samples can be loaded once the '
                                'Digitakt is running.', parent=self)
            return
        files = filedialog.askopenfilenames(
            parent=self, title='Load samples onto the +Drive',
            filetypes=samples.WAV_TYPES)
        if not files:
            return
        try:
            plan = samples.plan(list(files), card)
        except samples.Error as exc:
            messagebox.showerror(title, 'No samples can go on the +Drive: '
                                 '%s.' % exc, parent=self)
            return
        if not plan.samples:
            messagebox.showerror(title, 'None of these can go on the +Drive:'
                                 '\n\n%s' % _rejections(plan), parent=self)
            return
        if not messagebox.askokcancel(title, load_question(plan, self.app),
                                      parent=self):
            return
        emu.release_card = True
        self._stop_emulator('saving the session before loading the samples')
        if emu.is_alive() or not emu.flushed:
            messagebox.showerror(title, 'The +Drive image could not be '
                                 'written safely (%s), so no samples were '
                                 'loaded.' % (emu.save_error or 'the emulator '
                                              'did not stop'), parent=self)
            self._close_soon()
            return
        try:
            samples.write(plan, progress=lambda s: self._say(
                'loading %s onto the +Drive ...' % s.name, AMBER))
        except Exception as exc:                       # noqa: BLE001
            print('[dtpanel] loading samples failed: %s' % exc, flush=True)
            messagebox.showerror(title, 'Loading stopped: %s. %d of %d '
                                 'samples were loaded.'
                                 % (exc, len(plan.written),
                                    len(plan.samples)), parent=self)
        self.samples_added = [name for name, _ino in plan.written]
        print('[dtpanel] loaded %d sample(s) into /%s on %s: %s'
              % (len(plan.written), samples.INCOMING, card,
                 ', '.join(self.samples_added) or '-'), flush=True)
        self._close_soon()

    def _close_soon(self):
        """Close the window once the current event is over, never from
        inside it. LOAD SAMPLES runs from a canvas item's <Button-1>
        binding; destroying the window there frees the canvas while Tk is
        still dispatching that click, and Tk then walks freed memory: Tcl
        panics with 'alloc: invalid block' and the process dies with
        0x80000003 (measured, frozen and from source)."""
        self.after_idle(self.destroy)

    # -------------------------------------------------------------- shutdown
    def _stop_emulator(self, why=None):
        """Stop the emulator thread at a step boundary and wait for its
        flush (and save, with save_on_exit). -> True once it has ended."""
        emu = getattr(self, 'emu', None)
        if emu is None or not emu.is_alive():
            return True
        emu.stop_flag.set()
        emu.pause.clear()
        if why:
            self._say(why, AMBER)
        return self._wait_for_worker(emu)

    def quit_all(self):
        """Stop the emulator thread, then tear the window down.

        Idempotent: it is called both from WM_DELETE_WINDOW and from the
        `finally` around mainloop, and either may run first.
        """
        player = getattr(self, 'player', None)
        if player is not None:
            player.stop()
        emu = getattr(self, 'emu', None)
        self._stop_emulator(
            'saving the session -- this window closes when it is written'
            if getattr(emu, 'save_on_exit', None) else None)
        try:
            self.destroy()
        except tk.TclError:          # already torn down
            pass

    def _say(self, text, fill=None):
        """Put `text` on the status line now, even with no mainloop running."""
        fill = fill or self.DIM_C
        try:
            self.canvas.itemconfigure(self.status, text=text, fill=fill)
            self.update_idletasks()
        except (tk.TclError, AttributeError):
            pass

    def _wait_for_worker(self, emu):
        """Join the emulator thread. -> True once it has ended.

        The old fixed 5 s join gave up on a flush (and now a save) that was
        still running; then interpreter teardown freed Unicorn under the
        thread and the card was left half written. So the timeout applies
        only while the worker is stepping, where it can only mean a thread
        stuck inside Unicorn. Loading (which, with stop_flag set, goes
        straight on to the flush and save) and `finishing` are waited out
        in full: both are bounded work, and abandoning either loses the
        session.
        """
        deadline = time.monotonic() + self.STOP_TIMEOUT
        while emu.is_alive():
            emu.join(0.1)
            if emu.finishing.is_set() or not emu.ready.is_set():
                deadline = time.monotonic() + self.STOP_TIMEOUT
                continue
            if time.monotonic() >= deadline:
                print('[dtpanel] the emulator did not stop within %.0f s; '
                      'leaving it' % self.STOP_TIMEOUT, flush=True)
                return False
        return True

    def exit_code(self):
        """-> main()'s return code: 0 clean, 1 emulator failed, 2 not saved,
        4 (INCOMPATIBLE) the snapshot is from another build, 5 (LOAD_FAILED)
        the snapshot could not be opened, 6 (SAMPLES_ADDED) LOAD SAMPLES
        changed the card."""
        # First: whatever else happened, the card now holds files no
        # snapshot knows about, and only a rebuild can show them.
        if getattr(self, 'samples_added', None):
            return SAMPLES_ADDED
        emu = self.emu
        # Before `error`, which is also set: the launcher offers a rebuild
        # for this one rather than reporting a failure.
        if getattr(emu, 'incompatible', False):
            return INCOMPATIBLE
        # The snapshot itself would not open. Not a missing firmware or device
        # file (config.NotFound, device.DeviceError): another snapshot would
        # fail the same way, so those stay plain failures.
        if (emu.error
                and getattr(emu, 'stats', {}).get('status') == 'failed to load'
                and not str(emu.error).startswith(('DeviceError', 'NotFound'))):
            return LOAD_FAILED
        if emu.error or emu.is_alive():
            return 1
        if emu.save_on_exit and not emu.saved:
            return 2
        return 0

    # --------------------------------------------------------------- failure
    def _failure(self):
        """-> why the emulator is not running, or None while it is healthy."""
        emu = self.emu
        if emu.error:
            return emu.error
        if not emu.is_alive() and not emu.stop_flag.is_set():
            return 'the emulator thread ended unexpectedly; see the log'
        return None

    def _show_failure(self, text):
        """Draw the emulator's failure over the screen and on the status line.

        A window that simply stops -- a black screen and 'AUDIO off' -- is
        what an unrecognised firmware, a snapshot from another build or a
        halt all used to look like. The whole message goes over the screen,
        where there is room for it; the status line gets its first line.
        """
        if text == self._error_shown:
            return
        self._error_shown = text
        loading = self.emu.stats.get('status') == 'failed to load'
        incompatible = getattr(self.emu, 'incompatible', False)
        if incompatible:
            head = 'This snapshot was made by a different build.'
        elif loading:
            head = 'The snapshot could not be opened.'
        else:
            head = 'The emulator stopped.'
        body = text if len(text) <= 1500 else text[:1500] + ' ...'
        c = self.canvas
        c.itemconfigure(self.err_text, text='%s\n\n%s' % (head, body),
                        state='normal')
        c.itemconfigure(self.err_box, state='normal')
        c.tag_raise(self.err_box)
        c.tag_raise(self.err_text)
        if incompatible:
            # Not a crash, so not worded or coloured as one: the message
            # leads with its own verdict ('incompatible snapshot: rebuild
            # needed.').
            c.itemconfigure(self.status, fill=AMBER, text=_first_line(text))
        else:
            c.itemconfigure(self.status, fill=ERR,
                            text='EMULATOR STOPPED  ' + _first_line(text))

    # ------------------------------------------------------------------ loop
    def tick(self):
        # The reschedule is in `finally` on purpose. An exception anywhere in
        # here -- a bad bind, a half-built control surface -- otherwise skips
        # the `after` and silently kills the refresh loop for good, leaving a
        # window that looks alive but never updates again.
        try:
            self._tick()
        except Exception as exc:                       # noqa: BLE001
            import traceback
            traceback.print_exc()
            self.canvas.itemconfigure(self.status,
                                      text='tick error: %s' % exc)
        finally:
            self.after(40, self.tick)

    def _names_ready(self):
        """-> True once the controls can be named: the firmware's own table
        has been read, or -- for a product whose image has no static table,
        such as the Digitone -- the device file's measured labels are in
        and the emulator is up."""
        emu = self.emu
        if getattr(emu, 'button_names', None):
            return True
        labels = getattr(getattr(emu, 'device', None), 'labels', None)
        return bool(labels) and emu.ready.is_set()

    def _tick(self):
        emu = self.emu
        if not self._named and self._names_ready():
            # MEASURED names win over the firmware's own table, and must
            # DISPLACE it: this layout places a button by its label, and the
            # panel-test table calls code 25 "PLAY" while the code that
            # actually starts the transport is 10. Letting both claim the
            # label would leave whichever lost sending a trig from the PLAY
            # button, which is the bug this fixes.
            measured = dict(getattr(getattr(emu, 'device', None),
                                    'labels', None) or {})
            taken = set(measured.values())
            names = dict(measured)
            for code, name in (emu.button_names or {}).items():
                if code in names or name in taken:
                    continue
                names[code] = name
            self.codes = {n: c for c, n in names.items()}
            self.enc_codes = {n: c for c, n in
                              (getattr(emu, 'encoder_names', None)
                               or {}).items()}
            # Set before building, not after: if a bind fails the surface is
            # drawn once and imperfect, rather than retried every 40ms for
            # the life of the window.
            self._named = True
            self._build_controls()
        if self._named:
            self._draw_leds()
        self._draw_audio_status()
        fb = getattr(emu, 'fb', None)
        if fb:
            self.draw_screen(fb)
        failure = self._failure()
        if failure:
            self._show_failure(failure)
            return
        held = ', '.join(sorted(self.codes and
                                [n for n, c in self.codes.items()
                                 if c in self.held] or [])) or '-'
        text = 'held: %s      (shift-click latches, Esc clears)' % held
        if emu.device_error:
            text += '      no controls: ' + _first_line(emu.device_error, 90)
        self._set_text(self.status, text, fill=self.DIM_C)


def _rejections(plan, limit=12):
    lines = ['%s: %s' % (os.path.basename(path), why)
             for path, why in plan.rejected[:limit]]
    if len(plan.rejected) > limit:
        lines.append('... and %d more' % (len(plan.rejected) - limit))
    return '\n'.join(lines)


def load_question(plan, app, limit=12):
    """-> LOAD SAMPLES' confirmation text for `plan` (emu.samples.Plan)."""
    n = len(plan.samples)
    lines = ['Load %d sample%s into /incoming on the +Drive?'
             % (n, '' if n == 1 else 's'), '']
    for s in plan.samples[:limit]:
        lines.append('    %s%s  (%.2f s, %d Hz)'
                     % (s.name, '  [renamed: that name is taken]'
                        if s.renamed else '', s.seconds, s.rate))
    if n > limit:
        lines.append('    ... and %d more' % (n - limit))
    if plan.rejected:
        lines += ['', 'Left out:', _rejections(plan, limit)]
    lines += ['', 'The Digitakt only sees new samples after a restart, so '
              'this session is saved and closed first.']
    if app:
        lines.append('emutron then rebuilds it with the samples on the '
                     '+Drive and opens it again, in about 15 seconds.')
    else:
        lines.append('The window closes; rebuild the snapshots to see the '
                     'samples.')
    lines.append('Changes to the project that are not saved on the Digitakt '
                 'may be lost.')
    return '\n'.join(lines)


class _Stop(Exception):
    """argparse asked to exit; main() returns `code` instead."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class _Parser(argparse.ArgumentParser):
    # argparse exits the process on --help and on a bad argument. main() is
    # also called in-process, by the portable app's worker, which needs a
    # return code rather than a SystemExit; and a windowed build has no
    # stderr for the usage text, so it goes to stdout (the worker's log).
    def exit(self, status=0, message=None):
        if message:
            print(message, end='', flush=True)
        raise _Stop(status)

    def error(self, message):
        self.print_usage(sys.stdout)
        self.exit(USAGE_ERROR, '%s: error: %s\n' % (self.prog, message))


def parse_args(argv, prog='python -m emu.dtpanel',
               description='The Digitakt mk1 front panel.'):
    """-> Namespace(snapshot, syx, save_on_exit, audio, app). Raises
    _Stop."""
    ap = _Parser(prog=prog, description=description)
    ap.add_argument('snapshot', nargs='?',
                    help='the snapshot to open (default: the firmware\'s own, '
                         'from emu.run.paths_for)')
    # The old form, `dtpanel SNAP SYX`, still works.
    ap.add_argument('legacy_syx', nargs='?', help=argparse.SUPPRESS)
    ap.add_argument('--syx', help='the firmware .syx (default: DT2_SYX, or '
                                  'the only .syx in the working directory)')
    ap.add_argument('--save-on-exit', metavar='PATH',
                    help='on a clean close, save the session here (written '
                         'to PATH.tmp, then renamed over PATH)')
    # --no-audio: skip the audio model, for speed or for a snapshot whose
    # audio DMA is not set up (the window says so either way).
    ap.add_argument('--no-audio', dest='audio', action='store_false',
                    help='skip the audio model')
    ap.add_argument('--app', action='store_true',
                    help='run by the portable app, which rebuilds and '
                         'reopens after LOAD SAMPLES')
    args = ap.parse_args(argv)
    if args.legacy_syx:
        if args.syx and args.syx != args.legacy_syx:
            ap.error('two firmware files given: %s and %s'
                     % (args.legacy_syx, args.syx))
        args.syx = args.syx or args.legacy_syx
    del args.legacy_syx
    return args


def main(argv):
    """Run the panel until its window closes. -> the process exit code.

    0 on a clean close -- with --save-on-exit, only once the session is
    written; 1 if the emulator failed while running (its `error`: the run
    halted or crashed); 2 if the session could not be saved; 4
    (INCOMPATIBLE) if the snapshot was made by a different build -- rebuild
    needed; 5 (LOAD_FAILED) if the snapshot, the firmware or the device
    files could not be opened; 6 (SAMPLES_ADDED) if LOAD SAMPLES put samples
    on the card -- rebuild to see them; 64 (USAGE_ERROR) for arguments it
    cannot parse.
    """
    return run(argv, _digitakt_window())


def _digitakt_window():
    """-> the Digitakt mk1's window class: DigitaktPanel's machinery with the
    hardware's layout and black case (emu/dt1panel.py). Imported here, not at
    the top: dt1panel builds on this module."""
    from emu import dt1panel
    return dt1panel.DigitaktMk1Panel


def run(argv, panel_cls, prog='python -m emu.dtpanel',
        description='The Digitakt mk1 front panel.'):
    """main() for any product's window class (emu/dnpanel.py passes the
    Digitone's). Same arguments and return codes."""
    try:
        args = parse_args(argv, prog, description)
    except _Stop as stop:
        return stop.code
    # The panel is for using the instrument, so its +Drive persists: whatever
    # the firmware writes to the card lands in plusdrive.img in the working
    # directory -- unless DT2_PLUSDRIVE is set, which always wins (even set
    # empty: an in-memory card).
    if 'DT2_PLUSDRIVE' not in os.environ:
        os.environ['DT2_PLUSDRIVE'] = 'plusdrive.img'
    snap = args.snapshot
    if not snap:
        # Only the tested build keeps the historic top-level snapshot path;
        # every other firmware gets its own directory, so ask run.paths_for
        # rather than assuming the flat name and failing on a product whose
        # snapshots are one level down.
        try:
            from emu import run as _run
            snap, _prefix = _run.paths_for(config.firmware(args.syx))
        except SystemExit as exc:    # config.NotFound: no window to show it
            print('[dtpanel] %s' % exc, flush=True)
            return 1
    app = panel_cls(snap, syx=args.syx, audio=args.audio,
                    save_on_exit=args.save_on_exit, app=args.app)
    # The Tk thread draws holding the GIL: kept off the efficiency cores too,
    # or the emulator thread waits on it under load.
    macactivity.interactive_thread()
    try:
        app.mainloop()
    finally:
        # Ctrl-C, the X server going away, or an exception out of mainloop
        # all bypass WM_DELETE_WINDOW and would leave the worker inside
        # Unicorn while the interpreter frees it.
        app.quit_all()
    code = app.exit_code()
    if code == SAMPLES_ADDED and not args.app:
        print('[dtpanel] the snapshots predate the new samples: rebuild them '
              'from the cold boot to see them on the %s'
              % getattr(panel_cls, 'PRODUCT', 'Digitakt'), flush=True)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
