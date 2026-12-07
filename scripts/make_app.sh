#!/bin/bash
# Builds "CV Tailor.app" at the repo root for the owner's Mac: it runs the
# repo's own .venv on this working folder (no update check), and a shortcut to
# it is placed on the Desktop.
#
#   bash scripts/make_app.sh              build the app and the Desktop alias
#   bash scripts/make_app.sh --no-alias   build the app only
#
# Friends use scripts/install.sh instead. Safe to run again.

APP_NAME="CV Tailor"
BUNDLE_ID="io.github.maleaumb-lab.cv-tailor"

die() { printf 'Something went wrong: %s\n' "$*" >&2; exit 1; }

alias_wanted=1
for arg in "$@"; do
  case "$arg" in
    --no-alias) alias_wanted=0 ;;
    *) die "unknown option: $arg" ;;
  esac
done

REPO_DIR=$(cd "$(dirname "$0")/.." && pwd) || die "cannot find the repo folder"
[ -x "$REPO_DIR/.venv/bin/python" ] || die "no .venv in $REPO_DIR (create it first, then run this again)"

APP="$REPO_DIR/$APP_NAME.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" || die "cannot create $APP"

EXE="$APP/Contents/MacOS/$APP_NAME"
{
  printf '#!/bin/bash\n'
  printf '# Runs CV Tailor from the working folder, without checking for updates.\n'
  printf 'REPO=%q\n' "$REPO_DIR"
  cat <<'BODY'
export CVT_NO_UPDATE=1
export SYSTEM_VERSION_COMPAT=0
export PYTHONPATH="$REPO/src"
cd "$REPO" || exit 1
exec "$REPO/.venv/bin/python" -m cvtailor
BODY
} > "$EXE"
chmod 755 "$EXE"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>dev</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
plutil -lint "$APP/Contents/Info.plist" >/dev/null || die "the app's Info.plist is not valid"
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || echo "Could not sign the app; it should still open."
echo "Built $APP"

if [ "$alias_wanted" -eq 1 ]; then
  DESKTOP="$HOME/Desktop"
  mkdir -p "$DESKTOP"
  rm -f "$DESKTOP/$APP_NAME" 2>/dev/null
  if osascript - "$APP" "$DESKTOP" "$APP_NAME" >/dev/null 2>&1 <<'APPLESCRIPT'
on run argv
  set theApp to POSIX file (item 1 of argv) as alias
  set theFolder to POSIX file (item 2 of argv) as alias
  set theName to item 3 of argv
  tell application "Finder"
    make new alias file to theApp at theFolder with properties {name:theName}
  end tell
end run
APPLESCRIPT
  then
    echo "Desktop alias created: $DESKTOP/$APP_NAME"
  else
    ln -sfn "$APP" "$DESKTOP/$APP_NAME" || die "cannot create a Desktop shortcut"
    echo "Finder could not make an alias, so a plain symbolic link was created instead: $DESKTOP/$APP_NAME"
  fi
fi
