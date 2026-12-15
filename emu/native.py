"""Native accelerators in the patched Unicorn, when the build has them.

patches/unicorn-2.1.4-m68k-digikit-accel.patch adds two things to libunicorn
that the emulator otherwise does in Python hooks, where every crossing costs
microseconds:

  * uc_digikit_add_budget_hook: a block hook that ends emu_start after N
    translation blocks -- longrun._FastStepper's budget, without a Python
    call on every block (measured: a Python block hook alone holds a loop to
    ~10M instructions/s);
  * uc_digikit_edma_install: the software-started eDMA channels the audio
    render starts and polls (emu/edma_sw.py is the Python original, still
    used for the rare transfer that needs a page mapped first).

patches/unicorn-2.1.4-m68k-digikit-speed.patch adds engine options
(uc_digikit_set_options), both off unless asked for:

  * NATIVE_RTE: `rte` is done by QEMU's own ColdFire return instead of the
    Python UC_HOOK_INTR in Machine.install_exceptions -- the same frame pop,
    several thousand times a second without a crossing;
  * NO_MEM_EXIT: no exit-request check after every guest load and store.
    Those exist so a memory hook that stops emulation stops at that access;
    none of this emulator's memory hooks stops emulation, and the check is a
    helper call on every access (about a tenth of a live-audio run).
  * NO_HOOK_PC_SYNC: memory read/write hooks see the PC as last synced
    rather than an exact PC rebuilt (by re-translating the block) for every
    hooked access. Only for callers whose memory hooks never read the PC --
    the live-audio GUI turns it on (emu/gui.py).

It also fuses each MAC into one helper call; that needs no option.

Everything here degrades: on a Unicorn without the patch `available()` is
False and callers keep their Python paths.
"""
from __future__ import annotations

import ctypes

try:
    from unicorn.unicorn_py3.unicorn import uclib as _uclib
except Exception:                                   # noqa: BLE001
    _uclib = None

CHANNELS = 64


class Budget(ctypes.Structure):
    _fields_ = [('left', ctypes.c_int64), ('blocks', ctypes.c_int64)]


class Timer(ctypes.Structure):
    """Mirror of struct uc_digikit_timer (checked against its C size)."""
    _fields_ = [('clock', ctypes.c_double), ('next', ctypes.c_double),
                ('period', ctypes.c_double), ('vbr', ctypes.c_uint32),
                ('vec', ctypes.c_uint32), ('icr', ctypes.c_uint32),
                ('imr', ctypes.c_uint32), ('src', ctypes.c_uint32),
                ('tramp', ctypes.c_uint32), ('stride', ctypes.c_uint32),
                ('pending', ctypes.c_uint32), ('deferred', ctypes.c_uint32),
                ('pad', ctypes.c_uint32), ('fired', ctypes.c_uint64),
                ('missed', ctypes.c_uint64)]


class Edma(ctypes.Structure):
    """Mirror of struct uc_digikit_edma (checked against its C size)."""
    _fields_ = [('tcd_base', ctypes.c_uint32),
                ('map_page', ctypes.c_uint32),
                ('claimed', ctypes.c_uint64),
                ('pending', ctypes.c_uint16 * CHANNELS),
                ('deferred', ctypes.c_uint8 * CHANNELS),
                ('any_deferred', ctypes.c_uint8),
                ('pad', ctypes.c_uint8 * 7),
                ('transfers', ctypes.c_uint64 * CHANNELS),
                ('links', ctypes.c_uint64 * CHANNELS),
                ('bytes', ctypes.c_uint64 * CHANNELS),
                ('refused', ctypes.c_uint64 * CHANNELS),
                ('ndeferred', ctypes.c_uint64 * CHANNELS),
                ('links_ignored', ctypes.c_uint64 * CHANNELS)]


PanelFrame = ctypes.CFUNCTYPE(None, ctypes.c_void_p)


