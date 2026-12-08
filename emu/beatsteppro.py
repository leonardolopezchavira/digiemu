"""A ready-made Arturia BeatStep Pro layout for the Model:Cycles and the
Model:Samples windows.

The BeatStep Pro, in its Control Mode (the CNTRL button), is laid out like
the Models' panel:

- its 16 encoders are the 16 knobs: the top row PITCH, DECAY, COLOR, SHAPE,
  SWEEP, CONTOUR, DELAY SEND, REVERB SEND; the bottom row LFO SPEED,
  VOL+DIST, SWING, CHANCE, then LEVEL/DATA, VOLUME, REVERB SIZE and
  DELAY TIME (the column right of the knobs, top to bottom);
- its 16 step buttons are the 16 trig keys;
- its bottom row of pads is TRACK, T1..T6 and PAGE;
- its top row of pads is FUNCTION, PATTERN, DATA PUSH (pressing the
  LEVEL/DATA knob), BACK, MACHINE, PUNCH, GATE and LFO (RETRIG, SETTINGS
  and TEMPO stay on the window);
- its STOP, PLAY and RECORD are the Models' STOP, PLAY and RECORD.

(On the Model:Samples the same places are its own knobs and keys: COLOR is
SMPL START, MACHINE is WAVE and so on.)

Two halves make that work. `write_preset` writes a project file for
Arturia's MIDI Control Center (MCC), made from MCC's own factory project,
that sets the encoders, step buttons and pads to send on MIDI channel 16:
encoders CC 20..35 in "Relative #1", step buttons notes 60..75 and pads
notes 36..51, each held for as long as it is pressed. `bindings` is the
emu/controller.py side: what each of those messages plays on the panel.

The transport buttons are not in an MCC project but in the BeatStep Pro's
global settings; on their factory settings ("Both") they send a CC on
channel 1 -- STOP 51, RECORD 50, PLAY 54 -- as well as MMC, and the CCs are
what is bound here, each as a tap (a press and a release at once).

    uv run python -m emu.beatsteppro --preset OUT.beatsteppro [--factory F]

writes the MCC project. F is MCC's factory project, found in MCC's folder
on a Mac when not given.
"""
import glob
import json
import os
import re

from emu import controller
from emu.controller import CC, ENCODER, KEY, NOTE, PAD, Binding

CHANNEL = 16                   # the BeatStep Pro's controls send on this
KNOB_CC = 20                   # encoder n (1..16) sends CC KNOB_CC + n - 1
STEP_NOTE = 60                 # step button n sends note STEP_NOTE + n - 1
PAD_NOTE = 36                  # pad n (1..8 bottom, 9..16 top) PAD_NOTE + n-1
TRANSPORT_CHANNEL = 1          # the factory transport CCs' channel
TRANSPORT_CC = {51: 11, 54: 10, 50: 9}   # CC -> key code: STOP, PLAY, RECORD

# Places on the Models' panel: (kind, code), as devices/model-cycles.toml
# and model-samples.toml number them (the two panels share the codes).
KNOBS = (                      # encoders 1..16
    (ENCODER, 13), (ENCODER, 1), (ENCODER, 2), (ENCODER, 3),    # PITCH ..
    (ENCODER, 14), (ENCODER, 5), (ENCODER, 6), (ENCODER, 7),    # SWEEP ..
    (ENCODER, 15), (ENCODER, 9), (ENCODER, 10), (ENCODER, 11),  # LFO SPEED
    (ENCODER, 4), (ENCODER, 16), (ENCODER, 8), (ENCODER, 12))   # LEVEL ..
STEPS = tuple((KEY, 16 + i) for i in range(16))                # trigs 1..16
PADS = (                       # pads 1..8 (bottom row), 9..16 (top row)
    (KEY, 2), (PAD, 33), (PAD, 34), (PAD, 35), (PAD, 36), (PAD, 37),
    (PAD, 38), (KEY, 15),                  # TRACK, T1..T6, PAGE
    (KEY, 1), (KEY, 3), (KEY, 32), (KEY, 12),  # FUNCTION PATTERN DATA PUSH BACK
    (KEY, 5), (KEY, 6), (KEY, 7), (KEY, 8))    # MACHINE PUNCH GATE LFO


def bindings(controls):
    """-> the layout's controller bindings for a panel whose controls are
    `controls` ({name: (kind, code)}, controller.panel_controls), by the
    names that panel gives each place. Places the panel lacks are left out.
    """
    by_place = {place: name for name, place in controls.items()}
    out = []

    def add(source, channel, number, place, **kw):
        name = by_place.get(place)
        if name is not None:
            out.append(Binding(source, channel, number, name, **kw))

    for i, place in enumerate(KNOBS):
        add(CC, CHANNEL, KNOB_CC + i, place, mode='auto')
    for i, place in enumerate(STEPS):
        add(NOTE, CHANNEL, STEP_NOTE + i, place)
    for i, place in enumerate(PADS):
        add(NOTE, CHANNEL, PAD_NOTE + i, place)
    for number, code in TRANSPORT_CC.items():
        add(CC, TRANSPORT_CHANNEL, number, (KEY, code), tap=True)
    return out


