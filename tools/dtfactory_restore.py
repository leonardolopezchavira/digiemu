#!/usr/bin/env python3
"""Turn recordings of the Digitakt's factory samples back into the samples.

The Digitakt mk1 does not send its factory samples over USB, but it plays
them, and tools/dtfactory_record.py records track 1's own Overbridge
channel. Playback changes a sample in four ways, even with neutral
settings. This tool undoes them:

- Filter. The path from sample to output is a short linear filter: the
  treble rises by up to 2 dB near 10 kHz and falls above 15 kHz, and very
  low frequencies are cut. The tool applies the exact inverse.
- Level. The output is quieter than the sample. The filter's coefficients
  hold the level of the emulator's main output, which is upside down. The
  track channel over Overbridge is a fixed fraction of that, and the right
  way up (TRACK_TO_MAIN is negative).
- Start. The voice starts from silence, so the first 5 frames come out
  weaker than the rest. They have their own measured responses
  (START_V), and the first frames are solved as a set of equations.
- Slow offset. A tiny constant offset in a recording turns into a slow
  drift when the low cut is undone. The samples are whole 16-bit numbers,
  so the drift is seen as a slow error against the nearest whole number,
  and taken out.

The result is rounded to whole 16-bit values.

How it was measured (17 Dec 2026): white noise and single clicks were put
in a test factory area, played in the emulator (OS 1.53) on track 1 with
the recorder's neutral settings (filter type 0, volume and velocity 127),
and captured at 24 bits. The filter was fitted to one noise sample and
checked on another, which came back exactly except at its very start and
end. TRACK_TO_MAIN comes from a real Digitakt's Overbridge recordings: at
this value the restored samples land on whole numbers, and with this sign
their files have the hashes that the OS stores.

What stays uncertain: playback fades out over about the last 140 frames, so
a sample that still sounds there ends a little early. The first two or
three frames are almost silent in the output, so they are estimates, and
the next 10-20 can be some steps off (up to 40 in loud tests). A restored
sample is a very close copy, not a proven exact one. The "uncertain" count
is the number of values further than 0.25 from a whole number; it does not
catch every wrong value among the first frames. Samples under 400 frames
(such as single cycles) are skipped: they are over before the start and
the fade are. --loop has none of these limits: use it if you can.

--loop reads takes from "dtfactory_record.py --loop", where the sample
plays as a loop. The loop repeats with exactly the sample's length and
nothing is added at the loop point, so after the start the output is
periodic. Each harmonic is then corrected on its own, with no start or fade
in the way. The loop does not show where the sample begins or its constant
offset (the path passes no DC); both are read from the attack of the same
take. The attack must start from silence, so a take where another sound was
still playing is refused. On 17 Dec 2026 this gave exact copies of ten
factory samples from a real Digitakt.

Each restored sample is checked with the hash in the listing, which is the
OS's own hash of the whole sample file. "EXACT" means that it matches.

Use it only on recordings made with the recorder's neutral settings and
filter type 0.

    python dtfactory_restore.py --in recordings/ --out restored/ \\
        --list factory-list.json

Then build the area with --gain 1:

    python -m emu.dtfactory build ... --samples restored/ --gain 1

For --loop, add it to both the recorder and this tool.

Needs numpy.
"""
import argparse
import json
import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from emu import ekfsformat as ek  # noqa: E402

RATE = 48000

# Kick 1 (track 1's Overbridge channel) / the emulator's main output.
TRACK_TO_MAIN = -0.3386034

# The path, sample to main output: y = B(x) with the recursive part A.
# B[0] looks AHEAD frames ahead in the sample.
AHEAD = 8
B = [
    2.1407485945214877e-09, -1.0500909177079213e-10, -0.0001077554033982806,
    -0.00012537943981113283, 0.0031648044845068632, -0.009008557831275956,
    0.08634524320039631, -0.12349618016066266, -0.5920355130606761,
    0.1464948464386533, 0.5085932757174907, 0.02689272525645208,
    -0.04627103901130288, -0.0017365650883543378, 0.0013352799841376908,
    6.248860594514133e-05, -0.00010697248348964694, -7.320444673751841e-06,
    6.76295797458586e-06, 3.180121985544519e-07, -5.140888892704037e-07,
    -3.033616675542045e-08, 3.6618302901504036e-08, -7.317422186415094e-10,
    -3.496472654821236e-09,
]
A = [
    1.0, -0.28360457834816843, -0.7152727557173969,
]