class Panel(ctypes.Structure):
    """Mirror of struct uc_digikit_panel (checked against its C size)."""
    _fields_ = [('data', ctypes.c_uint32), ('adc', ctypes.c_uint32),
                ('pcsr1', ctypes.c_uint32), ('select', ctypes.c_uint32),
                ('pending', ctypes.c_uint32), ('pad0', ctypes.c_uint32),
                ('frames', ctypes.c_uint64), ('led_version', ctypes.c_uint64),
                ('reads', ctypes.c_uint64), ('writes', ctypes.c_uint64),
                ('adc_reads', ctypes.c_uint64),
                ('callbacks', ctypes.c_uint64),
                ('keys', ctypes.c_uint8 * 4), ('phase', ctypes.c_uint8 * 16),
                ('pads', ctypes.c_uint16 * 6),
                ('led_rows', ctypes.c_uint8 * 8),
                ('on_frame', PanelFrame), ('opaque', ctypes.c_void_p)]


IdleCall = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32)
IDLE_TX, IDLE_KICK = 1, 2


class Idle(ctypes.Structure):
    """Mirror of struct uc_digikit_idle (checked against its C size)."""
    _fields_ = [('spins', ctypes.c_uint64), ('yield_every', ctypes.c_uint64),
                ('yields', ctypes.c_uint64), ('passes', ctypes.c_uint64),
                ('callbacks', ctypes.c_uint64),
                ('b', ctypes.POINTER(Budget)), ('t', ctypes.POINTER(Timer)),
                ('fast_idle', ctypes.c_uint32),
                ('tx_pending', ctypes.c_uint32),
                ('on_idle', IdleCall), ('opaque', ctypes.c_void_p)]


def _fn(name, restype, argtypes):
    f = getattr(_uclib, name, None) if _uclib is not None else None
    if f is not None:
        f.restype = restype
        f.argtypes = argtypes
    return f


_add_budget = _fn('uc_digikit_add_budget_hook', ctypes.c_int,
                  [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                   ctypes.POINTER(Budget)])
_edma_install = _fn('uc_digikit_edma_install', ctypes.c_int,
                    [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                     ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(Edma)])
_add_budget_timer = _fn('uc_digikit_add_budget_timer_hook', ctypes.c_int,
                        [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                         ctypes.POINTER(Budget), ctypes.POINTER(Timer),
                         ctypes.c_void_p])
_timer_size = _fn('uc_digikit_timer_size', ctypes.c_size_t, [])
_inline_budget = _fn('uc_digikit_inline_budget', ctypes.c_int,
                     [ctypes.c_void_p, ctypes.POINTER(Budget),
                      ctypes.POINTER(Timer)])
_inline_sync = _fn('uc_digikit_inline_sync', None, [ctypes.c_void_p])
_inline_thread_safe = _fn('uc_digikit_inline_thread_safe', ctypes.c_int, [])
_edma_size = _fn('uc_digikit_edma_size', ctypes.c_size_t, [])
_panel_install = _fn('uc_digikit_panel_install', ctypes.c_int,
                     [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                      ctypes.c_void_p])
_panel_size = _fn('uc_digikit_panel_size', ctypes.c_size_t, [])
_idle_add = _fn('uc_digikit_idle_add', ctypes.c_int,
                 [ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                  ctypes.c_uint64, ctypes.c_void_p])
_idle_size = _fn('uc_digikit_idle_size', ctypes.c_size_t, [])
_hook_del = _fn('uc_hook_del', ctypes.c_int, [ctypes.c_void_p, ctypes.c_size_t])
_options_supported = _fn('uc_digikit_options_supported', ctypes.c_uint32, [])
_set_options = _fn('uc_digikit_set_options', ctypes.c_int,
                   [ctypes.c_void_p, ctypes.c_uint32])

_audio_version = _fn('uc_digikit_audio_version', ctypes.c_int, [])
_edma_start = _fn('uc_digikit_edma_start', ctypes.c_int,
                  [ctypes.c_void_p, ctypes.POINTER(Edma), ctypes.c_int])
