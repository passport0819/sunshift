#!/bin/bash
# Asked by the bar panel after `omarchy plugin add`, where this folder is the whole repository: does ./install.sh
# still have to run? Prints one word, or nothing when all is set up:
#   running  the panel's Set up button started install.sh, and it has not finished
#   failed   the last setup ended with an error (setup.log says why)
#   setup    the program or its service is not installed yet
#   update   `omarchy plugin update` brought a version the installed program does not have yet
#   twice    the panel of an earlier ./install.sh is in the bar as well
set -uo pipefail
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=installer/common.sh
. "$SRC/installer/common.sh"

if systemctl --user is-active --quiet sunshift-setup.service 2>/dev/null; then
  echo running
  exit 0
fi
need=
if [[ ! -e $DATA/VERSION || ! -e $UNITS/sunshift.service ]]; then
  need=setup
elif [[ $(< "$DATA/VERSION") != "$(< "$SRC/share/VERSION")" ]]; then
  need=update
elif [[ $(cat "$STATE_ROOT/installed" 2>/dev/null) != "$(< "$SRC/share/VERSION")" ]]; then
  need=setup  # install.sh did not reach its end (review of 1.9.2, F-007)
elif [[ -e $PLUGIN ]]; then
  need=twice
fi
# A failure counts until a newer version arrives or install.sh succeeds another way (Antigravity F-004). It counts also
# when every file is in place, e.g. after the service refused to start (F-001 of the 1.8.1 audit).
# Succeeding is install.sh reaching its end, not its first files: a Set up turned away while an install ran in a
# terminal logs its error in between (Carbon on 1.9.2, I-001).
log=$STATE_ROOT/setup.log
if [[ $(tail -n 1 "$log" 2>/dev/null) =~ ^exit\ [1-9] && $log -nt $SRC/share/VERSION &&
      ( ! -e $STATE_ROOT/installed || $log -nt $STATE_ROOT/installed ) ]]; then
  need=failed
fi
echo "$need"
