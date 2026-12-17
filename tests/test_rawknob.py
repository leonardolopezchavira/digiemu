"""Screens that read a knob's raw count (emu/rawknob.py) and the window's
wheel handling (DigitaktPanel._wheel), without firmware or a window."""
import os
import struct
import unittest
from unittest import mock

from unicorn import Uc, UC_ARCH_M68K, UC_MODE_BIG_ENDIAN
from unicorn.m68k_const import UC_M68K_REG_A7, UC_M68K_REG_D0

from emu import device, rawknob

try:
    from emu import dtpanel
except ImportError:                       # no tkinter: the wheel tests skip
    dtpanel = None

DEVICES = os.path.join(os.path.dirname(__file__), '..', 'devices')
DIGITAKT_153 = '9bdd44bb6102fb25c143cfab97bc92b7a89c463f795d3112dce89771e29bcc92'
DIGITONE_144 = 'd4f200d04484333d82822db7744e6484d0def8f2db8ddf55ee2b780cc13c9659'
NAMEVIEW_SITE = 0x400c60f6          # move.l d0,-(a7), after jsr $400c0256
STACK = 0x40100000


class ScaleTest(unittest.TestCase):
    def test_a_notch_of_four_counts_is_one_step(self):
        self.assertEqual(rawknob.scale(4, 4), 1)
        self.assertEqual(rawknob.scale(-4 & 0xffffffff, 4), -1)
        self.assertEqual(rawknob.scale(32, 4), 8)     # pushed: x8
        self.assertEqual(rawknob.scale(30, 4), 8)     # the parser's clamp
        self.assertEqual(rawknob.scale(-30 & 0xffffffff, 4), -8)
        self.assertEqual(rawknob.scale(1, 4), 1)      # never rounds to 0
        self.assertEqual(rawknob.scale(0, 4), 0)
        self.assertEqual(rawknob.scale(5, 1), 5)


class HookTest(unittest.TestCase):
    def test_the_name_editor_sees_one_letter_a_notch(self):
        uc = Uc(UC_ARCH_M68K, UC_MODE_BIG_ENDIAN)
        uc.mem_map(0x40000000, 0x200000)
        uc.mem_write(NAMEVIEW_SITE, b'\x2f\x00\x4e\x71')   # move.l d0,-(a7)
        self.assertEqual(rawknob.install(uc, (NAMEVIEW_SITE,), 4), 1)
        for count, want in ((4, 1), (-4, -1), (12, 3), (32, 8)):
            uc.reg_write(UC_M68K_REG_A7, STACK)
            uc.reg_write(UC_M68K_REG_D0, count & 0xffffffff)
            uc.emu_start(NAMEVIEW_SITE, NAMEVIEW_SITE + 2, count=1)
            pushed = struct.unpack('>i', uc.mem_read(STACK - 4, 4))[0]
            self.assertEqual(pushed, want)

    def test_one_count_a_notch_adds_no_hooks(self):
        uc = mock.Mock()
        self.assertEqual(rawknob.install(uc, (NAMEVIEW_SITE,), 1), 0)
        uc.hook_add.assert_not_called()

    def test_the_digitakt_153_file_names_the_name_editor(self):
        dt = device.load(os.path.join(DEVICES, 'digitakt.toml'))
        cfg = rawknob.config_for(dt, DIGITAKT_153)
        self.assertIn(NAMEVIEW_SITE, cfg['sites'])
        self.assertIsNone(rawknob.config_for(dt, '0' * 64))

    def test_the_digitone_144_file_names_the_name_editor(self):
        dn = device.load(os.path.join(DEVICES, 'digitone.toml'))
        cfg = rawknob.config_for(dn, DIGITONE_144)
        self.assertIn(0x400e1c56, cfg['sites'])


class FakePanel:
    _wheel = dtpanel.DigitaktPanel._wheel if dtpanel else None

    def __init__(self, counts=4):
        self.emu = mock.Mock()
        self.emu.device.encoder_counts = counts
        self._wheel_acc, self._wheel_last, self.turns = {}, {}, []

    def turn(self, code, step, event=None):
        self.turns.append(step)


def wheel(panel, delta):
    panel._wheel(9, mock.Mock(delta=delta))


@unittest.skipIf(dtpanel is None, 'emu.dtpanel needs tkinter')
class WheelTest(unittest.TestCase):
    def test_a_macos_swipe_is_one_notch_a_gap(self):
        panel = FakePanel()
        clock = [100.0]
        with mock.patch.object(dtpanel.sys, 'platform', 'darwin'), \
                mock.patch.object(dtpanel.tk, 'TkVersion', 8.6), \
                mock.patch.object(dtpanel.time, 'monotonic',
                                  lambda: clock[0]):
            for _ in range(40):                 # 40 events in 0.4 s
                wheel(panel, 1)
                clock[0] += 0.01
            self.assertEqual(panel.turns, [1] * 4)
            wheel(panel, -1)                    # a reversal goes at once
            self.assertEqual(panel.turns[-1], -1)

    def test_models_keep_every_event(self):
        panel = FakePanel(counts=1)
        with mock.patch.object(dtpanel.sys, 'platform', 'darwin'), \
                mock.patch.object(dtpanel.tk, 'TkVersion', 8.6):
            for _ in range(5):
                wheel(panel, 1)
        self.assertEqual(panel.turns, [1] * 5)

    def test_windows_adds_up_parts_of_a_notch(self):
        panel = FakePanel()
        with mock.patch.object(dtpanel.sys, 'platform', 'win32'):
            for delta in (40, 40, 40, -120, 240):
                wheel(panel, delta)
        self.assertEqual(panel.turns, [1, -1, 2])


if __name__ == '__main__':
    unittest.main()
