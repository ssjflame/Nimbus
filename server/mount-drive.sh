#!/bin/bash
# Legacy helper (nimbus.sh now does the Drive mounting itself). Kept for anyone who sourced it in their own scripts.
# Nimbus then shows your Drive's Nimbus folder as an extra library folder, alongside your local ones.
# Change these if you named things differently:
REMOTE="${NIMBUS_REMOTE:-gdrive}"          # the name you gave the remote in `rclone config`
FOLDER="${NIMBUS_DRIVE_FOLDER:-Nimbus}"    # the folder in your Drive that holds movies/ and shows/
# How much disk the Drive cache may use (GB): NIMBUS_CACHE_GB, else "drive_cache_gb" in config.json, else 100.
# A big cache = films you've started play back from your Mac's disk, so seeking a 4K film doesn't re-download it.
_cfg_cache_gb() {
  _c="${NIMBUS_CONFIG:-$(cd "$(dirname "$0")" && pwd)/config.json}"
  [ -f "$_c" ] && python3 -c 'import json,sys;v=json.load(open(sys.argv[1])).get("drive_cache_gb");print(int(v) if v else "")' "$_c" 2>/dev/null
}
CACHE_GB="${NIMBUS_CACHE_GB:-$(_cfg_cache_gb)}"
CACHE_GB="${CACHE_GB:-100}"
MNT="$HOME/NimbusDrive"

if ! command -v rclone >/dev/null 2>&1; then
  echo ""
  echo "  rclone isn't installed yet - see the 'Google Drive' section of README.md."
  read -r -p "  Press Enter to close…"; exit 1
fi
if ! rclone listremotes | grep -q "^${REMOTE}:"; then
  echo ""
  echo "  There's no rclone remote called '${REMOTE}' yet. Run:  rclone config   (see README.md)"
  read -r -p "  Press Enter to close…"; exit 1
fi

mkdir -p "$MNT" "$HOME/.cache/nimbus-rclone"
MOUNTED_HERE=0
if mount | grep -qF " on ${MNT} "; then
  echo "  Google Drive is already connected."
else
  MOUNTED_HERE=1
  echo "  Connecting Google Drive…"
  rclone mount "${REMOTE}:" "$MNT" \
    --vfs-cache-mode full --vfs-cache-max-size "${CACHE_GB}G" --vfs-cache-max-age 336h \
    --vfs-read-chunk-size 32M --vfs-read-chunk-size-limit 2G --vfs-read-ahead 2G --buffer-size 256M \
    --dir-cache-time 1000h --poll-interval 1m --attr-timeout 30s \
    --cache-dir "$HOME/.cache/nimbus-rclone" --volname "Google Drive" --allow-non-empty --daemon
  for _ in $(seq 1 40); do mount | grep -qF " on ${MNT} " && break; sleep 0.5; done
fi
if ! mount | grep -qF " on ${MNT} "; then
  echo "  Couldn't mount Google Drive. Is FUSE-T installed? (see README.md)"
  read -r -p "  Press Enter to close…"; exit 1
fi
mkdir -p "$MNT/$FOLDER/movies" "$MNT/$FOLDER/shows"
# Nimbus adds this as an extra library folder ("Google Drive") next to your local folders
export NIMBUS_DRIVE_PATH="$MNT/$FOLDER"
echo "  Google Drive folder: $NIMBUS_DRIVE_PATH (shown alongside your local library)"
NIMBUS_EXIT=0
# A Nimbus already running in another window will use this Drive too - then never unmount it from here.
if curl -s -m 2 "http://127.0.0.1:${PORT:-8080}/api/status" 2>/dev/null | grep -q '"version"'; then NIMBUS_EXIT=10; fi
# Unmount on exit only if this window mounted Drive AND this window's Nimbus was the one using it
# (exit code 10 = another Nimbus was already running and took over, so Drive must stay connected for it).
unmount_drive() {
  [ "$MOUNTED_HERE" = "1" ] || return 0
  [ "$NIMBUS_EXIT" = "10" ] && { echo "  Leaving Google Drive connected for the Nimbus that's already running."; return 0; }
  umount "$MNT" 2>/dev/null || diskutil unmount "$MNT" >/dev/null 2>&1
}
# Runs Nimbus and explains the special exit codes (no Python traceback for "already running")
run_nimbus() {
  "$@"
  local code=$?
  [ "$NIMBUS_EXIT" = "10" ] || NIMBUS_EXIT=$code
  case "$code" in
    0|10|130) ;;
    11|12) read -r -p "  Press Enter to close…" ;;
    *) echo "  Nimbus stopped with an error (code $code) - see above."; read -r -p "  Press Enter to close…" ;;
  esac
  return 0
}
