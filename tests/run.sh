#!/bin/bash
# Run all tests, one file after another, or all files at once with --parallel.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
export PYTHONDONTWRITEBYTECODE=1
if [[ ${1:-} == --parallel ]]; then
  # Every test class is a process of its own, as many at a time as there are processors.
  one() {
    local out
    if out=$(python3 -m unittest -q "$1" 2>&1); then echo "ok   $1"; else printf 'FAIL %s\n%s\n' "$1" "$out"; return 1; fi
  }
  export -f one
  for file in test_*.py; do
    sed -n 's/^class \([A-Za-z]*\)(\(unittest.TestCase\|TempCase\|InstallCase\)).*/\1/p' "$file" | grep -v 'InstallCase' | sed "s/^/${file%.py}./"
  done | xargs -P "$(nproc)" -I{} bash -c 'one "{}"'
else
  exec python3 -m unittest discover -p 'test_*.py' "$@"
fi
