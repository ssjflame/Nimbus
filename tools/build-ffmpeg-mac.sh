#!/usr/bin/env bash
# Builds a universal (Apple Silicon + Intel) ffmpeg + ffprobe for Nimbus.app from pinned upstream sources.
#
#   tools/build-ffmpeg-mac.sh <out-dir>
#
# Runs on an Apple Silicon Mac (CI: macos-15). The Intel half is cross-compiled. Every library is linked statically;
# the result only needs what ships with macOS 14+ (libSystem, libz, libbz2, libiconv, libc++ and the system
# frameworks) - the script checks that with otool and fails otherwise.
#
# Versions and the exact commits are in tools/ffmpeg.lock. A commit that doesn't match the lock fails the build;
# an empty commit in the lock is printed as "PIN name=<sha>" so it can be filled in.
#
# Enabled because the servers use them (grep server/ server-rs/): libx264, libx265 (shrink), libopus, VideoToolbox
# (h264_videotoolbox), libdav1d (AV1 decode), libzimg (zscale/tonemap for HDR), libass + freetype + fribidi +
# harfbuzz (subtitles= burn-in). Not included: libvmaf (the quality score in Shrink is optional and skipped without it).
set -euo pipefail

OUT="${1:?usage: build-ffmpeg-mac.sh <out-dir>}"
HERE="$(cd "$(dirname "$0")" && pwd)"
LOCK="$HERE/ffmpeg.lock"
MIN_MACOS=14.0
JOBS="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"
WORK="${FFMPEG_WORK:-$PWD/.ffmpeg-build}"
mkdir -p "$WORK/src" "$OUT"
OUT="$(cd "$OUT" && pwd)"

# shellcheck disable=SC1090
. "$LOCK"

need() { command -v "$1" || { echo "missing tool: $1 (brew install $2)" >&2; exit 1; }; }
need nasm nasm; need meson meson; need ninja ninja; need cmake cmake; need autoreconf autoconf; need pkg-config pkgconf
command -v glibtoolize || command -v libtoolize || { echo "missing tool: libtool" >&2; exit 1; }
command -v libtoolize >/dev/null || export LIBTOOLIZE=glibtoolize   # Homebrew names GNU libtoolize "glibtoolize"

PINS_OK=1
fetch() {   # name url tag lock-sha
  local name="$1" url="$2" tag="$3" want="$4" dir="$WORK/src/$1"
  if [ ! -d "$dir/.git" ]; then
    git -c advice.detachedHead=false clone -q --depth 1 --branch "$tag" "$url" "$dir"
  fi
  local got; got="$(git -C "$dir" rev-parse HEAD)"
  if [ -z "$want" ]; then
    echo "PIN ${name}=${got}   (${tag})"
    PINS_OK=0
  elif [ "$got" != "$want" ]; then
    echo "::error::$name $tag is $got, tools/ffmpeg.lock says $want" >&2
    exit 1
  fi
  echo "$name $tag $got $url" >> "$WORK/SOURCES.txt"
}

: > "$WORK/SOURCES.txt"
fetch x264     https://code.videolan.org/videolan/x264.git        "$X264_REF"     "$X264_COMMIT"
fetch x265     https://bitbucket.org/multicoreware/x265_git.git   "$X265_TAG"     "$X265_COMMIT"
fetch opus     https://github.com/xiph/opus.git                   "$OPUS_TAG"     "$OPUS_COMMIT"
fetch dav1d    https://code.videolan.org/videolan/dav1d.git       "$DAV1D_TAG"    "$DAV1D_COMMIT"
fetch zimg     https://github.com/sekrit-twc/zimg.git             "$ZIMG_TAG"     "$ZIMG_COMMIT"
fetch freetype https://github.com/freetype/freetype.git           "$FREETYPE_TAG" "$FREETYPE_COMMIT"
fetch fribidi  https://github.com/fribidi/fribidi.git             "$FRIBIDI_TAG"  "$FRIBIDI_COMMIT"
fetch harfbuzz https://github.com/harfbuzz/harfbuzz.git           "$HARFBUZZ_TAG" "$HARFBUZZ_COMMIT"
fetch libass   https://github.com/libass/libass.git               "$LIBASS_TAG"   "$LIBASS_COMMIT"
fetch ffmpeg   https://github.com/FFmpeg/FFmpeg.git               "$FFMPEG_TAG"   "$FFMPEG_COMMIT"
git -C "$WORK/src/zimg" submodule update --init --depth 1 -q 2>/dev/null || true

