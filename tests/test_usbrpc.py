"""The Model:Cycles' USB MIDI port (emu/usbrpc.py), without firmware: the
two hooks run on a bare Unicorn, and the chunked delivery on a fake ring."""
import os
import struct
import unittest
from unittest import mock

from unicorn import Uc, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN
from unicorn.m68k_const import UC_M68K_REG_A7

from emu import device, midi, usbrpc

BASE = 0x40080000
RPC, SEND = 0x40080880, 0x400828fe
STACK = 0x40100000
CYCLES_113 = '44fe586269631a0ca7da25a3383fc6733c314809505fc3cc52f1e0ed9800640c'
SAMPLES_113 = 'e11859b68deb7e5e3fe86ab32581212093849c4be5d3950add011eac398a2ce8'
DIGITONE_144 = 'd4f200d04484333d82822db7744e6484d0def8f2db8ddf55ee2b780cc13c9659'
DIGITONE_143 = 'c5a54cc05b921f2e4bd814834c5365c2a5aa01d7772a9a2961fac1c3095bf9aa'
DIGITAKT_153 = '9bdd44bb6102fb25c143cfab97bc92b7a89c463f795d3112dce89771e29bcc92'


def machine():
    uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
    uc.mem_map(BASE, 0x100000)
    uc.mem_write(RPC, b'\x4e\x71' * 4)                  # nop
    uc.mem_write(SEND, b'\x4e\x71' * 4)
    return type('M', (), {'uc': uc})()


class HooksTest(unittest.TestCase):
    def test_din_is_relabelled_as_usb_at_the_rpc_entry(self):
        m = machine()
        rpc = usbrpc.UsbRpc(RPC, SEND, lambda b: None).install(m)
        for iface, want in ((8, 2), (0x10, 2), (4, 4)):
            sp = STACK - 0x100
            m.uc.reg_write(UC_M68K_REG_A7, sp)
            m.uc.mem_write(sp + 12, struct.pack('>I', iface))
            m.uc.emu_start(RPC, RPC + 2, count=1)
            self.assertEqual(struct.unpack('>I', m.uc.mem_read(sp + 12, 4))[0],
                             want)
        self.assertEqual(rpc.relabelled, 2)

    def test_the_usb_writer_s_buffer_is_the_reply(self):
        m = machine()
        out = []
        usbrpc.UsbRpc(RPC, SEND, out.append).install(m)
        sp = STACK - 0x100
        reply = bytes([0xF0, 0x00, 0x20, 0x3C, 0x10, 0x00, 0x01, 0xF7])
        m.uc.mem_write(STACK - 0x800, reply)
        m.uc.reg_write(UC_M68K_REG_A7, sp)
        m.uc.mem_write(sp + 4, struct.pack('>II', STACK - 0x800, len(reply)))
        m.uc.emu_start(SEND, SEND + 2, count=1)
        self.assertEqual(out, [reply])


class BigMessageTest(unittest.TestCase):
    """A message too big for the DIN path goes in as a stand-in, and the RPC
    entry gets the whole message from SCRATCH."""

    def enter(self, m, msg, iface=8):
        """Call the RPC entry as the firmware does: the raw SysEx at sp+4,
        its length at sp+8, the interface at sp+12. -> (ptr, len)."""
        sp = STACK - 0x100
        buf = STACK - 0x8000
        m.uc.mem_write(buf, msg)
        m.uc.reg_write(UC_M68K_REG_A7, sp)
        m.uc.mem_write(sp + 4, struct.pack('>III', buf, len(msg), iface))
        m.uc.emu_start(RPC, RPC + 2, count=1)
        return struct.unpack('>II', m.uc.mem_read(sp + 4, 8))

    def test_a_32_kb_block_is_handed_over_whole(self):
        m = machine()
        rpc = usbrpc.UsbRpc(RPC, SEND, lambda b: None).install(m)
        block = usbrpc.request(231, b'\x46' + bytes(range(256)) * 128)
        self.assertGreater(len(block), 37000)
        small = usbrpc.request(232, usbrpc.PING)
        rpc.put(block)
        rpc.put(small)
        sent = list(rpc._pending)
        self.assertEqual(sent[0], block[:usbrpc.STAND_IN] + b'\xf7')
        self.assertEqual(sent[1], small)
        # The stand-in arrives: the firmware is pointed at the whole block.
        ptr, n = self.enter(m, sent[0])
        self.assertEqual((ptr, n), (usbrpc.SCRATCH, len(block)))
        self.assertEqual(bytes(m.uc.mem_read(ptr, n)), block)
        # A small message is left alone.
        ptr, n = self.enter(m, small)
        self.assertNotEqual(ptr, usbrpc.SCRATCH)
        self.assertEqual(n, len(small))
        self.assertEqual(rpc.swapped, 1)

    def test_a_garbled_stand_in_is_not_swapped(self):
        m = machine()
        rpc = usbrpc.UsbRpc(RPC, SEND, lambda b: None).install(m)
        block = usbrpc.request(1, b'\x46' + bytes(20000))
        rpc.put(block)
        stand_in = bytearray(rpc._pending[0])
        stand_in[100] ^= 1
        _ptr, n = self.enter(m, bytes(stand_in))
        self.assertEqual(n, len(stand_in))
        self.assertEqual(rpc.swapped, 0)
        # The resend matches the one still waiting.
        rpc.put(block)
        ptr, n = self.enter(m, rpc._pending[1])
        self.assertEqual((ptr, n), (usbrpc.SCRATCH, len(block)))


