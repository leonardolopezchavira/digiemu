"""emu/macactivity.py: the thread priorities change nothing off a Mac, and
on one the real-time policy takes in a thread of our own."""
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


if __name__ == '__main__':
    unittest.main()
