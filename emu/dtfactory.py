"""The Digitakt's factory sample area: build it, check it, put it on a card.

The Digitakt mk1 keeps its 448 factory samples outside the 1 GB sample
area of the +Drive. The OS holds only the names and a content hash of each
sample (OS 1.53: a table of {u32 hash, char *path} at 0x401f580c). The
audio is in a separate area of the eMMC that a format does not erase:

    sector 0x180000 (byte 0x30000000, 768 MB), up to 128 MB

At start-up the firmware reads the first 16 KB block of this area
(0x400693f4) and checks it:

    +0x00  u32 magic 0x4d61476a ("MaGj")
    +0x04  CRC-32 (zlib), little-endian, of bytes +0x08 .. +length
    +0x08  u16 0x2c
    +0x0a  u16 1 (version)
    +0x0c  u32 length of the header in bytes (from +0x00)
    +0x10  u32 number of entries
    +0x14  entries of 12 bytes: u32 hash, u32 file size, u32 first block

Then (0x4006948c, 0x400693a2) it looks up each name of its table by hash
and makes a file in /factory that is kept in RAM (inode >= 0x01000000).
The file data starts at sector 0x180000 + 32 * block, so block 0 is the
header and the data starts at block 1. Each file starts on a 16 KB block.
A file has the same format as a +Drive sample (emu/ekfsformat.py): a
64-byte header, 16-bit big-endian mono PCM, 16 zero bytes.

The hash in an entry is the table's value (bit 0 clear). The firmware sets
bit 0 itself. The size in an entry is the whole file, trailer included:
16 bytes more than the size the Digitakt lists over USB (factory-list.json),
because the listing leaves out the 16-byte trailer. Projects and sounds find
a sample by its hash and this size, so it must be exact. A factory sample
of listed size S has (S - 64) / 2 frames.

The firmware does not check the audio against the hash at start-up (only
the factory test command #VERIFY_SAMPLES does), so a recording of a
factory sample can stand in for it.

Do not commit an area or the samples in it: they are Elektron's.

    python -m emu.dtfactory build --image MAIN_OS --list factory-list.json \\
        --samples DIR --out factory-area.bin [--silence-missing]
    python -m emu.dtfactory install --area factory-area.bin --card plusdrive.img
    python -m emu.dtfactory check (--area factory-area.bin | --card plusdrive.img)
"""
import argparse
import json
import os
import struct
import sys
import zlib

if __package__ in (None, ''):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emu import ekfsformat as ek  # noqa: E402

MAGIC = 0x4D61476A
FORMAT = 0x2C
VERSION = 1
BLOCK = 0x4000
AREA_SECTOR = 0x180000
AREA_OFFSET = AREA_SECTOR * 512          # 0x30000000
AREA_MAX = 128 * 1024 * 1024             # the unerased gap, 768..896 MB
HEADER_FIXED = 0x14
ENTRY = 12

LOAD = 0x40000400
TABLES = {
    # OS: (table address, entries)
    '1.53': (0x401F580C, 448),
}


# The level of a recording made with tools/dtfactory_record.py (track 1
# neutral, volume and velocity 127, filter type 0, the track's Overbridge
# channel) against the sample: measured 17 Dec 2026 by playing test tones
# in the emulator (main out = 0.604 x sample) and comparing the hardware's
# main out with its track channel (track = 0.3386 x main). It varies a
# little with pitch (4.94 at 270 Hz, 4.62 at 3.7 kHz). This is only a rough
# copy: tools/dtfactory_restore.py --loop gives exact ones (use --gain 1).
RECORDING_GAIN = 4.94


class Error(Exception):
    pass


def firmware_table(image, version='1.53'):
    """-> [(path, hash)] from a MAIN OS image, in the firmware's order.
    The hash has bit 0 clear, as the table stores it."""
    addr, count = TABLES[version]
    with open(image, 'rb') as f:
        d = f.read()
    rows = []
    for i in range(count):
        o = addr - LOAD + 8 * i
        h, p = struct.unpack_from('>II', d, o)
        if not LOAD <= p < LOAD + len(d):
            raise Error('entry %d: path pointer 0x%x is outside the image'
                        % (i, p))
        s = d[p - LOAD:d.index(b'\0', p - LOAD)].decode('cp1252')
        if not s.startswith('/factory/'):
            raise Error('entry %d: %r is not a /factory path; is this the '
                        'OS %s image?' % (i, s, version))
        rows.append((s, h))
    return rows


LISTING_SHORTFALL = ek.SAMPLE_TRAILER   # the USB listing leaves it out


