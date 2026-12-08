# pyright: reportMissingImports=false
"""patches/unicorn-2.1.4-m68k-digikit-panel.patch: the Models' panel scan
answered by the patched Unicorn (emu/modelboard.py NativeModelPanel,
emu/native.py) instead of a Python hook per access.

A guest program does what the firmware's scan does each frame (select column
0, read each column and the pad ADC, select the next, drive the LED rows,
poll PIT1's PCSR) and stores everything it reads. The same program and the
same input script run once against the Python ModelPanel and once against
the native one, and every byte the guest read, the LEDs lit and the saved
state must be the same, frame for frame.
"""
import struct
import unittest

from unicorn import UC_ARCH_M68K, UC_MODE_BIG_ENDIAN, Uc

from emu import modelboard, native

CODE = 0x10000
BUF = 0x20000
PAGE = 0x1000


class RealMachine:
    """The parts of a Machine that ModelPanel.install and _pit1_delay use."""

    def __init__(self):
        self.uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        self.uc.mem_map(CODE, 0x10000)
        self.uc.mem_map(BUF, 0x10000)
        self.mapped = set()

    def ensure(self, addr):
        page = addr & ~(PAGE - 1)
        if page not in self.mapped:
            self.uc.mem_map(page, PAGE)
            self.mapped.add(page)


def _w_imm_abs(value, addr):          # move.w #value,(addr).l
    return struct.pack('>HHI', 0x33FC, value & 0xFFFF, addr)


def _b_abs_post(addr):                # move.b (addr).l,(a0)+
    return struct.pack('>HI', 0x10F9, addr)


def _w_abs_post(addr):                # move.w (addr).l,(a0)+
    return struct.pack('>HI', 0x30F9, addr)


def frame_program(leds):
    """One scan frame; `leds` is the 7 LED row bytes to drive."""
    code = struct.pack('>HI', 0x41F9, BUF)              # lea BUF,a0
    code += _w_imm_abs(0x0001, modelboard.PANEL_DATA)    # column 0
    for n in range(8):
        code += _b_abs_post(modelboard.PANEL_DATA)
        code += _w_abs_post(modelboard.ADC_RESULT)
        code += _w_imm_abs((((n + 1) & 7) << 5) | 1, modelboard.PANEL_DATA)
    for row, bits in enumerate(leds):
        code += _w_imm_abs(0xFFFF, modelboard.PANEL)
        code += _w_imm_abs((bits << 8) | (row << 5), modelboard.PANEL_DATA)
    code += _w_imm_abs(0x0000, modelboard.PCSR1)
    code += _w_abs_post(modelboard.PCSR1)
    return code


READ_BYTES = 8 * 3 + 2


class Rig:
    def __init__(self, native_panel):
        self.m = RealMachine()
        if native_panel:
            self.panel = modelboard.NativeModelPanel().install(self.m)
        else:
            modelboard._pit1_delay(self.m)
            self.panel = modelboard.ModelPanel().install(self.m)

    def frame(self, leds):
        code = frame_program(leds)
        self.m.uc.mem_write(CODE, code)
        self.m.uc.emu_start(CODE, CODE + len(code))
        return bytes(self.m.uc.mem_read(BUF, READ_BYTES))


def leds_for(frame):
    return [(0xFF ^ (1 << ((frame + row) % 8))) if (frame + row) % 3 else 0xFF
            for row in range(7)]


# frame -> input to queue before it: (method, args)
SCRIPT = {
    1: [('key', (0, 2, True))],
    2: [('key', (0, 2, False))],                 # a quick release: held 4
    3: [('turn', (5, 3)), ('pad', (1, 127))],
    6: [('turn', (5, -2)), ('key', (3, 7, True))],
    9: [('pad', (1, 0)), ('turn', (15, 1))],
    12: [('key', (1, 0, True)), ('key', (1, 0, False)), ('key', (1, 0, True))],
    20: [('release_all', ())],
    30: [('pad', (5, 40)), ('pad', (5, 0))],
}


