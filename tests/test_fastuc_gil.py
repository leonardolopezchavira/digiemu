"""emu/fastuc.keep_gil: the same C function, called without letting go of
the GIL, and the plain one back when switched off."""
import ctypes
import os
import unittest
from unittest import mock

from emu import fastuc


def _libc_abs():
    try:
        libc = ctypes.CDLL(None)
        fn = libc.abs
    except (OSError, AttributeError, TypeError):
        fn = ctypes.cdll.msvcrt.abs
    fn.restype, fn.argtypes = ctypes.c_int, [ctypes.c_int]
    return fn


class KeepGilTest(unittest.TestCase):
    def test_same_result_without_releasing_the_gil(self):
        fn = _libc_abs()
        kept = fastuc.keep_gil(fn)
        self.assertIsNot(kept, fn)
        self.assertEqual(kept._flags_ & ctypes._FUNCFLAG_PYTHONAPI,
                         ctypes._FUNCFLAG_PYTHONAPI)
        self.assertEqual(kept(-7), 7)

    def test_switched_off(self):
        fn = _libc_abs()
        with mock.patch.dict(os.environ, {'DIGIEMU_KEEP_GIL': '0'}):
            self.assertIs(fastuc.keep_gil(fn), fn)

    def test_no_prototype_no_change(self):
        fn = _libc_abs()
        fn.argtypes = None
        self.assertIs(fastuc.keep_gil(fn), fn)


if __name__ == '__main__':
    unittest.main()