_ssi_minors = _fn('uc_digikit_ssi_minors', ctypes.c_int,
                  [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                   ctypes.c_int, ctypes.c_int, ctypes.c_char_p,
                   ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)])
_raise = _fn('uc_digikit_raise', ctypes.c_int,
             [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int])
_irq = _fn('uc_digikit_irq', ctypes.c_int,
           [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint32)])

NATIVE_RTE = 1
NO_MEM_EXIT = 2
NO_HOOK_PC_SYNC = 4


def _handle(uc):
    """The uc_engine* of a unicorn.Uc, or None for anything else."""
    h = getattr(uc, '_uch', None)
    return h if isinstance(h, ctypes.c_void_p) else None


def budget_available(uc):
    return _add_budget is not None and _handle(uc) is not None


def timer_available(uc):
    """-> True when this library can count and deliver a periodic interrupt
    inside the block budget (patches/unicorn-2.1.4-m68k-digikit-timer.patch).
    """
    return (_add_budget_timer is not None and _handle(uc) is not None
            and _timer_size is not None
            and _timer_size() == ctypes.sizeof(Timer))


def inline_available(uc):
    """-> True when this library can count the budget (and timer) in the
    generated code instead of a block hook
    (patches/unicorn-2.1.4-m68k-digikit-inline-budget.patch)."""
    return (_inline_budget is not None and _inline_sync is not None
            and timer_available(uc))


def inline_thread_safe(uc):
    """-> True when the inline budget can be switched on from one thread
    and the engine run on another (the Digitone's DSP render thread):
    patches/unicorn-2.1.4-m68k-digikit-emac-inline.patch fixes the JIT
    write-protect state uc_digikit_inline_budget left behind, which made
    such a run fault."""
    return (inline_available(uc) and _inline_thread_safe is not None
            and _inline_thread_safe() == 1)


def edma_available(uc):
    return (_edma_install is not None and _handle(uc) is not None
            and _edma_size is not None
            and _edma_size() == ctypes.sizeof(Edma))


def panel_available(uc):
    """-> True when this library answers the Models' panel scan itself
    (patches/unicorn-2.1.4-m68k-digikit-panel.patch)."""
    return (_panel_install is not None and _handle(uc) is not None
            and _panel_size is not None
            and _panel_size() == ctypes.sizeof(Panel))


def idle_available(uc):
    """-> True when this library counts the idle spins itself
    (patches/unicorn-2.1.4-m68k-digikit-idle.patch), and has the native
    block budget the fast idle credits."""
    return (_idle_add is not None and _idle_size is not None
            and _idle_size() == ctypes.sizeof(Idle) and budget_available(uc))


def audio_built():
    """-> True when the library has the native audio path (the newest
    patch), switched on or not: the installers rebuild one without it."""
    return _audio_version is not None and _audio_version() >= 1


def audio_available(uc):
    """-> True when this library has the native audio path
    (patches/unicorn-2.1.4-m68k-digikit-audio.patch) and it is not switched
    off with DIGIEMU_NATIVE_AUDIO=0."""
    import os
    return (os.environ.get('DIGIEMU_NATIVE_AUDIO', '1') != '0'
            and _audio_version is not None and _audio_version() >= 1
            and _handle(uc) is not None and edma_available(uc))


def raiser(uc):
    """-> raise(vbr, vec, level) for Machine.raise_vector's srtrap-off
    path, done natively (level -1 for a trap), or None. It returns 1 taken,
    0 an empty slot, -1 'map the frame's page and do it in Python'."""
    if not audio_available(uc) or _raise is None:
        return None
    from emu.fastuc import keep_gil
    fn = keep_gil(_raise)
    h = _handle(uc)
    return lambda vbr, vec, level: fn(h, vbr, vec, level)


