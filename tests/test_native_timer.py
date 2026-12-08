# pyright: reportMissingImports=false
"""patches/unicorn-2.1.4-m68k-digikit-timer.patch: a periodic interrupt
counted and delivered inside the native block budget (emu/native.py,
Pits.use_native).

A two-instruction loop is interrupted by a handler that counts its calls and
returns. The timer must deliver once per period while the interrupt is
enabled and unmasked, hold a tick while the CPU's mask refuses it, drop
(and count) one the INTC disables, and enter the handler both straight (no
SR trampoline) and through Machine.install_srtrap_rts's trampolines.
"""

import struct
import types
import unittest

from unicorn import UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, Uc
from unicorn import m68k_const

from emu import native
from emu.harness import Machine, SRTRAP_STRIDE

CODE = 0x10000
HANDLER = CODE + 0x100
DATA = 0x40000000
VBR = DATA
ICR = DATA + 0x400
IMR = DATA + 0x408
STACK = DATA + 0x8000
TRAP = 0x10000000
VEC = 208
SRC = 16


def reg(name):
    return getattr(m68k_const, 'UC_M68K_REG_' + name)


def words(*ws):
    return b''.join(struct.pack('>H', w) for w in ws)


@unittest.skipUnless(
    native.timer_available(Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)),
    'this Unicorn has no native timer')
class NativeTimerTest(unittest.TestCase):
    INLINE = False

    def machine(self, sr=0x2000, level=3, masked=False, trampoline=False):
        uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        uc.ctl_set_cpu_model(m68k_const.UC_CPU_M68K_CFV4E)
        uc.mem_map(CODE, 0x10000)
        uc.mem_map(DATA, 0x10000)
        uc.mem_write(CODE, words(0x5281, 0x60FC))       # addq.l #1,d1; bra
        uc.mem_write(HANDLER, words(0x5282, 0x4E73))    # addq.l #1,d2; rte
        uc.mem_write(VBR + VEC * 4, struct.pack('>I', HANDLER))
        uc.mem_write(ICR, bytes([level]))
        imr = (1 << SRC) if masked else 0
        uc.mem_write(IMR, struct.pack('>Q', imr))
        uc.reg_write(reg('SR'), sr)      # before A7: SR can bank the stack
        uc.reg_write(reg('A7'), STACK)
        native.enable_options(uc, native.NATIVE_RTE)
        nb = native.NativeBudgetTimer(uc, inline=self.INLINE)
        t = nb.timer
        t.vbr, t.vec, t.icr, t.imr, t.src = VBR, VEC, ICR, IMR, SRC
        t.stride = SRTRAP_STRIDE
        if trampoline:
            uc.mem_map(TRAP, 0x100000)
            fake = types.SimpleNamespace(uc=uc, srtrap=TRAP)
            t.tramp = Machine.install_srtrap_rts(fake)
        return uc, nb

    def run_blocks(self, uc, nb, blocks):
        nb.state.left = blocks
        nb.state.blocks = 0
        uc.emu_start(CODE, 0)

    def test_one_delivery_per_period(self):
        uc, nb = self.machine()
        nb.timer.period = 100.0
        self.run_blocks(uc, nb, 10_000)
        calls = uc.reg_read(reg('D2'))
        self.assertEqual(calls, nb.timer.fired)
        self.assertIn(calls, range(97, 101))
        self.assertEqual(nb.timer.missed, 0)
        self.assertEqual(uc.reg_read(reg('A7')), STACK)   # every frame popped

    def test_the_cpu_mask_holds_the_tick(self):
        uc, nb = self.machine(sr=0x2700)
        nb.timer.period = 100.0
        self.run_blocks(uc, nb, 1_000)
        self.assertEqual(uc.reg_read(reg('D2')), 0)
        self.assertEqual(nb.timer.pending, 1)
        self.assertGreater(nb.timer.missed, 0)          # merged into the wait

    def test_the_intc_mask_drops_it(self):
        uc, nb = self.machine(masked=True)
        nb.timer.period = 100.0
        self.run_blocks(uc, nb, 1_000)
        self.assertEqual(uc.reg_read(reg('D2')), 0)
        self.assertEqual(nb.timer.pending, 0)
        self.assertGreater(nb.timer.missed, 0)

    def test_off_delivers_nothing(self):
        uc, nb = self.machine()
        self.run_blocks(uc, nb, 1_000)
        self.assertEqual(nb.timer.fired, 0)
        self.assertEqual(nb.timer.next, -1.0)

    def test_through_the_trampoline(self):
        uc, nb = self.machine(trampoline=True)
        nb.timer.period = 100.0
        self.run_blocks(uc, nb, 10_000)
        calls = uc.reg_read(reg('D2'))
        self.assertEqual(calls, nb.timer.fired)
        self.assertIn(calls, range(97, 101))
        self.assertEqual(uc.reg_read(reg('A7')), STACK)
        # The loop's own counter survived every entry (d0 is the scratch).
        self.assertGreater(uc.reg_read(reg('D1')), 1000)


