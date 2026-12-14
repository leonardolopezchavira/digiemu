#!/bin/zsh
# Opens a portable firmware's window through the panel worker: it resumes
# the last session only if it was saved against the +Drive as it is now,
# saves the session when the window closes, and rebuilds first when the
# +Drive changed (worker exit codes 3, 7 and 8).
#
# Usage: open-panel.sh PREFIX   (mc- for the Model:Cycles, ms- for the
# Model:Samples, dn1- for the Digitone, dt1- for the Digitakt; the first
# portable/firmware/PREFIX* folder is opened)
R="${0:A:h:h:h}"
PY="$R/.venv/bin/python"
cd "$R" || exit 1
dirs=(portable/firmware/${1:?usage: open-panel.sh PREFIX}*(N/))
if (( ! $#dirs )); then
  echo "No portable/firmware/$1* folder: import the firmware first." >&2
  exit 1
fi
N="${dirs[1]:t}"
export DIGIEMU_USB_LOG=1  # [usb] lines go to portable/firmware/$N/logs/panel.log
for attempt in 1 2; do
  "$PY" -m emu.portable --worker panel "$R/portable/firmware/$N"
  code=$?
  case $code in
    3|7|8) echo "Rebuilding $N from the +Drive as it is now..."
           "$PY" -m emu.portable --rebuild "$N" || exit 1 ;;
    *) exit $code ;;
  esac
done
