#!/bin/zsh
# Install digiemu from this folder on an Apple silicon Mac: double-click it
# (or run it with zsh). It can be run again at any time: whatever is already
# done is skipped, so a second run only adds firmware.
#
#   1. Apple's command line developer tools (git, clang), if missing
#   2. uv, which fetches Python 3.12 and the project's packages
#   3. cmake, to build the emulator's patched Unicorn engine
#   4. the patched Unicorn (tools/install-patched-unicorn.sh), if not built
#   5. your firmware: pick the Model:Cycles / Model:Samples .syx files
#      (DIGIEMU_INSTALL_SYX, one path per line, gives them without the dialog)
#
# Then open the Models with "Open Model Cycles.command" and
# "Open Model Samples.command" in this same folder.

R="${0:A:h:h:h}"
HERE="${0:A:h}"
cd "$R" || exit 1

step() { print -P "\n%B==> $*%b" }
finish() {
  print "\n$1"
  if [[ -z $DIGIEMU_INSTALL_SYX ]]; then
    print "\nPress Return to close this window."
    read -r
  fi
  exit ${2:-0}
}
fail() { finish "Install stopped: $*" 1 }

print -P "%BInstalling digiemu in%b $R"

[[ $(uname -m) == arm64 ]] || fail "digiemu needs a Mac with Apple silicon (M1 or later)."

# A folder downloaded as a ZIP is quarantined, and macOS would ask about
# every launcher in it; this is your own copy, so clear that once.
xattr -dr com.apple.quarantine "$R" 2>/dev/null
chmod +x "$HERE"/*.command "$HERE"/*.sh 2>/dev/null

step "1/5  Apple's command line developer tools"
if ! xcode-select -p >/dev/null 2>&1 || ! xcrun --find clang >/dev/null 2>&1; then
  xcode-select --install 2>/dev/null
  finish "macOS is now installing Apple's command line developer tools.
When that has finished, double-click \"Install digiemu\" again." 0
fi
print "Already installed."

step "2/5  uv and Python 3.12"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh \
    || fail "could not install uv (is the Mac online?)"
fi
uv sync --extra midi || fail "could not set up Python and the project's packages"

step "3/5  cmake"
if ! command -v cmake >/dev/null; then
  uv tool install cmake || fail "could not install cmake"
fi
print "$(cmake --version | head -1)"

step "4/5  The emulator's patched Unicorn engine"
PY="$R/.venv/bin/python"
if "$PY" - <<'PY' 2>/dev/null
import sys, unicorn
from emu import native
uc = unicorn.Uc(unicorn.UC_ARCH_M68K, unicorn.UC_MODE_BIG_ENDIAN)
sys.exit(0 if native.inline_available(uc) else 1)
PY
then
  print "Already built."
else
  print "Building it (a few minutes)..."
  # Unicorn's configure wants pkg-config to exist, though it needs nothing
  # from it: a stand-in that knows no packages will do.
  if ! command -v pkg-config >/dev/null; then
    stub=$(mktemp -d "${TMPDIR:-/tmp}/digiemu-pkgconfig.XXXXXX")
    print '#!/bin/sh\ncase "$1" in --version) echo 0.29.2;; *) exit 1;; esac' \
      > "$stub/pkg-config"
    chmod +x "$stub/pkg-config"
    export PATH="$stub:$PATH"
  fi
  tools/install-patched-unicorn.sh || fail "the Unicorn engine did not build"
fi

step "5/5  Firmware"
syx=()
if [[ -n $DIGIEMU_INSTALL_SYX ]]; then
  syx=(${(f)DIGIEMU_INSTALL_SYX})
else
  print "Pick the firmware files you downloaded from elektron.se:"
  print "model-cycles_OS1.13.syx and/or model-samples_OS1.13.syx."
  picked=$(osascript -e 'set fs to choose file with prompt "Pick your Model:Cycles and/or Model:Samples firmware (.syx). Command-click to pick both." with multiple selections allowed
set out to ""
repeat with f in fs
  set out to out & POSIX path of f & linefeed
end repeat
return out' 2>/dev/null)
  syx=(${(f)picked})
fi
if (( ! $#syx )); then
  print "No firmware picked. Run \"Install digiemu\" again to add it later."
fi
for f in $syx; do
  [[ -f $f ]] || { print "Not a file: $f"; continue; }
  print "\nSetting up ${f:t} (under a minute)..."
  "$PY" -m emu.portable --add "$f" || print "${f:t} was not set up (see above)."
done

step "Installed"
"$PY" -m emu.portable --list
[[ -z $DIGIEMU_INSTALL_SYX ]] && open "$HERE"
finish "Done. To play, double-click \"Open Model Cycles\" or \"Open Model Samples\"
in the folder that just opened ($HERE)."
