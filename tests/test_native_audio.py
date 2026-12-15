# pyright: reportMissingImports=false
"""patches/unicorn-2.1.4-m68k-digikit-audio.patch: the native audio path
(emu/native.NativeAudio) against the Python path it replaces.

Each test builds two identical machines, runs the same sequence on both --
one with the native calls, one with them taken away -- and requires the
same guest memory, registers, counters and output bytes. No firmware.
"""

import struct
import unittest

from unicorn import UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, Uc
from unicorn.m68k_const import (UC_M68K_REG_A7, UC_M68K_REG_PC,
                                UC_M68K_REG_SR)

from emu import native
from emu.edma import (ATTR, BITER, CITER, CSR, DADDR, DLAST, DOFF, NBYTES,
                      SADDR, SLAST, SOFF, TCD_BASE)
from emu.harness import VBR, Machine
from emu import edma_sw
from emu.ssi import (DIGITAKT2, FORCE_VECTOR, INTFRCH1, MK1, MODELS,
                     Ssi0Dma)

INTC1 = 0xFC04C000           # vectors 128..191
STACK = 0x40100000
HANDLER = 0x40001000
BUF = 0x40200000
RXBUF = 0x40300000


def available():
    try:
        return native.audio_available(Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN))
    except Exception:                                   # noqa: BLE001
        return False


def tcd(m, channel, *, source, dest, soff, doff, nbytes, citer, csr,
        slast=0, dlast=0):
    raw = bytearray(0x20)
    struct.pack_into('>I', raw, SADDR, source)
    struct.pack_into('>H', raw, ATTR, 0x0202)
    struct.pack_into('>h', raw, SOFF, soff)
    struct.pack_into('>I', raw, NBYTES, nbytes)
    struct.pack_into('>i', raw, SLAST, slast)
    struct.pack_into('>I', raw, DADDR, dest)
    struct.pack_into('>H', raw, CITER, citer)
    struct.pack_into('>h', raw, DOFF, doff)
    struct.pack_into('>I', raw, DLAST, dlast & 0xFFFFFFFF)
    struct.pack_into('>H', raw, BITER, citer)
    struct.pack_into('>H', raw, CSR, csr)
    m.uc.mem_write(TCD_BASE + channel * 0x20, bytes(raw))


def machine():
    m = Machine()
    for page in (VBR, STACK - 1, BUF, RXBUF, TCD_BASE, INTC1, 0xFC0BC000,
                 0xFC0C8000):
        m.ensure(page)
    # Every vector of INTC1 goes to one handler; levels set per test.
    for vec in range(64, 256):
        m.uc.mem_write(VBR + vec * 4, struct.pack('>I', HANDLER))
    m.uc.mem_write(INTC1 + 0x08, b'\0' * 8)            # IMR: nothing masked
    m.uc.reg_write(UC_M68K_REG_SR, 0x2000)
    m.uc.reg_write(UC_M68K_REG_A7, STACK)
    m.uc.reg_write(UC_M68K_REG_PC, 0x40000400)
    return m


def cpu(m):
    return tuple(m.uc.reg_read(r)
                 for r in (UC_M68K_REG_SR, UC_M68K_REG_A7, UC_M68K_REG_PC))


