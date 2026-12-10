#!/bin/bash
# Run all tests, one file after another, or all files at once with --parallel.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")" || exit 1
export PYTHONDONTWRITEBYTECODE=1
# Run from a git hook (a pre-push check in a linked work tree), git's own variables would point the tests' throwaway
# repositories at this one.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_PREFIX GIT_OBJECT_DIRECTORY
# One index of the place list for this run, shared by its processes, removed at the end.
places=$(mktemp -d -t sunshift-places-XXXXXX) || exit 1
trap 'rm -rf -- "$places"' EXIT
export SUNSHIFT_PLACES_INDEX=$places/index.sqlite
if [[ ${1:-} == --parallel ]]; then
  # Every test class is a process of its own, as many at a time as there are processors.
  # shellcheck disable=SC2329  # called by name from the bash that xargs starts
  one() {
    local out
    if out=$(python3 -m unittest -q "$1" 2>&1); then echo "ok   $1"; else printf 'FAIL %s\n%s\n' "$1" "$out"; return 1; fi
  }
  export -f one
  # The test loader names the classes, so none is missed because of its name or base class. Only classes
  # that hold tests count (the shared InstallCase base holds none).
  classes=$(python3 -c '
import glob, unittest
seen = set()
def walk(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from walk(test)
        else:
            yield test
for path in sorted(glob.glob("test_*.py")):
    module = path[:-3]
    for test in walk(unittest.defaultTestLoader.loadTestsFromName(module)):
        if type(test).__module__ == module:
            seen.add(f"{module}.{type(test).__name__}")
# A module that cannot be imported loads as one failed test that belongs to unittest, which the lines above
# leave out: without this the parallel run would pass without the tests of that module.
if unittest.defaultTestLoader.errors:
    raise SystemExit("\n".join(unittest.defaultTestLoader.errors))
print("\n".join(sorted(seen)))
') || { echo "FAIL: could not list the test classes" >&2; exit 1; }
  # Nothing found must not look like success.
  if [[ -z $classes ]]; then echo "FAIL: no test classes found, nothing was run" >&2; exit 1; fi
  printf '%s\n' "$classes" | xargs -P "$(nproc)" -I{} bash -c 'one "{}"'
  exit $?
else
  python3 -m unittest discover -p 'test_*.py' "$@"  # not exec: the trap above removes the index
fi
