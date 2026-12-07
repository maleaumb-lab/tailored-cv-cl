#!/bin/bash
# Turns a square PNG (1024 x 1024) into the app's Dock icon, assets/icon.icns.
# scripts/install.sh puts that file in the app when it exists.
#
#   bash scripts/make_icon.sh <icon.png>             writes assets/icon.icns
#   bash scripts/make_icon.sh <icon.png> <out.icns>  writes somewhere else
#
# Uses sips and iconutil, which come with macOS.

die() { printf 'Something went wrong: %s\n' "$*" >&2; exit 1; }

[ $# -ge 1 ] && [ $# -le 2 ] || die "usage: make_icon.sh <1024 x 1024 PNG> [<out.icns>]"
SRC=$1
[ -f "$SRC" ] || die "$SRC does not exist"

REPO_DIR=$(cd "$(dirname "$0")/.." && pwd) || die "cannot find the repo folder"
OUT=${2:-$REPO_DIR/assets/icon.icns}

width=$(sips -g pixelWidth "$SRC" 2>/dev/null | awk '/pixelWidth/ { print $2 }')
height=$(sips -g pixelHeight "$SRC" 2>/dev/null | awk '/pixelHeight/ { print $2 }')
[ -n "$width" ] && [ -n "$height" ] || die "$SRC is not an image sips can read"
[ "$width" = "$height" ] || die "$SRC is $width x $height; the icon must be square"
if [ "$width" -lt 1024 ]; then
  printf 'Note: %s is %s x %s; 1024 x 1024 gives a sharper icon.\n' "$SRC" "$width" "$height"
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/tailored-icon.XXXXXX") || die "cannot create a temporary folder"
trap 'rm -rf "$TMP"' EXIT
SET="$TMP/icon.iconset"
mkdir "$SET" || die "cannot create $SET"

# The sizes macOS asks for in an .iconset.
for size in 16 32 128 256 512; do
  sips -s format png -z "$size" "$size" "$SRC" --out "$SET/icon_${size}x${size}.png" >/dev/null 2>&1 \
    || die "sips could not make the ${size} px image"
  double=$((size * 2))
  sips -s format png -z "$double" "$double" "$SRC" --out "$SET/icon_${size}x${size}@2x.png" >/dev/null 2>&1 \
    || die "sips could not make the ${double} px image"
done

mkdir -p "$(dirname "$OUT")" || die "cannot create the folder for $OUT"
iconutil -c icns "$SET" -o "$OUT" || die "iconutil could not make $OUT"
echo "Made $OUT"
