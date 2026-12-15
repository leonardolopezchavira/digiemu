"""A light sampling profiler for one thread (DIGIEMU_PROFILE=1).

A background thread looks at the target thread's Python stack every few
milliseconds (sys._current_frames) and counts what it finds:

- "self": the innermost frame, i.e. where the time goes. While the target
  is inside the Unicorn engine (native code), its innermost Python frame is
  the call into the engine, so that line's share is the engine's share and
  everything else is Python.
- "incl": every function on the stack, i.e. what a call costs with all it
  calls.

report() prints the top entries since the last report and starts again.
The sampler costs little: one stack walk per sample, on its own thread,
and the target only waits for the GIL when it is running Python anyway.
"""
from __future__ import annotations

import collections
import os
import sys
import threading
import time


def _label(code, lineno=None):
    name = os.path.basename(code.co_filename)
    if lineno is None:
        return '%s:%s' % (name, code.co_name)
    return '%s:%s:%d' % (name, code.co_name, lineno)


class Sampler:
    def __init__(self, ident, interval_s=0.002, top=15):
        self.ident = ident
        self.interval_s = interval_s
        self.top = top
        self.samples = 0
        self.self_counts = collections.Counter()
        self.incl_counts = collections.Counter()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop,
                                        name='digiemu-sampler', daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(self.interval_s):
            frame = sys._current_frames().get(self.ident)
            if frame is None:
                continue
            self.sample(frame)

    def sample(self, frame):
        """Count one stack, innermost frame first."""
        seen = set()
        with self._lock:
            self.samples += 1
            self.self_counts[_label(frame.f_code, frame.f_lineno)] += 1
            while frame is not None:
                key = _label(frame.f_code)
                if key not in seen:
                    seen.add(key)
                    self.incl_counts[key] += 1
                frame = frame.f_back

    def report(self, out=None):
        """Print the top entries since the last report, then reset."""
        out = out or sys.stdout
        with self._lock:
            n = self.samples
            selfc, inclc = self.self_counts, self.incl_counts
            self.samples = 0
            self.self_counts = collections.Counter()
            self.incl_counts = collections.Counter()
        if not n:
            return
        lines = ['[profile] %d samples' % n]
        for title, counts in (('self', selfc), ('incl', inclc)):
            for key, c in counts.most_common(self.top):
                lines.append('[profile] %s %5.1f%%  %s'
                             % (title, 100.0 * c / n, key))
        out.write('\n'.join(lines) + '\n')
        out.flush()


def maybe_start(ident=None):
    """-> a running Sampler for the calling thread (or `ident`) when
    DIGIEMU_PROFILE=1, else None."""
    if os.environ.get('DIGIEMU_PROFILE') != '1':
        return None
    return Sampler(threading.get_ident() if ident is None else ident).start()
