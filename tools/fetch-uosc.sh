#!/usr/bin/env bash
# Bundle uosc (https://github.com/tomasklaen/uosc, LGPL-2.1-or-later — compatible with Nimbus's GPL-3.0-or-later)
# into desktop/src-tauri/mpv: scripts/uosc + fonts. Our own script-opts/uosc.conf is kept.
set -euo pipefail
VER="${UOSC_VERSION:-5.2.0}"
DEST="$(cd "$(dirname "$0")/.." && pwd)/desktop/src-tauri/mpv"
TMP="$(mktemp -d)"
curl -fsSL --retry 3 -o "$TMP/uosc.zip" "https://github.com/tomasklaen/uosc/releases/download/${VER}/uosc.zip"
# unzip is not on every runner (Windows images dropped it): Python always is
(cd "$TMP" && { command -v unzip >/dev/null && unzip -q uosc.zip || python3 -m zipfile -e uosc.zip .; })
rm -rf "$DEST/scripts/uosc" "$DEST/fonts"
cp -R "$TMP/scripts/uosc" "$DEST/scripts/uosc"
cp -R "$TMP/fonts" "$DEST/fonts"
# One fix of our own (noted in NIMBUS-BUNDLED.txt): uosc 5.2.0's opacity_to_alpha has no clamp, so an animation
# that overshoots (opacity > 1, or NaN while the window has no size yet) makes string.format fail with
# "bad argument #2 to 'format'" and kills uosc's renderer. Seen on slow virtual screens in CI; also possible on
# real machines under load. Clamp to 0..1 (NaN counts as fully visible).
UTILS="$DEST/scripts/uosc/lib/utils.lua"
python3 - "$UTILS" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
old = "\treturn 255 - math.ceil(255 * opacity)"
new = ("\tif opacity ~= opacity then opacity = 1 end -- Nimbus: NaN while the window has no size yet\n"
       "\topacity = math.max(0, math.min(1, opacity)) -- Nimbus: animations can overshoot\n"
       "\treturn 255 - math.ceil(255 * opacity)")
if old not in s:
    sys.exit("uosc's opacity_to_alpha changed: check whether the clamp is still needed")
open(p, "w").write(s.replace(old, new, 1))
PY
SHA=$(sha256sum "$TMP/uosc.zip" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$TMP/uosc.zip" | cut -d' ' -f1)
echo "uosc ${VER} from github.com/tomasklaen/uosc releases, sha256 ${SHA}. Licence: LGPL-2.1-or-later. Modified by Nimbus: opacity_to_alpha in lib/utils.lua clamps to 0..1." > "$DEST/scripts/uosc/NIMBUS-BUNDLED.txt"
rm -rf "$TMP"
test -f "$DEST/scripts/uosc/main.lua"
echo "bundled uosc ${VER} (${SHA})"
# Upscaling presets: the same shader set the Mac app ships (repo shaders/upscale, licences alongside).
SRC="$(cd "$(dirname "$0")/.." && pwd)/shaders/upscale"
if [ -f "$SRC/presets.json" ]; then
  find "$DEST/shaders" -mindepth 1 ! -name README.md -delete 2>/dev/null || true
  cp "$SRC"/*.glsl "$SRC"/*.hook "$SRC"/presets.json "$SRC"/LICENSE.* "$DEST/shaders/"
  echo "bundled upscaling shaders: $(ls "$DEST/shaders" | wc -l) files"
fi
