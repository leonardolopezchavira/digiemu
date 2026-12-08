# pyright: reportMissingImports=false
"""patches/unicorn-2.1.4-m68k-digikit-idle.patch: the idle spins counted by
the patched Unicorn (emu/longrun.py _native_idle, emu/native.py NativeIdle)
instead of the Python do_halt hook.

A guest does a little work, then parks in `bra.s *`. A native periodic
interrupt (as the Models' PIT3) and the scheduler kick (vector 32) land in
handlers that count their calls. The same guest is stepped with the Python
hook and with the native one, with and without fast idle, with the budget
counted by a block hook and inline: after every step the spins, the budget,
the timer, the kicks and the guest's registers must be the same.
"""
import collections
import struct
import types
import unittest

from unicorn import UC_ARCH_M68K, UC_HOOK_CODE, UC_MODE_BIG_ENDIAN, Uc
from unicorn import m68k_const

from emu import longrun, native
from emu.harness import Machine

CODE = 0x10000
SPIN = CODE + 6
KICK = CODE + 0x100
TICK = CODE + 0x200
DATA = 0x40000000
VBR = DATA
ICR = DATA + 0x400
IMR = DATA + 0x408
STACK = DATA + 0x8000
VEC, SRC = 208, 16


def reg(name):
    return getattr(m68k_const, 'UC_M68K_REG_' + name)


def words(*ws):
    return b''.join(struct.pack('>H', w) for w in ws)


class FakeTx:
    """A UART8 transmit channel with completions to hand over."""

    on_pending = None

    def __init__(self, m):
        self.m = m
        self._pending = 0
        self.delivered = 0

    @property
    def pending(self):
        return self._pending

    @pending.setter
    def pending(self, v):
        self._pending = v
        if self.on_pending is not None:
            self.on_pending(v)

    def deliver(self):
        if not self.pending:
            return False
        self.pending -= 1
        self.delivered += 1
        return True


class Rig:
    def __init__(self, use_native, fast_idle, inline, idle_yield=5000):
        uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        uc.ctl_set_cpu_model(m68k_const.UC_CPU_M68K_CFV4E)
        uc.mem_map(CODE, 0x10000)
        uc.mem_map(DATA, 0x10000)
        # addq.l #1,d1 ; addq.l #1,d1 ; addq.l #1,d1 ; bra.s * (at SPIN)
        uc.mem_write(CODE, words(0x5281, 0x5281, 0x5281, 0x60FE))
        uc.mem_write(KICK, words(0x5282, 0x4E73))       # addq.l #1,d2; rte
        uc.mem_write(TICK, words(0x5283, 0x4E73))       # addq.l #1,d3; rte
        uc.mem_write(VBR + 32 * 4, struct.pack('>I', KICK))
        uc.mem_write(VBR + VEC * 4, struct.pack('>I', TICK))
        uc.mem_write(ICR, bytes([3]))
        uc.mem_write(IMR, struct.pack('>Q', 0))
        uc.reg_write(reg('SR'), 0x2000)
        uc.reg_write(reg('A7'), STACK)
        native.enable_options(uc, native.NATIVE_RTE)
        m = types.SimpleNamespace(uc=uc, ctlregs={0x801: VBR}, srtrap=None,
                                  _ensure_frame=lambda sp, n: None)
        m.raise_vector = lambda vec, **kw: Machine.raise_vector(m, vec, **kw)
        self.m = m
        self.uc = uc
        self.ev = {'stand_ins': collections.Counter()}
        self.tx = FakeTx(m)
        if use_native:
            self.spins = longrun._native_idle(m, [SPIN], idle_yield,
                                              fast_idle, self.tx, self.ev)
            assert self.spins is not None
        else:
            self.spins = {'n': 0}
            uc.hook_add(UC_HOOK_CODE,
                        longrun.python_idle(m, self.ev, self.spins,
                                            idle_yield, fast_idle, self.tx),
                        begin=SPIN, end=SPIN)
        import os
        old = os.environ.get('DIGIEMU_INLINE_BUDGET')
        os.environ['DIGIEMU_INLINE_BUDGET'] = '1' if inline else '0'
        try:
            self.stepper = longrun._FastStepper(m, timer=True)
        finally:
            if old is None:
                del os.environ['DIGIEMU_INLINE_BUDGET']
            else:
                os.environ['DIGIEMU_INLINE_BUDGET'] = old
        m._fast_stepper_obj = self.stepper
        t = self.stepper.timer
        t.vbr, t.vec, t.icr, t.imr, t.src = VBR, VEC, ICR, IMR, SRC
        t.period = 700.0
        self.pc = CODE

    def step(self, instrs):
        self.stepper.run(self.pc, instrs)
        self.pc = self.uc.reg_read(reg('PC'))
        t = self.stepper.timer
        if self.stepper._sync:
            self.stepper._sync()
        return (self.spins['n'], self.stepper.blocks, self.stepper.left,
                t.clock, t.next, t.fired, self.ev['stand_ins']['idle_yield'],
                self.tx.delivered, self.pc, self.uc.reg_read(reg('SR')),
                self.uc.reg_read(reg('A7')), self.uc.reg_read(reg('D1')),
                self.uc.reg_read(reg('D2')), self.uc.reg_read(reg('D3')))


@unittest.skipUnless(native.idle_available(Uc(UC_ARCH_M68K,
                                               UC_MODE_BIG_ENDIAN)),
                     'Unicorn without the digikit idle patch')
class NativeIdleTest(unittest.TestCase):
    def both(self, fast_idle, inline, steps=60, size=3000):
        rigs = [Rig(False, fast_idle, inline), Rig(True, fast_idle, inline)]
        out = []
        for k in range(steps):
            if k % 7 == 3:
                for rig in rigs:
                    rig.tx.pending += 2       # completions queue up
            if k == 30:
                for rig in rigs:              # back to the work, once
                    rig.pc = CODE
            states = [rig.step(size + 37 * (k % 5)) for rig in rigs]
            self.assertEqual(states[0], states[1], 'step %d' % k)
            out.append(states[1])
        return rigs, out

    def test_fast_idle_inline(self):
        rigs, out = self.both(True, True)
        last = out[-1]
        self.assertGreater(last[5], 10)          # the timer ticked
        self.assertGreater(last[6], 5)           # the scheduler was kicked
        self.assertEqual(last[6], last[12])      # each kick entered once
        self.assertGreater(last[7], 10)          # tx completions delivered
        self.assertEqual(last[10], STACK)        # every frame popped

    def test_fast_idle_block_hook(self):
        self.both(True, False)

    def test_without_fast_idle(self):
        rigs, out = self.both(False, True, steps=20)
        self.assertGreater(out[-1][0], 1000)     # every pass counted

    def test_python_is_called_only_when_needed(self):
        rigs, _ = self.both(True, True)
        s = rigs[1].spins.native.state
        self.assertEqual(s.yields, rigs[1].ev['stand_ins']['idle_yield'])
        self.assertLess(s.callbacks, s.passes)

    def test_the_switch_turns_it_off(self):
        import os
        old = os.environ.get('DIGIEMU_NATIVE_IDLE')
        os.environ['DIGIEMU_NATIVE_IDLE'] = '0'
        try:
            uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
            m = types.SimpleNamespace(uc=uc)
            self.assertIsNone(longrun._native_idle(m, [SPIN], 10, True,
                                                   None, {}))
        finally:
            if old is None:
                del os.environ['DIGIEMU_NATIVE_IDLE']
            else:
                os.environ['DIGIEMU_NATIVE_IDLE'] = old


if __name__ == '__main__':
    unittest.main()
