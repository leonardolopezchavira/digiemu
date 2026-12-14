"""Keep macOS from throttling the window while it plays live audio.

Two parts: begin() opts the process out of App Nap, and
interactive_thread() keeps a thread on the performance cores under load.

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

On Windows begin() keeps the PC and its screen awake while live audio
plays (SetThreadExecutionState), and the two thread calls raise the thread's priority instead
(_win_thread_priority): interactive_thread() to ABOVE_NORMAL and
realtime_thread() to HIGHEST. Not TIME_CRITICAL and not MMCSS: the emulator
thread is busy almost all the time on a slow PC, and MMCSS drops a thread
that uses more than its share to the lowest priorities for a part of each
period. DIGIEMU_WIN_PRIORITY=0 leaves the priorities as they are.
"""
import os
import ctypes
import ctypes.util
import sys

# NSActivityOptions (Foundation/NSProcessInfo.h).
NS_ACTIVITY_USER_INITIATED = 0x00FFFFFF
NS_ACTIVITY_LATENCY_CRITICAL = 0xFF00000000

# pthread QoS classes (sys/qos.h).
QOS_CLASS_USER_INTERACTIVE = 0x21

_held = []      # the activity objects: the opt-out lasts while they are held


def begin(reason='Live audio from an emulated instrument'):
    """Opt this process out of App Nap and timer coalescing. -> the
    activity (kept here for the life of the process), or None where that
    is not macOS or the runtime call failed."""
    if sys.platform == 'win32':
        return _win_stay_awake()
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


def interactive_thread():
    """Give the calling thread the user-interactive QoS class, so macOS
    keeps it on the performance cores while other apps load the machine.
    -> True if it took.

    A thread of a process started from a terminal or a .command file runs at
    the default class, and under load (an app launching, Chrome opening its
    renderers) the scheduler moves default work onto the efficiency cores.
    Measured on an M1 with eight busy processes for ten seconds: the
    emulator thread fell to 70-90% of real time with 6 audio dropouts at the
    default class, and held 95-105% with 2 at this one. With nothing else
    running it makes no difference, because there it already has a
    performance core to itself. Call it from the thread itself: the emulator
    thread, and the Tk main thread, which holds the GIL while it draws.
    Anywhere but macOS, or if the call fails, it changes nothing.
    """
    if sys.platform == 'win32':
        return _win_thread_priority(THREAD_PRIORITY_ABOVE_NORMAL)
    if sys.platform != 'darwin':
        return False
    try:
        libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')
        fn = libc.pthread_set_qos_class_self_np
        fn.restype = ctypes.c_int
        fn.argtypes = [ctypes.c_uint, ctypes.c_int]
        return fn(QOS_CLASS_USER_INTERACTIVE, 0) == 0
    except (OSError, AttributeError):
        return False


# SetThreadExecutionState flags (winbase.h).
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def _win_stay_awake():
    """Keep Windows from sleeping or turning the screen off while the
    process plays live audio (until it exits): the idle timers do not see
    sound, and a laptop went to sleep in the middle of a pattern. -> the
    previous state (true) if it took, else None."""
    try:
        k32 = ctypes.WinDLL('kernel32')
        k32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
        k32.SetThreadExecutionState.restype = ctypes.c_uint32
        prev = k32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    except (OSError, AttributeError):
        return None
    return prev or None


# SetThreadPriority levels (processthreadsapi.h).
THREAD_PRIORITY_ABOVE_NORMAL = 1
THREAD_PRIORITY_HIGHEST = 2


def _win_thread_priority(level):
    """Set the calling thread's Windows priority to `level`. -> True if it
    took. Off with DIGIEMU_WIN_PRIORITY=0."""
    if os.environ.get('DIGIEMU_WIN_PRIORITY', '1') == '0':
        return False
    try:
        k32 = ctypes.WinDLL('kernel32')
        k32.GetCurrentThread.restype = ctypes.c_void_p
        k32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k32.SetThreadPriority.restype = ctypes.c_int
        return bool(k32.SetThreadPriority(k32.GetCurrentThread(), level))
    except (OSError, AttributeError):
        return False


# thread_policy_set (mach/thread_policy.h).
THREAD_TIME_CONSTRAINT_POLICY = 2


class _TimeConstraint(ctypes.Structure):
    _fields_ = [('period', ctypes.c_uint32), ('computation', ctypes.c_uint32),
                ('constraint', ctypes.c_uint32),
                ('preemptible', ctypes.c_int32)]


def realtime_thread(period_ms=5.0, computation_ms=4.0, constraint_ms=5.0):
    """Make the calling thread a time-constraint (real-time) thread, as
    macOS's own audio threads are: every `period_ms` it asks for
    `computation_ms` of CPU within `constraint_ms`, ahead of every
    ordinary thread however high its QoS class. -> True if it took.

    The emulator thread runs in 5 ms chunks of emulated time and sleeps off
    what it is ahead, which is that shape. A thread that overruns its
    computation for long is put back among the ordinary ones by the kernel
    for a while, which is no worse than interactive_thread().
    """
    if sys.platform == 'win32':
        return _win_thread_priority(THREAD_PRIORITY_HIGHEST)
    if sys.platform != 'darwin':
        return False
    try:
        libc = ctypes.CDLL('/usr/lib/libSystem.B.dylib')

        class _Timebase(ctypes.Structure):
            _fields_ = [('numer', ctypes.c_uint32),
                        ('denom', ctypes.c_uint32)]
        tb = _Timebase()
        if libc.mach_timebase_info(ctypes.byref(tb)) != 0 or not tb.numer:
            return False

        def ticks(ms):
            return int(ms * 1e6 * tb.denom / tb.numer)
        libc.mach_thread_self.restype = ctypes.c_uint32
        libc.thread_policy_set.argtypes = [ctypes.c_uint32, ctypes.c_uint32,
                                           ctypes.c_void_p, ctypes.c_uint32]
        policy = _TimeConstraint(ticks(period_ms), ticks(computation_ms),
                                 ticks(constraint_ms), 1)
        return libc.thread_policy_set(libc.mach_thread_self(),
                                      THREAD_TIME_CONSTRAINT_POLICY,
                                      ctypes.byref(policy), 4) == 0
    except (OSError, AttributeError):
        return False