@unittest.skipUnless(available(), 'this Unicorn has no native audio path')
class NativeSsiTest(unittest.TestCase):

    def pair(self, profile, setup):
        out = []
        for use_native in (True, False):
            m = machine()
            # Vector levels: transmit 6, the forced render 5.
            for vec, level in ((profile.tx_vector, 6), (FORCE_VECTOR, 5)):
                m.uc.mem_write(INTC1 + 0x40 + vec - 128, bytes([level]))
            setup(m)
            s = Ssi0Dma(m, request_hz=48000, instr_per_sec=48000 * 100,
                        profile=profile, batch=True)
            self.assertIsNotNone(s._audio)
            if not use_native:
                s._audio = None
            sent = []
            s.sink = sent.append
            s.arm_legacy() if setup is not None else None
            s.align(0)
            out.append((m, s, sent))
        return out

    def run_both(self, profile, setup, passes=400, force_every=7):
        (mn, sn, outn), (mp, sp, outp) = self.pair(profile, setup)
        done = 0
        for i in range(passes):
            done += 37 * (i % 5 + 1)
            for m, s in ((mn, sn), (mp, sp)):
                s.step(done)
                if i % force_every == 3:
                    # The guest forces vector 191 (INTFRCH1 bit 31).
                    m.uc.mem_write(INTFRCH1, b'\x80\0\0\0')
                    s._on_intfrch1(m.uc, 0, INTFRCH1, 4, 0x80000000, None)
                s.service(done)
            self.assertEqual(cpu(mn), cpu(mp), 'pass %d' % i)
            self.assertEqual(bytes(mn.uc.mem_read(STACK - 0x100, 0x100)),
                             bytes(mp.uc.mem_read(STACK - 0x100, 0x100)))
            self.assertEqual(bytes(mn.uc.mem_read(TCD_BASE, 0x800)),
                             bytes(mp.uc.mem_read(TCD_BASE, 0x800)),
                             'pass %d' % i)
            if i % 3 == 0:
                # The ISR returns: the mask drops, the source is cleared.
                for m, s in ((mn, sn), (mp, sp)):
                    m.uc.reg_write(UC_M68K_REG_SR, 0x2000)
                    m.uc.reg_write(UC_M68K_REG_A7, STACK)
                    s._on_cint(m.uc, 0, 0, 1, profile.tx_chan, None)
                    m.uc.mem_write(INTFRCH1, b'\0\0\0\0')
                    s._on_intfrch1(m.uc, 0, INTFRCH1, 4, 0, None)
        a, b = sn.checkpoint_state(), sp.checkpoint_state()
        self.assertEqual(a, b)
        self.assertEqual(b''.join(outn), b''.join(outp))
        self.assertGreater(sn.native_minors, 0)
        self.assertGreater(sn.native_irqs, 0)
        self.assertEqual(sp.native_minors, 0)
        self.assertGreater(a['vector170'], 0)
        self.assertGreater(a['vector191'], 0)
        return a

    def fill(self, m, n=0x2000):
        m.uc.mem_write(BUF, bytes((i * 7 + 3) & 0xFF for i in range(n)))

    def test_models_half_and_major(self):
        def setup(m):
            self.fill(m)
            tcd(m, 50, source=BUF, dest=0xFC0BC000, soff=4, doff=0,
                nbytes=8, citer=64, csr=0x06, slast=-512)
        a = self.run_both(MODELS, setup)
        self.assertGreater(a['half_loops'], 2)
        self.assertGreater(a['major_loops'][50], 2)

    def test_mk1_transmit_and_receive(self):
        def setup(m):
            self.fill(m)
            tcd(m, 54, source=BUF, dest=0xFC0C8000, soff=4, doff=0,
                nbytes=8, citer=64, csr=0x06, slast=-512)
            tcd(m, 52, source=0xFC0C8008, dest=RXBUF, soff=0, doff=4,
                nbytes=8, citer=64, csr=0x06, dlast=-512)
        a = self.run_both(MK1, setup)
        self.assertGreater(a['major_loops'][52], 2)

    def test_digitakt2_scatter_gather(self):
        sg_a, sg_b = BUF + 0x1000, BUF + 0x1020

        def setup(m):
            self.fill(m, 0x1000)
            # Two descriptors that chain to each other, as the DT2 wraps.
            for here, other, src in ((sg_a, sg_b, BUF), (sg_b, sg_a,
                                                          BUF + 0x400)):
                raw = bytearray(0x20)
                struct.pack_into('>I', raw, SADDR, src)
                struct.pack_into('>H', raw, ATTR, 0x0202)
                struct.pack_into('>h', raw, SOFF, 4)
                struct.pack_into('>I', raw, NBYTES, 0x20)
                struct.pack_into('>I', raw, DADDR, 0xFC0BC000)
                struct.pack_into('>H', raw, CITER, 32)
                struct.pack_into('>I', raw, DLAST, other)
                struct.pack_into('>H', raw, BITER, 32)
                struct.pack_into('>H', raw, CSR, 0x12)
                m.uc.mem_write(here, bytes(raw))
            m.uc.mem_write(TCD_BASE + 50 * 0x20,
                           bytes(m.uc.mem_read(sg_a, 0x20)))
            tcd(m, 48, source=0xFC0BC008, dest=RXBUF, soff=0, doff=4,
                nbytes=0x20, citer=32, csr=0x10, dlast=sg_a + 0x40)
            raw = bytearray(m.uc.mem_read(TCD_BASE + 48 * 0x20, 0x20))
            m.uc.mem_write(sg_a + 0x40, bytes(raw))
        a = self.run_both(DIGITAKT2, setup)
        self.assertGreater(a['scatter_gathers'][50], 2)

    def test_odd_shape_falls_back_to_python(self):
        m = machine()
        s = Ssi0Dma(m, request_hz=1, instr_per_sec=10, profile=MODELS)
        tcd(m, 50, source=BUF, dest=0xFC0BC000, soff=2, doff=0,
            nbytes=8, citer=64, csr=0x06)
        self.assertIsNone(s._audio.ssi_minors(TCD_BASE + 50 * 0x20, 4, True,
                                              True))
        # Nothing changed by the refusal.
        self.assertEqual(struct.unpack('>H', bytes(m.uc.mem_read(
            TCD_BASE + 50 * 0x20 + CITER, 2)))[0], 64)


