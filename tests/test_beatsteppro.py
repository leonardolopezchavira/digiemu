"""The ready-made Arturia BeatStep Pro layout (emu/beatsteppro.py): the
bindings it makes on both Models' panels, what the BeatStep Pro's messages
then play, and the MCC project it writes."""
import json
import unittest

from emu import beatsteppro, controller, device
from emu.controller import Controller


def model(name):
    return next(d for d in device.load_all() if d.name == name)


def play(dev, messages):
    sent = []
    ctl = Controller(lambda *a: sent.append(a),
                     lambda: controller.panel_controls(dev))
    beatsteppro.apply(ctl, dev)
    for m in messages:
        ctl.handle(bytes(m))
    return ctl, sent


class LayoutTest(unittest.TestCase):
    def test_every_control_but_settings_tempo_and_retrig(self):
        for name in ('Model:Cycles', 'Model:Samples'):
            dev = model(name)
            made = {b.target for b in beatsteppro.bindings(
                controller.panel_controls(dev))}
            left = set(controller.panel_controls(dev)) - made
            self.assertEqual(left, {'SETTINGS', 'TEMPO', 'RETRIG'}, name)

    def test_encoders_relative_both_ways(self):
        _ctl, sent = play(model('Model:Cycles'),
                         [(0xBF, 20, 65), (0xBF, 20, 63), (0xBF, 35, 1),
                          (0xBF, 35, 127)])
        # encoder 1 is PITCH (code 13), encoder 16 DELAY TIME (code 12)
        self.assertEqual(sent, [('encoder', 13, 1), ('encoder', 13, -1),
                                ('encoder', 12, 1), ('encoder', 12, -1)])

    def test_steps_pads_and_transport(self):
        _ctl, sent = play(model('Model:Samples'), [
            (0x9F, 60, 100), (0x8F, 60, 0),      # step 1 -> trig 1
            (0x9F, 37, 90), (0x8F, 37, 0),       # pad 2 -> T1, velocity
            (0x9F, 44, 127), (0x9F, 44, 0),      # pad 9 -> FUNCTION
            (0x9F, 46, 127), (0x8F, 46, 64),     # pad 11 -> DATA PUSH
            (0xB0, 54, 127), (0xB0, 54, 0),      # PLAY: a tap, no release
        ])
        self.assertEqual(sent, [
            ('press', 16, 0), ('release', 16, 0),
            ('press', 33, 90), ('release', 33, 0),
            ('press', 1, 0), ('release', 1, 0),
            ('press', 32, 0), ('release', 32, 0),
            ('press', 10, 0), ('release', 10, 0)])

    def test_samples_names(self):
        made = {b.number: b.target for b in beatsteppro.bindings(
            controller.panel_controls(model('Model:Samples')))
            if b.source == controller.CC and b.channel == 16}
        self.assertEqual(made[22], 'SMPL START')
        self.assertEqual(made[24], 'CUTOFF')


class AutoModeTest(unittest.TestCase):
    def test_relative_1_and_2(self):
        r = controller.relative_steps
        self.assertEqual([r(v, 'auto') for v in (65, 70, 63, 58)],
                         [1, 6, -1, -6])
        self.assertEqual([r(v, 'auto') for v in (1, 5, 127, 123)],
                         [1, 5, -1, -5])


class PresetTest(unittest.TestCase):
    FACTORY = ('{\n\t"device": "BeatStepPro",\n\t"32_1": 1,\n\t"32_3": 10,'
               '\n\t"112_3": 36,\n\t"90_111": 96,\n}')

    def test_sets_controls_keeps_the_rest(self):
        out = json.loads(beatsteppro.make_preset(self.FACTORY))
        self.assertEqual(out['device'], 'BeatStepPro')
        self.assertEqual(out['90_111'], 96)
        self.assertEqual((out['32_1'], out['32_2'], out['32_3'],
                          out['32_6']), (1, 15, 20, 1))
        self.assertEqual((out['63_1'], out['63_3'], out['63_6']),
                         (9, 75, 1))
        self.assertEqual((out['127_1'], out['127_3']), (9, 51))

    def test_refuses_another_device(self):
        with self.assertRaises(ValueError):
            beatsteppro.make_preset('{"device": "KeyStep"}')


class BindingJsonTest(unittest.TestCase):
    def test_tap_round_trips(self):
        b = controller.Binding('cc', 1, 54, 'PLAY', tap=True)
        self.assertTrue(controller.Binding.from_json(b.to_json()).tap)
        self.assertNotIn('tap', controller.Binding('cc', 1, 54,
                                                   'PLAY').to_json())


if __name__ == '__main__':
    unittest.main()


class MacPacketTest(unittest.TestCase):
    """What the BeatStep Pro's transport sent on Leonardo's Mac (8 Dec)."""

    def test_a_merged_packet_still_presses_stop(self):
        msg = bytes.fromhex('F07F7FFCB0337FB03300F07F7F0602F7')
        self.assertEqual(controller.split(msg),
                         [bytes.fromhex('B0337F'), bytes.fromhex('B03300')])
        ctl, sent = play(model('Model:Cycles'), [msg])
        self.assertEqual(sent, [('press', 11, 0), ('release', 11, 0)])

    def test_realtime_transport_dropped_only_with_a_tap_binding(self):
        ctl, _sent = play(model('Model:Cycles'), [])
        self.assertTrue(ctl.handle(b'\xfa'))
        self.assertFalse(ctl.handle(b'\xf8'))        # clock goes on
        bare = Controller(lambda *a: None, lambda: {})
        self.assertFalse(bare.handle(b'\xfa'))

    def test_mmc_and_plain_messages_unchanged(self):
        ctl, sent = play(model('Model:Cycles'),
                         [bytes.fromhex('F07F7F0602F7'), b'\xb0\x36\x7f',
                          b'\xb0\x36\x00'])
        self.assertEqual(sent, [('press', 10, 0), ('release', 10, 0)])
        self.assertFalse(ctl.handle(bytes.fromhex('F07F7F0602F7')))

    def test_running_status(self):
        self.assertEqual(controller.split(bytes.fromhex('9F3C649F3C00')),
                         [bytes.fromhex('9F3C64'), bytes.fromhex('9F3C00')])
        self.assertEqual(controller.split(bytes.fromhex('B0147F1500')),
                         [bytes.fromhex('B0147F'), bytes.fromhex('B01500')])
