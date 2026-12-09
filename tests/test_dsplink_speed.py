"""emu/dsplink.py's render speed-ups, on the stand-in section 7 of
tests/test_dsplink.py (no firmware):

  * the trampoline skip (DIGIEMU_DSP_TRAMPOLINE): a vector-96 handler that
    is `movea.l #imm,An; jmp target` is taken straight to the target with
    An set, so its code never runs from the data page it sits on;
  * the inline block budget (DIGIEMU_DSP_INLINE): the DSP's render budget
    counted by the generated code instead of a block hook, on the render
    thread too.

Each must leave what the DSP computes unchanged.
"""
import os
import struct
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from emu import dsplink, native  # noqa: E402
from test_dsplink import (COUNTER, DSP_HANDLER, _guest_byte,  # noqa: E402
                          _main, _section7)

REAL_HANDLER = 0x40000d00
IMM = 0x12345678


def _section7_trampoline():
    """_section7 with its vector-96 handler behind a trampoline:
    `movea.l #IMM,a2; jmp REAL_HANDLER`, and a handler that counts renders
    and stores a2 next to the count."""
    img = bytearray(_section7())

    def put(addr, code):
        img[addr - dsplink.DSP_LOAD:addr - dsplink.DSP_LOAD + len(code)] = code
    put(DSP_HANDLER, b'\x24\x7c' + struct.pack('>I', IMM)        # movea.l #,a2
        + b'\x4e\xf9' + struct.pack('>I', REAL_HANDLER))          # jmp
    put(REAL_HANDLER, b'\x52\xb9' + struct.pack('>I', COUNTER)   # addq #1
        + b'\x23\xca' + struct.pack('>I', COUNTER + 4)            # move.l a2,
        + b'\x4e\x73')                                            # rte
    return bytes(img)


def _boot(section7, skip=None, inline=None):
    env = {}
    if inline is not None:
        env['DIGIEMU_DSP_INLINE'] = '1' if inline else '0'
    with mock.patch.dict(os.environ, env):
        m = _main()
        cpu = dsplink.DspCpu(m, section7, request_sem=0x4137b70c)
        if skip is not None:
            cpu._skip_trampoline = skip
        _guest_byte(m, dsplink.RESET_SET, dsplink.RESET_BIT)
        done = 0
        for _ in range(50):
            done += dsplink.BOOT_SLICE
            cpu.service(done)
            if cpu.booted:
                break
    assert cpu.booted
    return m, cpu


def _render(m, cpu, n, base=10_000_000):
    for k in range(1, n + 1):
        _guest_byte(m, dsplink.PA4_SET if k % 2 else dsplink.PA4_CLR,
                    dsplink.PA4_BIT if k % 2 else 0xFF & ~dsplink.PA4_BIT)
        cpu.service(base + k)
    cpu.wait_idle()


class TrampolineSkipTest(unittest.TestCase):
    def test_skipped_with_the_register_set(self):
        m, cpu = _boot(_section7_trampoline(), skip=True)
        _render(m, cpu, 3)
        self.assertEqual(cpu.renders, 3)
        self.assertEqual(cpu.fired['trampoline_skipped'], 3)
        self.assertEqual(m.peek(dsplink.WINDOW + COUNTER, 8),
                         struct.pack('>II', 3, IMM))

    def test_off_runs_the_trampoline_to_the_same_result(self):
        m, cpu = _boot(_section7_trampoline(), skip=False)
        _render(m, cpu, 3)
        self.assertEqual(cpu.fired['trampoline_skipped'], 0)
        self.assertEqual(m.peek(dsplink.WINDOW + COUNTER, 8),
                         struct.pack('>II', 3, IMM))

    def test_a_plain_handler_is_left_alone(self):
        m, cpu = _boot(_section7(), skip=True)
        _render(m, cpu, 2)
        self.assertEqual(cpu.fired['trampoline_skipped'], 0)
        self.assertEqual(m.peek(dsplink.WINDOW + COUNTER, 4),
                         struct.pack('>I', 2))

    def test_the_environment_switch(self):
        code = ('import os; os.environ["DIGIEMU_DSP_TRAMPOLINE"] = "0"; '
                'from emu import dsplink; '
                'print(dsplink.DspCpu._skip_trampoline)')
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run([sys.executable, '-c', code], cwd=root,
                             capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), 'False')


@unittest.skipUnless(native.inline_thread_safe(_main().uc),
                     'needs the emac-inline Unicorn patch')
class InlineBudgetTest(unittest.TestCase):
    def test_inline_and_hook_budgets_render_the_same(self):
        results = []
        for inline in (True, False):
            m, cpu = _boot(_section7_trampoline(), skip=False, inline=inline)
            self.assertEqual(cpu._budget is not None
                             and cpu._budget.hook.value == 0, inline)
            _render(m, cpu, 4)
            results.append((cpu.renders, cpu.dsp_instructions,
                            m.peek(dsplink.WINDOW + COUNTER, 8)))
        self.assertEqual(results[0], results[1])

    def test_inline_budget_renders_on_a_thread(self):
        # The budget is switched on from the main thread and the renders run
        # on the render thread: the engine must not carry the main thread's
        # JIT write-protect state across (fixed in
        # unicorn-2.1.4-m68k-digikit-emac-inline.patch).
        m, cpu = _boot(_section7(), inline=True)
        cpu.start_thread()
        try:
            _render(m, cpu, 6, base=20_000_000)
            self.assertIsNone(cpu.error)
            self.assertEqual(cpu.renders, 6)
            self.assertEqual(m.peek(dsplink.WINDOW + COUNTER, 4),
                             struct.pack('>I', 6))
        finally:
            cpu.close()


if __name__ == '__main__':
    unittest.main()
