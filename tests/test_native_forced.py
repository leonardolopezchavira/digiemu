# pyright: reportMissingImports=false
"""patches/unicorn-2.1.4-m68k-digikit-forced.patch: the INTC force registers
watched, and their sources delivered, by the patched Unicorn from the inline
block budget (emu/intfrc.py ForcedInterrupts.use_native, emu/native.py)
instead of a Python write hook and step-boundary delivery.

A guest forces INTC1 source 2 (the Models' scan interrupt) and loops; the
handler clears the bit, counts and returns. Delivered once per assertion,
held while the CPU's IPL refuses it, retired at level 0, through the SR
trampolines too, and the same counts as the Python model over the same run.
"""
import os
import struct
import types
import unittest

from unicorn import UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, Uc
from unicorn import m68k_const

from emu import intfrc, longrun, native
from emu.harness import Machine, SRTRAP_STRIDE

CODE = 0x10000
LOOP = CODE + 10
HANDLER = CODE + 0x100
DATA = 0x40000000
VBR = DATA
STACK = DATA + 0x8000
INTC1, FIRST, SRC = 0xFC04C000, 128, 2
INTFRCL = INTC1 + intfrc.INTFRCL
TRAP = 0x10000000


def reg(name):
    return getattr(m68k_const, 'UC_M68K_REG_' + name)


def words(*ws):
    return b''.join(struct.pack('>H', w) for w in ws)


class Rig:
    def __init__(self, use_native, level=3, sr=0x2000, trampoline=False):
        old = os.environ.get('DIGIEMU_NATIVE_FORCED')
        os.environ['DIGIEMU_NATIVE_FORCED'] = '1' if use_native else '0'
        try:
            self._build(level, sr, trampoline)
        finally:
            if old is None:
                del os.environ['DIGIEMU_NATIVE_FORCED']
            else:
                os.environ['DIGIEMU_NATIVE_FORCED'] = old

    def _build(self, level, sr, trampoline):
        uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        uc.ctl_set_cpu_model(m68k_const.UC_CPU_M68K_CFV4E)
        uc.mem_map(CODE, 0x10000)
        uc.mem_map(DATA, 0x10000)
        uc.mem_map(INTC1, 0x1000)
        # move.l #4,INTFRCL ; loop: addq.l #1,d1 ; bra.s loop
        uc.mem_write(CODE, words(0x23FC) + struct.pack('>II', 1 << SRC, INTFRCL)
                     + words(0x5281, 0x60FC))
        # clr.l INTFRCL ; addq.l #1,d2 ; rte
        uc.mem_write(HANDLER, words(0x42B9) + struct.pack('>I', INTFRCL)
                     + words(0x5282, 0x4E73))
        uc.mem_write(VBR + (FIRST + SRC) * 4, struct.pack('>I', HANDLER))
        uc.mem_write(INTC1 + 0x40 + SRC, bytes([level]))
        uc.reg_write(reg('SR'), sr)
        uc.reg_write(reg('A7'), STACK)
        native.enable_options(uc, native.NATIVE_RTE)
        m = types.SimpleNamespace(uc=uc, ctlregs={0x801: VBR}, srtrap=None,
                                  _ensure_frame=lambda sp, n: None)
        if trampoline:
            uc.mem_map(TRAP, 0x100000)
            m.srtrap = TRAP
            m.install_srtrap_rts = lambda: Machine.install_srtrap_rts(m)
        m.raise_vector = lambda vec, **kw: Machine.raise_vector(m, vec, **kw)
        self.m, self.uc = m, uc
        self.forced = intfrc.ForcedInterrupts(m, sources=(SRC,), base=INTC1,
                                              first_vector=FIRST)
        self.stepper = longrun._FastStepper(m, timer=True)
        m._fast_stepper_obj = self.stepper
        self.pc = CODE
        self.done = 0

    def step(self, instrs=2000):
        """One spin() step: run, then service (as spin does)."""
        step = self.forced.step(self.done, None) or instrs
        step = min(step, instrs)
        self.done += self.stepper.run(self.pc, step)
        self.forced.service(self.done)
        self.pc = self.uc.reg_read(reg('PC'))

    def calls(self):
        return self.uc.reg_read(reg('D2'))


@unittest.skipUnless(native.forced_available(Uc(UC_ARCH_M68K,
                                                 UC_MODE_BIG_ENDIAN)),
                     'Unicorn without the digikit forced patch')
class NativeForcedTest(unittest.TestCase):
    def test_it_goes_native_with_the_inline_budget(self):
        rig = Rig(True)
        self.assertIsNotNone(rig.forced._native)
        self.assertIsNone(Rig(False).forced._native)

    def test_once_per_assertion(self):
        for use_native in (False, True):
            rig = Rig(use_native)
            for _ in range(20):
                rig.step()
            self.assertEqual(rig.calls(), 1, use_native)
            self.assertEqual(rig.forced.fired[SRC], 1)
            self.assertEqual(rig.forced.asserted, set())
            rig.pc = CODE                  # force it again
            for _ in range(20):
                rig.step()
            self.assertEqual(rig.calls(), 2, use_native)
            self.assertEqual(rig.uc.reg_read(reg('A7')), STACK)
            self.assertGreater(rig.uc.reg_read(reg('D1')), 1000)

    def test_the_ipl_holds_it_until_it_drops(self):
        rig = Rig(True, sr=0x2300)            # level 3 refuses level 3
        for _ in range(10):
            rig.step()
        self.assertEqual(rig.calls(), 0)
        self.assertEqual(rig.forced.asserted, {SRC})
        self.assertEqual(rig.forced.delivered, set())
        rig.uc.reg_write(reg('SR'), 0x2200)
        rig.step()
        self.assertEqual(rig.calls(), 1)

    def test_level_zero_is_retired(self):
        rig = Rig(True, level=0)
        for _ in range(10):
            rig.step()
        self.assertEqual(rig.calls(), 0)
        self.assertEqual(rig.forced.delivered, {SRC})

    def test_through_the_trampoline(self):
        rig = Rig(True, trampoline=True)
        for _ in range(20):
            rig.step()
        rig.pc = CODE
        for _ in range(20):
            rig.step()
        self.assertEqual(rig.calls(), 2)
        self.assertEqual(rig.uc.reg_read(reg('A7')), STACK)
        # Entered at the handler's level, and back to the loop's afterwards.
        self.assertEqual(rig.uc.reg_read(reg('SR')) & 0x0700, 0)

    def test_checkpoint_round_trip(self):
        rig = Rig(True, sr=0x2300)
        rig.step()
        state = rig.forced.checkpoint_state()
        self.assertEqual(state['asserted'], [SRC])
        other = Rig(True)
        other.forced.restore_checkpoint_state(state)
        self.assertEqual(other.forced.asserted, {SRC})
        self.assertEqual(other.forced._native.state.asserted, 1 << SRC)

    def test_the_switch_turns_it_off(self):
        self.assertIsNone(Rig(False).forced._native)


if __name__ == '__main__':
    unittest.main()
