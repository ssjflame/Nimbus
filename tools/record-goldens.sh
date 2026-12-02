#!/usr/bin/env bash
# Re-record the Python server's answers the differential suites replay once Python is gone (server-rs/compat/goldens).
# Run after a deliberate change to the Python reference, while server/server.py still exists:
#   tools/record-goldens.sh              # every converted suite
#   tools/record-goldens.sh misc_diff    # one
# Each suite is recorded, then replayed against the Python server itself (fakebin/python-as-rust) as a check.
# Record in the environment CI replays in: a suite without "# needs: ffmpeg" must be recorded with no ffmpeg on the
# machine (the answers say whether ffmpeg exists); one with it, with the pinned ffmpeg first on PATH
# (tools/fetch-ffmpeg.sh linux64 <dir>), which is what CI installs. Not recorded on purpose: media_diff and play_diff (stream processes) and sync_diff (its random traffic carries wall-clock times, so a recording can't be matched).
set -euo pipefail
cd "$(dirname "$0")/../server-rs/compat"
SUITES=(${@:-misc_diff awake_diff handoff_diff img_diff keyshare_diff markers_diff rest_diff subs_diff cat_diff state_diff titles_diff lib_diff encode_diff subs_online_diff})
export NIMBUS_SERVER_BIN="$PWD/fakebin/python-as-rust"
for s in "${SUITES[@]}"; do
  rm -f goldens/"$s".*.json.gz
  echo "== record $s"; NIMBUS_ORACLE=record python3 "$s.py" | tail -1 || true
  echo "== replay $s"; NIMBUS_ORACLE=replay python3 "$s.py" | tail -1 || true
done
# Known: misc_diff reports one difference in its own replay check ("status: python says python") - the stand-in for
# the Rust side is Python, which names its core. Against the real Rust core that line passes.