@unittest.skipUnless(
    native.inline_available(Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)),
    'this Unicorn has no inline budget')
class InlineTimerTest(NativeTimerTest):
    """The same, counted by the generated code
    (patches/unicorn-2.1.4-m68k-digikit-inline-budget.patch)."""
    INLINE = True

    def state(self, uc, nb):
        t, b = nb.timer, nb.state
        return (b.blocks, b.left, t.clock, t.next, t.fired, t.missed,
                t.pending, uc.reg_read(reg('PC')), uc.reg_read(reg('SR')),
                uc.reg_read(reg('A7')),
                uc.reg_read(reg('D1')), uc.reg_read(reg('D2')))

    def both(self, steps, period, **kw):
        out = []
        for inline in (False, True):
            self.INLINE = inline
            uc, nb = self.machine(**kw)
            nb.timer.period = period
            pc, seen = CODE, []
            for n in steps:
                nb.state.left = n
                nb.state.blocks = 0
                uc.emu_start(pc, 0)
                pc = uc.reg_read(reg('PC'))
                seen.append(self.state(uc, nb))
            out.append(seen)
        self.INLINE = True
        return out

    def test_block_for_block_as_the_hook(self):
        hook, inline = self.both([1, 2, 3, 97, 1000, 5, 4096, 1], 100.0)
        self.assertEqual(hook, inline)

    def test_block_for_block_with_the_trampoline(self):
        hook, inline = self.both([7, 333, 1000, 1, 2500], 37.5,
                                 trampoline=True)
        self.assertEqual(hook, inline)

    def test_block_for_block_while_masked(self):
        hook, inline = self.both([50, 500, 3], 10.0, sr=0x2700)
        self.assertEqual(hook, inline)

    def test_a_budget_is_exact(self):
        uc, nb = self.machine()
        for n in (1, 2, 1000, 65537):
            self.run_blocks(uc, nb, n)
            self.assertEqual((nb.state.blocks, nb.state.left), (n, 0))

    def test_a_write_from_a_hook_ends_the_step(self):
        # As emu/ssi.py does with `stepper.left = 0`: sync, write, sync.
        from unicorn import UC_HOOK_CODE
        uc, nb = self.machine()
        seen = []

        def on_code(uc_, addr, size, data):
            nb.sync()
            seen.append(nb.state.blocks)
            if nb.state.blocks >= 500:
                nb.state.left = 0
                nb.sync()
        uc.hook_add(UC_HOOK_CODE, on_code, begin=CODE, end=CODE)
        self.run_blocks(uc, nb, 100_000)
        self.assertEqual(seen[:3], [1, 2, 3])        # exact mid-run reads
        self.assertEqual(nb.state.blocks, 500)


if __name__ == '__main__':
    unittest.main()
