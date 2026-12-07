"""A MIDI controller as a second front panel (emu/controller.py): no
firmware, no MIDI ports -- the bindings are fed messages and what they hand
the panel's input is checked."""
import json
import os
import tempfile
import unittest

from emu import controller
from emu.controller import Binding, Controller

CONTROLS = {'PITCH': ('encoder', 13), 'DECAY': ('encoder', 1),
            'T1': ('pad', 33), 'FUNCTION': ('key', 1)}


def make(path=None):
    sent = []
    ctl = Controller(lambda *a: sent.append(a), lambda: CONTROLS, path)
    return ctl, sent


class RelativeModesTest(unittest.TestCase):
    def test_the_three_relative_encodings(self):
        r = controller.relative_steps
        self.assertEqual([r(v, 'twos') for v in (1, 3, 127, 125)],
                         [1, 3, -1, -3])
        self.assertEqual([r(v, 'offset64') for v in (65, 67, 63, 61)],
                         [1, 3, -1, -3])
        self.assertEqual([r(v, 'signmag') for v in (1, 3, 65, 67)],
                         [1, 3, -1, -3])

    def test_mode_guesses(self):
        g = controller.guess_mode
        self.assertEqual(g([1, 1, 127, 127]), 'twos')
        self.assertEqual(g([65, 65, 63]), 'offset64')
        self.assertEqual(g([1, 1, 65, 65]), 'signmag')
        self.assertEqual(g([40, 41, 42, 43, 44]), 'absolute')


class BindingTest(unittest.TestCase):
    def test_an_encoder_turns_the_panel_knob(self):
        ctl, sent = make()
        ctl.bind(Binding('cc', 1, 21, 'PITCH', 'twos'))
        self.assertTrue(ctl.handle(bytes([0xB0, 21, 2])))
        self.assertTrue(ctl.handle(bytes([0xB0, 21, 127])))
        self.assertEqual(sent, [('encoder', 13, 2), ('encoder', 13, -1)])

    def test_another_channel_or_cc_goes_on_to_midi(self):
        ctl, sent = make()
        ctl.bind(Binding('cc', 1, 21, 'PITCH', 'twos'))
        self.assertFalse(ctl.handle(bytes([0xB1, 21, 1])))
        self.assertFalse(ctl.handle(bytes([0xB0, 22, 1])))
        self.assertFalse(ctl.handle(bytes([0x90, 60, 100])))   # a key
        self.assertEqual(sent, [])

    def test_any_channel(self):
        ctl, sent = make()
        ctl.bind(Binding('cc', None, 21, 'PITCH', 'offset64'))
        ctl.handle(bytes([0xB5, 21, 66]))
        self.assertEqual(sent, [('encoder', 13, 2)])

    def test_absolute_turns_by_the_change(self):
        ctl, sent = make()
        ctl.bind(Binding('cc', 1, 21, 'PITCH', 'absolute'))
        for v in (60, 62, 61):
            ctl.handle(bytes([0xB0, 21, v]))
        self.assertEqual(sent, [('encoder', 13, 2), ('encoder', 13, -1)])

    def test_scale_carries_its_fractions(self):
        ctl, sent = make()
        ctl.bind(Binding('cc', 1, 21, 'PITCH', 'twos', scale=0.5))
        for _ in range(4):
            ctl.handle(bytes([0xB0, 21, 1]))
        self.assertEqual(sent, [('encoder', 13, 1), ('encoder', 13, 1)])

    def test_a_pad_plays_with_velocity_and_a_button_holds_a_key(self):
        ctl, sent = make()
        ctl.bind(Binding('note', 10, 36, 'T1'))
        ctl.bind(Binding('cc', 1, 64, 'FUNCTION'))
        ctl.handle(bytes([0x99, 36, 90]))
        ctl.handle(bytes([0x89, 36, 0]))
        ctl.handle(bytes([0xB0, 64, 127]))
        ctl.handle(bytes([0xB0, 64, 0]))
        self.assertEqual(sent, [('press', 33, 90), ('release', 33, 0),
                                ('press', 1, 0), ('release', 1, 0)])

    def test_a_new_binding_replaces_the_old_for_its_source_or_target(self):
        ctl, _sent = make()
        ctl.bind(Binding('cc', 1, 21, 'PITCH'))
        ctl.bind(Binding('cc', 1, 21, 'DECAY'))
        ctl.bind(Binding('cc', 1, 22, 'DECAY'))
        self.assertEqual([(b.number, b.target) for b in ctl.bindings],
                         [(22, 'DECAY')])

    def test_saved_and_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'controller.json')
            ctl, _ = make(path)
            ctl.bind(Binding('cc', 1, 21, 'PITCH', 'signmag', 2.0))
            ctl.save()
            with open(path) as f:
                self.assertEqual(json.load(f)['bindings'][0]['mode'],
                                 'signmag')
            again, _ = make(path)
            b = again.binding_for('PITCH')
            self.assertEqual((b.number, b.mode, b.scale), (21, 'signmag', 2.0))