class DeliveryTest(unittest.TestCase):
    """What a tool sends goes into the DIN ring CHUNK bytes at a time,
    GAP_S of emulated time apart, each with the receive vector."""

    def test_chunks_and_gaps(self):
        fed = []
        rpc = usbrpc.UsbRpc(RPC, SEND, lambda b: None)
        rpc.attach(object(), 1_000_000)               # 1M instructions/s
        msg = bytes([0xF0]) + bytes(1200) + bytes([0xF7])
        rpc.put(msg)
        with mock.patch.object(usbrpc, 'interrupt_level', lambda m, v: 6), \
                mock.patch.object(midi, '_take', lambda m, v: True), \
                mock.patch.object(midi, 'feed', lambda m, d: fed.append(d)):
            self.assertEqual(rpc.step(0), usbrpc.PENDING_STEP)
            self.assertTrue(rpc.service(0))
            self.assertEqual(rpc.step(100), 5000 - 100)  # the gap
            self.assertFalse(rpc.service(100))
            self.assertTrue(rpc.service(5000))
            self.assertTrue(rpc.service(10000))
            self.assertIsNone(rpc.step(15000))
        self.assertEqual([len(d) for d in fed], [512, 512, 178])
        self.assertEqual(b''.join(fed), msg)

    def test_a_masked_vector_waits(self):
        rpc = usbrpc.UsbRpc(RPC, SEND, lambda b: None)
        rpc.attach(object(), 1_000_000)
        rpc.put(b'\xf0\x01\xf7')
        with mock.patch.object(usbrpc, 'interrupt_level', lambda m, v: 6), \
                mock.patch.object(midi, '_take', lambda m, v: False), \
                mock.patch.object(midi, 'feed') as feed:
            self.assertFalse(rpc.service(0))
            feed.assert_not_called()
        self.assertEqual(rpc.step(0), usbrpc.PENDING_STEP)


class FramingTest(unittest.TestCase):
    """The framing matches the one used to restore backups (Elektroid's):
    7 bytes to 8, the high bits first."""

    def test_a_ping_request(self):
        self.assertEqual(usbrpc.request(0, usbrpc.PING),
                         bytes.fromhex('f000203c1000' '00' '0000000001' 'f7'))
        raw = usbrpc.request(0x1234, b'\x53/projects\x00')
        self.assertTrue(raw.startswith(usbrpc.HEADER) and raw.endswith(b'\xf7'))
        self.assertTrue(all(b < 0x80 for b in raw[1:-1]))
        self.assertEqual(usbrpc.response(raw),
                         b'\x12\x34\x00\x00\x53/projects\x00')

    def test_high_bits_round_trip(self):
        data = bytes(range(256))
        self.assertEqual(usbrpc.decode(usbrpc.encode(data)), data)
        self.assertEqual(usbrpc.encode(b'\x80\x01'), b'\x40\x00\x01')

    def test_ping_replies_are_described(self):
        head = b'\x00\x01\x00\x00\x81'
        # The Models: a 4-byte id. The Digitone 1.44: one byte (its real
        # reply, from the headless self-test).
        models = head + b'\x00\x00\x00\x1b\x02\x01\x02Model:Cycles\x00'
        self.assertEqual(usbrpc.describe_ping(models),
                         "device id 27, 2 opcodes, name 'Model:Cycles'")
        digitone = head + b'\x14\x16' + bytes([1, 2, 3, 4, 6, 7, 9]) \
            + bytes(range(0x50, 0x5f)) + b'Digitone\x00'
        self.assertEqual(usbrpc.describe_ping(digitone),
                         "device id 20, 22 opcodes, name 'Digitone'")
        # The Digitakt 1.53: one byte too, and the sample file system's
        # opcodes (0x10-0x46) besides the data ones (its real reply, from
        # the headless self-test).
        digitakt = head + bytes.fromhex(
            '0c2c0102030504060709505251101311122021222328303132364041424617'
            '181929535455565758595a5b5c5d5e') + b'Digitakt\x00'
        self.assertEqual(usbrpc.describe_ping(digitakt),
                         "device id 12, 44 opcodes, name 'Digitakt'")

    def test_not_the_protocol(self):
        self.assertIsNone(usbrpc.response(b'\xf0\x7e\x00\x06\x01\xf7'))


