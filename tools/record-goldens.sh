#!/usr/bin/env bash
# Re-record the Python server's answers the differential suites replay once Python is gone (server-rs/compat/goldens).
# Run after a deliberate change to the Python reference, while server/server.py still exists:
#   tools/record-goldens.sh              # every converted suite
#   tools/record-goldens.sh misc_diff    # one
# Each suite is recorded, then replayed against the Python server itself (fakebin/python-as-rust) as a check.
#
# Recordings must be made in the environment CI replays in:
#   - a suite whose suites/*.sh says "# needs: ffmpeg" gets the pinned ffmpeg (tools/ffmpeg.lock, the same build the
#     apps ship and compat CI installs) first on PATH;
#   - every other suite must see NO ffmpeg at all. The Python server also looks in /usr/local/bin, /usr/bin and
#     /opt/homebrew/bin, so on a machine with ffmpeg installed this script hides it in a private mount namespace
#     (Linux, as root: unshare + overlay). Elsewhere it refuses rather than record the wrong answers.
# Not recorded on purpose: media_diff and play_diff (stream processes), subs_online_diff (auto-sync measures a
# slightly different offset on different machines even with the same ffmpeg) and sync_diff (its random traffic carries
# wall-clock times, so a recording can't be matched).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/server-rs/compat"
SUITES=(${@:-misc_diff awake_diff handoff_diff img_diff keyshare_diff markers_diff rest_diff subs_diff cat_diff state_diff titles_diff lib_diff encode_diff})
export NIMBUS_SERVER_BIN="$PWD/fakebin/python-as-rust"
FF="${NIMBUS_PINNED_FFMPEG:-$HOME/.cache/nimbus-ffmpeg}"

needs_ffmpeg() { grep -l "python3 $1.py" suites/*.sh | xargs grep -l "^# needs: .*ffmpeg" >/dev/null 2>&1; }
has_ffmpeg() { for d in /usr/local/bin /usr/bin /opt/homebrew/bin; do [ -e "$d/ffmpeg" ] || [ -e "$d/ffprobe" ] && return 0; done; command -v ffmpeg >/dev/null || command -v ffprobe >/dev/null; }

hide_ffmpeg() {   # run "$@" with ffmpeg/ffprobe invisible: private mount namespace, overlay whiteouts
  if ! has_ffmpeg; then "$@"; return; fi
  [ "$(uname)" = Linux ] && [ "$(id -u)" = 0 ] && command -v unshare >/dev/null || {
    echo "ffmpeg is installed here and can't be hidden (needs Linux + root): record on a machine without it" >&2; exit 1; }
  local clean; clean="$(mktemp -d)"
  for d in $(echo "$PATH" | tr ':' ' '); do [ -d "$d" ] || continue; for f in "$d"/*; do
    b="$(basename "$f")"; [ "$b" = ffmpeg ] || [ "$b" = ffprobe ] || [ -e "$clean/$b" ] || ln -s "$f" "$clean/$b"; done; done
  unshare -m bash -c '
    set -e
    for d in /usr/local/bin /usr/bin /opt/homebrew/bin; do
      [ -d "$d" ] || continue
      w=$(mktemp -d); mkdir -p "$w/up" "$w/work"; n=0
      for f in ffmpeg ffprobe; do [ -e "$d/$f" ] && mknod "$w/up/$f" c 0 0 && n=1; done
      [ $n = 1 ] && mount -t overlay overlay -o "lowerdir=$d,upperdir=$w/up,workdir=$w/work" "$d"
    done
    PATH="'"$clean"'" exec "$@"' bash "$@"
}

with_pinned() {
  [ -x "$FF/ffmpeg" ] || bash "$ROOT/tools/fetch-ffmpeg.sh" linux64 "$FF" >/dev/null
  PATH="$FF:$PATH" "$@"
}

for s in "${SUITES[@]}"; do
  if needs_ffmpeg "$s"; then run=with_pinned; else run=hide_ffmpeg; fi
  rm -f goldens/"$s".*.json.gz
  echo "== record $s ($run)"; NIMBUS_ORACLE=record $run python3 "$s.py" | tail -1 || true
  echo "== replay $s"; NIMBUS_ORACLE=replay $run python3 "$s.py" | tail -1 || true
done
rm -f goldens/*.tmp
# Known: misc_diff reports one difference in its own replay check ("status: python says python") - the stand-in for
# the Rust side is Python, which names its core. Against the real Rust core that line passes.
