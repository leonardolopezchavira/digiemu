"""Host audio output for the emulated codec stream.

The SSI transmit model (`emu/ssi.py`) hands its `sink` every byte the
transmit DMA moves: on Digitakt mk1, stereo pairs of big-endian 32-bit words.
`frames_from_ssi` turns those into 16-bit little-endian stereo, and a player
queues them to the host.

`WaveOut` is Windows `winmm` (or WASAPI on request), macOS AudioQueue or Linux libpulse-simple
(PulseAudio or PipeWire) through ctypes -- nothing to install. Elsewhere,
or when no device opens, `WavFile` records the same stream to a file so the
output can still be checked by ear afterwards.

The emulator runs slower than real time, so the stream arrives in bursts
with gaps between them. The player never blocks the emulator thread: a block
that finds every buffer still playing is dropped and counted, which is
audible as a gap rather than a stall.
"""
from __future__ import annotations

import array
import ctypes
import ctypes.util
import os
import struct
import sys
import threading
import time
import uuid
import wave

WAVE_MAPPER = 0xFFFFFFFF
WAVE_FORMAT_PCM = 1
CALLBACK_NULL = 0
WHDR_DONE = 0x00000001
MMSYSERR_NOERROR = 0


def frames_from_ssi(data, word_bits=32, sample_bits=24):
    """Big-endian SSI words, left/right interleaved -> 16-bit LE stereo.

    `sample_bits` is how many of each `word_bits` word carry the sample,
    counted from the least significant bit (right-justified, the SSI's
    default). The top 16 of those bits are kept.
    """
    step = word_bits // 8
    count = len(data) // step
    if word_bits == 32 and sample_bits == 24:
        # The live-audio case, a few thousand times a second. Bits 23..8 of
        # a big-endian word are its bytes 1 and 2, and taken as a signed
        # 16-bit value they are exactly the 24-bit sample shifted right by 8
        # (the sign bit is among them). So: those two bytes, little-endian.
        data = bytes(data[:count * 4])
        out = bytearray(2 * count)
        out[0::2] = data[2::4]
        out[1::2] = data[1::4]
        return bytes(out)
    words = struct.unpack('>%d%s' % (count, 'I' if step == 4 else 'H'),
                          data[:count * step])
    shift = sample_bits - 16
    sign = 1 << (sample_bits - 1)
    mask = (1 << sample_bits) - 1
    out = []
    for w in words:
        v = w & mask
        if v & sign:
            v -= 1 << sample_bits
        out.append(v >> shift if shift >= 0 else v << -shift)
    return struct.pack('<%dh' % len(out), *out)


class _WaveFormatEx(ctypes.Structure):
    _fields_ = [('wFormatTag', ctypes.c_ushort),
                ('nChannels', ctypes.c_ushort),
                ('nSamplesPerSec', ctypes.c_uint),
                ('nAvgBytesPerSec', ctypes.c_uint),
                ('nBlockAlign', ctypes.c_ushort),
                ('wBitsPerSample', ctypes.c_ushort),
                ('cbSize', ctypes.c_ushort)]


class _WaveHdr(ctypes.Structure):
    pass


_WaveHdr._fields_ = [('lpData', ctypes.c_void_p),
                     ('dwBufferLength', ctypes.c_uint),
                     ('dwBytesRecorded', ctypes.c_uint),
                     ('dwUser', ctypes.c_size_t),
                     ('dwFlags', ctypes.c_uint),
                     ('dwLoops', ctypes.c_uint),
                     ('lpNext', ctypes.POINTER(_WaveHdr)),
                     ('reserved', ctypes.c_size_t)]


