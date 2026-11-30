#!/bin/bash
# Builds Nimbus.app with one command.
#   ./build.sh              → build/Build/Products/Release/Nimbus.app (+ copies it next to this script)
#   ./build.sh --homebrew   → use Homebrew's libmpv instead of MPVKit (brew install mpv first)
#   ./build.sh --open       → just generate the Xcode project and open it
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

SPEC="project.yml"
OPEN=0
for a in "$@"; do
  case "$a" in
    --homebrew) SPEC="project-homebrew.yml" ;;
    --open) OPEN=1 ;;
  esac
done

if ! command -v xcodegen >/dev/null 2>&1; then
  echo "  XcodeGen isn't installed — installing it with Homebrew…"
  if ! command -v brew >/dev/null 2>&1; then
    echo "  Homebrew isn't installed either. Get it from https://brew.sh then run this again."; exit 1
  fi
  brew install xcodegen
fi
if ! xcode-select -p 2>/dev/null | grep -q "Xcode.app"; then
  echo "  Xcode isn't selected as the developer tools. Run:"
  echo "    sudo xcode-select -s /Applications/Xcode.app/Contents/Developer"
  exit 1
fi

echo "  Generating Nimbus.xcodeproj from $SPEC…"
xcodegen generate --spec "$SPEC" --quiet

if [ "$OPEN" = "1" ]; then open Nimbus.xcodeproj; exit 0; fi

echo "  Building (the first build downloads MPVKit, ~150 MB — give it a few minutes)…"
xcodebuild -project Nimbus.xcodeproj -scheme Nimbus -configuration Release \
  -derivedDataPath build -destination 'platform=macOS,arch=arm64' \
  CODE_SIGN_IDENTITY="-" CODE_SIGN_STYLE=Manual DEVELOPMENT_TEAM="" \
  build | { command -v xcbeautify >/dev/null 2>&1 && xcbeautify || cat; }

APP="build/Build/Products/Release/Nimbus.app"
if [ -d "$APP" ]; then
  rm -rf "./Nimbus.app"
  cp -R "$APP" "./Nimbus.app"
  echo ""
  echo "  Done! Nimbus.app is in $(pwd)"
  echo "  Drag it into your Applications folder. First launch: right-click it → Open."
else
  echo "  The build didn't produce Nimbus.app — scroll up for the first error."; exit 1
fi
