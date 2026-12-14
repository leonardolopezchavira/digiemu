"""emu/sampler.py: counts where a thread's time goes, and reports it."""
import io
import os
import sys
import threading
import time
import unittest
from unittest import mock

from emu import sampler


def _busy(stop):
    while not stop.is_set():
        sum(range(1000))


class SamplerTest(unittest.TestCase):
    def test_counts_the_innermost_frame_and_every_caller(self):
        s = sampler.Sampler(0)
        s.sample(sys._getframe())
        self.assertEqual(s.samples, 1)
        self.assertTrue(any('test_counts_the_innermost_frame' in k
                            for k in s.self_counts))
        self.assertTrue(any(k.endswith(':test_counts_the_innermost_frame'
                                       '_and_every_caller')
                            for k in s.incl_counts))

    def test_samples_another_thread_and_resets_on_report(self):
        stop = threading.Event()
        t = threading.Thread(target=_busy, args=(stop,))
        t.start()
        try:
            s = sampler.Sampler(t.ident, interval_s=0.001).start()
            time.sleep(0.1)
            s.stop()
        finally:
            stop.set()
            t.join()
        out = io.StringIO()
        s.report(out)
        self.assertIn('_busy', out.getvalue())
        self.assertEqual(s.samples, 0)

    def test_off_unless_asked(self):
        with mock.patch.dict(os.environ, {'DIGIEMU_PROFILE': '0'}):
            self.assertIsNone(sampler.maybe_start())


if __name__ == '__main__':
    unittest.main()