def device_sizes(listing):
    """factory-list.json (from dtfactory_list.py) -> {path: (hash, file
    size)}. The file size is the listed size + 16 (measured in the
    emulator 17 Dec 2026: with the listed size the firmware lists every
    factory file 16 bytes short and plays none of them)."""
    with open(listing) as f:
        rep = json.load(f)
    return {r['path']: (int(r['hash'], 16), r['size'] + LISTING_SHORTFALL)
            for r in rep['files']}


def fit_sample(sample, size):
    """A +Drive sample file -> the same sample with exactly `size` bytes:
    the PCM is cut or padded with silence. The header's PCM length follows."""
    pcm_len = size - ek.SAMPLE_HEADER - ek.SAMPLE_TRAILER
    if pcm_len < 0 or pcm_len & 1:
        raise Error('size %d cannot hold a sample' % size)
    head = bytearray(sample[:ek.SAMPLE_HEADER])
    pcm = sample[ek.SAMPLE_HEADER:len(sample) - ek.SAMPLE_TRAILER]
    pcm = pcm[:pcm_len] + bytes(max(0, pcm_len - len(pcm)))
    struct.pack_into('>I', head, 0x04, pcm_len)
    return bytes(head) + pcm + bytes(ek.SAMPLE_TRAILER)


def silent_sample(size, rate=48000):
    head = bytearray(ek.SAMPLE_HEADER)
    struct.pack_into('>II', head, 0x04, 0, rate)
    head[0x14] = ek.SAMPLE_BYTE_14
    return fit_sample(bytes(head) + bytes(ek.SAMPLE_TRAILER), size)


def build_area(entries):
    """entries: [(hash, file bytes)] -> the area's bytes (header + data)."""
    n = len(entries)
    length = HEADER_FIXED + ENTRY * n
    if length > BLOCK:
        raise Error('%d entries do not fit in one 16 KB header' % n)
    header = bytearray(BLOCK)
    struct.pack_into('>IIHHII', header, 0, MAGIC, 0, FORMAT, VERSION,
                     length, n)
    data = bytearray()
    block = 1
    seen = set()
    for i, (h, body) in enumerate(entries):
        if h in seen:
            raise Error('hash %08x is in the area twice' % h)
        seen.add(h)
        struct.pack_into('>III', header, HEADER_FIXED + ENTRY * i,
                         h, len(body), block)
        blocks = (len(body) + BLOCK - 1) // BLOCK
        data += body + bytes(blocks * BLOCK - len(body))
        block += blocks
    crc = zlib.crc32(bytes(header[8:length])) & 0xFFFFFFFF
    struct.pack_into('<I', header, 4, crc)
    area = bytes(header) + bytes(data)
    if len(area) > AREA_MAX:
        raise Error('area is %d bytes; the gap holds %d' % (len(area), AREA_MAX))
    return area


def parse_header(blk):
    """The area's first 16 KB -> [(hash, size, block)], with the checks the
    firmware makes (0x400693f4). Error if the firmware would reject it."""
    if len(blk) < HEADER_FIXED:
        raise Error('header is too short')
    magic, crc, fmt, ver, length, n = struct.unpack_from('>IIHHII', blk, 0)
    if magic != MAGIC:
        raise Error('no factory area (magic %08x)' % magic)
    if ver != VERSION or fmt != FORMAT:
        raise Error('format %#x version %d; the firmware wants %#x and %d'
                    % (fmt, ver, FORMAT, VERSION))
    if not HEADER_FIXED <= length <= len(blk):
        raise Error('header length %d is wrong' % length)
    got = zlib.crc32(bytes(blk[8:length])) & 0xFFFFFFFF
    if got != struct.unpack_from('<I', blk, 4)[0]:
        raise Error('header CRC does not match')
    return [struct.unpack_from('>III', blk, HEADER_FIXED + ENTRY * i)
            for i in range(n)]


def check_area(area, table=None):
    """-> a report dict. Checks the header, that every file is inside the
    area and is a sample, and (with `table`) that every name has an entry."""
    rows = parse_header(area[:BLOCK])
    problems = []
    for h, size, block in rows:
        start = block * BLOCK
        if block < 1 or start + size > len(area):
            problems.append('%08x: block %d, size %d is outside the area'
                            % (h, block, size))
            continue
        body = area[start:start + size]
        pcm_len = struct.unpack_from('>I', body, 4)[0]
        if pcm_len != size - ek.SAMPLE_HEADER - ek.SAMPLE_TRAILER:
            problems.append('%08x: header PCM length %d does not fit size %d'
                            % (h, pcm_len, size))
    missing = []
    if table is not None:
        have = {h for h, _, _ in rows}
        missing = [p for p, h in table if h not in have]
    return {'entries': len(rows), 'bytes': sum(s for _, s, _ in rows),
            'problems': problems, 'missing': missing}