class _WinMMOut:
    """Queue 16-bit stereo PCM to the default Windows output device."""

    def __init__(self, rate=48000, channels=2, buffers=16, block_ms=20):
        if sys.platform != 'win32':
            raise OSError('WaveOut needs Windows')
        self.rate, self.channels = rate, channels
        self.gain = 1.0
        self.frame = 2 * channels
        self.block = max(self.frame,
                         rate * block_ms // 1000 * self.frame)
        self.dropped = 0
        self.played = 0
        self._pending = bytearray()
        self._winmm = ctypes.WinDLL('winmm')
        fmt = _WaveFormatEx(WAVE_FORMAT_PCM, channels, rate,
                            rate * self.frame, self.frame, 16, 0)
        self._handle = ctypes.c_void_p()
        err = self._winmm.waveOutOpen(ctypes.byref(self._handle), WAVE_MAPPER,
                                      ctypes.byref(fmt), None, None,
                                      CALLBACK_NULL)
        if err != MMSYSERR_NOERROR:
            raise OSError('waveOutOpen failed: MMSYSERR %d' % err)
        self._bufs = [ctypes.create_string_buffer(self.block)
                      for _ in range(buffers)]
        self._hdrs = [_WaveHdr() for _ in range(buffers)]
        for buf, hdr in zip(self._bufs, self._hdrs):
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = self.block
            hdr.dwFlags = 0
            self._winmm.waveOutPrepareHeader(self._handle, ctypes.byref(hdr),
                                             ctypes.sizeof(hdr))
            hdr.dwFlags |= WHDR_DONE          # free until first written

    def _free(self):
        for i, hdr in enumerate(self._hdrs):
            if hdr.dwFlags & WHDR_DONE:
                return i
        return None

    def queued(self):
        """Blocks handed to the device and not yet played."""
        return sum(1 for h in self._hdrs if not h.dwFlags & WHDR_DONE)

    def write(self, pcm, block=False, abort=None):
        """Append 16-bit LE PCM; full blocks go to the device at once.

        block=False drops a block that finds every buffer busy (live use:
        never stall the caller). block=True waits for a free buffer instead
        (playing a finished recording), until `abort()` says to give up.
        """
        pcm = apply_gain(pcm, self.gain)
        self._pending += pcm
        while len(self._pending) >= self.block:
            if not self._submit(bytes(self._pending[:self.block]),
                                block, abort):
                return
            del self._pending[:self.block]

    def _submit(self, chunk, block, abort):
        """Queue one full block. -> False if abandoned (abort)."""
        i = self._free()
        while i is None and block:
            if abort is not None and abort():
                return False
            time.sleep(0.002)
            i = self._free()
        if i is None:
            self.dropped += 1
            return True
        hdr = self._hdrs[i]
        ctypes.memmove(self._bufs[i], chunk, self.block)
        hdr.dwFlags &= ~WHDR_DONE
        self._winmm.waveOutWrite(self._handle, ctypes.byref(hdr),
                                 ctypes.sizeof(hdr))
        self.played += 1
        return True

    def drain(self, abort=None):
        """Send any partial block, then wait until everything has played.

        The tail is padded with silence to a whole block: a prepared header
        keeps the length it was prepared with.
        """
        if self._pending:
            tail = bytes(self._pending).ljust(self.block, b'\0')
            self._pending = bytearray()
            self._submit(tail, True, abort)
        while self.queued():
            if abort is not None and abort():
                return
            time.sleep(0.005)

    def close(self):
        if self._handle is None:
            return
        self._winmm.waveOutReset(self._handle)
        for hdr in self._hdrs:
            self._winmm.waveOutUnprepareHeader(self._handle, ctypes.byref(hdr),
                                               ctypes.sizeof(hdr))
        self._winmm.waveOutClose(self._handle)
        self._handle = None


# -- WASAPI (Windows' own audio interface) ----------------------------------
# COM through ctypes: each interface pointer points at a table of method
# pointers, and a method is called with the interface pointer first. The
# indices are the methods' places in mmdeviceapi.h and audioclient.h
# (after IUnknown's QueryInterface, AddRef, Release).
_CLSID_MMDEVICE_ENUMERATOR = 'BCDE0395-E52F-467C-8E3D-C4579291692E'
_IID_IMMDEVICE_ENUMERATOR = 'A95664D2-9614-4F35-A746-DE8DB63617E6'
_IID_IAUDIO_CLIENT = '1CB9AD4C-DBFA-4C32-B178-C2F568A703B2'
_IID_IAUDIO_RENDER_CLIENT = 'F294ACFC-3146-4483-A7BF-ADDCA7C260E2'
_RELEASE = 2
_ENUM_GET_DEFAULT_ENDPOINT = 4
_DEVICE_ACTIVATE = 3
_CLIENT_INITIALIZE = 3
_CLIENT_GET_BUFFER_SIZE = 4
_CLIENT_GET_CURRENT_PADDING = 6
_CLIENT_START = 10
_CLIENT_STOP = 11
_CLIENT_GET_SERVICE = 14
_RENDER_GET_BUFFER = 3
_RENDER_RELEASE_BUFFER = 4
_E_RENDER = 0
_E_CONSOLE = 0
_CLSCTX_ALL = 0x17
_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850          # 0x80010106: COM already set up
_AUDCLNT_SHAREMODE_SHARED = 0
_AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM = 0x80000000
_AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY = 0x08000000
# The device buffer: room for the largest cushion (gui.LIVE_MAX_MS, 240 ms)
# and more. It is only an upper bound: the latency is what is queued.
WASAPI_BUFFER_MS = 500


class _Guid(ctypes.Structure):
    _fields_ = [('raw', ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text):
        g = cls()
        ctypes.memmove(g.raw, uuid.UUID(text).bytes_le, 16)
        return g


def _com(obj, index, *argtypes):
    """-> a callable for method `index` of COM object `obj` (an address),
    which raises OSError on a failed HRESULT."""
    functype = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)
    vtbl = ctypes.cast(ctypes.c_void_p(obj),
                       ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = functype(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])

    def call(*args):
        hr = fn(obj, *args)
        if hr < 0:
            raise OSError('WASAPI call %d failed: HRESULT 0x%08X'
                          % (index, hr & 0xFFFFFFFF))
        return hr
    return call


def _com_release(obj):
    if obj:
        functype = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)
        vtbl = ctypes.cast(ctypes.c_void_p(obj),
                           ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        functype(ctypes.c_ulong, ctypes.c_void_p)(vtbl[_RELEASE])(obj)


class _WasapiOut:
    """Queue 16-bit stereo PCM to the default Windows output device through
    WASAPI in shared mode, for live audio.

    WinMM (_WinMMOut) is a layer over WASAPI in current Windows, with its
    own buffering under the blocks it reports, so the cushion the pacing
    holds was not all the delay. Here the PCM goes straight into the
    shared-mode engine's buffer, and queued_ms() is the engine's own count
    of frames not yet played (GetCurrentPadding), so the cushion is the
    delay, plus the engine's period (about 10 ms).

    The client is polled, not event-driven: every write moves what fits
    into the device buffer. The emulator writes every few milliseconds,
    and the buffer (WASAPI_BUFFER_MS) is far longer than any cushion, so
    nothing is held back here in live use. The stream starts at the first
    write, so the cushion is in place before the engine reads it.
    """

    def __init__(self, rate=48000, channels=2, buffers=16, block_ms=20):
        if sys.platform != 'win32':
            raise OSError('WASAPI needs Windows')
        self.rate, self.channels = rate, channels
        self.gain = 1.0
        self.frame = 2 * channels
        self.block_ms = block_ms
        self.dropped = 0
        self.played = 0
        self._pending = bytearray()
        self._started = False
        self._enum = self._device = self._client = self._render = None
        ole = ctypes.OleDLL('ole32')
        hr = ctypes.windll.ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
        if hr < 0 and hr != _RPC_E_CHANGED_MODE:
            raise OSError('CoInitializeEx failed: 0x%08X' % (hr & 0xFFFFFFFF))
        try:
            vp = ctypes.c_void_p
            enum = vp()
            ole.CoCreateInstance(
                ctypes.byref(_Guid.of(_CLSID_MMDEVICE_ENUMERATOR)), None,
                _CLSCTX_ALL, ctypes.byref(_Guid.of(_IID_IMMDEVICE_ENUMERATOR)),
                ctypes.byref(enum))
            self._enum = enum.value
            device = vp()
            _com(self._enum, _ENUM_GET_DEFAULT_ENDPOINT, ctypes.c_int,
                 ctypes.c_int, ctypes.POINTER(vp))(
                _E_RENDER, _E_CONSOLE, ctypes.byref(device))
            self._device = device.value
            client = vp()
            _com(self._device, _DEVICE_ACTIVATE, ctypes.POINTER(_Guid),
                 ctypes.c_uint32, vp, ctypes.POINTER(vp))(
                ctypes.byref(_Guid.of(_IID_IAUDIO_CLIENT)), _CLSCTX_ALL,
                None, ctypes.byref(client))
            self._client = client.value
            fmt = _WaveFormatEx(WAVE_FORMAT_PCM, channels, rate,
                                rate * self.frame, self.frame, 16, 0)
            _com(self._client, _CLIENT_INITIALIZE, ctypes.c_int,
                 ctypes.c_uint32, ctypes.c_int64, ctypes.c_int64,
                 ctypes.POINTER(_WaveFormatEx), vp)(
                _AUDCLNT_SHAREMODE_SHARED,
                _AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM
                | _AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY,
                WASAPI_BUFFER_MS * 10000, 0, ctypes.byref(fmt), None)
            size = ctypes.c_uint32()
            _com(self._client, _CLIENT_GET_BUFFER_SIZE,
                 ctypes.POINTER(ctypes.c_uint32))(ctypes.byref(size))
            self._capacity = size.value
            render = vp()
            _com(self._client, _CLIENT_GET_SERVICE, ctypes.POINTER(_Guid),
                 ctypes.POINTER(vp))(
                ctypes.byref(_Guid.of(_IID_IAUDIO_RENDER_CLIENT)),
                ctypes.byref(render))
            self._render = render.value
            print('[audio] WASAPI shared mode, %d-frame device buffer'
                  % self._capacity, flush=True)
        except OSError:
            self.close()
            raise
        u32p = ctypes.POINTER(ctypes.c_uint32)
        self._padding = _com(self._client, _CLIENT_GET_CURRENT_PADDING, u32p)
        self._get_buffer = _com(self._render, _RENDER_GET_BUFFER,
                                ctypes.c_uint32,
                                ctypes.POINTER(ctypes.c_void_p))
        self._release_buffer = _com(self._render, _RENDER_RELEASE_BUFFER,
                                    ctypes.c_uint32, ctypes.c_uint32)
        self._lock = threading.Lock()

    def _device_frames(self):
        n = ctypes.c_uint32()
        self._padding(ctypes.byref(n))
        return n.value

    def _pump(self):
        """Move what fits from _pending into the device buffer."""
        frames = min(len(self._pending) // self.frame,
                     self._capacity - self._device_frames())
        if frames <= 0:
            return
        ptr = ctypes.c_void_p()
        self._get_buffer(frames, ctypes.byref(ptr))
        nbytes = frames * self.frame
        ctypes.memmove(ptr, bytes(self._pending[:nbytes]), nbytes)
        self._release_buffer(frames, 0)
        del self._pending[:nbytes]
        self.played += 1
        if not self._started:
            _com(self._client, _CLIENT_START)()
            self._started = True

    def queued_ms(self):
        """-> milliseconds handed over and not yet played: the engine's
        padding and anything still waiting here."""
        with self._lock:
            if self._client is None:
                return 0.0
            frames = self._device_frames() + len(self._pending) // self.frame
        return frames * 1000.0 / self.rate

    def queued(self):
        """Blocks (of block_ms) not yet played, rounded up: 0 only when the
        stream has run dry."""
        ms = self.queued_ms()
        return 0 if ms <= 0 else -(-int(ms) // self.block_ms) or 1

    def write(self, pcm, block=False, abort=None):
        """Append 16-bit LE PCM and move what fits to the device at once.

        block=False never waits: PCM beyond a full device buffer waits here
        for the next write (and the oldest is dropped past a second
        buffer's worth). block=True waits until it has all gone to the
        device, until `abort()` says to give up."""
        pcm = apply_gain(pcm, self.gain)
        with self._lock:
            if self._client is None:
                return
            self._pending += pcm
            self._pump()
            limit = self._capacity * self.frame
            if not block and len(self._pending) > limit:
                cut = (len(self._pending) - limit) // self.frame * self.frame
                del self._pending[:cut]
                self.dropped += 1
        while block and self._pending:
            if abort is not None and abort():
                return
            time.sleep(0.005)
            with self._lock:
                if self._client is None:
                    return
                self._pump()

    def drain(self, abort=None):
        """Wait until everything written has played."""
        while self.queued_ms() > 0:
            if abort is not None and abort():
                return
            with self._lock:
                if self._client is not None:
                    self._pump()
            time.sleep(0.005)

    def close(self):
        lock = getattr(self, '_lock', None)
        if lock is not None:
            lock.acquire()
        try:
            if self._client is not None and self._started:
                try:
                    _com(self._client, _CLIENT_STOP)()
                except OSError:
                    pass
            for name in ('_render', '_client', '_device', '_enum'):
                _com_release(getattr(self, name))
                setattr(self, name, None)
        finally:
            if lock is not None:
                lock.release()


class _AudioStreamBasicDescription(ctypes.Structure):
    _fields_ = [
        ('mSampleRate', ctypes.c_double),
        ('mFormatID', ctypes.c_uint32),
        ('mFormatFlags', ctypes.c_uint32),
        ('mBytesPerPacket', ctypes.c_uint32),
        ('mFramesPerPacket', ctypes.c_uint32),
        ('mBytesPerFrame', ctypes.c_uint32),
        ('mChannelsPerFrame', ctypes.c_uint32),
        ('mBitsPerChannel', ctypes.c_uint32),
        ('mReserved', ctypes.c_uint32),
    ]


class _AudioTimeStamp(ctypes.Structure):
    _fields_ = [
        ('mSampleTime', ctypes.c_double),
        ('mHostTime', ctypes.c_uint64),
        ('mRateScalar', ctypes.c_double),
        ('mWordClockTime', ctypes.c_uint64),
        ('mSMPTETime', ctypes.c_uint8 * 24),
        ('mFlags', ctypes.c_uint32),
        ('mReserved', ctypes.c_uint32),
    ]


class _PropertyAddress(ctypes.Structure):
    _fields_ = [('mSelector', ctypes.c_uint32), ('mScope', ctypes.c_uint32),
                ('mElement', ctypes.c_uint32)]


def _fourcc(s):
    return struct.unpack('>I', s.encode('ascii'))[0]


# This process's I/O cycle on the default output device, in frames, for
# low-latency output. The device's default (512 on a Mac's own speakers,
# 10.7 ms at 48 kHz) is a whole extra cushion between the queue and the
# speaker. It is a per-process setting and goes with the process.
LOW_LATENCY_IO_FRAMES = 128


def set_output_io_frames(frames):
    """Ask the default macOS output device to run this process's I/O in
    `frames`-frame cycles. -> the size it took, or None if it could not be
    read or set."""
    try:
        ca = ctypes.CDLL('/System/Library/Frameworks/CoreAudio.framework/'
                         'CoreAudio')
    except OSError:
        return None
    vp = ctypes.c_void_p
    ca.AudioObjectGetPropertyData.argtypes = [ctypes.c_uint32, vp,
                                              ctypes.c_uint32, vp, vp, vp]
    ca.AudioObjectSetPropertyData.argtypes = [ctypes.c_uint32, vp,
                                              ctypes.c_uint32, vp,
                                              ctypes.c_uint32, vp]

    def get(obj, sel):
        addr = _PropertyAddress(_fourcc(sel), _fourcc('glob'), 0)
        size, value = ctypes.c_uint32(4), ctypes.c_uint32()
        err = ca.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None,
                                            ctypes.byref(size),
                                            ctypes.byref(value))
        return None if err else value.value

    device = get(1, 'dOut')     # kAudioHardwarePropertyDefaultOutputDevice
    if not device:
        return None
    addr = _PropertyAddress(_fourcc('fsiz'), _fourcc('glob'), 0)
    value = ctypes.c_uint32(int(frames))
    ca.AudioObjectSetPropertyData(device, ctypes.byref(addr), 0, None, 4,
                                  ctypes.byref(value))
    return get(device, 'fsiz')


class _AudioQueueBuffer(ctypes.Structure):
    _fields_ = [
        ('mAudioDataBytesCapacity', ctypes.c_uint32),
        ('mAudioData', ctypes.c_void_p),
        ('mAudioDataByteSize', ctypes.c_uint32),
        ('mUserData', ctypes.c_void_p),
        ('mPacketDescriptionCapacity', ctypes.c_uint32),
        ('mPacketDescriptions', ctypes.c_void_p),
        ('mPacketDescriptionCount', ctypes.c_uint32),
    ]


class _AudioQueueOut:
    """Queue 16-bit stereo PCM to the default macOS output device via AudioQueue.

    low_latency: what is written goes to the device at once, however short,
    rather than waiting to fill a block (which held up to a block of audio
    back, unaccounted for); queued_ms() reads the queue's own play position
    rather than counting whole blocks; and the device's I/O cycle is
    shortened (LOW_LATENCY_IO_FRAMES).
    """

    def __init__(self, rate=48000, channels=2, buffers=16, block_ms=20,
                 low_latency=False):
        path = ctypes.util.find_library('AudioToolbox') or (
            '/System/Library/Frameworks/AudioToolbox.framework/AudioToolbox'
        )
        try:
            self._lib = ctypes.CDLL(path)
        except OSError as exc:
            raise OSError('cannot load AudioToolbox: %s' % exc) from exc

        self.rate, self.channels = rate, channels
        self.frame = 2 * channels
        self.block = max(self.frame, rate * block_ms // 1000 * self.frame)
        self.buffers = buffers
        self.block_ms = block_ms
        self.low_latency = bool(low_latency)
        self._enqueued = 0              # frames enqueued since the last start
        self.io_frames = (set_output_io_frames(LOW_LATENCY_IO_FRAMES)
                          if self.low_latency else None)
        self.dropped = 0
        self.played = 0
        self.gain = 1.0
        self._pending = bytearray()
        self._started = False
        self._lock = threading.Lock()

        # kAudioFormatLinearPCM ('lpcm'), signed integer and packed: plain
        # interleaved 16-bit stereo, one frame per packet.
        fmt = _AudioStreamBasicDescription(
            float(rate), 0x6c70636d, (1 << 2) | (1 << 3), self.frame, 1,
            self.frame, channels, 16, 0
        )
        self._cb_type = ctypes.CFUNCTYPE(
            None, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_AudioQueueBuffer)
        )
        self._cb = self._cb_type(self._on_buffer_done)
        self._aq = ctypes.c_void_p()
        err = self._lib.AudioQueueNewOutput(
            ctypes.byref(fmt), self._cb, None, None, None, 0, ctypes.byref(self._aq)
        )
        if err != 0:
            raise OSError('AudioQueueNewOutput failed: %d' % err)

        self._bufs = []
        self._buf_map = {}
        self._free_indices = []
        for i in range(buffers):
            buf = ctypes.POINTER(_AudioQueueBuffer)()
            err = self._lib.AudioQueueAllocateBuffer(self._aq, self.block, ctypes.byref(buf))
            if err != 0:
                self.close()
                raise OSError('AudioQueueAllocateBuffer failed: %d' % err)
            self._bufs.append(buf)
            self._buf_map[ctypes.addressof(buf.contents)] = i
            self._free_indices.append(i)

    def _on_buffer_done(self, user_data, aq, buf_ptr):
        addr = ctypes.addressof(buf_ptr.contents)
        idx = self._buf_map.get(addr)
        if idx is not None:
            with self._lock:
                self._free_indices.append(idx)

    def queued(self):
        """Blocks handed to the device and not yet played."""
        with self._lock:
            if not hasattr(self, '_bufs') or not self._bufs:
                return 0
            return len(self._bufs) - len(self._free_indices)

    def queued_ms(self):
        """-> milliseconds of audio handed to the queue and not yet played:
        from the queue's play position when low_latency, else whole blocks."""
        if not self.low_latency or not self._started or self._aq is None:
            return self.queued() * self.block_ms
        ts = _AudioTimeStamp()
        if self._lib.AudioQueueGetCurrentTime(self._aq, None, ctypes.byref(ts),
                                              None) != 0:
            return self.queued() * self.block_ms
        left = self._enqueued - max(0.0, ts.mSampleTime)
        return max(0.0, left) * 1000.0 / self.rate

    def _free(self):
        with self._lock:
            if self._free_indices:
                return self._free_indices.pop(0)
            return None

    def write(self, pcm, block=False, abort=None):
        """Append 16-bit LE PCM; full blocks go to the device at once."""
        pcm = apply_gain(pcm, self.gain)
        self._pending += pcm
        if self.low_latency:
            while len(self._pending) >= self.frame:
                n = min(len(self._pending), self.block)
                n -= n % self.frame
                if not self._submit(bytes(self._pending[:n]), block, abort):
                    return
                del self._pending[:n]
            return
        while len(self._pending) >= self.block:
            if not self._submit(bytes(self._pending[:self.block]), block, abort):
                return
            del self._pending[:self.block]

    def _submit(self, chunk, block, abort):
        """Queue one full block. -> False if abandoned (abort)."""
        if not hasattr(self, '_aq') or self._aq is None:
            return False
        if self._started and self.queued() == 0:
            # It ran dry. The queue's timeline kept running, so a block
            # enqueued now is already late and plays out at once: the
            # stream never builds a cushion again and every block after
            # it is a dropout. Stopping restarts the timeline at the
            # next block.
            self._lib.AudioQueueStop(self._aq, True)
            self._started = False
        i = self._free()
        while i is None and block:
            if abort is not None and abort():
                return False
            time.sleep(0.002)
            i = self._free()
        if i is None:
            self.dropped += 1
            return True
        buf = self._bufs[i]
        ctypes.memmove(buf.contents.mAudioData, chunk, len(chunk))
        buf.contents.mAudioDataByteSize = len(chunk)
        err = self._lib.AudioQueueEnqueueBuffer(self._aq, buf, 0, None)
        if err != 0:
            self.dropped += 1
            with self._lock:
                self._free_indices.append(i)
            return True
        if not self._started:
            self._enqueued = 0
        self._enqueued += len(chunk) // self.frame
        if not self._started:
            self._lib.AudioQueueStart(self._aq, None)
            self._started = True
        self.played += 1
        return True

    def drain(self, abort=None):
        """Send any partial block, then wait until everything has played."""
        if self._pending:
            tail = bytes(self._pending).ljust(self.block, b'\0')
            self._pending = bytearray()
            self._submit(tail, True, abort)
        while self.queued():
            if abort is not None and abort():
                return
            time.sleep(0.005)

    def close(self):
        if not hasattr(self, '_aq') or self._aq is None:
            return
        aq = self._aq
        self._aq = None
        try:
            self._lib.AudioQueueStop(aq, True)
            self._lib.AudioQueueDispose(aq, True)
        except Exception:
            pass


PA_SAMPLE_S16LE = 3
PA_STREAM_PLAYBACK = 1
PA_DEFAULT = 0xFFFFFFFF


class _PaSampleSpec(ctypes.Structure):
    _fields_ = [('format', ctypes.c_int),
                ('rate', ctypes.c_uint32),
                ('channels', ctypes.c_uint8)]


class _PaBufferAttr(ctypes.Structure):
    _fields_ = [('maxlength', ctypes.c_uint32),
                ('tlength', ctypes.c_uint32),
                ('prebuf', ctypes.c_uint32),
                ('minreq', ctypes.c_uint32),
                ('fragsize', ctypes.c_uint32)]


class _PulseOut:
    """Queue 16-bit stereo PCM to the default Linux output via libpulse-simple.

    PipeWire serves the same API through pipewire-pulse. pa_simple_write
    blocks, so a writer thread feeds the server from a queue of at most
    `buffers` blocks; write() never waits on it, and a block that finds the
    queue full is dropped, as with the other backends. While that thread
    runs, nothing else uses the connection.

    The server is asked for a short buffer (tlength: two blocks, and at
    least 1024 frames, 21 ms). pa_simple sets PA_STREAM_ADJUST_LATENCY, so
    that is the target for the sink's latency and the stream's buffer
    together, and the server may settle on another figure.

    queued() counts the blocks still here and those the server has taken
    and not yet played. The second part is reckoned here, from what was
    written and when (_account): the server's own figure,
    pa_simple_get_latency, includes the device's latency, which is not ours
    to count, so it serves only as an upper limit.

    A write that fails (the server went away: PipeWire was restarted) ends
    the connection, and the writer thread tries for a new one every
    RETRY_S. Until it has one, queued() is 0, a block is dropped and a
    blocking write waits.

    DIGIEMU_PULSE_MS overrides tlength, in milliseconds. After a session
    that dropped blocks or lost the server, close() prints the counts.
    """

    RETRY_S = 1.0           # between tries for a new connection
    CLOSE_WAIT_S = 1.0      # how long close() waits for the writer thread
    SETTLE_WRITES = 10      # a new stream's latency figures are not used
    _libs = None            # (libpulse-simple, pa_strerror), loaded once
    _now = staticmethod(time.monotonic)

    @classmethod
    def _load(cls):
        """-> (libpulse-simple, pa_strerror), or OSError. Kept, because
        find_library runs ldconfig and a replay opens a new output."""
        if cls._libs is not None:
            return cls._libs
        try:
            lib = ctypes.CDLL(ctypes.util.find_library('pulse-simple')
                              or 'libpulse-simple.so.0')
            pa = ctypes.CDLL(ctypes.util.find_library('pulse')
                             or 'libpulse.so.0')
        except OSError as exc:
            raise OSError('cannot load libpulse-simple: %s' % exc) from exc
        pa.pa_strerror.restype = ctypes.c_char_p
        pa.pa_strerror.argtypes = [ctypes.c_int]
        lib.pa_simple_new.restype = ctypes.c_void_p
        lib.pa_simple_new.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p,
            ctypes.c_char_p, ctypes.POINTER(_PaSampleSpec), ctypes.c_void_p,
            ctypes.POINTER(_PaBufferAttr), ctypes.POINTER(ctypes.c_int)]
        err_p = ctypes.POINTER(ctypes.c_int)
        for name in ('pa_simple_drain', 'pa_simple_flush'):
            getattr(lib, name).argtypes = [ctypes.c_void_p, err_p]
        lib.pa_simple_write.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, err_p]
        lib.pa_simple_free.argtypes = [ctypes.c_void_p]
        lib.pa_simple_free.restype = None
        lib.pa_simple_get_latency.argtypes = [ctypes.c_void_p, err_p]
        lib.pa_simple_get_latency.restype = ctypes.c_uint64
        cls._libs = (lib, pa.pa_strerror)
        return cls._libs

    def __init__(self, rate=48000, channels=2, buffers=16, block_ms=20):
        self._lib, self._strerror = self._load()
        self.rate, self.channels = rate, channels
        self.gain = 1.0
        self.frame = 2 * channels
        self.block = max(self.frame, rate * block_ms // 1000 * self.frame)
        self.buffers = buffers
        self.dropped = 0
        self.played = 0
        self.lost = 0               # connections ended by a failed call
        self._pending = bytearray()
        self._spec = _PaSampleSpec(PA_SAMPLE_S16LE, rate, channels)
        # 1024 frames is about 21 ms. A graph whose quantum is that long or
        # longer leaves the stream no room: raise DIGIEMU_PULSE_MS there.
        self._tlength = max(2 * self.block, 1024 * self.frame)
        try:
            ms = int(os.environ.get('DIGIEMU_PULSE_MS', '0'))
        except ValueError:
            ms = 0
        if ms > 0:
            self._tlength = max(self.block, rate * ms // 1000 * self.frame)
        self._attr = _PaBufferAttr(PA_DEFAULT, self._tlength, PA_DEFAULT,
                                   PA_DEFAULT, PA_DEFAULT)
        self._pa = self._connect()
        self._queue = []
        self._busy = False
        # What the server holds of ours (_account). It plays nothing until
        # it has prebuf, which it sets to tlength: _pre is the seconds it
        # is holding back until then, and None once it plays; _play_end is
        # when what it has will have been played.
        self._pre = 0.0
        self._play_end = 0.0
        self._writes = 0
        self._fresh = 0             # writes on this connection
        self._draining = False      # drain() waits for pa_simple_drain
        self._closing = False
        self._closed = False
        self._exited = False        # the writer thread has returned
        self._abandoned = False     # close() did not wait for it
        self._cond = threading.Condition()
        self._thread = threading.Thread(target=self._writer, daemon=True,
                                        name='digiemu-pulse')
        self._thread.start()

    def _why(self, err):
        return (self._strerror(err.value) or b'?').decode(errors='replace')

    def _seconds(self, nbytes):
        return nbytes / (self.rate * self.frame)

    def _connect(self):
        """-> a new pa_simple playback stream, or OSError."""
        err = ctypes.c_int(0)
        pa = self._lib.pa_simple_new(None, b'digiemu', PA_STREAM_PLAYBACK,
                                     None, b'playback',
                                     ctypes.byref(self._spec), None,
                                     ctypes.byref(self._attr),
                                     ctypes.byref(err))
        if not pa:
            raise OSError('pa_simple_new failed: %s' % self._why(err))
        return pa

    def _writer(self):
        try:
            self._serve()
        finally:
            # After an exception too: nothing may wait on a thread that
            # has gone.
            with self._cond:
                self._exited = True
                self._busy = False
                self._queue.clear()
                if self._abandoned:         # close() gave up waiting
                    self._release()
                self._cond.notify_all()

    def _serve(self):
        err = ctypes.c_int(0)
        while True:
            with self._cond:
                while (self._pa and not self._queue and not self._draining
                       and not self._closing):
                    self._cond.wait()
                if self._closing:
                    return
                pa, chunk = self._pa, None
                if pa and self._queue:
                    chunk = self._queue.pop(0)
                self._busy = bool(pa)
            if not pa:
                self._reconnect()
            elif chunk is None:             # drain(), and the queue is empty
                if self._lib.pa_simple_drain(pa, ctypes.byref(err)) < 0:
                    self._disconnect(pa, err, 0)
                    continue
                with self._cond:
                    self._pre, self._play_end = 0.0, 0.0
                    self._busy = self._draining = False
                    self._cond.notify_all()
            elif self._lib.pa_simple_write(pa, chunk, len(chunk),
                                           ctypes.byref(err)) < 0:
                self._disconnect(pa, err, 1)
            else:
                lat = self._lib.pa_simple_get_latency(pa, ctypes.byref(err))
                with self._cond:
                    self._account(self._seconds(len(chunk)), lat / 1e6)
                    self._busy = False
                    self._cond.notify_all()

    def _account(self, took, latency):
        """The server has just taken `took` seconds of audio and gives
        `latency` as the time until it is heard (writer thread, lock held).

        It plays in real time from the moment it has prebuf, so what it
        holds is what it was given since then less the time gone by. Two
        limits keep the count from drifting off, as the device's clock is
        not this one: it never holds more than tlength and the block it
        just took, and never more than its own latency figure, which
        counts the device's latency as well. (A failed figure is
        PA_USEC_INVALID, the largest there is, and limits nothing.)"""
        now = self._now()
        self._writes += 1
        self._fresh += 1
        if self._pre is None and self._play_end <= now:
            self._pre = 0.0                 # it ran dry, and holds back again
        if self._pre is None:
            self._play_end += took
        else:
            self._pre += took
            if self._pre < self._seconds(self._tlength):
                return
            self._pre, self._play_end = None, now + self._pre
        limit = self._seconds(self._tlength) + took
        if self._fresh > self.SETTLE_WRITES:
            limit = min(limit, latency)
        self._play_end = min(self._play_end, now + limit)

    def _disconnect(self, pa, err, held):
        """A call failed: free the connection and count the blocks it had
        (`held` in the call, and the queue) as dropped (writer thread)."""
        self._lib.pa_simple_free(pa)
        with self._cond:
            closing = self._closing
            gone = len(self._queue) + held
            self._queue.clear()
            self.played -= gone
            self.dropped += gone
            self.lost += 1
            self._pa = None
            self._busy = self._draining = False
            self._pre, self._play_end, self._fresh = 0.0, 0.0, 0
            self._cond.notify_all()
        if not closing:
            print('[audio] pulse: lost the server (%s); trying for a new '
                  'connection every %g s' % (self._why(err), self.RETRY_S),
                  flush=True)

    def _reconnect(self):
        """Wait RETRY_S, or until close(), then try once for a new
        connection (writer thread)."""
        with self._cond:
            if self._cond.wait_for(lambda: self._closing, self.RETRY_S):
                return
        try:
            pa = self._connect()
        except OSError:
            return
        with self._cond:
            self._pa = pa
            self._cond.notify_all()
            if self._closing:
                return
        print('[audio] pulse: connected again', flush=True)

    def _server_left(self):
        """Seconds of ours the server has and has not played (_account)."""
        with self._cond:
            if self._pre is not None:
                return self._pre
            return self._play_end - self._now()

    def queued(self):
        """Blocks handed to the device and not yet played: the ones still
        here and the ones the server has. A block counts until it has been
        played to the end, as with the other backends, so this is 0 only
        when the stream has run dry. Leaving the server's out made a
        stream that had just moved everything to the server look dry, and
        the caller then queued a second cushion on top of it -- as
        latency."""
        with self._cond:
            n = len(self._queue) + self._busy
        left = self._server_left()
        if left > 0:
            n += -(-round(left * self.rate) * self.frame // self.block)
        return n

    def write(self, pcm, block=False, abort=None):
        """Append 16-bit LE PCM; full blocks go to the device at once."""
        if self._closed:
            return
        pcm = apply_gain(pcm, self.gain)
        self._pending += pcm
        while len(self._pending) >= self.block:
            if not self._submit(bytes(self._pending[:self.block]),
                                block, abort):
                return
            del self._pending[:self.block]

    def _submit(self, chunk, block, abort):
        """Queue one full block. -> False if abandoned (abort)."""
        with self._cond:
            while (block and not self._closing and not self._exited
                   and (not self._pa or len(self._queue) >= self.buffers)):
                if abort is not None and abort():
                    return False
                self._cond.wait(0.005)
            if self._closing or self._exited:
                return False
            if not self._pa or len(self._queue) >= self.buffers:
                self.dropped += 1
                return True
            self._queue.append(chunk)
            self.played += 1
            self._cond.notify_all()
        return True

    def drain(self, abort=None):
        """Send any partial block, then wait until everything has played:
        the writer thread calls pa_simple_drain once the queue is empty,
        which also plays what the server was holding back for prebuf."""
        if self._pending:
            tail = bytes(self._pending).ljust(self.block, b'\0')
            self._pending = bytearray()
            self._submit(tail, True, abort)
        if abort is not None and abort():
            return                  # stopped: close() drops what is left
        with self._cond:
            if not self._pa:
                return
            self._draining = True
            self._cond.notify_all()
            while (self._draining and not self._closing
                   and not self._exited):
                if abort is not None and abort():
                    return
                self._cond.wait(0.005)

    def close(self):
        if self._closed:
            return
        self._closed = True
        with self._cond:
            self._closing = True
            self.played -= len(self._queue)
            self._queue.clear()
            self._cond.notify_all()
        self._thread.join(self.CLOSE_WAIT_S)
        with self._cond:
            if not self._exited:
                # A call that has not come back: the server stopped
                # answering. Freeing the connection under it is not safe,
                # so the writer thread (a daemon) frees it if it returns.
                self._abandoned = True
                print('[audio] pulse: the server is not answering; closed '
                      'without it', flush=True)
                return
        if self.dropped or self.lost:
            print('[audio] pulse: tlength %d ms, %d writes, dropped %d, '
                  'server lost %d times'
                  % (self._tlength * 1000 // (self.rate * self.frame),
                     self._writes, self.dropped, self.lost), flush=True)
        self._release()

    def _release(self):
        """Drop what the server still holds and free the connection."""
        if self._pa:
            err = ctypes.c_int(0)
            self._lib.pa_simple_flush(self._pa, ctypes.byref(err))
            self._lib.pa_simple_free(self._pa)
            self._pa = None


class WaveOut:
    """Queue 16-bit stereo PCM to the default host output device."""

    def __new__(cls, rate=48000, channels=2, buffers=16, block_ms=20,
                low_latency=False):
        if sys.platform == 'win32':
            # WinMM by default. DIGIEMU_AUDIO_API=wasapi sends live audio
            # through WASAPI (_WasapiOut) instead: on a Windows laptop at
            # the edge of real time it had about 100 times the dropouts
            # of WinMM (Digitone, 14 Dec 2026), so it stays opt-in.
            # Replays always use WinMM.
            if (low_latency
                    and os.environ.get('DIGIEMU_AUDIO_API', '').lower()
                    == 'wasapi'):
                try:
                    return _WasapiOut(rate, channels, buffers, block_ms)
                except (OSError, AttributeError, ValueError) as exc:
                    print('[audio] WASAPI unavailable (%s); using WinMM'
                          % exc, flush=True)
            return _WinMMOut(rate, channels, buffers, block_ms)
        if sys.platform == 'darwin':
            return _AudioQueueOut(rate, channels, buffers, block_ms,
                                  low_latency)
        if sys.platform.startswith('linux'):
            return _PulseOut(rate, channels, buffers, block_ms)
        raise OSError('WaveOut needs Windows, macOS or Linux (PulseAudio/PipeWire)')


class WavFile:
    """The same interface, recording to a .wav file instead."""

    def __init__(self, path, rate=48000, channels=2):
        self.rate, self.channels = rate, channels
        self.gain = 1.0
        self.dropped = 0
        self.played = 0
        self._w = wave.open(path, 'wb')
        self._w.setnchannels(channels)
        self._w.setsampwidth(2)
        self._w.setframerate(rate)

    def queued(self):
        return 0

    def write(self, pcm):
        pcm = apply_gain(pcm, self.gain)
        self._w.writeframes(pcm)
        self.played += 1

    def close(self):
        if self._w is not None:
            self._w.close()
            self._w = None


def trim_silence(pcm, channels=2, threshold=8, rate=48000, pad_ms=10):
    """16-bit LE PCM with leading and trailing near-silence cut off.

    Keeps `pad_ms` either side of the first and last sample whose magnitude
    exceeds `threshold`. -> b'' when nothing does.
    """
    frame = 2 * channels
    n = len(pcm) // frame
    if not n:
        return b''
    samples = array.array('h', bytes(pcm[:n * frame]))
    if sys.byteorder == 'big':
        samples.byteswap()
    first = next((i for i in range(len(samples))
                  if abs(samples[i]) > threshold), None)
    if first is None:
        return b''
    last = next(i for i in range(len(samples) - 1, -1, -1)
                if abs(samples[i]) > threshold)
    pad = rate * pad_ms // 1000
    start = max(0, first // channels - pad)
    end = min(n, last // channels + 1 + pad)
    return bytes(pcm[start * frame:end * frame])


def write_wav(path, pcm, rate=48000, channels=2):
    with wave.open(path, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


def apply_gain(pcm, gain):
    """Multiply 16-bit LE PCM by `gain`, clipping to int16 range.

    Used by the panel's Master Volume knob: the hardware's volume pot is
    analog (not in the firmware's code table), so the emulator applies the
    knob position as a software gain before the samples reach the host
    audio device.
    """
    if gain == 1.0 or not pcm:
        return pcm
    samples = array.array('h')
    samples.frombytes(pcm)
    if sys.byteorder == 'big':
        samples.byteswap()
    # Promote to int32 so a gain > 1.0 doesn't overflow before clipping.
    out = array.array('h', (max(-32768, min(32767, int(s * gain)))
                              for s in samples))
    if sys.byteorder == 'big':
        out.byteswap()
    return out.tobytes()


class Player:
    """Plays one finished recording at a time, on its own thread.

    A new play() stops the one before. Never touches the emulator: the
    caller hands it a copy of the PCM.
    """

    def __init__(self, rate=48000, channels=2):
        self.rate, self.channels = rate, channels
        self.gain = 1.0             # the panel's Master Volume
        self.error = None
        self._thread = None
        self._stop = threading.Event()

    @property
    def playing(self):
        return self._thread is not None and self._thread.is_alive()

    def play(self, pcm):
        self.stop()
        self._stop = threading.Event()
        stop = self._stop
        self._thread = threading.Thread(target=self._run, args=(pcm, stop),
                                        daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._thread = None

    def _run(self, pcm, stop):
        try:
            out = WaveOut(self.rate, self.channels)
        except OSError as exc:
            self.error = str(exc)
            return
        # A tenth of a second at a time, so turning Master Volume during a
        # replay is heard at once rather than on the next PLAY.
        step = self.rate * self.channels * 2 // 10
        try:
            for i in range(0, len(pcm), step):
                if stop.is_set():
                    break
                out.gain = self.gain
                out.write(pcm[i:i + step], block=True, abort=stop.is_set)
            out.drain(abort=stop.is_set)
        finally:
            out.close()


def open_output(rate=48000, channels=2, fallback_path=None):
    """The host device if there is one, else a WAV file if a path is given."""
    try:
        return WaveOut(rate, channels)
    except OSError as exc:
        if fallback_path is None:
            raise
        print('[audio] no output device (%s); recording to %s'
              % (exc, fallback_path), flush=True)
        return WavFile(fallback_path, rate, channels)
