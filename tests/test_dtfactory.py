"""The Digitakt factory area builder (emu/dtfactory.py), without firmware."""
import struct
import zlib

import pytest

from emu import dtfactory as df
from emu import ekfsformat as ek


def _sample(frames, value=0x1234):
    head = bytearray(ek.SAMPLE_HEADER)
    struct.pack_into('>II', head, 4, frames * 2, 48000)
    head[0x14] = ek.SAMPLE_BYTE_14
    return bytes(head) + struct.pack('>h', value) * frames + bytes(16)


def test_header_layout_and_crc():
    entries = [(0x10, df.fit_sample(_sample(10), 80 + 20)),
               (0x20, df.fit_sample(_sample(9000), 80 + 2 * 9000))]
    area = df.build_area(entries)
    magic, crc, fmt, ver, length, n = struct.unpack_from('>IIHHII', area, 0)
    assert (magic, fmt, ver, n) == (0x4D61476A, 0x2C, 1, 2)
    assert length == 0x14 + 12 * 2
    assert crc == struct.unpack('>I', struct.pack(
        '<I', zlib.crc32(area[8:length])))[0]
    # The firmware's check: CRC over +8..length, then over the stored CRC,
    # leaves the CRC-32 residue.
    raw = ~zlib.crc32(area[8:length]) & 0xFFFFFFFF
    raw = ~zlib.crc32(area[4:8], ~raw & 0xFFFFFFFF) & 0xFFFFFFFF
    assert raw == 0xDEBB20E3
    rows = df.parse_header(area[:df.BLOCK])
    assert rows == [(0x10, 100, 1), (0x20, 18080, 2)]
    assert len(area) == df.BLOCK * (1 + 1 + 2)


def test_files_sit_on_their_blocks():
    a = df.fit_sample(_sample(3, 7), 86)
    area = df.build_area([(2, a)])
    assert area[df.BLOCK:df.BLOCK + len(a)] == a
    assert df.check_area(area)['problems'] == []


def test_fit_cuts_and_pads():
    s = _sample(100)
    cut = df.fit_sample(s, 80 + 2 * 40)
    pad = df.fit_sample(s, 80 + 2 * 400)
    assert len(cut) == 160 and len(pad) == 880
    assert struct.unpack_from('>I', cut, 4)[0] == 80
    assert struct.unpack_from('>I', pad, 4)[0] == 800
    assert pad[0x40 + 200:0x40 + 800] == bytes(600)
    with pytest.raises(df.Error):
        df.fit_sample(s, 81)


def test_bad_header_is_refused():
    area = bytearray(df.build_area([(1, df.silent_sample(100))]))
    area[0x14] ^= 1
    with pytest.raises(df.Error):
        df.parse_header(bytes(area[:df.BLOCK]))


def test_duplicate_hash_is_refused():
    with pytest.raises(df.Error):
        df.build_area([(1, df.silent_sample(100)), (1, df.silent_sample(100))])


def test_install_writes_only_the_area(tmp_path):
    card = tmp_path / 'plusdrive.img'
    card.write_bytes(b'\xee' * 4096)
    area = df.build_area([(5, df.silent_sample(100))])
    df.install(area, str(card))
    with open(card, 'rb') as f:
        assert f.read(4096) == b'\xee' * 4096
    got = df.read_card_area(str(card))
    assert got == area[:len(got)] and len(got) == df.BLOCK + 100


def _wav(frames, value):
    data = struct.pack('<%dh' % frames, *([value] * frames))
    return (b'RIFF' + struct.pack('<I', 36 + len(data)) + b'WAVE'
            + b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 48000, 96000, 2, 16)
            + b'data' + struct.pack('<I', len(data)) + data)


def test_gain_scales_before_16_bit():
    s = df.wav_to_sample_gain(_wav(4, 1000), 2.0)
    assert struct.unpack_from('>h', s, 0x40)[0] == round(1000 / 32768 * 2 * 32767)
    assert df.wav_to_sample_gain(_wav(4, 30000), 4.0)[0x40:0x42] == b'\x7f\xff'


def test_tone_has_the_size():
    t = df.test_tone(80 + 2 * 480, 3)
    assert len(t) == 1040 and struct.unpack_from('>I', t, 4)[0] == 960


def test_listing_sizes_get_the_trailer(tmp_path):
    p = tmp_path / 'list.json'
    p.write_text('{"files": [{"path": "/factory/a", "hash": "7a3f07f1", '
                 '"size": 322580, "protected": 1}]}')
    assert df.device_sizes(str(p)) == {'/factory/a': (0x7A3F07F1, 322596)}


def test_16_bit_at_gain_1_is_copied_exactly():
    data = struct.pack('<4h', -32768, -1, 1, 32767)
    wav = (b'RIFF' + struct.pack('<I', 36 + 8) + b'WAVE'
           + b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 48000, 96000, 2, 16)
           + b'data' + struct.pack('<I', 8) + data)
    s = df.wav_to_sample_gain(wav, 1.0)
    assert struct.unpack_from('>4h', s, 0x40) == (-32768, -1, 1, 32767)


def test_install_if_needed(tmp_path):
    card = tmp_path / 'plusdrive.img'
    card.write_bytes(bytes(512))
    assert df.install_if_needed(str(tmp_path), str(card)) is False
    area = df.build_area([(5, df.silent_sample(100))])
    (tmp_path / df.AREA_FILE).write_bytes(area)
    assert df.install_if_needed(str(tmp_path), str(card)) is True
    assert df.install_if_needed(str(tmp_path), str(card)) is False
    assert df.card_has_area(str(card), area)


def test_pending(tmp_path):
    card = tmp_path / 'plusdrive.img'
    card.write_bytes(bytes(512))
    assert not df.pending(str(tmp_path), str(card))
    (tmp_path / df.AREA_FILE).write_bytes(bytes(df.BLOCK))      # invalid
    assert not df.pending(str(tmp_path), str(card))
    area = df.build_area([(5, df.silent_sample(100))])
    (tmp_path / df.AREA_FILE).write_bytes(area)
    assert df.pending(str(tmp_path), str(card))
    df.install(area, str(card))
    assert not df.pending(str(tmp_path), str(card))
