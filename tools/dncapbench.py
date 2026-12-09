#!/usr/bin/env python3
"""Digitone (mk1) speed bench: paced dropouts and unpaced capacity, headless.

Adapted from tools/capbench.py. Opens a portable Digitone firmware folder's
GUI snapshot with a stub sound card, taps PLAY (the factory pattern), then:

  --paced N   N seconds at real time: realtime ratio, audio dropouts
              (live_underruns) and the cushion the GUI ended on;
  --seconds S S seconds unpaced: capacity (emulated seconds per wall
              second), % of wall the main thread waited for the DSP render
              (DspCpu.wait_idle), % the DSP render thread was busy, and the
              RMS of the audio rendered (16-bit; the pattern should play).

    python tools/dncapbench.py portable/firmware/dn1-... [--paced 60] [--seconds 10]

The +Drive is copied to a temp dir: the folder's own image is never opened.
"""
import argparse
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('folder', help='portable/firmware/dn1-... folder')
    ap.add_argument('--paced', type=float, default=0,
                    help='seconds to measure at real time first (default 0: skip)')
    ap.add_argument('--seconds', type=float, default=10,
                    help='seconds to measure unpaced (default 10)')
    args = ap.parse_args()

    folder = os.path.abspath(args.folder)
    syx = [f for f in os.listdir(folder) if f.endswith('.syx')]
    if len(syx) != 1:
        sys.exit('expected one .syx in %s, found %r' % (folder, syx))
    snapdir = os.path.join(folder, 'snapshots')
    subs = [d for d in os.listdir(snapdir)
            if os.path.isdir(os.path.join(snapdir, d))]
    if len(subs) != 1:
        sys.exit('expected one folder in %s, found %r' % (snapdir, subs))
    snaps = os.path.join(snapdir, subs[0])
    tmp = tempfile.mkdtemp(prefix='dncapbench-')
    card = os.path.join(tmp, 'plusdrive.img')
    shutil.copyfile(os.path.join(folder, 'plusdrive.img'), card)

    sections = os.path.join(folder, 'sections')
    os.environ['DT2_SYX'] = os.path.join(folder, syx[0])
    os.environ['DT2_SECTIONS'] = sections
    os.environ['DT2_SNAPSHOTS'] = snaps
    os.environ['DT2_PLUSDRIVE'] = card
    os.environ['DT2_MAIN_IMG'] = os.path.join(sections, 'section_3_MAIN_OS.bin')
    os.environ['DT2_DEVICES'] = os.path.join(ROOT, 'devices')
    os.chdir(ROOT)
    sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, 'tools'))

    from emu import gui, dsplink
    import livecheck
    gui.audioout.WaveOut = livecheck.StubOut

    dsps = []
    waited = [0.0]
    orig_init = dsplink.DspCpu.__init__
    orig_wait = dsplink.DspCpu.wait_idle

    def init(self, *a, **k):
        orig_init(self, *a, **k)
        dsps.append(self)

    def wait_idle(self):
        t0 = time.perf_counter()
        try:
            return orig_wait(self)
        finally:
            waited[0] += time.perf_counter() - t0

    dsplink.DspCpu.__init__ = init
    dsplink.DspCpu.wait_idle = wait_idle

    emu = gui.Emulator(os.path.join(snaps, 'gui.snap'), realtime=True)
    emu.start()
    if not emu.ready.wait(180):
        print('emulator not ready after 180 s', flush=True)
        os._exit(1)
    time.sleep(1.0)
    emu.inbox.append(('press', 11, 0))           # PLAY
    time.sleep(0.15)
    emu.inbox.append(('release', 11, 0))
    time.sleep(1.0)
    ips = emu._pits.sources[0].ips
    dsp = dsps[-1] if dsps else None
    print('dsp object: %s, threaded=%s' % (type(dsp).__name__ if dsp else None,
                                           getattr(dsp, 'threaded', None)), flush=True)

    if args.paced:
        i0, u0, t0 = emu.stats['instrs'], emu.live_underruns, time.perf_counter()
        time.sleep(args.paced)
        i1, u1, t1 = emu.stats['instrs'], emu.live_underruns, time.perf_counter()
        print('PACED %.0f s: realtime %.3f  dropouts %d  cushion %d ms'
              % (t1 - t0, (i1 - i0) / ips / (t1 - t0), u1 - u0, emu.live_target_ms),
              flush=True)

    emu.realtime = False
    time.sleep(1.0)
    emu.audio_clear()
    w0 = waited[0]
    d0 = dsp.wall if dsp else 0.0
    r0 = dsp.renders if dsp else 0
    n0 = dsp.dsp_instructions if dsp else 0
    i0, t0 = emu.stats['instrs'], time.perf_counter()
    time.sleep(args.seconds)
    i1, t1 = emu.stats['instrs'], time.perf_counter()
    w1 = waited[0]
    d1 = dsp.wall if dsp else 0.0
    r1 = dsp.renders if dsp else 0
    n1 = dsp.dsp_instructions if dsp else 0
    pcm = emu.audio_take()
    wall = t1 - t0
    samples = memoryview(pcm).cast('h') if len(pcm) >= 2 else []
    rms = (sum(v * v for v in samples) / len(samples)) ** 0.5 if len(samples) else 0.0
    print('UNPACED %.1f s: capacity %.3f  wait %.1f%%  dsp busy %.1f%%  rms %.0f  (ips %dM)'
          % (wall, (i1 - i0) / ips / wall, 100 * (w1 - w0) / wall,
             100 * (d1 - d0) / wall, rms, ips // 1_000_000), flush=True)
    nr = max(1, r1 - r0)
    print('RENDERS %d  instrs/render %.0f  us/render %.1f  trampoline_skipped %d'
          % (r1 - r0, (n1 - n0) / nr, 1e6 * (d1 - d0) / nr,
             dsp.fired['trampoline_skipped'] if dsp else -1), flush=True)
    emu.stop_flag.set()
    emu.join(15)
    shutil.rmtree(tmp, ignore_errors=True)
    os._exit(0)


if __name__ == '__main__':
    main()