# The first 5 sample frames: each row is one frame's effect on v (the output
# after removing A), at output frames -1, 0, 1, ...
START_V = [
    [
        -9.632110595703125e-05, 0.00034274488679234027,
        -0.0009804340991603848, 0.03777968553939238, -0.0041510359938565,
        -0.03104422054547142, -0.0019829981384574973, 0.00012238560942567618,
        4.7653677015219316e-05, -3.03803492794851e-05,
        -8.423633468304854e-06, 1.0486464824537999e-06,
        3.3613617987478185e-07, -8.571808320174327e-08,
        -6.48741939850416e-08, 1.943570488220864e-08, -7.120260168687497e-08,
        3.330370590538627e-08, -2.940928192474079e-09,
    ],
    [
        -0.0005280960820522934, 0.0017841312007200554, -0.005035823760032397,
        -0.011877058027771555, 0.07702133503664342, -0.01831709483451372,
        -0.04192292995409323, -0.0013112393783466835, 0.00038284105438987897,
        -0.00011839822990395311, -7.622802407479881e-05,
        -3.2986643511067823e-06, 2.6646798323323425e-06,
        -4.954495942620894e-07, -3.255001388143908e-07,
        -6.220877478402796e-09, -2.0543290737962388e-08,
        -3.5517548503980834e-08, 9.395290653589183e-08,
        1.1083490904720955e-07,
    ],
    [
        0.0023353110529574722, -0.008844113911213057, 0.02557000307168625,
        -0.400813316843388, -0.059213221408386044, 0.4574324714447372,
        0.029791034237716146, -0.04489323628870236, -0.0024632037112129017,
        0.0011170758471075494, 8.454469966694134e-05, -9.871855380887834e-05,
        -1.0473382978439319e-05, 5.74917878359664e-06,
        3.8929698884231784e-07, -4.522705458324429e-07,
        -2.610557925148034e-08, 1.803952354552732e-07, 4.412886843289422e-08,
        -9.777063702577377e-08, -3.98267318870956e-08,
    ],
    [
        0.0024495135523471207, -0.006387173878499352, 0.01610461118485071,
        -0.13394658686966818, -0.5231231065002201, 0.15684537673161802,
        0.5078926419455352, 0.02667526241978304, -0.046101658401645755,
        -0.001693332349472827, 0.0013300952392085608, 6.110814053295055e-05,
        -0.00010626533673335856, -7.031552106392079e-06,
        6.8396499386651904e-06, 1.4150930288680825e-07,
        -5.141406288773197e-07, 4.140099949001032e-08, 9.05258499617808e-08,
        3.890207566838329e-08, -9.123460578219864e-08, 2.658542192814084e-10,
    ],
    [
        -0.0005090225957241684, 0.004262328211173314, -0.011572672475125596,
        0.07969872118204664, -0.11717888213304763, -0.5898157065724529,
        0.14635780759120604, 0.5085402117112474, 0.026926455301997027,
        -0.04626179614713751, -0.0017374605358422652, 0.0013349741779539468,
        6.274238598340384e-05, -0.00010696130513703503,
        -7.35496385089341e-06, 6.868475608505639e-06, 2.3798145486566592e-07,
        -5.043795934919684e-07, 4.1281438085396735e-08,
        2.7178061781348364e-08, -6.882157018047157e-08,
        -1.0302824290865827e-08, 8.205933797045392e-08,
    ],
]

