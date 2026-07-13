#!/usr/bin/env bash
#
# mayhem/test.sh — RUN jtbl's own test suite (deps already installed by mayhem/build.sh) and emit
# a CTRF (ctrf.io) summary. exit 0 iff failed==0. PATCH-grade oracle: the suite asserts exact
# rendered table strings and parsed-JSON structures (tests/test_get_json.py +
# tests/test_make_table.py, 30 unittest methods — upstream's ENTIRE suite, the same one
# runtests.sh / CI runs via `python3 -m unittest`), so a no-op patch that neuters the
# parser/renderer FAILS here (anti-reward-hacking).
#
# It does NOT compile — build.sh installed pytest + atheris + tabulate into the in-image site dir
# and compiled the jtbl_run_tests ELF wrapper. We only RUN the suite. The suite is routed through
# that compiled NON-system wrapper so the gate's sabotage check (neuter non-system binaries to
# exit(0)) actually perturbs the run (the CPython interpreter under /usr/bin would otherwise be
# spared).
set -uo pipefail
[ -n "${SOURCE_DATE_EPOCH:-}" ] || unset SOURCE_DATE_EPOCH
: "${MAYHEM_JOBS:=$(nproc)}"

SRC="${SRC:-/mayhem}"
cd "$SRC"

# Put the in-image site dir (atheris + tabulate + pytest) and the jtbl source tree on PYTHONPATH.
PY_PREFIX=/opt/toolchains/python
# shellcheck disable=SC1091
[ -f "$PY_PREFIX/env.sh" ] && source "$PY_PREFIX/env.sh"
export PYTHONPATH="$PY_PREFIX/site:$SRC${PYTHONPATH:+:$PYTHONPATH}"

# emit_ctrf <tool> <passed> <failed> [skipped] [pending] [other]
emit_ctrf() {
  local tool="$1" passed="$2" failed="$3" skipped="${4:-0}" pending="${5:-0}" other="${6:-0}"
  local tests=$(( passed + failed + skipped + pending + other ))
  cat > "${CTRF_REPORT:-$SRC/ctrf-report.json}" <<JSON
{
  "results": {
    "tool": { "name": "$tool" },
    "summary": {
      "tests": $tests,
      "passed": $passed,
      "failed": $failed,
      "pending": $pending,
      "skipped": $skipped,
      "other": $other
    }
  }
}
JSON
  printf 'CTRF {"results":{"tool":{"name":"%s"},"summary":{"tests":%d,"passed":%d,"failed":%d,"pending":%d,"skipped":%d,"other":%d}}}\n' \
    "$tool" "$tests" "$passed" "$failed" "$pending" "$skipped" "$other"
  [ "$failed" -eq 0 ]
}

RUNNER="$SRC/jtbl_run_tests"
if [ ! -x "$RUNNER" ]; then
  echo "test.sh: $RUNNER missing/not executable — mayhem/build.sh must build it first" >&2
  emit_ctrf "pytest" 0 1 0
  exit 1
fi

# Run the ENTIRE upstream suite (tests/ — the same unittest.TestCase suite upstream's runtests.sh
# and CI run; pytest collects unittest classes natively). -p no:cacheprovider keeps the read-only
# image happy.
LOG="$(mktemp)"
"$RUNNER" -p no:cacheprovider -q tests/ 2>&1 | tee "$LOG"
rc=${PIPESTATUS[0]}

# Parse pytest's summary line, e.g. "30 passed in 0.5s" / "1 failed, 29 passed in ...".
line="$(grep -E '^(=+ )?[0-9].*(passed|failed|error|skipped|xfailed|xpassed)' "$LOG" | tail -1)"
get() { echo "$line" | grep -oE "[0-9]+ $1" | grep -oE '^[0-9]+' | head -1; }
passed="$(get passed)";  passed="${passed:-0}"
failed="$(get failed)";  failed="${failed:-0}"
errors="$(get error)";   errors="${errors:-0}"
skipped="$(get skipped)"; skipped="${skipped:-0}"
xfailed="$(get xfailed)"; xfailed="${xfailed:-0}"
xpassed="$(get xpassed)"; xpassed="${xpassed:-0}"
rm -f "$LOG"

# pytest errors (collection/setup) count as failures for the oracle; count expected xfails as
# passes (they asserted the documented expectation) and any xpass as a failure.
failed=$(( failed + errors + xpassed ))
passed=$(( passed + xfailed ))

# If pytest itself could not run (rc!=0 and no parseable counts), report a failure.
if [ "$(( passed + failed + skipped ))" -eq 0 ] && [ "$rc" -ne 0 ]; then
  emit_ctrf "pytest" 0 1 0
  exit 1
fi

emit_ctrf "pytest" "$passed" "$failed" "$skipped"
