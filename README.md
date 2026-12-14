# digiemu, with hardware-like Elektron windows and Transfer (a fork)

This is a fork of [elekloader/digiemu](https://github.com/elekloader/digiemu),
which runs the Elektron Digitakt (mk1), Digitone (mk1), Model:Cycles and
Model:Samples' own firmware in an emulator with a clickable front panel.
This README covers only what this fork adds on top of it. Upstream's own
README, the general guide to digiemu (its Windows and macOS apps, the
panel, loading samples, the command line, building and testing), is kept in
[docs/UPSTREAM-DIGIEMU-README.md](docs/UPSTREAM-DIGIEMU-README.md).

You bring the firmware: `model-cycles_OS1.13.syx`,
`model-samples_OS1.13.syx`, `Digitone_and_Digitone_Keys_OS1.44.syx` and/or
`Digitakt_OS1.53.syx`, from Elektron's support pages. Nothing here contains
Elektron's code, and none of it is affiliated with or endorsed by Elektron.

**Tested on a Mac only.** Everything below was built and tested on an
Apple silicon Mac (an M1 MacBook Air). See [Windows](#windows) for what
should carry over.

## Where each machine stands

| | Model:Cycles 1.13 | Model:Samples 1.13 | Digitone mk1 1.44 | Digitakt mk1 1.53 |
|---|---|---|---|---|
| Window like the hardware | flat grey case | white case | silver, brushed-metal plate | flat black, yellow-green screen |
| FUNCTION-combo legends | yes | yes | yes | yes |
| Knob push by clicking | LEVEL/DATA | LEVEL/DATA | all nine knobs | all nine knobs |
| LEDs | keys, pages, knob p-locks | keys, pages, knob p-locks | keys, pages | keys, pages, TRK |
| MIDI controller window (Learn) | yes | yes | yes | yes |
| BeatStep Pro layout | yes | yes | no | no |
| Elektron Transfer over USB | list, back up, load, folder copy | list, back up, load samples, folder copy | load sound packs, back up projects and sound banks | load samples |
| Free-running speed on an M1 | 3.18x real time | 2.78x | 2.19x | 2.7x |
| One-click launcher (macOS) | yes | yes | yes | yes |

Upstream's Digitakt II and Digitone II paths are left as upstream had
them.

## What this fork adds

### Windows like the hardware

Each machine's window places its keys, knobs, pads and trig keys where the
device has them, laid out from photos of the hardware:

- **Model:Cycles**: the flat grey case, with the blue LEVEL/DATA and white
  VOLUME knobs and the rose REVERB SIZE and DELAY TIME knobs.
- **Model:Samples**: the white case, with dark keys, the red-orange
  LEVEL/DATA and white VOLUME.
- **Digitone mk1**: the silver panel on a brushed-aluminium plate, a teal
  FUNC key, and T1-T4 in red, yellow, green and magenta.
- **Digitakt mk1**: the flat black panel, with an orange FUNC key and
  orange legends, the track names under the trigs (KICK to CYMBAL, MIDI A
  to MIDI H), QUICK MUTE, and a yellow-green screen like the hardware's
  OLED.

Under each key is what it does with FUNCTION held (FUNC + RECORD is COPY).
The key LEDs light as on the hardware, and so do the four page LEDs
(1:4 to 4:4) for 64-step patterns. On the Models each knob has its
parameter-lock LED, and on the Digitakt TRK has its own small LED.

**A click on a knob, without dragging, pushes it.** On the Models that is
LEVEL/DATA. On the Digitone and Digitakt it is every knob. A drag or the
mouse wheel turns a knob. On the Digitakt, menus work as on the hardware:
the arrow keys move, YES or a click on LEVEL/DATA enters, and NO goes back.

### A MIDI controller as a second front panel

MIDI > Controller... binds a controller's knobs, pads and buttons to the
panel's own with Learn: pick a control, press Learn and move the
controller's knob, pad or button. An endless encoder turns the knob, a pad
plays a pad with its velocity, and a button holds a key. It goes in as panel
input, so the firmware's MIDI CONFIG does not matter for it. Whatever no
binding claims, such as a keyboard's notes, still goes to MIDI IN. The
bindings are kept in `controller.json` beside the session. The DATA knob's
push can be bound too, as DATA PUSH, and bindings made on one Model carry
over to the other, on the knobs and keys in the same places.

`uv run python -m emu.controller --monitor` shows what a controller sends.
See `emu/controller.py` for the file format and knob modes.

### A ready-made Arturia BeatStep Pro layout (the Models)

**BeatStep Pro layout** in the controller window binds everything at once,
the same on both Models:

- the 16 encoders are the 16 knobs, and the step buttons the trig keys;
- the bottom pads are TRACK, T1-T6 and PAGE;
- the top pads are FUNCTION, PATTERN, DATA push, BACK, MACHINE, PUNCH, GATE
  and LFO;
- STOP, PLAY and RECORD are as on the device.

SETTINGS, TEMPO and RETRIG stay on screen. Write the matching MIDI Control
Center project with
`uv run python -m emu.beatsteppro --preset "digiemu Models.beatsteppro"`,
send it to the BeatStep Pro with Arturia's MIDI Control Center, and press
CNTRL. The Digitone and Digitakt have no ready-made layout: bind a
controller to them with Learn.

### Elektron Transfer over USB

Each window opens a second pair of virtual MIDI ports named like the
hardware's USB port: **Elektron Model:Cycles**, **Elektron Model:Samples**,
**Elektron Digitone** or **Elektron Digitakt**. Elektron Transfer finds the
emulated machine on it, and the firmware answers with its own file
protocol:

- On the Models, Transfer lists, backs up and loads projects, sounds and
  samples, including folder copies
  ([MODELS.md](MODELS.md#the-usb-midi-port-transfer-and-elektroid)).
- On the Digitone (OS 1.44 only), it has loaded a sound pack and backed up
  a project and a bank of sounds
  ([DIGITONE-MK1.md](DIGITONE-MK1.md#the-usb-midi-port-transfer)).
- On the Digitakt (OS 1.53 only), it has loaded samples
  ([DIGITAKT-MK1.md](DIGITAKT-MK1.md#the-usb-midi-port-transfer)).

The firmware reports its real OS version. Transfer's 32 KB sample blocks are
handed to the firmware whole. `DIGIEMU_USB_LOG=1` prints every message each
way, and the launchers turn it on, writing to the firmware folder's
`logs/panel.log`. Check the port without Transfer:

```sh
uv run python -m emu.usbrpc --selftest portable/firmware/<firmware folder>
uv run python -m emu.usbrpc --ping "Elektron Digitakt"   # with the window open
```

The port is keyed to each firmware's SHA-256, so a modified OS build gets no
port.

### Low-latency live audio, fewer dropouts and more speed

- **Latency.** The lag from a key or controller to the sound drops from
  about 370 ms to a 40 ms cushion on a Mac (80 ms elsewhere).
  `DIGIEMU_LIVE_MS` sets another cushion. The emulator is paced to the
  output queue rather than the wall clock, a dry queue is refilled at once
  (the macOS AudioQueue restarts after it runs dry), and live audio keeps
  macOS from napping the app.
- **Speed.** The busiest timer (PIT3) and the idle loop run natively, the
  block budget is counted inline in the generated code, and the Models'
  front-panel scan is answered in the patched Unicorn. The EMAC
  multiply-accumulate instructions run as generated code instead of helper
  calls
  ([patches/README.md](patches/README.md#what-the-inline-emac-patch-changes)).
  On the Digitone, the DSP skips a jump routine on its hot path and gets
  its own inline budget.
- **Scheduling on a Mac.** The emulator and window threads stay on the
  performance cores, and the emulator thread runs as a real-time thread
  under live audio.

Free-running on an M1, before and after: Model:Cycles 1.63x to 3.18x real
time, Model:Samples 1.55x to 2.78x, Digitone 1.11x to 2.19x, Digitakt
1.35x to 2.7x. Screens and audio are the same with the speed-ups on and
off.

### A clean first boot

First-time setup boots each machine a second time from its finished
+Drive, as a power cycle would, and saves the session from that second boot.
On the Digitakt 1.53, the firmware's factory install (FACTORY SOUNDS to
+DRIVE) unpacks 512 KB into a 256 KB heap buffer. A session saved straight
after it kept the damaged heap, and the firmware froze after a Transfer
sample load. On the hardware the next power-on clears it.

### One-click install and launchers on macOS

See [Installing on a Mac](#installing-on-a-mac). The launchers in
`tools/macos` (**Open Model Cycles**, **Open Model Samples**, **Open
Digitone** and **Open Digitakt**) resume the last session. They rebuild it
first when the +Drive has changed, after a Transfer copy for example, so
the firmware never runs on a stale copy of its own +Drive (on the
Model:Samples that once made a Transfer listing loop forever).

## Fixes along the way

- **Transfer on the Models:** the USB port opens only after the firmware is
  identified. The release header is seeded, so the software-version request
  no longer answers blank.
- **Model:Samples:** messages over 16 KB, which Transfer uses for samples,
  go through a scratch page in one piece.
- **Digitakt:** the LEVEL/DATA push was not wired at all. It turned out to
  be on a seventh panel channel (control code 48), so it now pushes.
- **Digitone:** the DSP's thread kept a CPU protection setting wrong under
  the inline budget, which could crash it.
- **Models:** no stray coprocessor hook on the panel scanner's address. The
  knob and page LED ids are checked on the device's matrix, and the select
  switch under PITCH has no key of its own.
- **Controller input:** merged MIDI packets are split, and START/STOP is
  dropped while a key is tapped.
- **Window:** a status text is redrawn only when it changes, which leaves
  more time for emulation.

## Switches

Each improvement can be turned off for comparison. Set these before
starting a window:

| Variable | Effect |
|---|---|
| `DIGIEMU_LIVE_MS=30` | live-audio cushion in ms (default 40 on a Mac, 80 elsewhere) |
| `DIGIEMU_RT_THREAD=0` | no real-time emulator thread |
| `DIGIEMU_EMAC_INLINE=0` | EMAC through the helper calls |
| `DIGIEMU_NATIVE_TIMER=0` | PIT3 in Python |
| `DIGIEMU_NATIVE_IDLE=0` | idle loop in Python |
| `DIGIEMU_NATIVE_PANEL=0` | Models' panel scan in Python |
| `DIGIEMU_DSP_TRAMPOLINE=0` | the Digitone DSP's jump routine as before |
| `DIGIEMU_FIRST_BOOT_REBOOT=0` | first-time setup boots once |
| `DIGIEMU_USB=0` | no USB MIDI port |
| `DIGIEMU_USB_LOG=1` | log every USB message |

## Installing on a Mac

For a Mac with Apple silicon (M1 or later). This fork has no prebuilt
release. Upstream's downloads do not have these changes, so install from
source as below. You need an internet connection, about 3 GB of free space,
and your `.syx` files.

1. On this page, click **Code > Download ZIP**. Open the ZIP in Downloads
   and move the `digiemu-main` folder somewhere to keep it, such as
   Documents.
2. Open `digiemu-main/tools/macos` and double-click
   **Install digiemu.command**. macOS says it cannot verify the file: open
   **System Settings > Privacy & Security**, scroll down, click **Open
   Anyway** next to "Install digiemu.command", and confirm. (Or open
   Terminal, type `zsh ` with a space, drag the file onto the window, and
   press Return.)
3. If macOS offers to install the **command line developer tools**, click
   **Install**, wait for it to finish, and double-click
   **Install digiemu.command** again.
4. The installer sets everything up by itself: uv and Python 3.12, the
   project's packages, cmake, and the emulator's patched Unicorn engine
   (built on your Mac, which takes a few minutes). When it asks, pick your
   `.syx` files (Command-click to pick several). Each takes about a minute
   to set up, and the installer then opens the `tools/macos` folder.
5. Double-click **Open Model Cycles.command**, **Open Model
   Samples.command**, **Open Digitone.command** or **Open
   Digitakt.command** to play. Closing the window saves the session.

Run the installer again at any time: what is already done is skipped, so it
is also how to add another machine's firmware later. Your +Drives and
sessions are kept in `portable/firmware` inside the folder: copy that folder
to keep them safe, or back up with Transfer.

To record a machine's MIDI in a DAW, use the virtual port named after it
(for example "Model:Cycles (digiemu)"), not the "Elektron ..." port, which
is the USB stand-in for Transfer.

Developers who prefer git:
`git clone https://github.com/leonardolopezchavira/digiemu.git`, then
`zsh "digiemu/tools/macos/Install digiemu.command"`.

## Windows

Nothing here has been tried on Windows. From the code:

- **Expected to work:** the windows (layouts, cases, legends, LEDs, knob
  push), the controller window and the BeatStep Pro layout, the quicker
  controller input, the clean first boot and the emulator speed-ups. The
  speed-ups live in the patched Unicorn that
  `tools\install-patched-unicorn.ps1` builds.
- **Mac only for now:**
  - the 40 ms cushion (Windows keeps 80 ms);
  - the performance-core and real-time thread settings;
  - Transfer: the USB port is a virtual MIDI port, which Windows cannot
    create without a loopback driver such as loopMIDI;
  - the one-click installer and launchers.

## Documentation

| | |
|---|---|
| [docs/UPSTREAM-DIGIEMU-README.md](docs/UPSTREAM-DIGIEMU-README.md) | Upstream digiemu's README: the general guide |
| [MODELS.md](MODELS.md) | The Model:Cycles and Model:Samples: panel, LEDs, USB port and Transfer |
| [DIGITONE-MK1.md](DIGITONE-MK1.md) | The Digitone mk1: its second CPU, panel, speed and USB port |
| [DIGITAKT-MK1.md](DIGITAKT-MK1.md) | The Digitakt mk1: boot, panel, audio, USB port and the first-boot heap overrun |
| [patches/README.md](patches/README.md) | The Unicorn patches: inline budget, native timer, idle and panel, inline EMAC |
| [docs/STATUS.md](docs/STATUS.md) | Where the emulation stands |

## Licence and credits

GPL-2.0-or-later, as upstream ([LICENSE](LICENSE)). The patches in
`patches/` modify QEMU source vendored inside Unicorn, so they carry its
licence. **No Elektron firmware is included**; it is copyright Elektron.
digiemu itself is upstream's work (see
[docs/UPSTREAM-DIGIEMU-README.md](docs/UPSTREAM-DIGIEMU-README.md#relationship-to-digikit)
for its own origins in m-dwyer/digikit).