@unittest.skipUnless(available(), 'this Unicorn has no native audio path')
class NativeIrqTest(unittest.TestCase):

    def test_unmapped_stack_falls_back_and_python_maps_it(self):
        results = []
        for use_native in (True, False):
            m = machine()
            m.uc.mem_write(INTC1 + 0x40 + 170 - 128, b'\x06')
            s = Ssi0Dma(m, request_hz=1, instr_per_sec=10, profile=MODELS)
            if not use_native:
                s._audio = None
            new_stack = 0x40500000          # its page below is not mapped
            m.uc.reg_write(UC_M68K_REG_A7, new_stack)
            if use_native:
                self.assertIsNone(s._native_irq(170))
            s.int50_asserted = True
            self.assertTrue(s._deliver_vector170())
            results.append((cpu(m), bytes(m.uc.mem_read(new_stack - 8, 8))))
        self.assertEqual(results[0], results[1])

    def test_masked_and_blocked(self):
        m = machine()
        m.uc.mem_write(INTC1 + 0x40 + 170 - 128, b'\x06')
        s = Ssi0Dma(m, request_hz=1, instr_per_sec=10, profile=MODELS)
        m.uc.mem_write(INTC1 + 0x08, struct.pack('>Q', 1 << 42))
        self.assertEqual(s._native_irq(170), 0)
        self.assertEqual(s._native_irq(170, respect_mask=False), 6)
        m.uc.reg_write(UC_M68K_REG_SR, 0x2600)
        m.uc.mem_write(INTC1 + 0x08, b'\0' * 8)
        self.assertEqual(s._native_irq(170), 0)

    def test_replaced_raise_vector_keeps_python(self):
        m = machine()
        s = Ssi0Dma(m, request_hz=1, instr_per_sec=10, profile=MODELS)
        m.raise_vector = lambda *a, **k: False
        self.assertIsNone(s._native_irq(170))