build_arch() {
  local arch="$1"
  local P="$WORK/$arch/prefix" B="$WORK/$arch/build"
  local host cpu
  case "$arch" in
    arm64)  host=aarch64-apple-darwin; cpu=aarch64 ;;
    x86_64) host=x86_64-apple-darwin;  cpu=x86_64 ;;
  esac
  rm -rf "$B"; mkdir -p "$P" "$B"
  local CF="-arch $arch -mmacosx-version-min=$MIN_MACOS -O2"
  export CFLAGS="$CF" CXXFLAGS="$CF" LDFLAGS="-arch $arch -mmacosx-version-min=$MIN_MACOS"
  export MACOSX_DEPLOYMENT_TARGET=$MIN_MACOS
  # only our own .pc files: nothing from Homebrew may leak into the binary
  export PKG_CONFIG_LIBDIR="$P/lib/pkgconfig" PKG_CONFIG_PATH=""
  local CMAKE=(cmake -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$P" -DCMAKE_OSX_ARCHITECTURES="$arch"
               -DCMAKE_OSX_DEPLOYMENT_TARGET=$MIN_MACOS -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DBUILD_SHARED_LIBS=OFF
               -DCMAKE_SYSTEM_PROCESSOR="$cpu" -DCMAKE_FIND_ROOT_PATH="$P" -DCMAKE_PREFIX_PATH="$P"
               -DCMAKE_IGNORE_PREFIX_PATH="/opt/homebrew;/usr/local")
  cat > "$B/cross.ini" <<EOF
[binaries]
c = 'clang'
cpp = 'clang++'
objc = 'clang'
ar = 'ar'
strip = 'strip'
pkg-config = 'pkg-config'
[built-in options]
c_args = ['-arch', '$arch', '-mmacosx-version-min=$MIN_MACOS']
cpp_args = ['-arch', '$arch', '-mmacosx-version-min=$MIN_MACOS']
c_link_args = ['-arch', '$arch', '-mmacosx-version-min=$MIN_MACOS']
cpp_link_args = ['-arch', '$arch', '-mmacosx-version-min=$MIN_MACOS']
[properties]
pkg_config_libdir = '$P/lib/pkgconfig'
needs_exe_wrapper = false
[host_machine]
system = 'darwin'
cpu_family = '$cpu'
cpu = '$cpu'
endian = 'little'
EOF
  local MESON=(meson setup --prefix="$P" --libdir=lib --buildtype=release --default-library=static -Dauto_features=disabled --cross-file "$B/cross.ini")

  echo "== [$arch] x264"
  ( cd "$WORK/src/x264" && git clean -qfdx && ./configure --prefix="$P" --host="$host" --enable-static --enable-pic --disable-cli \
      --extra-cflags="$CF" --extra-ldflags="$LDFLAGS" && make -s -j"$JOBS" && make install )

  echo "== [$arch] x265"
  # x265 4.1 still asks for two policies' OLD behaviour, which CMake 4 refuses; NEW is what it gets anyway
  sed -i '' -E 's/cmake_policy\(SET (CMP0025|CMP0054) OLD\)//' "$WORK/src/x265/source/CMakeLists.txt"
  # x265 4.1's Arm assembly doesn't always build with Apple's toolchain; the SVE/I8MM variants are off (Apple Silicon
  # has neither). The result must link: if it doesn't build or a test program can't link it, build the C code instead
  # (slower Shrink on this architecture, still works).
  local x265x=(); [ "$arch" = x86_64 ] && x265x=(-DCMAKE_SYSTEM_NAME=Darwin)
  x265_ok() {
    printf '#include <x265.h>\nint main(void){return x265_api_get(0)==0;}\n' > "$B/x265t.c"
    clang -arch "$arch" -mmacosx-version-min=$MIN_MACOS "$B/x265t.c" -I"$P/include" "$P/lib/libx265.a" -lc++ -o "$B/x265t"
  }
  if ! { "${CMAKE[@]}" ${x265x[@]+"${x265x[@]}"} -S "$WORK/src/x265/source" -B "$B/x265" -DENABLE_SHARED=OFF -DENABLE_CLI=OFF \
          -DENABLE_LIBNUMA=OFF -DENABLE_SVE=OFF -DENABLE_SVE2=OFF -DENABLE_SVE2_SME=OFF -DENABLE_NEON_I8MM=OFF \
          && cmake --build "$B/x265" -j"$JOBS" && cmake --install "$B/x265" && x265_ok; }; then
    echo "::warning::[$arch] x265 with assembly didn't build or link - using its C code (slower Shrink on $arch)"
    rm -rf "$B/x265"
    "${CMAKE[@]}" ${x265x[@]+"${x265x[@]}"} -S "$WORK/src/x265/source" -B "$B/x265" -DENABLE_SHARED=OFF -DENABLE_CLI=OFF \
        -DENABLE_LIBNUMA=OFF -DENABLE_ASSEMBLY=OFF
    cmake --build "$B/x265" -j"$JOBS"
    cmake --install "$B/x265"
    x265_ok
  fi
  # x265.pc: static users need the C++ runtime
  sed -i '' 's/^Libs.private:.*/Libs.private: -lc++/' "$P/lib/pkgconfig/x265.pc" || true
  grep -q '^Libs.private' "$P/lib/pkgconfig/x265.pc" || echo 'Libs.private: -lc++' >> "$P/lib/pkgconfig/x265.pc"

  echo "== [$arch] opus"
  "${CMAKE[@]}" -S "$WORK/src/opus" -B "$B/opus" -DOPUS_BUILD_PROGRAMS=OFF -DOPUS_BUILD_TESTING=OFF
  cmake --build "$B/opus" -j"$JOBS"
  cmake --install "$B/opus"

  echo "== [$arch] dav1d"
  "${MESON[@]}" -Denable_tools=false -Denable_tests=false "$B/dav1d" "$WORK/src/dav1d"
  ninja -C "$B/dav1d"
  ninja -C "$B/dav1d" install

  echo "== [$arch] zimg"
  ( cd "$WORK/src/zimg" && git clean -qfdx && ./autogen.sh && ./configure --prefix="$P" --host="$host" \
      --enable-static --disable-shared && make -s -j"$JOBS" && make install )

  echo "== [$arch] freetype"
  "${MESON[@]}" "$B/freetype" "$WORK/src/freetype"
  ninja -C "$B/freetype"
  ninja -C "$B/freetype" install

  echo "== [$arch] fribidi"
  "${MESON[@]}" -Ddocs=false -Dbin=false -Dtests=false "$B/fribidi" "$WORK/src/fribidi"
  ninja -C "$B/fribidi"
  ninja -C "$B/fribidi" install

  echo "== [$arch] harfbuzz"
  "${MESON[@]}" -Dfreetype=enabled -Dcoretext=enabled "$B/harfbuzz" "$WORK/src/harfbuzz"
  ninja -C "$B/harfbuzz"
  ninja -C "$B/harfbuzz" install

  echo "== [$arch] libass"
  ( cd "$WORK/src/libass" && git clean -qfdx && ./autogen.sh && ./configure --prefix="$P" --host="$host" \
      --enable-static --disable-shared --disable-fontconfig --disable-require-system-font-provider --enable-coretext \
      && make -s -j"$JOBS" && make install )

  echo "== [$arch] ffmpeg"
  local cross=(); [ "$arch" = x86_64 ] && cross=(--enable-cross-compile)
  ( cd "$WORK/src/ffmpeg" && git clean -qfdx && ./configure --prefix="$P" --arch="$cpu" --target-os=darwin ${cross[@]+"${cross[@]}"} \
      --cc="clang -arch $arch" --cxx="clang++ -arch $arch" --pkg-config-flags=--static \
      --extra-cflags="$CF -I$P/include" --extra-ldflags="$LDFLAGS -L$P/lib" --extra-libs="-lc++" \
      --enable-gpl --enable-static --disable-shared --disable-doc --disable-ffplay --disable-debug \
      --disable-autodetect --enable-securetransport --enable-videotoolbox --enable-audiotoolbox --enable-zlib --enable-bzlib --enable-iconv \
      --enable-libx264 --enable-libx265 --enable-libopus --enable-libdav1d --enable-libzimg \
      --enable-libass --enable-libfreetype --enable-libfribidi --enable-libharfbuzz \
      > "$B/ffmpeg-configure.log" 2>&1 || { tail -40 "$B/ffmpeg-configure.log"; tail -60 ffbuild/config.log; exit 1; }
    make -s -j"$JOBS" && make install )
}