def apply(ctl, device):
    """Replace `ctl`'s bindings with the layout, for `device`'s panel.
    -> how many bindings it made."""
    made = bindings(controller.panel_controls(device))
    ctl.replace_all(made)
    return len(made)


# -- the MCC project -----------------------------------------------------------
# An MCC .beatsteppro project is JSON with an "<item>_<parameter>" key per
# setting (MCC's BeatStepPro.json describes them). Items: encoders 32..47,
# step buttons 48..63, pads 112..127. Parameters: 1 mode (encoder 1 = CC;
# button 9 = note), 2 channel (0..15), 3 CC or note number, 4 and 5 the
# range (a note's off and on velocity for a step button), 6 the option
# (encoder: 0 absolute, 1..3 Relative #1..#3; button: 1 gate, held while
# pressed), 7 the encoder's acceleration (0 slow), 8 the ports (3: USB and
# MIDI).
KNOB_ITEM, STEP_ITEM, PAD_ITEM = 32, 48, 112
RELATIVE_1 = 1
MODE_CC, MODE_NOTE, GATE = 1, 9, 1
STEP_VELOCITY = 100

_FACTORY = '**/BeatStepPro/Factory/Default.beatsteppro'
FACTORY_GLOBS = (
    '/Library/Arturia/MIDI Control Center/' + _FACTORY,
    os.path.expanduser('~/Library/Arturia/MIDI Control Center/') + _FACTORY,
    '/Applications/Arturia/MIDI Control Center.app/' + _FACTORY,
)


def preset_settings():
    """-> {"<item>_<parameter>": value} the layout sets."""
    out = {}
    ch = CHANNEL - 1
    for i in range(16):
        k = KNOB_ITEM + i
        out.update({'%d_1' % k: MODE_CC, '%d_2' % k: ch,
                    '%d_3' % k: KNOB_CC + i, '%d_4' % k: 0, '%d_5' % k: 127,
                    '%d_6' % k: RELATIVE_1, '%d_7' % k: 0, '%d_8' % k: 3})
        s = STEP_ITEM + i
        out.update({'%d_1' % s: MODE_NOTE, '%d_2' % s: ch,
                    '%d_3' % s: STEP_NOTE + i, '%d_4' % s: 0,
                    '%d_5' % s: STEP_VELOCITY, '%d_6' % s: GATE,
                    '%d_8' % s: 3})
        p = PAD_ITEM + i
        out.update({'%d_1' % p: MODE_NOTE, '%d_2' % p: ch,
                    '%d_3' % p: PAD_NOTE + i, '%d_4' % p: 0, '%d_5' % p: 127,
                    '%d_6' % p: GATE, '%d_8' % p: 3})
    return out


def load_project(text):
    """-> an MCC project's settings, in file order. MCC writes a comma
    after the last entry, which plain JSON refuses."""
    return json.loads(re.sub(r',(\s*[}\]])', r'\1', text))


def make_preset(factory_text):
    """-> the text of an MCC project: `factory_text`'s, with the layout's
    controls set."""
    project = load_project(factory_text)
    if project.get('device') != 'BeatStepPro':
        raise ValueError('not a BeatStep Pro project (device %r)'
                         % (project.get('device'),))
    project.update(preset_settings())
    return json.dumps(project, indent='\t') + '\n'


def find_factory():
    """-> MCC's factory BeatStep Pro project on this machine, or None."""
    for pattern in FACTORY_GLOBS:
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return hits[0]
    return None


def write_preset(out, factory=None):
    factory = factory or find_factory()
    if not factory:
        raise OSError('MCC\'s factory BeatStep Pro project was not found; '
                      'give it with --factory')
    with open(factory, encoding='utf-8') as f:
        text = make_preset(f.read())
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text)
    return factory


def main(argv):
    import argparse
    p = argparse.ArgumentParser(prog='python -m emu.beatsteppro')
    p.add_argument('--preset', metavar='OUT', required=True,
                   help='write the MCC project for the layout here')
    p.add_argument('--factory', metavar='F',
                   help='MCC\'s factory BeatStep Pro project to start from')
    args = p.parse_args(argv)
    try:
        used = write_preset(args.preset, args.factory)
    except (OSError, ValueError) as exc:
        print('error: %s' % exc)
        return 1
    print('wrote %s (from %s)' % (args.preset, used))
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(main(sys.argv[1:]))