@unittest.skipUnless(native.panel_available(Uc(UC_ARCH_M68K,
                                                UC_MODE_BIG_ENDIAN)),
                     'Unicorn without the digikit panel patch')
class NativePanelTest(unittest.TestCase):
    def run_both(self, frames, restore_at=None):
        rigs = [Rig(False), Rig(True)]
        for f in range(frames):
            if restore_at == f:
                # The native side continues from the Python side's state.
                state = rigs[0].panel.checkpoint_state()
                rigs[1] = Rig(True)
                rigs[1].panel.restore_checkpoint_state(state)
                rigs[1].panel._key_want = {k: list(v) for k, v in
                                           rigs[0].panel._key_want.items()}
                rigs[1].panel._key_since = dict(rigs[0].panel._key_since)
                rigs[1].panel._pad_want = {k: list(v) for k, v in
                                           rigs[0].panel._pad_want.items()}
                rigs[1].panel._pad_since = dict(rigs[0].panel._pad_since)
                rigs[1].panel._turns = list(rigs[0].panel._turns)
                rigs[1].panel._turn_since = list(rigs[0].panel._turn_since)
                rigs[1].panel._input()
            for rig in rigs:
                for name, args in SCRIPT.get(f, ()):
                    getattr(rig.panel, name)(*args)
            reads = [rig.frame(leds_for(f)) for rig in rigs]
            self.assertEqual(reads[0], reads[1], 'frame %d' % f)
            self.assertEqual(rigs[0].panel.lit(), rigs[1].panel.lit())
            self.assertEqual(rigs[0].panel.checkpoint_state(),
                             rigs[1].panel.checkpoint_state(), 'frame %d' % f)
            self.assertEqual(rigs[0].panel.led_version > 0,
                             rigs[1].panel.led_version > 0)
        return rigs

    def test_the_guest_reads_the_same_frame_for_frame(self):
        rigs = self.run_both(50)
        # release_all at frame 20 let everything go; PIT1's PIF reads set.
        self.assertEqual(list(rigs[1].panel.keys), [0, 0, 0, 0])
        self.assertEqual(rigs[1].frame(leds_for(0))[-1] & 4, 4)

    def test_input_reaches_the_reads(self):
        rig = Rig(True)
        rig.panel.key(0, 2, True)
        first = rig.frame(leds_for(0))
        self.assertEqual(first[0], 1 << 2)
        rig.panel.pad(0, 127)
        second = rig.frame(leds_for(1))
        self.assertGreater(struct.unpack('>H', second[1:3])[0],
                           modelboard.PAD_ARM)

    def test_no_callback_without_input(self):
        rig = Rig(True)
        for f in range(10):
            rig.frame(leds_for(f))
        counts = rig.panel.counts()
        self.assertEqual(counts['frames'], 10)
        self.assertEqual(counts['reads'], 80)
        self.assertEqual(counts['adc_reads'], 80)
        self.assertEqual(counts['callbacks'], 0)
        rig.panel.key(2, 1, True)
        rig.frame(leds_for(10))
        self.assertEqual(rig.panel.counts()['callbacks'], 1)
        self.assertEqual(rig.panel._s.pending, 0)

    def test_a_restored_state_carries_on_the_same(self):
        self.run_both(40, restore_at=7)

    def test_the_switch_turns_it_off(self):
        import os
        m = RealMachine()
        old = os.environ.get('DIGIEMU_NATIVE_PANEL')
        os.environ['DIGIEMU_NATIVE_PANEL'] = '0'
        try:
            self.assertFalse(modelboard.use_native(m))
        finally:
            if old is None:
                del os.environ['DIGIEMU_NATIVE_PANEL']
            else:
                os.environ['DIGIEMU_NATIVE_PANEL'] = old
        self.assertTrue(modelboard.use_native(m))


if __name__ == '__main__':
    unittest.main()