def read_card_area(card):
    with open(card, 'rb') as f:
        f.seek(AREA_OFFSET)
        head = f.read(BLOCK)
        rows = parse_header(head)
        end = max([(b * BLOCK + s) for _, s, b in rows] or [BLOCK])
        f.seek(AREA_OFFSET)
        return f.read(end)


def install(area, card):
    """Write the area into a +Drive card image at 768 MB. Nothing else in
    the card changes. The card must be closed (emutron not running)."""
    parse_header(area[:BLOCK])
    size = os.path.getsize(card)
    if size < AREA_OFFSET + len(area):
        # The card file can be shorter than the card: the rest reads as 0.
        pass
    with open(card, 'r+b') as f:
        f.seek(AREA_OFFSET)
        f.write(area)
        f.flush()
        os.fsync(f.fileno())


CLIPPED = [0]


def wav_to_sample_gain(data, gain=1.0):
    """A WAV -> a +Drive sample, with the audio multiplied by `gain` before
    it becomes 16-bit (recordings are quieter than the samples)."""
    info = ek.wav_info(data)
    if gain == 1.0 and info.tag == 1 and info.bits == 16 \
            and info.channels == 1:
        # Copy 16-bit values unchanged (wav_to_sample scales by 32767/32768,
        # which moves some values by one step).
        n = info.frames
        vals = struct.unpack('<%dh' % n, info.pcm[:2 * n])
        head = bytearray(ek.SAMPLE_HEADER)
        struct.pack_into('>III', head, 0x04, 2 * n, info.rate, 0)
        head[0x14] = ek.SAMPLE_BYTE_14
        return (bytes(head) + struct.pack('>%dh' % n, *vals)
                + bytes(ek.SAMPLE_TRAILER))
    if gain == 1.0:
        return ek.wav_to_sample(data)[0]
    width = info.bits // 8
    frame = width * info.channels
    out = bytearray(info.frames * 2)
    for i in range(info.frames):
        acc = 0.0
        for ch in range(info.channels):
            p = i * frame + ch * width
            if info.tag == 3:
                v = struct.unpack_from('<f', info.pcm, p)[0]
            elif width == 2:
                v = struct.unpack_from('<h', info.pcm, p)[0] / 32768.0
            elif width == 3:
                v = int.from_bytes(info.pcm[p:p + 3], 'little',
                                   signed=True) / 8388608.0
            elif width == 4:
                v = struct.unpack_from('<i', info.pcm, p)[0] / 2147483648.0
            else:
                v = (info.pcm[p] - 128) / 128.0
            acc += v
        v = int(round(acc / info.channels * gain * 32767.0))
        if not -32768 <= v <= 32767:
            CLIPPED[0] += 1
        struct.pack_into('>h', out, 2 * i, max(-32768, min(32767, v)))
    head = bytearray(ek.SAMPLE_HEADER)
    struct.pack_into('>III', head, 0x04, len(out), info.rate, 0)
    head[0x14] = ek.SAMPLE_BYTE_14
    return bytes(head) + bytes(out) + bytes(ek.SAMPLE_TRAILER)


def test_tone(size, index, rate=48000):
    """A stand-in sample of `size` bytes: a sine at a pitch that names the
    entry (100 Hz + 10 Hz * index), at half scale. For testing the area."""
    import math
    frames = (size - ek.SAMPLE_HEADER - ek.SAMPLE_TRAILER) // 2
    f = 100.0 + 10.0 * index
    pcm = bytearray(frames * 2)
    for i in range(frames):
        struct.pack_into('>h', pcm, 2 * i,
                         int(round(16384 * math.sin(2 * math.pi * f * i / rate))))
    head = bytearray(ek.SAMPLE_HEADER)
    struct.pack_into('>III', head, 0x04, len(pcm), rate, 0)
    head[0x14] = ek.SAMPLE_BYTE_14
    return bytes(head) + bytes(pcm) + bytes(ek.SAMPLE_TRAILER)


AREA_FILE = 'factory-area.bin'     # in a Digitakt firmware folder


def card_has_area(card, area):
    """-> True if the card already holds exactly this area."""
    try:
        with open(card, 'rb') as f:
            f.seek(AREA_OFFSET)
            return f.read(len(area)) == area
    except OSError:
        return False


def install_if_needed(root, card):
    """The first run's hook (emu/bootstrap.py): if the firmware folder
    `root` holds factory-area.bin and the card does not hold it yet, write
    it into the card. -> True if it wrote. Writing moves the card's stamp,
    so the first run then boots the card cold, which is where the firmware
    reads the area. Reset to factory deletes the card but keeps this file,
    so the next card gets the area again."""
    path = os.path.join(root, AREA_FILE)
    if not os.path.exists(path) or not os.path.exists(card):
        return False
    with open(path, 'rb') as f:
        area = f.read()
    parse_header(area[:BLOCK])
    if card_has_area(card, area):
        return False
    install(area, card)
    return True


