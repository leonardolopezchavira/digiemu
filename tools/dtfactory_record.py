#!/usr/bin/env python3
"""Record the samples in a real Digitakt's sample pool over Overbridge.

The Digitakt does not send its factory samples over USB, but it plays
them. This tool plays each pool slot on track 1 with neutral settings and
records the track's own Overbridge channel. emu/dtfactory.py then puts the
recordings in emutron's factory sample area. The recordings are close
copies, not exact ones: the Digitakt's playback changes the samples a
little.

    python tools/dtfactory_record.py --list factory-list.json \\
        --folder "/factory/Drums/Acoustic/Ambient Kit" --first-slot 9 \\
        --out recordings/

Before you start: put the Digitakt in Overbridge mode, connect it by USB
and load the samples of --folder into the pool, in the order the +Drive
browser lists them, from slot --first-slot. The tool sends MIDI to track 1
only (notes and CCs on channel 1). It never saves anything on the
Digitakt: reload the project afterwards without saving.

For each slot the tool records until the sound stops, cuts the recording
at the sample's real length (from the device listing) and writes
<out>/<path without /factory/>.wav (48 kHz, mono, 32-bit float). It
checks each length against the listing, so a wrong order shows at once.

Needs: sounddevice, numpy, python-rtmidi (uv run --with ...).
"""
import argparse
import json
import os
import struct
import sys
import time

RATE = 48000
DEVICE = 'Digitakt'
PORT = 'Elektron Digitakt'
TRACK_CHANNEL = 2          # input index: Main L, Main R, Kick 1, ...

# Track 1 neutral sound: (CC, value). Digitakt mk1 CC map. Play mode (17):
# 0 reverse, 1 reverse loop, 2 forward loop, 3 forward once (measured in
# the emulator, 17 Dec 2026).
NEUTRAL = [
    (16, 64), (17, 3), (18, 0), (20, 0), (21, 127), (22, 0), (23, 127),
    (70, 0), (71, 127), (72, 127), (73, 127), (74, 127), (75, 0), (77, 64),
    (78, 0), (79, 127), (80, 127), (81, 0), (82, 0), (83, 0), (10, 64),
    (7, 127), (109, 64), (95, 127),
]
SLOT_CC = 19


