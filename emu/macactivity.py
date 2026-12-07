"""Keep macOS from throttling the window while it plays live audio.

A window behind others, or one whose app is not frontmost, is a candidate
for App Nap and for a lower scheduling priority: macOS then coalesces its
timers and gives it less CPU. The emulator only just keeps up with real
time, so either is a dropout in the live audio (heard on an M1 whenever
another app opened or took the focus). NSProcessInfo's
beginActivityWithOptions:reason: with NSActivityUserInitiated and
NSActivityLatencyCritical is the documented way to opt out, for as long as
the returned activity object is held.

Called through the Objective-C runtime with ctypes, as emu/audioout.py
calls AudioToolbox: nothing to install. Anywhere else, or if the call
fails, begin() returns None and nothing changes.
"""
import ctypes
import ctypes.util
import sys

# NSActivityOptions (Foundation/NSProcessInfo.h).
NS_ACTIVITY_USER_INITIATED = 0x00FFFFFF
NS_ACTIVITY_LATENCY_CRITICAL = 0xFF00000000

_held = []      # the activity objects: the opt-out lasts while they are held


def begin(reason='Live audio from an emulated instrument'):
    """Opt this process out of App Nap and timer coalescing. -> the
    activity (kept here for the life of the process), or None where that
    is not macOS or the runtime call failed."""
    if sys.platform != 'darwin':
        return None
    try:
        objc = ctypes.CDLL(ctypes.util.find_library('objc'))
        ctypes.CDLL('/System/Library/Frameworks/Foundation.framework/'
                    'Foundation')
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        send = ctypes.cast(objc.objc_msgSend, ctypes.c_void_p).value

        def msg(restype, *argtypes):
            # objc_msgSend takes each method's own C signature; on arm64
            # it must be called through a prototype that matches it.
            return ctypes.CFUNCTYPE(restype, ctypes.c_void_p,
                                    ctypes.c_void_p, *argtypes)(send)

        sel = objc.sel_registerName
        text = msg(ctypes.c_void_p, ctypes.c_char_p)(
            objc.objc_getClass(b'NSString'), sel(b'stringWithUTF8String:'),
            reason.encode('utf-8'))
        info = msg(ctypes.c_void_p)(objc.objc_getClass(b'NSProcessInfo'),
                                    sel(b'processInfo'))
        activity = msg(ctypes.c_void_p, ctypes.c_uint64, ctypes.c_void_p)(
            info, sel(b'beginActivityWithOptions:reason:'),
            NS_ACTIVITY_USER_INITIATED | NS_ACTIVITY_LATENCY_CRITICAL, text)
        if not activity:
            return None
        msg(ctypes.c_void_p)(activity, sel(b'retain'))
    except (OSError, AttributeError, TypeError, ValueError):
        return None
    _held.append(activity)
    return activity
