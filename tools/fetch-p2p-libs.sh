#!/bin/bash
# Puts libnimbus_p2p.so (zero-setup remote access: server-rs/p2p-client, built for Android by CI and published on the
# ci/android-p2p branch) into android/app/src/main/jniLibs/, where the Android build picks it up. Without it the app
# still builds and works; only "connect from anywhere" is missing. Used by build-android.yml and tools/mac-buildloop.sh.
cd "$(dirname "$0")/.." || exit 1
# NIMBUS_P2P_REQUIRED=1 (release builds): a missing library is an error, not a silent skip.
miss() { echo "fetch-p2p-libs: $1"; [ -n "$NIMBUS_P2P_REQUIRED" ] && exit 1; exit 0; }
git fetch -q origin +ci/android-p2p:refs/remotes/origin/ci-android-p2p 2>/dev/null || miss "no ci/android-p2p branch (yet)"
tmp=$(mktemp -d)
if git archive refs/remotes/origin/ci-android-p2p | tar -x -C "$tmp" && [ -f "$tmp/arm64-v8a/libnimbus_p2p.so" ]; then
  dest=android/app/src/main/jniLibs
  rm -rf "$dest" && mkdir -p "$dest" && cp -R "$tmp"/arm64-v8a "$tmp"/x86_64 "$dest"/ 2>/dev/null
  echo "fetch-p2p-libs: $(ls "$dest" | tr '\n' ' ')from $(git log -1 --format=%s refs/remotes/origin/ci-android-p2p)"
else
  rm -rf "$tmp"; miss "the branch has no library"
fi
rm -rf "$tmp"
