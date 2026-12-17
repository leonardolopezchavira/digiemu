"""A journal for the +Drive card file, so a flush that stops part way
cannot leave a half-written card.

The card file (plusdrive.img) gets a session's writes only when the session
flushes (emu/esdhc.py, Card.flush), usually as the window closes. That flush
used to write each changed byte straight into the file. When the process
stopped part way -- the Mac went to sleep on a flat battery, the window was
force-quit, the launcher ended it -- some of the writes were in the file and
some were not. On Model:Samples that left a folder whose entry was in its
parent but whose own list of contents was all zeros, and the firmware then
looped for ever when Transfer added a file there (16 Dec 2026).

Now a flush first writes all of its changes to `<card>.journal` and syncs
it, then puts them into the card, then deletes the journal. A journal that
is complete (it ends with its trailer) when a card is next opened is put
into the card again first, so the card always has all of a flush or none of
it. A journal without its trailer is from a flush that stopped before it
touched the card, and is deleted.

File format, all big-endian: MAGIC, then records, then TRAILER.
    b'E' u64 lo u64 hi           an erased range [lo, hi), reads as zeros
    b'W' u64 offset u32 n bytes  n bytes written at offset
"""
import os
import struct

MAGIC = b'DIGIEMU-CARD-JOURNAL-1\n'
TRAILER = b'END\n'
_ZERO_CHUNK = 1 << 20


def journal_path(card_path):
    return card_path + '.journal'


def runs(overlay):
    """{offset: byte} -> [(offset, bytes)], contiguous runs in order."""
    out = []
    start = prev = None
    buf = bytearray()
    for offset in sorted(overlay):
        if prev is not None and offset == prev + 1:
            buf.append(overlay[offset])
        else:
            if start is not None:
                out.append((start, bytes(buf)))
            start, buf = offset, bytearray([overlay[offset]])
        prev = offset
    if start is not None:
        out.append((start, bytes(buf)))
    return out


def write(card_path, erased, written):
    """Write and sync the journal for erased ranges [(lo, hi)] and written
    runs [(offset, bytes)]. -> its path."""
    path = journal_path(card_path)
    with open(path, 'wb') as f:
        f.write(MAGIC)
        for lo, hi in erased:
            f.write(b'E' + struct.pack('>QQ', lo, hi))
        for offset, data in written:
            f.write(b'W' + struct.pack('>QI', offset, len(data)))
            f.write(data)
        f.write(TRAILER)
        f.flush()
        os.fsync(f.fileno())
    _sync_dir(path)
    return path


def read(path):
    """-> (erased, written) from a complete journal, or None when it is
    incomplete or not a journal."""
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if not data.startswith(MAGIC) or not data.endswith(TRAILER):
        return None
    erased, written = [], []
    o, end = len(MAGIC), len(data) - len(TRAILER)
    while o < end:
        kind = data[o:o + 1]
        o += 1
        if kind == b'E' and o + 16 <= end:
            erased.append(struct.unpack_from('>QQ', data, o))
            o += 16
        elif kind == b'W' and o + 12 <= end:
            offset, n = struct.unpack_from('>QI', data, o)
            o += 12
            if o + n > end:
                return None
            written.append((offset, data[o:o + n]))
            o += n
        else:
            return None
    return erased, written


def apply_to_file(card_path, erased, written):
    """Put a journal's changes into the card file with plain file writes."""
    with open(card_path, 'r+b') as f:
        size = os.fstat(f.fileno()).st_size
        for lo, hi in erased:
            hi = min(hi, size)
            for a in range(lo, hi, _ZERO_CHUNK):
                b = min(hi, a + _ZERO_CHUNK)
                f.seek(a)
                f.write(bytes(b - a))
        for offset, data in written:
            f.seek(offset)
            f.write(data)
        f.flush()
        os.fsync(f.fileno())


def recover(card_path):
    """Finish or drop a journal a stopped flush left next to `card_path`.
    -> 'replayed', 'dropped' or None (there was none). Call it before the
    card file is opened or read."""
    path = journal_path(card_path)
    if not os.path.exists(path):
        return None
    got = read(path)
    if got is not None and os.path.exists(card_path):
        apply_to_file(card_path, *got)
        os.utime(card_path)
        result = 'replayed'
    else:
        result = 'dropped'
    os.remove(path)
    return result


def done(card_path):
    """The flush is in the card: delete its journal."""
    try:
        os.remove(journal_path(card_path))
    except FileNotFoundError:
        pass


def _sync_dir(path):
    if os.name == 'nt':
        return
    try:
        fd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
