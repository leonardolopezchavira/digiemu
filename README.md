# digiemu — a Digitakt mk1, Digitone mk1, Model:Cycles and Model:Samples emulator

digiemu runs the Elektron Digitakt (mk1)'s, Digitone (mk1)'s, Model:Cycles'
and Model:Samples' own firmware on a Windows PC or an Apple silicon Mac. An
emulated ColdFire CPU boots the real operating system to its live user
interface, and a clickable front panel plays it: the screen, every key and
encoder with the key LEDs, the sequencer, the +Drive, and live 48 kHz audio.
On the Digitone a second emulated CPU runs the firmware's own FM voice
engine. The Digitone has a window of its own, and the two Models share one,
with velocity pads.

You bring the firmware. digiemu contains none of Elektron's code, and it is
not affiliated with or endorsed by Elektron.

## This fork: Model:Cycles, Model:Samples, Digitone and Digitakt improvements

This fork of [elekloader/digiemu](https://github.com/elekloader/digiemu)
adds the following for the Model:Cycles, the Model:Samples, the
Digitone (mk1) and the Digitakt (mk1). The downloads under Quick start are
upstream's builds and do not have them, so build from source (below). As
upstream, you bring the firmware (`model-cycles_OS1.13.syx`,
`model-samples_OS1.13.syx`, `Digitone_and_Digitone_Keys_OS1.44.syx`,
`Digitakt_OS1.53.syx`).

Where each machine stands:

| | Model:Cycles 1.13 | Model:Samples 1.13 | Digitone mk1 1.44 | Digitakt mk1 1.53 |
|---|---|---|---|---|
| Panel like the hardware | grey case | white case | silver, brushed-metal plate | flat black, yellow-green screen |
| FUNCTION-combo legends | yes | yes | yes | yes |
| Knob push by clicking | LEVEL/DATA | LEVEL/DATA | all nine knobs | all nine knobs |
| Key, page and knob LEDs | yes | yes | key and page LEDs | key, page and TRK LEDs |
| MIDI controller window (Learn) | yes | yes | yes | yes |
| BeatStep Pro layout | yes | yes | no | no |
| Transfer over USB | list, back up, load, folder copy | list, back up, load samples, folder copy | load sound packs, back up projects and sound banks | load samples |
| Free-running speed on an M1 | 3.18x real time | 2.78x | 2.19x | 2.7x |
| One-click launcher (macOS) | yes | yes | yes | yes |

- **A panel like the hardware.** The keys, knobs, pads and trig keys sit
  where they are on the device: a flat grey case for the Model:Cycles, a
  white one for the Model:Samples, and the silver Digitone mk1 panel on a
  brushed-aluminium plate with coloured FUNC and T1-T4 keys, and the
  black Digitakt mk1 panel with its orange FUNC key and legends, the track
  names under the trigs and a yellow-green screen. Each key
  shows its FUNCTION-combo legend, and the key LEDs light as on the
  hardware. On the Models each knob has its parameter-lock LED and the four
  page LEDs show 64-step patterns. Click the LEVEL/DATA knob (on the
  Digitone and Digitakt, any knob) without dragging to push it.
- **A MIDI controller as a second front panel.** MIDI > Controller... binds
  a controller's knobs, pads and buttons with Learn, and keeps them in
  `controller.json` (see Using the panel), on all four machines. Bindings
  made on one Model carry over to the other.
- **A ready-made Arturia BeatStep Pro layout, for the Models.** The
  **BeatStep Pro layout** button in the controller window binds everything
  at once, the same on both Models: 16 encoders = the 16 knobs, step
  buttons = trig keys, bottom pads = TRACK, T1-T6, PAGE, top pads =
  FUNCTION, PATTERN, DATA push, BACK, MACHINE, PUNCH, GATE, LFO, and
  STOP/PLAY/RECORD as on the device (SETTINGS, TEMPO and RETRIG stay on
  screen). Write the matching MIDI Control Center project with
  `uv run python -m emu.beatsteppro --preset "digiemu Models.beatsteppro"`,
  send it to the BeatStep Pro, and press CNTRL. There is no BeatStep Pro
  layout for the Digitone or Digitakt; bind a controller to them with Learn.
- **Elektron Transfer over USB.** Each machine opens a MIDI port named like
  the hardware's USB port (**Elektron Model:Cycles**, **Elektron
  Model:Samples**, **Elektron Digitone**, **Elektron Digitakt**), and
  Transfer finds the emulated
  device on it. On the Models it lists, backs up and loads projects, sounds
  and samples, including folder copies
  ([MODELS.md](MODELS.md#the-usb-midi-port-transfer-and-elektroid)). On
  the Digitone (OS 1.44 only) it has loaded a sound pack and backed up a
  project and a bank of sounds
  ([DIGITONE-MK1.md](DIGITONE-MK1.md#the-usb-midi-port-transfer)). On
  the Digitakt (OS 1.53 only) it has loaded samples
  ([DIGITAKT-MK1.md](DIGITAKT-MK1.md#the-usb-midi-port-transfer)).
- **A clean first boot.** First-time setup boots each machine a second
  time from its finished +Drive, as a power cycle would, and saves the
  session from that boot. On the Digitakt the factory install damages the
  firmware's memory, which froze it after a Transfer sample load.
  `DIGIEMU_FIRST_BOOT_REBOOT=0` turns it off.
- **Low-latency live audio.** The lag from a key or controller to the
  sound drops from about 370 ms to a 40 ms cushion on a Mac (80 ms
  elsewhere). `DIGIEMU_LIVE_MS=30` sets another cushion.
- **Fewer dropouts and more speed.** Native timers and idle loop, the
  emulator kept on the performance cores, and a real-time emulator thread
  on the Mac (`DIGIEMU_RT_THREAD=0` turns that off). The EMAC
  multiply-accumulate instructions run as generated code instead of helper
  calls ([patches/README.md](patches/README.md#what-the-inline-emac-patch-changes);
  `DIGIEMU_EMAC_INLINE=0` turns that off), and on the Digitone the DSP
  skips a jump routine on its hot path (`DIGIEMU_DSP_TRAMPOLINE=0` turns
  that off). Free-running on an M1: Model:Cycles 1.63x to 3.18x real time,
  Model:Samples 1.55x to 2.78x, Digitone 1.11x to 2.19x, Digitakt 1.35x
  to 2.7x. Screens and audio
  are the same with the speed-ups on and off.
- **A one-click installer and launchers on macOS.** See
  [Installing this fork on a Mac](#installing-this-fork-on-a-mac). The
  launchers, `tools/macos/Open Model Cycles.command`,
  `Open Model Samples.command`, `Open Digitone.command` and
  `Open Digitakt.command`, resume the last
  session and rebuild first when the +Drive changed (after a Transfer copy,
  say).

**Tested on a Mac only.** All of the above was built and tested on an
Apple silicon Mac (an M1 MacBook Air) and has not been tried on Windows.
From the code, this is what should carry over:

- **Expected to work on Windows:** the panels (layout, cases, legends,
  LEDs, knob push), the MIDI controller window and the BeatStep Pro layout,
  the quicker handling of controller input, and the emulator speed-ups
  (native timers and idle loop, the inline block budget and inline EMAC,
  all in the patched Unicorn that `tools\install-patched-unicorn.ps1`
  builds).
- **Mac only for now:** the 40 ms audio cushion (Windows plays through
  another sound backend and keeps 80 ms), keeping the emulator on the
  performance cores and the real-time emulator thread (both macOS calls),
  Transfer (the USB port is a virtual MIDI port, which Windows cannot
  create without a loopback driver such as loopMIDI), and the one-click
  launchers.

### Installing this fork on a Mac

For a Mac with Apple silicon (M1 or later). You need an internet
connection, about 3 GB of free space, and the firmware from Elektron's
website: `model-cycles_OS1.13.syx`, `model-samples_OS1.13.syx`,
`Digitone_and_Digitone_Keys_OS1.44.syx` and/or `Digitakt_OS1.53.syx` (from
the Model:Cycles, Model:Samples, Digitone and Digitakt support pages, inside
the OS download).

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
4. The installer then sets everything up by itself: uv and Python 3.12, the
   project's packages, cmake, and the emulator's patched Unicorn engine
   (built on your Mac; a few minutes). When it asks, pick your `.syx`
   files (Command-click to pick several). Each takes about a minute to
   set up, and the installer then opens the `tools/macos` folder.
5. Double-click **Open Model Cycles.command**, **Open Model
   Samples.command**, **Open Digitone.command** or **Open
   Digitakt.command** to play. Closing the
   window saves the session.

The installer can be run again at any time: what is already done is
skipped, so running it again is also how to add another machine's
firmware later. Your +Drives and sessions are kept in `portable/firmware` inside the
folder: copy that folder to keep them safe, or back up with Transfer.

To play a Model from a BeatStep Pro, press **BeatStep Pro layout** in the
window's MIDI > Controller..., and load the matching project onto the BeatStep with
Arturia's MIDI Control Center (see the BeatStep Pro bullet above). Any
other controller can be bound with Learn in the same window.

Developers who prefer git:
`git clone https://github.com/leonardolopezchavira/digiemu.git` and then
`zsh "digiemu/tools/macos/Install digiemu.command"`.


## Quick start (Windows)

1. Download `digiemu-win64-<version>.zip` from
   [Releases](https://github.com/irpina/digiemu/releases) and unzip it
   anywhere you can write to, except a OneDrive folder.
2. Get the firmware from Elektron's website: `Digitakt_OS1.53.syx` for the
   Digitakt, `Digitone_and_Digitone_Keys_OS1.44.syx` (or 1.43) for the
   Digitone, `model-cycles_OS1.13.syx` for the Model:Cycles or
   `model-samples_OS1.13.syx` for the Model:Samples.
3. Run `digiemu.exe`, click **Add firmware** and pick the `.syx`.
4. When it says the firmware is ready, click **Play**.

Step 3 runs once per firmware. On a desktop it takes about 25 seconds for a
Digitakt or Digitone, 15 for a Model:Samples and 35 for a Model:Cycles
(longer on a slow laptop). digiemu identifies the device and version from
the file itself,
prepares an emulated +Drive, and runs the firmware's own first boot, which
installs the factory project and sounds onto it. From then on, **Play** opens
that device's panel straight away, and closing the panel saves the session
so the next Play carries on where you left off. Any number of devices can be
set up side by side.

The exe is not code-signed, so Windows shows a SmartScreen prompt the first
time, and a PC with Smart App Control turned on blocks it.

## Quick start (macOS)

1. Download `digiemu-macos-arm64-<version>.dmg` from
   [Releases](https://github.com/irpina/digiemu/releases), open it, and drag
   **digiemu** to **Applications**. It runs on Macs with Apple silicon (M1
   or later), and it is signed and notarized by Apple: the first time, macOS
   asks whether to open it, as it does for any app from the internet.
2. Get the firmware from Elektron's website, as above.
3. Open digiemu, click **Add firmware** and pick the `.syx`.
4. When it says the firmware is ready, click **Play**.

Everything else works as on Windows. The app keeps your firmware folders,
sessions and logs in `~/Library/Application Support/digiemu`, since nothing
may be written inside the app itself.

## Using the panel

- **Keys:** click to press. **Shift-click latches** a key, for combinations
  such as FUNC + a trig; Esc (or *clear latched*) releases them.
- **Encoders:** mouse wheel or drag. Click the letter under a knob (or, on
  the Models, the LEVEL/DATA knob itself, and on the Digitone and Digitakt
  any knob) to push it.
- **Master Volume** (Digitakt and Digitone, top left): mouse wheel or drag.
  A software gain on the live output and on PLAY's replay, from silent up to
  1.5× (which can clip). The real knob is analog, so the firmware never sees
  it. On the Models, VOLUME is the firmware's own knob instead.
- **Audio:** MUTE silences the live output. PLAY replays what has been
  recorded, CLEAR empties the recording, and SAVE WAV writes it to a file.
- **MIDI:** the DIN MIDI IN and OUT ports. The MIDI button picks a device to
  play from and one to send to, and the choice is kept for next time. On
  Linux and macOS there are also virtual ports named after the device, for
  a DAW. Windows has no virtual MIDI ports, so there a DAW connects through
  a loopback port (made with loopMIDI, for example) picked like a device.
  The firmware's own MIDI CONFIG still applies: after setup, PORT CONFIG >
  INPUT FROM is USB only, so set it to MIDI (and OUTPUT TO, for MIDI out).
  The Windows and macOS apps include MIDI; from source it needs `uv sync --extra midi`.
- **A MIDI controller as a panel:** MIDI > Controller... binds the MIDI IN
  device's knobs, pads and buttons to the panel's own: pick a control,
  press Learn and move the controller's knob, pad or button. An endless
  encoder then turns the knob as the knob's own encoder does, a pad plays a
  pad with its velocity, and a button holds a key. This goes in as panel
  input, so the firmware's MIDI CONFIG does not matter for it, and whatever
  no binding claims (the keyboard's notes, say) still goes to MIDI IN. The
  bindings are kept in `controller.json` beside the session; see
  `emu/controller.py` for the format and the knob modes, and
  `uv run python -m emu.controller --monitor` to see what a controller
  sends. A Model's first controller window starts with the bindings made
  on the other Model, on the knobs and keys in the same places (the
  Cycles' COLOR is the Samples' SMPL START).
- **LOAD SAMPLES** (Digitakt and Model:Samples): see below.

The Digitakt window is laid out like the black Digitakt mk1's panel, flat
as the hardware, with a yellow-green screen: Master Volume and LEVEL/DATA
down the left, the eight encoders right of the screen with TRIG, SRC, FLTR,
AMP and LFO under them, FUNC (orange), TRK, PTN and BANK down the left, the
menu keys and transport beside them, and the sixteen trigs in two rows
with the track names under them. Under each key, in orange, is its FUNC
combination (FUNC + RECORD is Copy). **A click on a knob pushes it**; a
drag turns it. In menus the arrow keys move, YES or a click on LEVEL/DATA
enters, and NO goes back.

The Digitone window is laid out like the silver Digitone mk1's panel, on
a brushed-aluminium plate with a screw in each corner: MAIN VOLUME and LEVEL/DATA down the left, the eight encoders right of the
screen with the parameter pages under them, FUNC (teal) and the menu keys
and transport at the left, and T1–T4 in red, yellow, green and magenta
beside the trig keys. Under each key is its FUNC combination (FUNC +
RECORD is COPY). **A click on a knob pushes it**; a drag turns it. The
Digitone has no sample engine, so it has no LOAD SAMPLES.

The Model:Cycles and Model:Samples share a window: VOLUME and LEVEL/DATA at
the top left, fourteen knobs right of the screen, a row of keys, the
transport, six pads and sixteen trig keys. VOLUME is the firmware's own
knob, so there is no software Master Volume. **A pad's velocity is where you
click it**: the top edge is the hardest hit. A click on LEVEL/DATA pushes
it, which on the Model:Samples opens a folder or picks a sample in the
sample browser (WAVE).

### Loading samples

LOAD SAMPLES picks one or more WAV files and puts them in `/incoming` on the
+Drive, where the Digitakt's (or the Model:Samples') sample browser finds
them. Any WAV with 8-, 16-,
24- or 32-bit integer samples or 32-bit float samples works, at any sample
rate. Stereo is mixed down to mono, as on the hardware.

The firmware reads the +Drive's file index only when it starts, so loading
restarts it: digiemu saves and closes the session, writes the samples,
rebuilds (about 15 seconds) and opens the panel again. **Changes to the
project that you have not saved on the device may be lost**, so save first.

A sample keeps its file name, without the extension, up to 64 characters. A
name the firmware would confuse with one already there gets `-2`, `-3` and so
on. Files that cannot be loaded are listed and left out before anything
restarts.

### Your firmware folders

Everything lives next to the exe, in `firmware\<name>\`: your `.syx`, the
+Drive image (`plusdrive.img`), the snapshots and the logs. You can move or
copy the whole digiemu folder. On the Mac the same folders are in
`~/Library/Application Support/digiemu/`. **Do not share anything inside
`firmware`:** it is derived from Elektron's firmware.

- **Rebuild** starts the firmware again from its +Drive as it is now. Your
  projects and samples stay; the saved session does not.
- **Reset to factory** deletes the +Drive image and sets the firmware up
  again from scratch.

### Command line

`digiemu-console.exe` does the same without the window, which is what a CI
job testing a custom firmware build wants:

```text
digiemu-console.exe --add FILE.syx [--yes]   set up a firmware (--yes: accept an untested release)
digiemu-console.exe --list                   list what is set up here
digiemu-console.exe --rebuild NAME           start one again from its +Drive
digiemu-console.exe --reset NAME --yes       reset one to factory
digiemu-console.exe --check FILE.syx         check a build before you flash it (exit 0: it passed)
    [--baseline STOCK.syx] [--timing]        compare with this stock build; also time the audio
```

On the Mac the same program is `/Applications/digiemu.app/Contents/MacOS/digiemu`,
with the same options. `--home DIR` uses another data folder. On the
reference desktop, setting up takes about 23 seconds for a Digitakt (about
13 on a +Drive that already holds the factory content), 25 for a Digitone,
16 for a Model:Samples and 36 for a Model:Cycles.

### Checking a custom build before you flash it

In the app, **Check firmware...** takes the build's .syx and compares it
with the stock firmware you have set up here (or another stock .syx you
pick). A check takes a few minutes, runs in the background, and ends with
PASS or FAIL and the reasons. Its report stays in `checks/` next to
`digiemu.exe` (on the Mac, in `~/Library/Application Support/digiemu/`).

From source, `emu.fwcheck` does the same from the command line:

```text
python -m emu.fwcheck CUSTOM.syx --baseline STOCK.syx --out check
```

It checks the file as the device receives it (every checksum, the section
table, and a bootstrap version that would make the device rewrite its
bootstrap). It runs the build's own bootstrap from the flash, then boots
the OS from where that leaves it. Then it drives the build with a key
script under a stricter emulator:
- it holds the firmware to the MCF5441x's memory map, instruction set and
  exceptions;
- it times the firmware in core cycles, so the audio render is checked
  against its deadline;
- it compares every screen and sample with the stock build's.

[docs/FIRMWARE-CHECK.md](docs/FIRMWARE-CHECK.md) says what a pass means and
what no emulator run can tell you.

## Status

digiemu is tested with **Digitakt mk1 OS 1.53** (SHA-256
`9bdd44bb6102fb25c143cfab97bc92b7a89c463f795d3112dce89771e29bcc92`) and
**Digitone mk1 OS 1.43** (SHA-256
`c5a54cc05b921f2e4bd814834c5365c2a5aa01d7772a9a2961fac1c3095bf9aa`) and
**1.44** (SHA-256
`d4f200d04484333d82822db7744e6484d0def8f2db8ddf55ee2b780cc13c9659`),
**Model:Cycles OS 1.13** (SHA-256
`44fe586269631a0ca7da25a3383fc6733c314809505fc3cc52f1e0ed9800640c`) and
**Model:Samples OS 1.13** (SHA-256
`e11859b68deb7e5e3fe86ab32581212093849c4be5d3950add011eac398a2ce8`). Other
releases of these four are offered as untested and run once you confirm.
Other Elektron products are recognised and turned away for now.

**Works:** booting to the live user interface; every key, encoder and key
LED (and the Models' pads, with velocity); the sequencer and patterns; the
+Drive with projects (and, on the Digitakt and Model:Samples, samples); live
48 kHz audio; MIDI. On the Digitone the FM voices are rendered by its second
CPU's own code, on a thread of its own. A desktop runs about 2.5 times
faster than the Digitakt needs, which leaves headroom for live audio; the
Digitone also uses most of a second core. `tools/capbench.py` measures a
given PC. [MODELS.md](MODELS.md) covers what the Models add.

**Not yet:**
- The Digitakt's and Model:Samples' factory *sample* libraries live on the
  real devices' storage, not in the firmware, so `/factory` is empty and
  sounds that use it are silent until you load samples of your own.
- The Models' USB audio and battery (Power Handle) are not modelled.
- Whether a 44.1 kHz sample plays at the right pitch is not checked yet. A
  48 kHz sample's rendered output has been checked against its source.
- The Digitone runs as a plain Digitone: the Digitone Keys' keyboard, wheels
  and extra keys are not there.
- Some interrupt-controller behaviour is approximated rather than modelled.
- The macOS app has been built and played (Model:Cycles and Model:Samples)
  on an M1 in this fork, but not signed. There is no build for Intel Macs.

[docs/STATUS.md](docs/STATUS.md) has the details and the list of open work.

## From source

You need Python 3.12 (with [uv](https://docs.astral.sh/uv/)), a C toolchain
to build the patched Unicorn engine ([docs/UNICORN.md](docs/UNICORN.md)), and
your own `.syx`. Tested on Windows 11 and on Linux (WSL2, and Arch with
PipeWire). Live audio on Linux goes through PulseAudio's API and has been
run on Arch only.

```sh
uv sync
tools/install-patched-unicorn.sh           # Windows: tools\install-patched-unicorn.ps1
uv run python -m emu.portable              # the app, with its data in portable/
uv run python -m emu.portable --add Digitakt_OS1.53.syx   # or set up without the window
```

The emulator does not run without the patched Unicorn. Of the seven patches
in [patches/](patches/README.md), three fix how Unicorn emulates the
ColdFire's flags and its multiply-accumulate unit, three make it fast enough
for live audio, and one keeps Apple silicon and other aarch64 hosts from
crashing on a constant subtraction.

To work on the emulator itself (the panel on its own, the boot tools, the
tracing tools), start with [DIGITAKT-MK1.md](DIGITAKT-MK1.md);
[DIGITONE-MK1.md](DIGITONE-MK1.md) covers what the Digitone adds, and
[MODELS.md](MODELS.md) what the Model:Cycles and Model:Samples add.

### Building the Windows app

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\build-windows.ps1 `
    -BuildVenv ..\.venv-build -SitePackagesFrom <site-packages with PyInstaller> `
    -Out ..\build-out
```

The build is offline. It bundles the patched Unicorn from this checkout's
`.venv`, clears the exes' Control Flow Guard flag (Unicorn's `longjmp` fails
under it; the process then has the same protections as `python.exe`), and
runs a self-test of both exes before it writes the zip. The script's header
and [packaging/](packaging/) explain each step.

### Building the macOS app

```bash
python3.12 -m venv ../venv-mac
../venv-mac/bin/pip install -r requirements.txt -r requirements-build.txt
PYTHON=../venv-mac/bin/python tools/install-patched-unicorn.sh
tools/build-macos.sh --python ../venv-mac/bin/python --out ../build-out-mac \
    [--identity "Developer ID Application: ..." [--notarize]]
```

It builds `digiemu.app` for Apple silicon with
`packaging/digiemu-macos.spec`, signs it (ad hoc without `--identity`, which
is for trying it on that Mac only), runs the self-test on the signed app,
audits it, and makes `digiemu-macos-arm64-<version>.dmg`, auditing the app
again from inside the `.dmg`. It is signed with the hardened runtime and one
entitlement, `com.apple.security.cs.allow-jit`: Unicorn translates the
firmware's code as it runs, and without it cannot allocate the buffer for
that code. `--notarize` has Apple notarize the app and the `.dmg`, with an App
Store Connect API key in `NOTARY_KEY`, `NOTARY_KEY_ID` and `NOTARY_ISSUER`.
The script's header explains each step.

### Releasing

Releases are built by GitHub Actions
([.github/workflows/release.yml](.github/workflows/release.yml)):

1. Bump `APP_VERSION` in `emu/portable.py` in a pull request. Optionally add
   the release notes as `docs/releases/vX.Y.Z.md`. Then merge it.
2. Tag the merge commit and push the tag:
   `git tag vX.Y.Z origin/main && git push origin vX.Y.Z`.
3. On a Windows runner, the workflow checks that the tag matches
   `APP_VERSION`, builds the patched Unicorn from source, and runs
   `tools/build-windows.ps1` with the build tools pinned in
   `requirements-build.txt`. On a macOS runner it does the same with
   `tools/build-macos.sh`, which signs and notarizes the app. It then
   attaches the zip, the `.dmg` and `SHA256SUMS.txt` to a **draft** release
   for the tag.
4. Review the draft and publish it.

Signing the macOS app needs five repository secrets: `MACOS_CERTIFICATE`
(the Developer ID Application certificate with its private key, exported as
a `.p12`, base64-encoded), `MACOS_CERTIFICATE_PASSWORD`, and an App Store
Connect API key for notarizing: `NOTARY_KEY` (the `.p8` file's text),
`NOTARY_KEY_ID` and `NOTARY_ISSUER`.

A pull request that changes the build runs the same builds without
releasing anything, and keeps the zip and the `.dmg` as workflow artifacts.
Its app is signed with the Developer ID but not notarized: only a tag or a
manual run waits on Apple. A pull request from a fork has no secrets, so its
app is signed ad hoc.

### Tests

`tools/ci/run-tests.sh [PYTHON]` runs every test module on its own. Tests that
need the firmware skip without it, and none of the test data comes from
Elektron. CI runs the tests and a content guard, which rejects firmware,
snapshots, card images and any file over 1 MB, on every pull request.

## Documentation

| | |
|---|---|
| [docs/STATUS.md](docs/STATUS.md) | What works, what does not, and the open work |
| [docs/FIRMWARE-CHECK.md](docs/FIRMWARE-CHECK.md) | Checking a custom build before it goes on a device: what `emu.fwcheck` checks and what it cannot |
| [DIGITAKT-MK1.md](DIGITAKT-MK1.md) | How the mk1 emulation works: boot, panel, audio, sequencer, and the tools |
| [DIGITONE-MK1.md](DIGITONE-MK1.md) | The Digitone: its second CPU, card, panel and measurements |
| [MODELS.md](MODELS.md) | The Model:Cycles and Model:Samples: their scanned panel, codec, audio and +Drive |
| [docs/mk1/](docs/mk1/00-INDEX.md) | The firmware reference: 01–09 are generated, 10 onwards written by hand |
| [patches/README.md](patches/README.md) | The six Unicorn patches |
| [docs/TOOLS.md](docs/TOOLS.md) | The reverse-engineering tools |
| [docs/history/](docs/history/README.md) | Dated session handoffs, newest first |

## Relationship to digikit

digiemu is derived from [m-dwyer/digikit](https://github.com/m-dwyer/digikit)
at upstream commit `a5643ba`. Upstream targets the Digitakt II and Digitone
II, and those paths still work: every mk1 behaviour is selected by the device
file (`devices/digitakt.toml`), and a device file that says nothing keeps
upstream's behaviour. Upstream's README is
[docs/UPSTREAM-README.md](docs/UPSTREAM-README.md), and its research notes are
[docs/FINDINGS.md](docs/FINDINGS.md) and the
[upstream handoffs](docs/history/README.md#upstream-digitakt-ii-and-digitone-ii).

This repository is published as one snapshot rather than with digikit's
history. Not included: Elektron firmware, anything extracted from it
(sections, snapshots, card images), and any tooling for building, signing or
patching firmware images.

## Licence

GPL-2.0-or-later ([LICENSE](LICENSE)). The patches in `patches/` modify QEMU
source vendored inside Unicorn, so they carry its licence.

The licence covers the code here and nothing else. **No Elektron firmware is
included**; it is copyright Elektron. Nothing here grants any right to
Elektron's software, and nothing here is legal advice.

Container-format knowledge derives from `mischa85/elektron-firmware-tool`
(MIT). Architecture and memory-map facts marked *Documented* in
`docs/FINDINGS.md` derive from `lalzart/digitakt-ii-firmware-research-public`
(MIT). MIT is GPL-compatible, so both carry forward under this licence.