class NativeAudio:
    """The native audio-path calls on one engine (see audio_available).

    Each call does what the Python path does in one crossing, with the GIL
    kept (none calls back into Python). Each returns None, or a negative
    code, for a case it leaves to Python; the caller then runs its Python.
    """

    OUT = 1 << 16                     # room for one SSI batch of bytes

    def __init__(self, uc):
        from emu.fastuc import keep_gil
        self.h = _handle(uc)
        self._start = keep_gil(_edma_start)
        self._minors = keep_gil(_ssi_minors)
        self._irq = keep_gil(_irq)
        self._out = ctypes.create_string_buffer(self.OUT)
        self._moved = ctypes.c_uint32()
        self._level = ctypes.c_uint32()

    def edma_start(self, edma, channel):
        """-> 0 run, 1 deferred (map a page first), -1 not handled."""
        return self._start(self.h, ctypes.byref(edma.state), channel)

    def ssi_minors(self, tcd, n, tx, irq_chan):
        """-> (flags, bytes moved) or None to run it in Python."""
        f = self._minors(self.h, tcd, n, 1 if tx else 0, 1 if irq_chan else 0,
                         self._out, self.OUT, ctypes.byref(self._moved))
        if f < 0:
            return None
        n = self._moved.value
        return f, (ctypes.string_at(self._out, n) if n else b'')

    def irq(self, vbr, vec, icr, imr, src, respect_mask=True):
        """-> (taken level or 0 or -1 for 'frame page unmapped', ICR level
        or 0)."""
        r = self._irq(self.h, vbr, vec, icr, imr, src,
                      1 if respect_mask else 0, ctypes.byref(self._level))
        return r, self._level.value


SSI_HALF, SSI_MAJOR, SSI_SG, SSI_INT_MAJOR = 1, 2, 4, 8


def options_supported():
    """-> the speed options (NATIVE_RTE | NO_MEM_EXIT) this library has."""
    return _options_supported() if _options_supported is not None else 0


def enable_options(uc, options):
    """Turn on `options` on this engine, in addition to any already on.
    -> the options now on (0 if the library has none). Unsupported bits are
    ignored, so callers can ask for what they want and read back what they
    got."""
    handle = _handle(uc)
    if handle is None or _set_options is None:
        return 0
    want = (getattr(uc, '_digikit_options', 0) | options) & options_supported()
    err = _set_options(handle, want)
    if err:
        raise RuntimeError('uc_digikit_set_options failed: %d' % err)
    uc._digikit_options = want
    return want


class NativeBudget:
    """A native block budget on one engine. Keep the object alive.

    `inline`: counted by the generated code with no timer and no hook
    (inline_available); the budget is read afresh at emu_start and exact
    after it returns."""

    def __init__(self, uc, inline=False):
        self.state = Budget()
        self.hook = ctypes.c_size_t()
        if inline:
            err = _inline_budget(_handle(uc), ctypes.byref(self.state), None)
            if err:
                raise RuntimeError('uc_digikit_inline_budget failed: %d' % err)
            return
        err = _add_budget(_handle(uc), ctypes.byref(self.hook),
                          ctypes.byref(self.state))
        if err:
            raise RuntimeError('uc_digikit_add_budget_hook failed: %d' % err)


class NativeBudgetTimer:
    """The block budget with one native periodic interrupt folded in (see
    emu/pit.py, Pits.use_native). `state` is the budget, as NativeBudget's;
    `timer` the interrupt. Keep the object alive."""

    def __init__(self, uc, inline=False):
        self.state = Budget()
        self.timer = Timer()
        self.timer.next = -1.0
        self._pair = (ctypes.c_void_p * 2)()
        self.hook = ctypes.c_size_t()
        # `inline`: counted by the generated code, no hook (inline_available).
        # Then `sync()` must run before Python reads `state` or `timer` while
        # emu_start is running (from a hook), and after it writes them.
        self.sync = None
        if inline:
            handle = _handle(uc)
            err = _inline_budget(handle, ctypes.byref(self.state),
                                 ctypes.byref(self.timer))
            if err:
                raise RuntimeError('uc_digikit_inline_budget failed: %d' % err)
            from emu.fastuc import keep_gil
            sync = keep_gil(_inline_sync)
            self.sync = lambda: sync(handle)
            return
        err = _add_budget_timer(_handle(uc), ctypes.byref(self.hook),
                                ctypes.byref(self.state),
                                ctypes.byref(self.timer), self._pair)
        if err:
            raise RuntimeError('uc_digikit_add_budget_timer_hook failed: %d'
                               % err)