FIRST = 170            # frames solved with the start equations
EXTRA = 90             # more equations than unknowns, to find frame 0
FADE = 140             # frames at the end where playback fades out
UNSURE = 0.25          # distance to a whole number that counts as uncertain
PAD = 4096             # silence added before a recording
# What is plausible, in 16-bit steps. It only matters for the first frames,
# which the recording hardly shows.
NOISE = 0.05           # error of a recorded frame
LOUD = 8000.0          # a sample value
CUT = 10.0             # an output frame the recorder cut off as silence
SHIFTS = range(-4, 5)  # where frame 0 can be, against the recording's start
# Shorter samples are only start and fade: nothing clean to solve them from.
SHORTEST = FIRST + EXTRA + FADE
SETTLED = 1000         # --loop: frames to leave out before the steady part
ATTACK = 40            # --loop: frames that show the start and the offset
MISFIT = 2.0           # --loop: largest error of the attack, in 16-bit steps


def read_wav(path):
    """-> mono float64 samples of a 48 kHz, 32-bit float WAV."""
    with open(path, 'rb') as f:
        d = f.read()
    if d[:4] != b'RIFF' or d[8:12] != b'WAVE':
        raise ValueError('not a WAV file')
    pos, fmt, data = 12, None, None
    while pos + 8 <= len(d):
        size = struct.unpack_from('<I', d, pos + 4)[0]
        if d[pos:pos + 4] == b'fmt ':
            fmt = struct.unpack_from('<HHI', d, pos + 8) + \
                struct.unpack_from('<H', d, pos + 22)
        elif d[pos:pos + 4] == b'data':
            data = d[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
    if fmt != (3, 1, RATE, 32) or data is None:
        raise ValueError('expected mono 32-bit float at %d Hz, got %r'
                         % (RATE, fmt))
    return np.frombuffer(data, dtype='<f4').astype(np.float64)


def write_wav(path, values):
    data = np.asarray(values, dtype='<i2').tobytes()
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'wb') as f:
        f.write(b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVEfmt '
                + struct.pack('<IHHIIHH', 16, 1, 1, RATE, RATE * 2, 2, 16)
                + b'data' + struct.pack('<I', len(data)) + data)


def file_hash(values):
    """The OS's hash (bit 0 set) of the sample file with these values."""
    data = np.asarray(values, dtype='>i2').tobytes()
    head = bytearray(ek.SAMPLE_HEADER)
    struct.pack_into('>II', head, 0x04, len(data), RATE)
    head[0x14] = ek.SAMPLE_BYTE_14
    return ek.ekfs_hash(bytes(head) + data + bytes(ek.SAMPLE_TRAILER),
                        ek.SAMPLE_HASH_SEED) | 1


def remove_poles(y):
    """Undo the recursive part: v[n] = sum A[k] * y[n - k]."""
    return np.convolve(y, A)[:len(y)]