build_arch arm64
build_arch x86_64

for b in ffmpeg ffprobe; do
  lipo -create "$WORK/arm64/prefix/bin/$b" "$WORK/x86_64/prefix/bin/$b" -output "$OUT/$b"
  strip -x "$OUT/$b" 2>/dev/null || true
  codesign --force --sign - "$OUT/$b"
  chmod 755 "$OUT/$b"
  lipo -info "$OUT/$b"
  # only system libraries: anything else would be missing on the user's Mac
  # (a universal file prints one "<file> (architecture …):" header per slice - those lines end in ':')
  bad="$(otool -L "$OUT/$b" | grep -v ':$' | awk '{print $1}' | grep -vE '^(/usr/lib/|/System/Library/)' || true)"
  otool -L "$OUT/$b" | grep -v ':$' | awk '{print "  links " $1}' | sort -u
  if [ -n "$bad" ]; then echo "::error::$b links to non-system libraries:"; echo "$bad"; exit 1; fi
done

cp "$WORK/src/ffmpeg/COPYING.GPLv3" "$OUT/LICENSE.ffmpeg.txt" 2>/dev/null || cp "$WORK/src/ffmpeg/COPYING.GPLv2" "$OUT/LICENSE.ffmpeg.txt"
{
  echo "ffmpeg and ffprobe for Nimbus.app (universal: arm64 + x86_64, macOS $MIN_MACOS+), built by tools/build-ffmpeg-mac.sh"
  echo "from these sources (name, tag, commit, repository). Licence: GPL (ffmpeg built with --enable-gpl; x264/x265 GPL-2.0-or-later)."
  echo
  cat "$WORK/SOURCES.txt"
  echo
  echo "Configuration: $("$OUT/ffmpeg" -hide_banner -buildconf 2>/dev/null | sed -n '2,$p' | tr -s ' \n' ' ')"
} > "$OUT/SOURCES.txt"
"$OUT/ffmpeg" -hide_banner -version | head -1
[ "$PINS_OK" = 1 ] || echo "::warning::tools/ffmpeg.lock has empty commits - copy the PIN lines above into it"
