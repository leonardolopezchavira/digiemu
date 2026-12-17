# emutron: hardware-like Elektron windows and Transfer (a fork of digiemu)

<!-- Written in ASD-STE100 (Simplified Technical English). -->

emutron is a fork of
[elekloader/digiemu](https://github.com/elekloader/digiemu). digiemu is an
emulator. It runs the firmware of the Elektron Digitakt (mk1), Digitone
(mk1), Model:Cycles and Model:Samples, and it shows a front panel that you
can click.

Until version 0.5.1, the name of this fork was also digiemu. In the code,
the Python modules, the environment variables (`DIGIEMU_...`) and the data
folders still use the name digiemu.

This README gives only the changes that this fork adds to digiemu. For the
general guide to digiemu, refer to the upstream README in
[docs/UPSTREAM-DIGIEMU-README.md](docs/UPSTREAM-DIGIEMU-README.md). That
guide gives the Windows and macOS apps, the panel, the samples, the command
line, the build procedure and the tests.

You must supply the firmware. Get these files from the Elektron support
pages:

- `model-cycles_OS1.13.syx`
- `model-samples_OS1.13.syx`
- `Digitone_and_Digitone_Keys_OS1.44.syx`
- `Digitakt_OS1.53.syx`

This repository does not contain Elektron code. Elektron does not approve or
support this project.

**NOTE:** We did most of the work and the tests on an Apple silicon Mac (an
M1 MacBook Air). We also did a test of the Windows zip on one laptop. For
the results, refer to [Windows](#windows).

## Status of each machine

| | Model:Cycles 1.13 | Model:Samples 1.13 | Digitone mk1 1.44 | Digitakt mk1 1.53 |
|---|---|---|---|---|
| Window that looks like the hardware | flat grey case | white case | silver, brushed metal plate | flat black, yellow-green screen |
| FUNCTION legends | yes | yes | yes | yes |
| Knob push with a click | LEVEL/DATA | LEVEL/DATA | all nine knobs | all nine knobs |
| LEDs | keys, pages, knob parameter locks | keys, pages, knob parameter locks | keys, pages | keys, pages, TRK |
| MIDI controller window (Learn) | yes | yes | yes | yes |
| BeatStep Pro layout | yes | yes | no | no |
| Elektron Transfer through USB | list, back up, load, copy folders | list, back up, load samples, copy folders | load sound packs, back up projects and sound banks | load samples |
| Maximum speed on an M1 | 3.18 times real time | 2.78 times | 2.19 times | 2.7 times |
| Launcher for macOS | yes | yes | yes | yes |

This fork does not change the upstream paths for the Digitakt II and the
Digitone II.

## Changes in this fork

### Windows that look like the hardware

Each window puts the keys, knobs, pads and trig keys in the same positions
as on the machine. We used photos of the hardware for the layouts:

- **Model:Cycles:** a flat grey case. The LEVEL/DATA knob is blue and the
  VOLUME knob is white. The REVERB SIZE and DELAY TIME knobs are rose.
- **Model:Samples:** a white case with dark keys. The LEVEL/DATA knob is
  red-orange and the VOLUME knob is white.
- **Digitone mk1:** a silver panel on a brushed aluminium plate. The FUNC
  key is teal. The T1 to T4 keys are red, yellow, green and magenta.
- **Digitakt mk1:** a flat black panel with an orange FUNC key and orange
  legends. The track names (KICK to CYMBAL, MIDI A to MIDI H) are below the
  trig keys. The screen is yellow-green, as on the hardware.

Below each key, a legend shows the function of the key when you hold FUNC.
For example, FUNC + RECORD is COPY. The key LEDs come on as on the hardware.
The four page LEDs (1:4 to 4:4) show patterns of 64 steps. On the Models,
each knob has an LED for its parameter lock. On the Digitakt, the TRK key
has a small LED.

**To push a knob, click it and do not move the mouse.** On the Models, you
can push the LEVEL/DATA knob. On the Digitone and the Digitakt, you can push
all of the knobs. To turn a knob, drag it or use the mouse wheel.

On the Digitakt, use the menus as on the hardware:

- To move in a menu, push the arrow keys.
- To open an item, push YES or click the LEVEL/DATA knob.
- To go back, push NO.

### A MIDI controller as a second front panel

Use MIDI > Controller... to connect the knobs, pads and buttons of a MIDI
controller to the controls of the panel. To make a binding, do these steps:

1. Select a control in the list.
2. Push **Learn**.
3. Move the knob, pad or button on the controller.

An endless encoder turns the knob. A pad plays a pad with its velocity. A
button holds a key. The bindings go to the firmware as panel input, thus the
MIDI CONFIG settings of the firmware have no effect on them. Messages
without a binding, for example the notes of a keyboard, go to MIDI IN.

The window keeps the bindings in `controller.json`, next to the session.
You can also make a binding for the push of the DATA knob (DATA PUSH). The
bindings of one Model go to the other Model, on the knobs and keys in the
same positions.

To see the messages from a controller, use
`uv run python -m emu.controller --monitor`. For the file format and the
knob modes, refer to `emu/controller.py`.

### A BeatStep Pro layout for the Models

Push **BeatStep Pro layout** in the controller window. This button makes
all of the bindings for an Arturia BeatStep Pro. The layout is the same on
the two Models:

- The 16 encoders turn the 16 knobs.
- The step buttons are the trig keys.
- The bottom pads are TRACK, T1 to T6 and PAGE.
- The top pads are FUNCTION, PATTERN, DATA push, BACK, MACHINE, PUNCH, GATE
  and LFO.
- STOP, PLAY and RECORD are the same as on the machine.

SETTINGS, TEMPO and RETRIG have no pad. Use the window for these keys.

To set up the BeatStep Pro, do these steps:

1. Write the project for MIDI Control Center:
   `uv run python -m emu.beatsteppro --preset "digiemu Models.beatsteppro"`.
2. Send the project to the BeatStep Pro with the Arturia MIDI Control
   Center.
3. Push CNTRL on the BeatStep Pro.

The Digitone and the Digitakt have no layout of this type. To use a
controller with them, make the bindings with Learn.

### Elektron Transfer through USB

Each window opens a second pair of virtual MIDI ports. These ports have the
same name as the USB port of the hardware:

- **Elektron Model:Cycles**
- **Elektron Model:Samples**
- **Elektron Digitone**
- **Elektron Digitakt**

Elektron Transfer finds the emulated machine on this port. The firmware
replies with its own file protocol. These are the results of our tests:

- **Models:** Transfer lists, backs up and loads projects, sounds and
  samples. It also copies folders
  ([MODELS.md](MODELS.md#the-usb-midi-port-transfer-and-elektroid)).
- **Digitone (OS 1.44 only):** Transfer loaded a sound pack. It backed up a
  project and a bank of sounds
  ([DIGITONE-MK1.md](DIGITONE-MK1.md#the-usb-midi-port-transfer)).
- **Digitakt (OS 1.53 only):** Transfer loaded samples
  ([DIGITAKT-MK1.md](DIGITAKT-MK1.md#the-usb-midi-port-transfer)).

The firmware gives its correct OS version to Transfer. The window sends each
32 KB block of a sample to the firmware as one message.

To record all of the USB messages, set `DIGIEMU_USB_LOG=1`. The launchers
set it for you, and they write the messages to `logs/panel.log` in the
firmware folder.

To examine the port without Transfer, use these commands:

```sh
uv run python -m emu.usbrpc --selftest portable/firmware/<firmware folder>
uv run python -m emu.usbrpc --ping "Elektron Digitakt"   # when the window is open
```

**NOTE:** The port works only with the SHA-256 of each tested firmware. A
modified OS build does not get a port.

### Less audio delay, fewer dropouts and more speed

- **Audio delay:** The delay from a key or a controller to the sound was
  approximately 370 ms. It is now 40 ms on a Mac and 80 ms on other
  computers. To set a different value, use `DIGIEMU_LIVE_MS`.
- **Audio pace:** The output queue sets the pace of the emulator, not the
  clock of the computer. If the queue becomes empty, the window fills it
  again immediately. On a Mac, the audio output starts again after the queue
  becomes empty. During live audio, macOS does not put the app to sleep.
- **Speed:** The busiest timer (PIT3) and the idle loop run in native code.
  The generated code counts the block budget. On the Models, the patched
  Unicorn engine replies to the scan of the front panel. The EMAC
  multiply-accumulate instructions run as generated code, not as calls to
  helper functions
  ([patches/README.md](patches/README.md#what-the-inline-emac-patch-changes)).
  On the Digitone, the DSP does not use a jump routine on its fastest path.
  The DSP also has its own block budget.
- **Native audio path:** The audio DMA starts, the loops of the audio port
  (SSI) and the start of each interrupt run in native code, not in Python
  ([patches/README.md](patches/README.md)). On the Digitone, the main CPU
  starts approximately 3,000 DMA transfers each second, and each start is
  now approximately seven times faster. All four machines use the faster
  start of an interrupt. To stop this, set `DIGIEMU_NATIVE_AUDIO=0`.
- **Threads on a Mac:** The emulator thread and the window thread stay on
  the performance cores. During live audio, the emulator thread is a
  real-time thread.

This table gives the maximum speed on an M1, before and after these
changes:

| Machine | Before | After |
|---|---|---|
| Model:Cycles | 1.63 times real time | 3.18 times |
| Model:Samples | 1.55 times | 2.78 times |
| Digitone | 1.11 times | 2.19 times |
| Digitakt | 1.35 times | 2.7 times |

The screens and the audio are the same with and without these changes.

### A clean first boot

During the first setup, the setup procedure starts each machine two times.
The second start uses the completed +Drive, as after a power cycle. The
setup procedure saves the session from the second start.

On the Digitakt 1.53, the factory install of the firmware (FACTORY SOUNDS
to +DRIVE) puts 512 KB of data into a 256 KB heap buffer. This damages the
heap. Before this change, the saved session kept the damaged heap. After a
Transfer sample load, the firmware stopped. On the hardware, the next power
cycle removes this damage.

### Installer and launchers for macOS

For the installation, refer to [Installation from the source](#installation-from-the-source).
The launchers are in `tools/macos`:

- **Open Model Cycles**
- **Open Model Samples**
- **Open Digitone**
- **Open Digitakt**

A launcher opens the last session. If the +Drive changed (for example,
after a Transfer copy), the launcher first makes a new session from the
+Drive. Thus the firmware always uses the current +Drive. On the
Model:Samples, an old session once caused a Transfer list to repeat
continuously.

## Problems that we repaired

- **Transfer on the Models:** The USB port now opens after the window
  identifies the firmware. The firmware now gives its version to Transfer.
  Before this repair, the version was blank.
- **Large messages:** Transfer sends messages that are larger than 16 KB
  for samples. The window now sends these messages to the firmware through a
  scratch page, as one message.
- **Digitakt LEVEL/DATA push:** The window did not send this push. The push
  is on a seventh panel channel (control code 48). The window now sends it.
- **Knobs in the name screens (Digitakt and Digitone):** One notch moved
  four letters. Some screens of the firmware use each count of a knob as
  one step, and the window sends four counts for each notch. The window now
  divides the count by four on these screens (`[[raw_knob]]` in the device
  file). One notch now moves one letter.
- **Trackpad (Digitakt and Digitone on a Mac):** One swipe moved a knob
  many steps. The window now sends a maximum of one notch for each knob in
  each 100 ms.
- **Digitone DSP:** The block budget on the DSP thread did not restore a CPU
  protection setting. This could stop the DSP. The DSP thread now restores
  the setting.
- **Models:** The window does not put a coprocessor hook on the address of
  the panel scanner. We examined the LED identifiers of the knobs and the
  pages on the matrix of the machine. The select switch below PITCH does not
  have a key in the window.
- **Controller input:** The window divides MIDI packets that contain more
  than one message. It ignores START and STOP while you push a key quickly.
- **Window:** The window shows a status text again only when the text
  changes. This gives more time to the emulator.

## Switches

You can stop each change, for example to compare the speed. Set these
variables before you open a window:

| Variable | Result |
|---|---|
| `DIGIEMU_LIVE_MS=30` | Sets the live audio delay in ms (default: 40 on a Mac, 80 on other computers) |
| `DIGIEMU_RT_THREAD=0` | Stops the real-time emulator thread |
| `DIGIEMU_EMAC_INLINE=0` | Runs EMAC through the helper functions |
| `DIGIEMU_NATIVE_TIMER=0` | Runs PIT3 in Python |
| `DIGIEMU_NATIVE_IDLE=0` | Runs the idle loop in Python |
| `DIGIEMU_NATIVE_PANEL=0` | Runs the panel scan of the Models in Python |
| `DIGIEMU_NATIVE_AUDIO=0` | Runs the audio DMA, the SSI loops and the interrupt entry in Python |
| `DIGIEMU_DSP_TRAMPOLINE=0` | Uses the jump routine of the Digitone DSP |
| `DIGIEMU_FIRST_BOOT_REBOOT=0` | Starts the machine only one time during the first setup |
| `DIGIEMU_USB=0` | Does not open the USB MIDI port |
| `DIGIEMU_USB_LOG=1` | Records all of the USB messages |
| `DIGIEMU_RAW_KNOB=0` | Sends four counts for each notch on all screens, also the name screens |
| `DIGIEMU_WHEEL_MS=100` | Sets the minimum time between two trackpad notches on a knob, in ms (0: no limit) |

## Installation on a Mac

### Installation from the .dmg file

You need a Mac with Apple silicon (M1 or newer) and your `.syx` files. Do
these steps:

1. Open [Releases](https://github.com/leonardolopezchavira/emutron/releases)
   and download the newest **emutron-macos-arm64-x.y.z.dmg** (version 0.5.1
   and older: **digiemu-macos-arm64-x.y.z.dmg**).
2. Open the .dmg file and drag **emutron** to **Applications**.
3. Open **emutron** in Applications.
4. If macOS cannot verify the app, open **System Settings > Privacy &
   Security**. Scroll down and click **Open Anyway** next to "emutron".
   Then confirm. You do this step one time only.
5. Click **Add firmware** and select a `.syx` file. The setup takes
   approximately one minute for each firmware file.
6. Click **Play**.

**NOTE:** We do not have an Apple Developer ID. Thus Apple does not notarize
the app, and macOS shows the warning in step 4.

The app keeps the firmware folders, the sessions and the logs in
`~/Library/Application Support/digiemu`. When you replace the app with a
newer version, these files stay. The older digiemu app of this fork and the
upstream digiemu app use the same folder. If you install emutron, you can
delete the old digiemu app from Applications.

### Installation from the source

You need these items:

- A Mac with Apple silicon (M1 or newer)
- A connection to the internet
- Approximately 3 GB of free disk space
- Your `.syx` files

With this procedure, you also get the launchers in `tools/macos`. Do these
steps:

1. On this page, click **Code > Download ZIP**.
2. Open the ZIP file in Downloads.
3. Move the `emutron-main` folder to a permanent location, for example
   Documents.
4. Open `emutron-main/tools/macos`.
5. Double-click **Install emutron.command**.
6. If macOS cannot verify the file, open **System Settings > Privacy &
   Security**. Scroll down and click **Open Anyway** next to "Install
   emutron.command". Then confirm.
7. If macOS asks you to install the **command line developer tools**, click
   **Install**. When the installation is complete, double-click
   **Install emutron.command** again.
8. When the installer asks for the firmware, select your `.syx` files. To
   select more than one file, hold Command and click each file.
9. Wait until the installer opens the `tools/macos` folder.
10. To play, double-click **Open Model Cycles.command**, **Open Model
    Samples.command**, **Open Digitone.command** or **Open
    Digitakt.command**.

The installer gets uv, Python 3.12, the project packages and cmake. Then it
builds the patched Unicorn engine on your Mac. This takes some minutes.
Each firmware file takes approximately one minute.

When you close a window, the window saves the session.

You can start the installer again at any time. It does not do the completed
steps again. To add the firmware of a different machine, start the
installer again.

The +Drives and the sessions are in `portable/firmware`, in the
`emutron-main` folder. To keep them safe, make a copy of that folder, or
back up the machine with Transfer.

**NOTE:** To record the MIDI of a machine in a DAW, use the virtual port
with the name of the machine (for example, "Model:Cycles (digiemu)"). Do not
use the "Elektron ..." port. That port is the USB port for Transfer.

If you use git, do these steps:

1. Enter `git clone https://github.com/leonardolopezchavira/emutron.git`.
2. Enter `zsh "emutron/tools/macos/Install emutron.command"`.

## Windows

We did a test of the Windows zip on one laptop: a Lenovo T480 with an Intel
Core i7-8550U, 16 GB of memory and Windows 11 (14 December 2026).

- **Results on that laptop:**
  - The Model:Cycles plays correctly.
  - The Digitone plays at 99 to 101% of real time when the laptop is on
    mains power, with no dropouts (15 December 2026). Before the native
    audio path, it played at 93 to 97% of real time, and you heard clicks.
    On battery power it plays at 25 to 37% of real time. Do not use battery
    power for the Digitone.
  - Set the power mode to Best Performance.
  - Smart App Control blocks the app because the app has no code
    signature. To use the app, set Smart App Control to off in Windows
    Security. You possibly cannot set it to on again.
- **Changes for Windows in this fork:**
  - The Unicorn engine is compiled with clang-cl (`-O3`), not with
    Microsoft's compiler. `tools\install-patched-unicorn.ps1 -Compiler msvc`
    gives the old build.
  - The emulator, DSP and window threads get a higher priority.
    `DIGIEMU_WIN_PRIORITY=0` stops this.
  - Windows does not go to sleep and does not turn off the screen while
    live audio plays.
  - Short calls into the engine keep the Python lock (GIL), and the lock
    changes threads after 0.5 ms. This also applies on a Mac.
    `DIGIEMU_KEEP_GIL=0` and `DIGIEMU_SWITCH_MS=0` stop this.
  - The Windows app uses Python 3.12.
  - Live audio uses WinMM. `DIGIEMU_AUDIO_API=wasapi` uses WASAPI. On the
    test laptop, WASAPI gave more dropouts.
- **Tools to find slow parts:**
  - The panel log of a Digitone shows how much the DSP thread works and
    how long the emulator thread waits for it.
  - `DIGIEMU_PROFILE=1` writes the functions that use the most time of the
    emulator thread to the panel log, one time each 30 seconds.
- **To set an environment variable**, make a `.bat` file in the folder of
  `emutron.exe`, for example:

  ```
  set DIGIEMU_LIVE_MS=60
  start "" "%~dp0emutron.exe"
  ```

- **These parts work only on a Mac:**
  - The 40 ms audio delay (Windows uses 80 ms)
  - Transfer. The USB port is a virtual MIDI port. Windows cannot make a
    virtual port without a loopback driver, for example loopMIDI.
  - The installer and the launchers

## Documents

| Document | Contents |
|---|---|
| [docs/UPSTREAM-DIGIEMU-README.md](docs/UPSTREAM-DIGIEMU-README.md) | The upstream README of digiemu: the general guide |
| [MODELS.md](MODELS.md) | The Model:Cycles and Model:Samples: panel, LEDs, USB port and Transfer |
| [DIGITONE-MK1.md](DIGITONE-MK1.md) | The Digitone mk1: second CPU, panel, speed and USB port |
| [DIGITAKT-MK1.md](DIGITAKT-MK1.md) | The Digitakt mk1: boot, panel, audio, USB port and the heap damage during the first boot |
| [patches/README.md](patches/README.md) | The Unicorn patches: block budget, native timer, idle loop, panel, EMAC and audio path |
| [docs/STATUS.md](docs/STATUS.md) | The status of the emulation |

## Licence and credits

The licence is GPL-2.0-or-later, the same as upstream ([LICENSE](LICENSE)).
The patches in `patches/` change QEMU source code in Unicorn, thus they
have the QEMU licence. **This repository does not contain Elektron
firmware.** Elektron has the copyright of its firmware. The upstream authors
wrote digiemu. For the origin of digiemu in m-dwyer/digikit, refer to
[docs/UPSTREAM-DIGIEMU-README.md](docs/UPSTREAM-DIGIEMU-README.md#relationship-to-digikit).