def pending(root, card):
    """-> True if the folder holds a valid factory-area.bin whose header
    block the card does not hold: the firmware needs a cold boot (Rebuild)
    to see the samples. Reads 16 KB of each, so a list refresh stays fast.
    An invalid file never asks for a rebuild."""
    path = os.path.join(root, AREA_FILE)
    try:
        with open(path, 'rb') as f:
            head = f.read(BLOCK)
        parse_header(head)
        with open(card, 'rb') as f:
            f.seek(AREA_OFFSET)
            return f.read(BLOCK) != head
    except (OSError, Error):
        return False


def build_from_samples(table, sizes, sample_dir, silence_missing=False,
                       gain=1.0, tones=False):
    """-> (area bytes, report). For each table name, sample_dir holds
    '<path without /factory/>.wav' (a recording, any WAV the +Drive takes)."""
    entries, used, silent = [], 0, []
    clipped = []
    for path, h in table:
        if path not in sizes:
            raise Error('%s is not in the device listing' % path)
        dev_hash, size = sizes[path]
        if dev_hash & ~1 != h & ~1:
            raise Error('%s: device hash %08x, firmware %08x'
                        % (path, dev_hash, h))
        rel = path[len('/factory/'):]
        wav = os.path.join(sample_dir, rel + '.wav') if sample_dir else None
        if wav and os.path.exists(wav):
            with open(wav, 'rb') as f:
                before = CLIPPED[0]
                sample = wav_to_sample_gain(f.read(), gain)
                if CLIPPED[0] > before:
                    clipped.append((path, CLIPPED[0] - before))
            body = fit_sample(sample, size)
            used += 1
        elif tones:
            body = test_tone(size, len(entries))
            silent.append(path)
        elif silence_missing:
            body = silent_sample(size)
            silent.append(path)
        else:
            raise Error('no recording for %s (%s)' % (path, wav))
        entries.append((h, body))
    return build_area(entries), {'recorded': used, 'silent': len(silent),
                                 'silent_paths': silent, 'clipped': clipped}


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m emu.dtfactory',
                                 description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build', help='build an area from recordings')
    b.add_argument('--image', required=True, help='OS 1.53 MAIN OS section')
    b.add_argument('--list', required=True, help='factory-list.json')
    b.add_argument('--samples', help='folder of recordings (path.wav)')
    b.add_argument('--out', required=True)
    b.add_argument('--silence-missing', action='store_true',
                   help='put silence where a recording is missing')
    b.add_argument('--test-tones', action='store_true',
                   help='put a test tone (100 Hz + 10 Hz x entry number) '
                        'where a recording is missing')
    b.add_argument('--gain', type=float, default=RECORDING_GAIN,
                   help='multiply the recordings by this before 16-bit '
                        '(default %(default)s, for dtfactory_record.py)')
    i = sub.add_parser('install', help='write an area into a card image')
    i.add_argument('--area', required=True)
    i.add_argument('--card', required=True)
    c = sub.add_parser('check', help='check an area or a card')
    c.add_argument('--area')
    c.add_argument('--card')
    c.add_argument('--image', help='also check every name has an entry')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'build':
            table = firmware_table(a.image)
            area, rep = build_from_samples(table, device_sizes(a.list),
                                           a.samples, a.silence_missing,
                                           a.gain, a.test_tones)
            with open(a.out, 'wb') as f:
                f.write(area)
            print('Wrote %s: %d bytes, %d recorded, %d stand-ins'
                  % (a.out, len(area), rep['recorded'], rep['silent']))
            for path, n in rep['clipped']:
                print('  clipped %d frames: %s' % (n, path))
        elif a.cmd == 'install':
            with open(a.area, 'rb') as f:
                area = f.read()
            install(area, a.card)
            print('Wrote the factory area (%d bytes) into %s at 768 MB'
                  % (len(area), a.card))
        else:
            if bool(a.area) == bool(a.card):
                ap.error('give --area or --card')
            if a.area:
                with open(a.area, 'rb') as f:
                    area = f.read()
            else:
                area = read_card_area(a.card)
            table = firmware_table(a.image) if a.image else None
            rep = check_area(area, table)
            print('%d entries, %d bytes of samples, %d problems, %d names '
                  'without an entry' % (rep['entries'], rep['bytes'],
                                        len(rep['problems']),
                                        len(rep['missing'])))
            for p in rep['problems'][:20]:
                print('  ' + p)
            return 1 if rep['problems'] or rep['missing'] else 0
    except (Error, ek.Error, OSError) as exc:
        print('failed: %s' % exc)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