class LearnTest(unittest.TestCase):
    def test_learn_binds_the_first_knob_and_refines_its_mode(self):
        ctl, sent = make()
        ctl.learn('PITCH')
        for v in (1, 1, 127, 127):
            self.assertTrue(ctl.handle(bytes([0xB2, 30, v])))
        b = ctl.binding_for('PITCH')
        self.assertEqual((b.channel, b.number, b.mode), (3, 30, 'twos'))
        self.assertEqual(sent, [])            # learning moves nothing
        ctl.finish_learn()
        ctl.handle(bytes([0xB2, 30, 1]))
        self.assertEqual(sent, [('encoder', 13, 1)])

    def test_another_control_ends_learn_and_acts(self):
        ctl, sent = make()
        ctl.bind(Binding('cc', 1, 22, 'DECAY', 'twos'))
        ctl.learn('PITCH')
        ctl.handle(bytes([0xB0, 21, 65]))
        self.assertIsNotNone(ctl.learning)
        self.assertTrue(ctl.handle(bytes([0xB0, 22, 1])))
        self.assertIsNone(ctl.learning)
        self.assertEqual(sent, [('encoder', 1, 1)])

    def test_a_pad_is_learnt_on_its_press(self):
        ctl, sent = make()
        ctl.learn('T1')
        self.assertTrue(ctl.handle(bytes([0x89, 40, 0])))   # a release first
        self.assertIsNotNone(ctl.learning)
        ctl.handle(bytes([0x99, 40, 100]))
        self.assertIsNone(ctl.learning)
        b = ctl.binding_for('T1')
        self.assertEqual((b.source, b.channel, b.number, b.mode),
                         ('note', 10, 40, None))


class PanelControlsTest(unittest.TestCase):
    def test_names_kinds_and_codes_from_a_device_file(self):
        from emu import device
        devices = os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'devices')
        dev = device.load(os.path.join(devices, 'model-cycles.toml'))
        controls = controller.panel_controls(dev)
        self.assertEqual(controls['PITCH'], ('encoder', 13))
        self.assertEqual(controls['T1'], ('pad', 33))
        self.assertEqual(controls['FUNCTION'], ('key', 1))
        self.assertEqual(sum(1 for k, _c in controls.values()
                             if k == 'encoder'), 16)


class HostMidiDeviceSinkTest(unittest.TestCase):
    """The device input reaches the controller first; what it leaves goes
    on to the DIN port's sink."""

    def test_device_messages_are_filtered(self):
        from emu import midi
        host = midi.HostMidi.__new__(midi.HostMidi)
        din = []
        host._sink = din.append
        host.device_sink = lambda msg: msg[1] == 21
        host._from_device(bytes([0xB0, 21, 1]))
        host._from_device(bytes([0x90, 60, 100]))
        self.assertEqual(din, [bytes([0x90, 60, 100])])


if __name__ == '__main__':
    unittest.main()
