"""emu/macactivity.py: the thread priorities change nothing off a Mac and
Windows, on a Mac the real-time policy takes in a thread of our own, and on
Windows the thread priority goes up."""
import sys
import threading
import unittest
from unittest import mock

from emu import macactivity


class RealtimeThreadTest(unittest.TestCase):
    def test_nothing_happens_off_a_mac(self):
        with mock.patch.object(macactivity.sys, 'platform', 'linux'):
            self.assertFalse(macactivity.realtime_thread())
            self.assertFalse(macactivity.interactive_thread())

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS only')
    def test_a_thread_of_our_own_becomes_real_time(self):
        took = []
        t = threading.Thread(target=lambda: took.append(
            macactivity.realtime_thread()))
        t.start()
        t.join()
        self.assertEqual(took, [True])


class WindowsPriorityTest(unittest.TestCase):
    def test_windows_raises_the_thread_priority(self):
        with mock.patch.object(macactivity.sys, 'platform', 'win32'), \
                mock.patch.object(macactivity, '_win_thread_priority',
                                  return_value=True) as set_priority:
            self.assertTrue(macactivity.interactive_thread())
            self.assertTrue(macactivity.realtime_thread())
        self.assertEqual(
            [c.args[0] for c in set_priority.call_args_list],
            [macactivity.THREAD_PRIORITY_ABOVE_NORMAL,
             macactivity.THREAD_PRIORITY_HIGHEST])

    def test_windows_stays_awake_during_live_audio(self):
        with mock.patch.object(macactivity.sys, 'platform', 'win32'), \
                mock.patch.object(macactivity, '_win_stay_awake',
                                  return_value=1) as awake:
            self.assertEqual(macactivity.begin(), 1)
        awake.assert_called_once_with()

    def test_the_switch_turns_it_off(self):
        with mock.patch.dict(macactivity.os.environ,
                             {'DIGIEMU_WIN_PRIORITY': '0'}):
            self.assertFalse(macactivity._win_thread_priority(
                macactivity.THREAD_PRIORITY_HIGHEST))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows only')
    def test_a_thread_of_our_own_gets_a_higher_priority(self):
        took = []
        t = threading.Thread(target=lambda: took.append(
            macactivity.realtime_thread()))
        t.start()
        t.join()
        self.assertEqual(took, [True])


if __name__ == '__main__':
    unittest.main()
