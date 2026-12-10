#!/usr/bin/env bash
# Puts the pinned rclone for one platform into a folder (next to the bundled ffmpeg).
#
#   tools/fetch-rclone.sh <mac|win64|linux64> <dest-dir>
#
# Downloads rclone's own release zips from GitHub and checks each against the SHA-256 in tools/rclone.lock.
# mac = one universal binary made from the arm64 and x86_64 builds (lipo). Exit codes: 0 done, 2 bad usage,
# 4 download or checksum failed. Nothing is left in <dest-dir> unless every check passed.
set -euo pipefail
PLAT="${1:-}"; DEST="${2:-}"
case "$PLAT" in mac|win64|linux64) ;; *) echo "usage: fetch-rclone.sh <mac|win64|linux64> <dest-dir>" >&2; exit 2 ;; esac
[ -n "$DEST" ] || { echo "usage: fetch-rclone.sh <mac|win64|linux64> <dest-dir>" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck disable=SC1091
. "$HERE/rclone.lock"
V="$RCLONE_VERSION"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
sha() { if command -v sha256sum >/dev/null; then sha256sum "$1" | awk '{print $1}'; else shasum -a 256 "$1" | awk '{print $1}'; fi; }
get() {   # get <arch-name> <expected sha> -> unpacked folder path on stdout
  local name="rclone-$V-$1" want="$2"
  curl -fsSL --retry 4 --retry-delay 3 -o "$TMP/$name.zip" "https://github.com/rclone/rclone/releases/download/$V/$name.zip" \
    || { echo "::error::couldn't download $name.zip" >&2; exit 4; }
  local got; got="$(sha "$TMP/$name.zip")"
  [ "$got" = "$want" ] || { echo "::error::$name.zip checksum is $got, tools/rclone.lock says $want" >&2; exit 4; }
  (cd "$TMP" && { command -v unzip >/dev/null && unzip -q -o "$name.zip" || python3 -m zipfile -e "$name.zip" .; })
  echo "$TMP/$name"
}
mkdir -p "$TMP/out"
case "$PLAT" in
  mac)
    A="$(get osx-arm64 "$SHA256_OSX_ARM64")"; X="$(get osx-amd64 "$SHA256_OSX_AMD64")"
    lipo -create "$A/rclone" "$X/rclone" -output "$TMP/out/rclone"
    cp "$A/README.txt" "$TMP/out/rclone-README.txt" 2>/dev/null || true ;;
  win64)
    W="$(get windows-amd64 "$SHA256_WINDOWS_AMD64")"; cp "$W/rclone.exe" "$TMP/out/rclone.exe" ;;
  linux64)
    L="$(get linux-amd64 "$SHA256_LINUX_AMD64")"; cp "$L/rclone" "$TMP/out/rclone" ;;
esac
chmod 755 "$TMP/out"/rclone* 2>/dev/null || true
mkdir -p "$DEST"
cp -R "$TMP/out/." "$DEST/"
echo "rclone $V ($PLAT) -> $DEST"
ls -l "$DEST"/rclone*
