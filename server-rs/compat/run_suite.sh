#!/bin/bash
# Run one compatibility suite against the Rust binary:   compat/run_suite.sh <name>      (list: ls compat/suites)
#
# A suite is compat/suites/<name>.sh. It runs from compat/ with `set -e -o pipefail` and these variables set:
#   NIMBUS_SERVER_BIN   the Rust server      NIMBUS_P2P_PROXY   the iroh client proxy (when built)
# Optional header comments, read by CI and by this script:
#   # needs: ffmpeg     CI puts a static ffmpeg + ffprobe on PATH (fast)
#   # apt: pkg pkg      other system packages (slow on runners: avoid when you can)
#   # pip: pkg pkg      Python packages the suite needs (CI installs them)
#   # retry: N          run it up to N more times when it fails (only for tests that depend on the outside world)
# CI runs every suite as its own job (workflow "Build server-rs"), so adding a suite = adding one file here.
cd "$(dirname "$0")" || exit 2
name="$1"; f="suites/$name.sh"
[ -f "$f" ] || { echo "no such suite: $name (have: $(ls suites | sed 's/\.sh$//' | tr '\n' ' '))"; exit 2; }
root="$(cd .. && pwd)"
: "${NIMBUS_SERVER_BIN:=$root/target/release/nimbus-server}"
: "${NIMBUS_P2P_PROXY:=$root/target/release/nimbus-p2p-proxy}"
export NIMBUS_SERVER_BIN NIMBUS_P2P_PROXY
[ -x "$NIMBUS_SERVER_BIN" ] || { echo "no Rust server at $NIMBUS_SERVER_BIN (cargo build --release, or set NIMBUS_SERVER_BIN)"; exit 2; }
retries=$(sed -n 's/^# retry: *\([0-9][0-9]*\).*/\1/p' "$f" | head -n 1)
tries=$(( ${retries:-0} + 1 ))
for i in $(seq 1 "$tries"); do
  echo "== suite $name (attempt $i of $tries) =="
  if bash -e -o pipefail "$f"; then echo "== suite $name: passed =="; exit 0; fi
  echo "== suite $name: attempt $i failed =="
done
exit 1