def natural_order(names):
    """The +Drive browser's order (emu/ekfsformat.natcmp)."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import functools
    from emu.ekfsformat import natcmp
    key = functools.cmp_to_key(lambda x, y: natcmp(x.encode('cp1252'),
                                                   y.encode('cp1252')))
    return sorted(names, key=key)


def write_wav(path, samples):
    import numpy as np
    data = np.asarray(samples, dtype='<f4').tobytes()
    head = b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE'
    head += b'fmt ' + struct.pack('<IHHIIHH', 16, 3, 1, RATE, RATE * 4, 4, 32)
    head += b'data' + struct.pack('<I', len(data))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(head + data)


def onset(x, level):
    import numpy as np
    idx = np.flatnonzero(np.abs(x) > level)
    return int(idx[0]) if len(idx) else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--list', required=True, help='factory-list.json')
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--folder',
                   help='factory folder loaded in the pool, e.g. '
                        '"/factory/Toolbox/Noise"')
    g.add_argument('--paths',
                   help='text file: the factory path of each pool slot from '
                        '--first-slot on, one per line')
    ap.add_argument('--first-slot', type=int, required=True,
                    help='pool slot of the folder\'s first sample (1..127)')
    ap.add_argument('--count', type=int, help='only the first N samples')
    ap.add_argument('--out', required=True)
    ap.add_argument('--filter-type', type=int, default=0,
                    help='CC 76 value for track 1 (default 0)')
    ap.add_argument('--loop', action='store_true',
                    help='play each sample looped (CC 17 = 2) and keep a bit '
                         'more than two passes from the onset, at least '
                         '0.8 s, for dtfactory_restore.py --loop')
    ap.add_argument('--onset', type=float, default=1e-4,
                    help='level where a sample starts (default 1e-4)')
    ap.add_argument('--tolerance', type=float, default=0.05,
                    help='allowed length difference (default 5%%)')
    a = ap.parse_args()

    import numpy as np
    import rtmidi
    import sounddevice as sd

    with open(a.list) as f:
        listing = {r['path']: r['size'] for r in json.load(f)['files']}
    if a.paths:
        with open(a.paths) as f:
            full = [ln.strip() for ln in f if ln.strip()]
        folder = os.path.commonpath(full) if len(full) > 1 else \
            os.path.dirname(full[0])
        names = [p[len(folder) + 1:] for p in full]
        missing = [p for p in full if p not in listing]
        if missing:
            raise SystemExit('not in the listing: %s' % missing[:3])
    else:
        folder = a.folder.rstrip('/')
        names = [p[len(folder) + 1:] for p in listing
                 if p.startswith(folder + '/')
                 and '/' not in p[len(folder) + 1:]]
        names = natural_order(names)
    if a.count:
        names = names[:a.count]
    if not names:
        raise SystemExit('no factory samples directly in %s' % folder)
    if a.first_slot + len(names) - 1 > 127:
        raise SystemExit('the folder does not fit in the pool from slot %d'
                         % a.first_slot)

    out = rtmidi.MidiOut()
    ports = [i for i, n in enumerate(out.get_ports()) if PORT in n]
    if not ports:
        raise SystemExit('no MIDI port %r' % PORT)
    out.open_port(ports[0])
    dev = [i for i, d in enumerate(sd.query_devices())
           if DEVICE in d['name'] and d['max_input_channels'] >= 3]
    if not dev:
        raise SystemExit('no Overbridge audio device %r' % DEVICE)
    dev = dev[0]
    chans = sd.query_devices(dev)['max_input_channels']

    def cc(n, v):
        out.send_message([0xB0, n, v])
        time.sleep(0.01)

    # With the neutral decay a looped sample never stops. Decay 0 (CC 80)
    # silences it after the note, so the next take starts from silence.
    loop = {17: 2, 80: 0} if a.loop else {}
    neutral = [(n, loop.get(n, v)) for n, v in NEUTRAL]
    for n, v in neutral + [(76, a.filter_type)]:
        cc(n, v)
    time.sleep(0.6)

    report = []
    k, retry = 0, 0
    while k < len(names):
        name = names[k]
        path = folder + '/' + name
        size = listing[path]
        frames = (size - 64) // 2     # the listing leaves out the trailer
        slot = a.first_slot + k
        cc(SLOT_CC, slot)          # 0 is OFF, 1..127 the pool slots
        time.sleep(1.0 if k == 0 else 0.6)   # 200 ms was not always enough
        # Looped: a bit more than two passes, so one whole pass comes after
        # the start has settled.
        keep = (max(int(0.8 * RATE), int(2.2 * frames) + 5800) if a.loop
                else frames)
        seconds = keep / RATE + 0.2 if a.loop else frames / RATE + 1.5
        rec = sd.rec(int((seconds + 0.5) * RATE), samplerate=RATE,
                     channels=chans, dtype='float32', device=dev)
        time.sleep(0.3)
        out.send_message([0x90, 60, 127])
        time.sleep(seconds)
        out.send_message([0x80, 60, 0])
        sd.wait()
        x = rec[:, TRACK_CHANNEL].astype(np.float64)
        start = onset(x, a.onset)
        row = {'slot': slot, 'path': path, 'frames': frames}
        if start is None:
            row['error'] = 'silent'
            report.append(row)
            print('slot %3d  %-40s SILENT' % (slot, name))
            k += 1
            continue
        # The sound's own length: last point above the level, from onset.
        # Overbridge can drop a 4096-frame block without a warning: a run
        # of exact zeros inside the sound. Take it again then.
        z = (x[start:start + keep] == 0.0).astype(np.int8)
        runs = np.diff(np.concatenate([[0], z, [0]]))
        lens = np.flatnonzero(runs == -1) - np.flatnonzero(runs == 1)
        if len(lens) and lens.max() >= 1024 and retry < 3:
            print('slot %3d  %-40s dropout, taking it again' % (slot, name))
            retry += 1
            continue
        retry = 0
        tail = np.flatnonzero(np.abs(x[start:]) > a.onset)
        heard = int(tail[-1]) + 1 if len(tail) else 0
        row.update(start=start, heard=heard,
                   peak=float(np.max(np.abs(x[start:start + frames]))))
        # Many samples fade to silence before their end, so a short "heard"
        # is normal. A sound that goes on past the length means the slot
        # holds another sample.
        ok = a.loop or heard <= frames * (1 + a.tolerance) + 64
        row['ok'] = bool(ok)
        y = x[start:start + keep]
        y = np.concatenate([y, np.zeros(keep - len(y))])
        rel = path[len('/factory/'):]
        write_wav(os.path.join(a.out, rel + '.wav'), y)
        report.append(row)
        print('slot %3d  %-40s %7d frames, heard %7d, peak %.3f %s'
              % (slot, name, frames, heard, row['peak'],
                 '' if ok else '  <-- length does not fit: check the order'))
        k += 1
    with open(os.path.join(a.out, 'record-%s.json'
                           % folder.strip('/').replace('/', '_')), 'w') as f:
        json.dump({'folder': folder, 'first_slot': a.first_slot,
                   'loop': a.loop,
                   'filter_type': a.filter_type, 'rows': report}, f, indent=1)
    bad = [r for r in report if not r.get('ok')]
    print('%d recorded, %d to check' % (len(report) - len(bad), len(bad)))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
