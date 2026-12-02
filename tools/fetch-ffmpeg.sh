#!/usr/bin/env bash
# Puts the pinned ffmpeg + ffprobe (and their licence/source notes) for one platform into a folder.
#
#   tools/fetch-ffmpeg.sh <mac|win64|linux64> <dest-dir>
#
# Downloads ffmpeg-<platform>.tar.gz from this repo's toolchain release (tools/ffmpeg.lock: TOOLCHAIN_TAG) and
# checks it against the SHA-256 in the lock. Exit codes: 0 done, 2 bad usage, 3 not pinned yet, 4 download or
# checksum failed. Nothing is left in <dest-dir> unless the check passed.
set -euo pipefail
PLAT="${1:-}"; DEST="${2:-}"
case "$PLAT" in mac|win64|linux64) ;; *) echo "usage: fetch-ffmpeg.sh <mac|win64|linux64> <dest-dir>" >&2; exit 2 ;; esac
[ -n "$DEST" ] || { echo "usage: fetch-ffmpeg.sh <mac|win64|linux64> <dest-dir>" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
# shellcheck disable=SC1091
. "$HERE/ffmpeg.lock"
case "$PLAT" in mac) WANT="$SHA256_MAC" ;; win64) WANT="$SHA256_WIN64" ;; linux64) WANT="$SHA256_LINUX64" ;; esac
REPO="${GITHUB_REPOSITORY:-ssjflame/Nimbus}"
ASSET="ffmpeg-$PLAT.tar.gz"
URL="https://github.com/$REPO/releases/download/$TOOLCHAIN_TAG/$ASSET"
if [ -z "$WANT" ]; then
  echo "::warning::tools/ffmpeg.lock has no SHA256 for $PLAT yet - not bundling ffmpeg" >&2
  exit 3
fi
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
if ! curl -fsSL --retry 4 --retry-delay 3 -o "$TMP/$ASSET" "$URL"; then
  echo "::error::couldn't download $URL" >&2; exit 4
fi
if command -v sha256sum >/dev/null; then GOT="$(sha256sum "$TMP/$ASSET" | awk '{print $1}')"
else GOT="$(shasum -a 256 "$TMP/$ASSET" | awk '{print $1}')"; fi
if [ "$GOT" != "$WANT" ]; then
  echo "::error::$ASSET checksum is $GOT, tools/ffmpeg.lock says $WANT" >&2; exit 4
fi
mkdir -p "$TMP/x"
tar -xzf "$TMP/$ASSET" -C "$TMP/x"
mkdir -p "$DEST"
cp -R "$TMP/x/." "$DEST/"
chmod 755 "$DEST"/ffmpeg* "$DEST"/ffprobe* 2>/dev/null || true
echo "ffmpeg ($PLAT, $TOOLCHAIN_TAG, sha256 $GOT) -> $DEST"
ls -l "$DEST"