class DescribeTest(unittest.TestCase):
    def test_a_request_and_other_sysex(self):
        line = usbrpc.describe(usbrpc.request(7, (0x40, 1, 2)))
        self.assertTrue(line.startswith('seq 7 op 0x40, '), line)
        self.assertIn('0102', line)
        self.assertIn('not the file protocol',
                      usbrpc.describe(b'\xf0\x7e\x00\xf7'))


class DeviceFileTest(unittest.TestCase):
    def test_the_models_1_13_have_a_usb_port(self):
        here = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'devices')
        mc = device.load(os.path.join(here, 'model-cycles.toml'))
        cfg = usbrpc.config_for(mc, CYCLES_113)
        self.assertEqual((cfg['rpc_entry'], cfg['usb_send']), (RPC, SEND))
        self.assertTrue(cfg['port_name'])
        self.assertIsNone(usbrpc.config_for(mc, '0' * 64))
        ms = device.load(os.path.join(here, 'model-samples.toml'))
        cfg = usbrpc.config_for(ms, SAMPLES_113)
        self.assertEqual((cfg['rpc_entry'], cfg['usb_send'],
                          cfg['release_header'], cfg['port_name']),
                         (0x4007f8e0, 0x4008194a, 0x40dadf00,
                          'Elektron Model:Samples'))
        self.assertIsNone(usbrpc.config_for(ms, CYCLES_113))
        self.assertIsNone(usbrpc.config_for(mc, SAMPLES_113))

    def test_the_digitone_1_44_has_a_usb_port(self):
        here = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'devices')
        dn = device.load(os.path.join(here, 'digitone.toml'))
        cfg = usbrpc.config_for(dn, DIGITONE_144)
        self.assertEqual((cfg['rpc_entry'], cfg['usb_send'],
                          cfg['release_header'], cfg['port_name']),
                         (0x400e9d88, 0x400ee5c8, 0x419eaecc,
                          'Elektron Digitone'))
        # Only the firmware the addresses were found on gets the port.
        self.assertIsNone(usbrpc.config_for(dn, DIGITONE_143))
        self.assertIsNone(usbrpc.config_for(dn, CYCLES_113))

    def test_the_digitakt_1_53_has_a_usb_port(self):
        here = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'devices')
        dt = device.load(os.path.join(here, 'digitakt.toml'))
        cfg = usbrpc.config_for(dt, DIGITAKT_153)
        self.assertEqual((cfg['rpc_entry'], cfg['usb_send'],
                          cfg['release_header'], cfg['port_name']),
                         (0x400d484c, 0x400d6e1e, 0x421ed5a8,
                          'Elektron Digitakt'))
        self.assertIsNone(usbrpc.config_for(dt, DIGITONE_144))
        self.assertIsNone(usbrpc.config_for(dt, CYCLES_113))

    def test_the_scratch_page_is_outside_the_digitakt_s_memory(self):
        # The big-message page must not alias the Digitakt's 128 MB of DDR
        # (0x40000000-0x47FFFFFF) or the pages mapped above it up to 0x4FFFFFFF
        # (measured on a 1.53 session; the next is 0x80000000).
        here = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'devices')
        dt = device.load(os.path.join(here, 'digitakt.toml'))
        self.assertGreaterEqual(usbrpc.SCRATCH, 0x50000000)
        self.assertLess(usbrpc.SCRATCH + usbrpc.SCRATCH_SIZE, 0x80000000)
        self.assertEqual(dt.ddr_bytes, 128 << 20)
        self.assertLessEqual(0x40000000 + dt.ddr_bytes,
                             usbrpc.SCRATCH)


if __name__ == '__main__':
    unittest.main()


class HistoryTest(unittest.TestCase):
    def test_the_last_messages_are_kept_for_a_stall_report(self):
        rpc = usbrpc.UsbRpc(0, 0, lambda b: None)
        big = usbrpc.request(7, bytes([0x46]) + bytes(40000))
        rpc.put(usbrpc.request(1, usbrpc.PING))
        rpc.put(big)
        lines = rpc.state()
        self.assertIn('1 big messages waiting', lines[0])
        self.assertIn('seq 1 op 0x01', lines[1])
        self.assertIn('seq 7 op 0x46, %d bytes' % len(big), lines[2])

    def test_brief_matches_describe_on_the_head(self):
        msg = usbrpc.request(3, bytes([0x10]) + b'/samples\0')
        self.assertTrue(usbrpc.brief(msg).startswith('seq 3 op 0x10'))