def invert(v):
    """Undo the rest of the filter, for a v that starts in PAD silence."""
    size = 1 << int(np.ceil(np.log2(len(v) + 2 * PAD)))
    w = np.exp(-2j * np.pi * np.arange(size // 2 + 1) / size)
    h = sum(c * w ** (k - AHEAD) for k, c in enumerate(B))
    spec = np.fft.rfft(v, size)
    spec[1:] /= h[1:]          # h[0] is 0: the path passes no DC
    spec[0] = 0
    x = np.fft.irfft(spec, size)[:len(v)]
    # What the lost DC leaves is a straight line; the silence shows it.
    n = np.arange(len(v))
    quiet = slice(PAD // 8, PAD - PAD // 8)
    return x - np.polyval(np.polyfit(n[quiet], x[quiet], 1), n)


def remove_drift(x, block=256):
    """Take out a slow error against whole numbers, block by block."""
    marks, values, level, slope = [0], [0.0], 0.0, 0.0
    for i in range(FIRST, len(x), block):
        part = x[i:i + block] - (level + slope)
        step = float(np.median(part - np.round(part)))
        new = level + slope + step
        slope = 0.8 * slope + 0.2 * (new - level)
        level = new
        marks.append(i + len(part) / 2.0)
        values.append(level)
    return x - np.interp(np.arange(len(x)), marks, values)


def start_matrix():
    """Rows: v at frames -1 ..; columns: sample frames 0 .."""
    rows = np.arange(-1, FIRST + EXTRA)
    m = np.zeros((len(rows), FIRST + EXTRA + len(B)))
    for i, r in enumerate(rows):
        for k in range(m.shape[1]):
            if k < len(START_V):
                if r + 1 < len(START_V[k]):
                    m[i, k] = START_V[k][r + 1]
            elif 0 <= r - k + AHEAD < len(B):
                m[i, k] = B[r - k + AHEAD]
    return m


def restore(rec, frames, matrix=None):
    """A recording cut at its onset -> (whole numbers as int64 before
    clipping, distance of each value to its whole number, score, position)."""
    if matrix is None:
        matrix = start_matrix()
    y = np.concatenate([np.zeros(PAD), rec, np.zeros(64)]) \
        * (32768.0 / TRACK_TO_MAIN)
    count = min(FIRST, frames)
    best = None
    for shift in SHIFTS:
        zero = PAD + shift                     # index of sample frame 0
        # The recorder cut off the first, nearly silent output frames
        # (-1 ..). They are solved together with the sample.
        lost = max(0, 1 - shift)
        early = np.zeros(lost)
        for _ in range(2):
            yy = y.copy()
            yy[zero - 1:zero - 1 + lost] = early
            x = invert(remove_poles(yy))[zero:zero + frames]
            x = remove_drift(np.concatenate([x, np.zeros(frames - len(x))]))
            whole = np.round(x)
            later = np.zeros(matrix.shape[1])
            size = min(frames, len(later))
            later[:size] = whole[:size]
            later[:count] = 0
            target = remove_poles(y)[zero - 1:zero - 1 + len(matrix)]
            m = matrix[:len(target)]
            target = target - m @ later
            gone = np.zeros((len(target), lost))
            for i in range(lost):
                gone[i:i + len(A), i] = -np.array(A)
            system = np.hstack([m[:, :count], gone]) / NOISE
            prior = np.diag(np.r_[np.full(count, 1 / LOUD),
                                  np.full(lost, 1 / CUT)])
            s = np.linalg.lstsq(
                np.vstack([system, prior]),
                np.r_[target / NOISE, np.zeros(count + lost)],
                rcond=None)[0]
            x[:count] = s[:count]
            whole[:count] = np.round(s[:count])
            early = s[count:]
        # The right position gives whole numbers and plausible values.
        fit = system @ s - target / NOISE
        off = np.abs(x - whole)
        score = (np.sum(fit ** 2) + np.sum((prior @ s) ** 2)
                 + np.sum((off[5:count] / NOISE) ** 2))
        if best is None or score < best[2]:
            best = (whole.astype(np.int64), off, score, shift)
    return best


def restore_loop(rec, frames, matrix=None):
    """A looped take cut at its onset -> the same as restore()."""
    if matrix is None:
        matrix = start_matrix()
    v = remove_poles(rec * (32768.0 / TRACK_TO_MAIN))
    count = (len(v) - SETTLED) // frames
    if count < 1:
        raise ValueError('take too short for --loop')
    cycle = v[SETTLED:SETTLED + count * frames]
    cycle = np.roll(cycle.reshape(count, frames).mean(0), SETTLED % frames)
    w = np.exp(-2j * np.pi * np.arange(frames // 2 + 1) / frames)
    spec = np.fft.rfft(cycle)
    spec[1:] /= sum(c * w ** (k - AHEAD) for k, c in enumerate(B))[1:]
    spec[0] = 0
    x = np.fft.irfft(spec, frames)
    # All values are whole numbers plus one common offset ...
    part = x[:1024]
    x -= np.angle(np.mean(np.exp(2j * np.pi * part))) / (2 * np.pi)
    # ... and in long samples a slow drift. Two passes: the first finds it.
    if frames > 2048:
        x = remove_drift(np.concatenate([x, x]))[frames:]
    best = None
    for shift in SHIFTS:
        turned = np.roll(x, -shift)            # if frame 0 is at `shift`
        # The first two values of v lack the frames the recorder cut off.
        rows = np.arange(max(-1, 2 - shift), ATTACK)
        m = matrix[rows + 1]
        loop = turned[np.arange(m.shape[1]) % frames]
        diff = v[rows + shift] - m @ loop
        step = m.sum(1)
        offset = float(np.round(diff @ step / (step @ step)))
        error = diff - offset * step
        # What was cut off must have been nearly silent.
        m = matrix[:max(0, 1 - shift)]
        early = m @ (turned[np.arange(m.shape[1]) % frames] + offset)
        for i in range(len(early)):
            for k in range(1, min(i + 1, len(A))):
                early[i] -= A[k] * early[i - k]
        loud = np.maximum(0, np.abs(early) - CUT)
        score = float(np.mean(error ** 2) + np.sum(loud ** 2))
        if best is None or score < best[2]:
            whole = np.round(turned)
            best = ((whole + offset).astype(np.int64),
                    np.abs(turned - whole), score, shift)
    if best[2] ** 0.5 > MISFIT:
        raise ValueError('the attack does not fit the loop (error %.0f): was '
                         'another sound still playing?' % best[2] ** 0.5)
    return best


def main(argv=None):
    ap = argparse.ArgumentParser(
        description='Undo the Digitakt playback path in recordings made '
                    'with dtfactory_record.py.')
    ap.add_argument('--in', dest='src', required=True, metavar='DIR',
                    help='recordings from dtfactory_record.py')
    ap.add_argument('--out', required=True, metavar='DIR')
    ap.add_argument('--list', required=True, help='factory-list.json')
    ap.add_argument('--loop', action='store_true',
                    help='the recordings were made with the recorder\'s '
                         '--loop (single-cycle samples)')
    a = ap.parse_args(argv)
    if os.path.realpath(a.src) == os.path.realpath(a.out):
        ap.error('--in and --out must be different folders')
    with open(a.list) as f:
        rows = json.load(f)['files']
    listing = {r['path']: r['size'] for r in rows}
    hashes = {r['path']: int(r['hash'], 16) | 1 for r in rows}
    found = []
    for folder, _dirs, names in os.walk(a.src):
        for name in names:
            if name.lower().endswith('.wav'):
                full = os.path.join(folder, name)
                found.append(os.path.relpath(full, a.src))
    if not found:
        print('no WAV files in %s' % a.src)
        return 1
    matrix = start_matrix()
    failed = exact = 0
    for rel in sorted(found):
        path = '/factory/' + os.path.splitext(rel)[0].replace(os.sep, '/')
        if path not in listing:
            print('%-44s not in the listing, skipped' % rel)
            failed += 1
            continue
        frames = (listing[path] - 64) // 2
        if frames < SHORTEST and not a.loop:
            print('%-44s %7d frames, too short without --loop, skipped'
                  % (rel, frames))
            failed += 1
            continue
        try:
            rec = read_wav(os.path.join(a.src, rel))
            if a.loop:
                result = restore_loop(rec, frames, matrix)
            else:
                result = restore(rec[:frames], frames, matrix)
        except ValueError as exc:
            print('%-44s %s, skipped' % (rel, exc))
            failed += 1
            continue
        whole, off, score, shift = result
        clipped = int(np.sum((whole > 32767) | (whole < -32768)))
        out = np.clip(whole, -32768, 32767)
        write_wav(os.path.join(a.out, rel), out)
        match = file_hash(out) == hashes[path]
        exact += match
        first = min(FIRST, frames)
        print('%-44s %7d frames, peak %5d, clipped %d, uncertain %d '
              '(%d in the first %d), starts at %+d'
              % (rel, frames, np.max(np.abs(out)), clipped,
                 np.sum(off > UNSURE), np.sum(off[:first] > UNSURE), first,
                 shift)
              + (', attack error %.2f' % score ** 0.5 if a.loop else '')
              + (', EXACT' if match else ', hash differs'))
    print('%d restored (%d exact), %d skipped'
          % (len(found) - failed, exact, failed))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