class NativeEdma:
    """The native software eDMA on one engine. Keep the object alive."""

    def __init__(self, uc, tcd_base, map_page, claimed):
        self.state = Edma()
        self.state.tcd_base = tcd_base
        self.state.map_page = map_page
        mask = 0
        for ch in claimed:
            mask |= 1 << ch
        self.state.claimed = mask
        self.hooks = (ctypes.c_size_t(), ctypes.c_size_t())
        err = _edma_install(_handle(uc), ctypes.byref(self.hooks[0]),
                            ctypes.byref(self.hooks[1]),
                            ctypes.byref(self.state))
        if err:
            raise RuntimeError('uc_digikit_edma_install failed: %d' % err)


class NativePanel:
    """The Models' panel registers answered natively on one engine, from
    `state` (a Panel; see emu/modelboard.py, NativeModelPanel): `on_frame`
    is called from inside emulation at a frame start while `state.pending`
    is set. `adc` or `pcsr1` 0 leaves that register alone. Keep the object
    alive as long as the engine runs."""

    def __init__(self, uc, state, data, adc, pcsr1, on_frame):
        self.state = state
        state.data = data
        state.adc = adc
        state.pcsr1 = pcsr1

        def frame(_opaque):
            try:
                on_frame()
            except Exception as exc:                # noqa: BLE001
                # Nothing may escape into the engine.
                print('[native] panel frame failed: %r' % (exc,), flush=True)
        self._frame = PanelFrame(frame)
        state.on_frame = self._frame
        self.hooks = (ctypes.c_size_t * 4)()
        err = _panel_install(_handle(uc), self.hooks, ctypes.byref(state))
        if err:
            raise RuntimeError('uc_digikit_panel_install failed: %d' % err)


class NativeIdle:
    """The idle spins counted natively on one engine (emu/longrun.py's
    do_halt): `kick()` is called for each vector-32 reschedule due, `tx()`
    while `state.tx_pending` is set. `attach(stepper)` gives it a
    _FastStepper's native budget (and timer) for fast idle. Keep the object
    alive as long as the engine runs."""

    def __init__(self, uc, addresses, yield_every, fast_idle, kick, tx):
        self.state = Idle()
        self.state.yield_every = int(yield_every)
        self.state.fast_idle = 1 if fast_idle else 0

        def call(_opaque, what):
            try:
                if what & IDLE_TX:
                    tx()
                if what & IDLE_KICK:
                    kick()
            except Exception as exc:                # noqa: BLE001
                # Nothing may escape into the engine.
                print('[native] idle callback failed: %r' % (exc,), flush=True)
        self._call = IdleCall(call)
        self.state.on_idle = self._call
        handle = _handle(uc)
        self.hooks = []
        for address in addresses:
            h = ctypes.c_size_t()
            err = _idle_add(handle, ctypes.byref(h), address,
                            ctypes.byref(self.state))
            if err:
                raise RuntimeError('uc_digikit_idle_add failed: %d' % err)
            self.hooks.append(h)
        self._keep = None

    def attach(self, budget, timer=None):
        """Credit fast idle to `budget` (a Budget), clamped to `timer` (a
        Timer) when given. Both must outlive the hooks."""
        self._keep = (budget, timer)
        self.state.b = ctypes.pointer(budget)
        self.state.t = ctypes.pointer(timer) if timer is not None else None
