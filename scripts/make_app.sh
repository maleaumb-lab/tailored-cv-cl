#!/bin/bash
# Installs Tailored CV + CL on the owner's Mac from this working folder, then puts a
# shortcut to it on the Desktop.
#
#   bash scripts/make_app.sh              install, then make the Desktop alias
#   bash scripts/make_app.sh --no-alias   install only
#
# It runs scripts/install.sh --from <this folder>, which copies the program to
# ~/Library/Application Support/Tailored CV + CL/runtime and builds
# ~/Applications/Tailored CV + CL.app. An app opened from Finder cannot read the
# Desktop folder, so an app that ran straight from this folder (and its .venv)
# would not start; the installed copy does. Run this again after a change to
# see it in the app. Your data is kept.
#
# The installed app checks GitHub for a newer release at each launch, like a
# friend's copy: a published release newer than this folder's version replaces it.

APP_NAME="Tailored CV + CL"

die() { printf 'Something went wrong: %s\n' "$*" >&2; exit 1; }

alias_wanted=1
for arg in "$@"; do
  case "$arg" in
    --no-alias) alias_wanted=0 ;;
    *) die "unknown option: $arg" ;;
  esac
done

REPO_DIR=$(cd "$(dirname "$0")/.." && pwd) || die "cannot find the repo folder"

TAILORED_NO_REVEAL=1 bash "$REPO_DIR/scripts/install.sh" --from "$REPO_DIR" || die "the install did not finish (see above)"

APP="$HOME/Applications/$APP_NAME.app"
[ -d "$APP" ] || die "$APP was not built"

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
    echo "Desktop alias created: $DESKTOP/$APP_NAME -> $APP"
  else
    ln -sfn "$APP" "$DESKTOP/$APP_NAME" || die "cannot create a Desktop shortcut"
    echo "Finder could not make an alias, so a plain symbolic link was created instead: $DESKTOP/$APP_NAME"
  fi
fi