@unittest.skipUnless(available(), 'this Unicorn has no native audio path')
class NativeRaiseTest(unittest.TestCase):
    """Machine.raise_vector: the native push against the Python one."""

    def both(self, vec, level, stack=STACK, sr=0x2104, empty=False):
        out = []
        for use_native in (True, False):
            m = machine()
            self.assertIsNotNone(m._native_raise)
            if not use_native:
                m._native_raise = None
            if empty:
                m.uc.mem_write(VBR + vec * 4, b'\0\0\0\0')
            m.uc.reg_write(UC_M68K_REG_SR, sr)
            m.uc.reg_write(UC_M68K_REG_A7, stack)
            taken = m.raise_vector(vec, level=level)
            out.append((taken, cpu(m),
                        bytes(m.uc.mem_read(stack - 8, 8))))
        self.assertEqual(out[0], out[1])
        return out[0]

    def test_interrupt(self):
        taken, (sr, a7, pc), frame = self.both(170, 6)
        self.assertTrue(taken)
        self.assertEqual((sr & 0x2700, a7, pc), (0x2600, STACK - 8, HANDLER))
        self.assertEqual(frame[:4], struct.pack('>HH', 0x4000 | (170 << 2),
                                                0x2104))

    def test_trap_keeps_the_ipl(self):
        taken, (sr, _a7, _pc), _f = self.both(100, None, sr=0x2300)
        self.assertTrue(taken)
        self.assertEqual(sr & 0x2700, 0x2300)

    def test_empty_slot(self):
        taken, _cpu, _f = self.both(100, 3, empty=True)
        self.assertFalse(taken)

    def test_unmapped_stack(self):
        taken, (_sr, a7, _pc), _f = self.both(170, 6, stack=0x40900000)
        self.assertTrue(taken)
        self.assertEqual(a7, 0x40900000 - 8)


@unittest.skipUnless(available(), 'this Unicorn has no native audio path')
class NativeSsrtTest(unittest.TestCase):

    def run_both(self, dest):
        out = []
        for use_native in (True, False):
            m = machine()
            m.uc.mem_write(BUF, bytes(range(256)) * 4)
            bank = edma_sw.SoftwareBank(m)
            self.assertIsNotNone(bank._audio)
            if not use_native:
                bank._audio = None
            calls = []
            bank.before_ssrt = lambda c: calls.append(('before', c.channel))
            bank.after_ssrt = lambda c: calls.append(('after', c.channel))
            tcd(m, 47, source=BUF, dest=dest, soff=4, doff=4, nbytes=0x40,
                citer=16, csr=0x0008)
            bank._on_ssrt(m.uc, 0, edma_sw.EDMA_SSRT, 1, 47, None)
            bank.service(0)
            out.append((calls, bytes(m.uc.mem_read(dest, 0x400)),
                        bytes(m.uc.mem_read(TCD_BASE + 47 * 0x20, 0x20)),
                        bank.ssrt_starts, bank.transfers, bank.bytes_moved,
                        bank.deferred))
        self.assertEqual(out[0], out[1])
        return out[0]

    def test_start_runs_and_shows_done(self):
        calls, data, raw, starts, transfers, moved, deferred = \
            self.run_both(RXBUF)
        self.assertEqual(calls, [('before', 47), ('after', 47)])
        self.assertEqual(data, bytes(range(256)) * 4)
        self.assertTrue(struct.unpack('>H', raw[CSR:CSR + 2])[0] & 0x80)
        self.assertEqual((starts, transfers, moved, deferred), (1, 1, 0x400, 0))

    def test_unmapped_destination_is_deferred(self):
        calls, data, raw, starts, transfers, moved, deferred = \
            self.run_both(0x40700000)
        self.assertEqual(calls, [('before', 47)])
        self.assertEqual(data, bytes(range(256)) * 4)
        self.assertEqual((starts, transfers, deferred), (1, 1, 1))


class SwitchTest(unittest.TestCase):

    def test_off_switch(self):
        import os
        old = os.environ.get('DIGIEMU_NATIVE_AUDIO')
        os.environ['DIGIEMU_NATIVE_AUDIO'] = '0'
        try:
            self.assertFalse(native.audio_available(
                Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)))
        finally:
            if old is None:
                del os.environ['DIGIEMU_NATIVE_AUDIO']
            else:
                os.environ['DIGIEMU_NATIVE_AUDIO'] = old


if __name__ == '__main__':
    unittest.main()
