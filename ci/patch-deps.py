#!/usr/bin/env python3
"""Patch the Android dependency recipes for the problems this build hits.

1. minizip-ng: PPMd is ON by default in 4.x and needs 7-Zip's Ppmd8 symbols,
   which this build never compiles. OpenColorIO then fails to link with
   "undefined symbol: Ppmd8_*". The recipe simply never passed MZ_PPMD=OFF.

Idempotent: running twice changes nothing.
"""
import pathlib
import sys

SRC = pathlib.Path(sys.argv[1])
BUILD_SH = SRC / "build_files/android/deps/build.sh"

OLD_FLAGS = "-DMZ_OPENSSL=OFF -DMZ_SIGNING=OFF -DMZ_LZMA=OFF -DMZ_ZSTD=OFF"
NEW_FLAGS = "-DMZ_OPENSSL=OFF -DMZ_SIGNING=OFF -DMZ_PPMD=OFF -DMZ_LZMA=OFF -DMZ_ZSTD=OFF"


def main():
    if not BUILD_SH.exists():
        print("  deps patch: build.sh not found, skipped")
        return 0
    text = BUILD_SH.read_text(encoding="utf-8")
    if "-DMZ_PPMD=OFF" in text:
        print("  deps patch: MZ_PPMD already off")
        return 0
    if OLD_FLAGS not in text:
        print("  deps patch: minizip flag line not found, skipped")
        return 0
    BUILD_SH.write_text(text.replace(OLD_FLAGS, NEW_FLAGS, 1), encoding="utf-8")
    print("  deps patch: MZ_PPMD=OFF added to the minizip-ng recipe")
    return 0




OLD_VORBIS = '  autotools_install "$src" vorbis --disable-static --enable-shared --with-ogg="$LIBDIR/ogg"'
NEW_VORBIS = ('  CPPFLAGS="-I$LIBDIR/ogg/include ${CPPFLAGS:-}" \\\n'
              '  LDFLAGS="-L$LIBDIR/ogg/lib ${LDFLAGS:-}" \\\n'
              '    autotools_install "$src" vorbis --disable-static --enable-shared --with-ogg="$LIBDIR/ogg"')


def patch_vorbis():
    text = BUILD_SH.read_text(encoding="utf-8")
    if "CPPFLAGS=\"-I$LIBDIR/ogg/include" in text:
        print("  deps patch: vorbis ogg flags already set")
        return
    if OLD_VORBIS not in text:
        print("  deps patch: vorbis recipe line not found, skipped")
        return
    BUILD_SH.write_text(text.replace(OLD_VORBIS, NEW_VORBIS, 1), encoding="utf-8")
    print("  deps patch: vorbis now gets ogg headers and libs explicitly")




OLD_OGG = '  autotools_install "$src" ogg --disable-static --enable-shared'
NEW_OGG = '  autotools_install "$src" ogg'


def patch_ogg():
    text = BUILD_SH.read_text(encoding="utf-8")
    if OLD_OGG not in text:
        print("  deps patch: ogg recipe already plain")
        return
    BUILD_SH.write_text(text.replace(OLD_OGG, NEW_OGG, 1), encoding="utf-8")
    print("  deps patch: libogg builds its default static+shared, so its tests link")


if __name__ == "__main__":
    rc = main()
    patch_vorbis()
    patch_ogg()
    raise SystemExit(rc)
