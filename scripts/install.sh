#!/bin/bash
# Tailored CV + CL installer.
#
#   curl -fsSL https://raw.githubusercontent.com/maleaumb-lab/tailored-cv-cl/main/scripts/install.sh | bash
#   bash scripts/install.sh --from <folder or .tar.gz>     (test from a copied folder)
#
# Safe to run again: it upgrades the program in place and never touches
# app.db or files/. No sudo. Works with the bash 3.2, curl, tar, plutil and
# codesign that ship with macOS 11.
#
# Test hooks: TAILORED_UPDATE_URL replaces the GitHub release address (same as the
# launcher); TAILORED_NO_REVEAL=1 does not show the app in Finder at the end.
#
# The whole script lives in one function so that, when piped into bash, the
# shell has read all of it before anything runs.

REPO="maleaumb-lab/tailored-cv-cl"
APP_NAME="Tailored CV + CL"
BUNDLE_ID="io.github.maleaumb-lab.tailored-cv-cl"
PYTHON_URL="https://www.python.org/downloads/macos/"
# LEGACY: the working name this app had before it was renamed. Used only to carry one
# test install over (move its data folder, remove its app); nothing else may name it.
LEGACY_APP_NAME="CV Tailor"
LEGACY_BUNDLE_ID="io.github.maleaumb-lab.cv-tailor"

say() { printf '%s\n' "$*"; }
step() { printf '==> %s\n' "$*"; }
die() { printf '\nSomething went wrong: %s\n' "$*" >&2; exit 1; }

# Python versions Tailored CV + CL works with, best first. 3.12 is the one to install.
PY_PREFERRED="3.12 3.11 3.10 3.9 3.13"
PY_FRAMEWORKS="/Library/Frameworks/Python.framework/Versions"

# Prints "3.12" for a Python 3.12 interpreter, or nothing.
py_version() {
  "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null
}

# The python3 on the PATH, unless it is the stub that only opens an install
# prompt (/usr/bin/python3 on a Mac without developer tools).
path_python() {
  p=$(command -v python3 2>/dev/null) || return 0
  if [ "$p" = "/usr/bin/python3" ] && ! xcode-select -p >/dev/null 2>&1; then
    return 0
  fi
  printf '%s\n' "$p"
}

# True when the environment at $1 was made at that very location. A venv records its own
# path in its scripts, so one that was moved (the data folder was renamed) must be rebuilt
# even though bin/python still runs.
venv_is_here() {
  [ -f "$1/bin/activate" ] || return 1
  grep -qF -- "$1" "$1/bin/activate" 2>/dev/null && return 0
  real=$(cd "$1" 2>/dev/null && pwd -P) || return 1
  grep -qF -- "$real" "$1/bin/activate" 2>/dev/null
}

# Prints the CFBundleIdentifier of the Info.plist at $1. PlistBuddy, because plutil's raw
# output needs macOS 12. PlistBuddy offers to create a missing file, so check it is there.
bundle_id() {
  [ -f "$1" ] || return 1
  /usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$1" 2>/dev/null
}

# After a failed upgrade: install again, with the environment's python $1, the libraries of
# the version still in place ($2, its requirements.txt) when they differ from the new ones
# ($3), so that version keeps running. Output goes to the log $4. Never fails.
# This gives back the old set only because requirements.txt pins every library with ==,
# the transitive ones included: keep it that way (tests/test_install_script.py checks it).
restore_libraries() {
  [ -f "$2" ] || return 0
  cmp -s "$2" "$3" && return 0
  say "Putting back the libraries of the version already installed."
  "$1" -m pip install --disable-pip-version-check -r "$2" >>"$4" 2>&1 \
    || say "Could not put back the previous libraries (details: $4)."
  return 0
}

# Prints the path of the best usable Python (see PY_PREFERRED), or nothing.
find_python() {
  generic=$(path_python)
  for v in $PY_PREFERRED; do
    for p in "$PY_FRAMEWORKS/$v/bin/python3" "$(command -v "python$v" 2>/dev/null)" "$generic"; do
      [ -n "$p" ] && [ -x "$p" ] || continue
      if [ "$(py_version "$p")" = "$v" ]; then
        printf '%s\n' "$p"
        return 0
      fi
    done
  done
  return 0
}

# Prints the versions of every Python found, e.g. "3.8 3.14" (used when none fits).
other_pythons() {
  found=""
  for p in "$PY_FRAMEWORKS"/3.*/bin/python3 "$(path_python)"; do
    [ -n "$p" ] && [ -x "$p" ] || continue
    v=$(py_version "$p")
    [ -n "$v" ] || continue
    case " $found " in
      *" $v "*) ;;
      *) found="${found:+$found }$v" ;;
    esac
  done
  printf '%s\n' "$found"
}

# Refuses archives with absolute paths, .. segments or links.
check_archive() {
  tar -tzf "$1" >"$2/names.txt" 2>/dev/null || return 1
  if grep -E '^/|(^|/)\.\.(/|$)' "$2/names.txt" >/dev/null; then
    return 1
  fi
  tar -tvzf "$1" 2>/dev/null | grep -E '^[lh]' >/dev/null && return 1
  return 0
}

# Unpacks archive $1 under $2 and prints the single top-level folder.
unpack() {
  mkdir -p "$2/x"
  check_archive "$1" "$2" || return 1
  tar -xzf "$1" -C "$2/x" || return 1
  count=0
  top=""
  for entry in "$2"/x/*; do
    [ -e "$entry" ] || continue
    count=$((count + 1))
    top="$entry"
  done
  [ "$count" -eq 1 ] && [ -d "$top" ] || return 1
  printf '%s\n' "$top"
}

manual_fallback() {
  cat >&2 <<EOF

Could not download the latest release from GitHub. It may be busy: wait a few
minutes and run the same line again.

If it keeps failing, do it by hand:
  1. Open https://github.com/$REPO/releases/latest
  2. Download "Source code (tar.gz)" and double-click the file to unpack it.
  3. Open Terminal, type "cd " (with a space), drag the unpacked folder into
     the Terminal window, press Return, then run:
       bash scripts/install.sh --from .
EOF
}

main() {
  # When piped, stdin is this script; keep every program away from it.
  exec </dev/null

  from=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --from)
        [ $# -ge 2 ] || die "--from needs a folder or a .tar.gz file"
        from="$2"
        shift 2
        ;;
      -h|--help)
        say "Usage: install.sh [--from <folder or .tar.gz>]"
        return 0
        ;;
      *)
        die "unknown option: $1"
        ;;
    esac
  done

  step "Looking for Python"
  PY=$(find_python)
  if [ -z "$PY" ]; then
    others=$(other_pythons)
    if [ -n "$others" ]; then
      found="This Mac has Python $others, which Tailored CV + CL cannot use (it works with 3.9 to 3.13)."
    else
      found="This Mac does not have Python yet."
    fi
    cat >&2 <<EOF

Tailored CV + CL needs Python 3.12. $found
1. Download the Python 3.12 macOS installer from $PYTHON_URL
2. Open it and click Continue until it is done.
3. Run the install line again.
EOF
    exit 1
  fi
  say "Using $("$PY" --version 2>&1) ($PY)"

  DATA="${TAILORED_DATA_DIR:-$HOME/Library/Application Support/$APP_NAME}"
  case "$DATA" in
    /) ;;
    */) DATA="${DATA%/}" ;;
  esac
  RUNTIME="$DATA/runtime"
  APP="$HOME/Applications/$APP_NAME.app"

  # One-time move from the old name: the whole data folder (database, files, runtime) is
  # renamed in place, before anything is created. Only on a default install, only when the
  # new folder does not exist yet. If the move fails, carry on with a new empty folder.
  OLD_DATA="$HOME/Library/Application Support/$LEGACY_APP_NAME"
  if [ -z "${TAILORED_DATA_DIR:-}" ] && [ ! -e "$DATA" ] && [ -d "$OLD_DATA" ] && [ ! -L "$OLD_DATA" ]; then
    step "Moving your data to $DATA"
    mv "$OLD_DATA" "$DATA" || say "Could not move the old data folder $OLD_DATA; starting with an empty one."
  fi

  TMP=$(mktemp -d "${TMPDIR:-/tmp}/tailored-install.XXXXXX") || die "cannot create a temporary folder"
  trap 'rm -rf "$TMP"' EXIT

  TAG=""
  SRC=""
  if [ -n "$from" ]; then
    step "Reading Tailored CV + CL from $from"
    if [ -d "$from" ]; then
      folder=$(cd "$from" && pwd) || die "cannot open $from"
      mkdir -p "$TMP/new"
      [ -d "$folder/src" ] && [ -f "$folder/requirements.txt" ] || die "$from does not look like a Tailored CV + CL folder"
      cp -R "$folder/src" "$folder/requirements.txt" "$TMP/new/" || die "cannot copy $from"
      if [ -d "$folder/bootstrap" ]; then
        cp -R "$folder/bootstrap" "$TMP/new/" || die "cannot copy $from"
      fi
      if [ -f "$folder/assets/icon.icns" ]; then
        mkdir -p "$TMP/new/assets" && cp "$folder/assets/icon.icns" "$TMP/new/assets/" || die "cannot copy $from"
      fi
      SRC="$TMP/new"
    elif [ -f "$from" ]; then
      SRC=$(unpack "$from" "$TMP") || die "$from is not a safe Tailored CV + CL archive"
    else
      die "$from does not exist"
    fi
  else
    step "Downloading the latest Tailored CV + CL release"
    if ! curl -fsSL --max-time 30 -H "Accept: application/vnd.github+json" \
        -o "$TMP/release.json" "${TAILORED_UPDATE_URL:-https://api.github.com/repos/$REPO/releases/latest}"; then
      manual_fallback
      exit 1
    fi
    URL=$("$PY" -I -c 'import json, sys
d = json.load(open(sys.argv[1]))
print(d["tarball_url"])' "$TMP/release.json" 2>/dev/null) || URL=""
    TAG=$("$PY" -I -c 'import json, sys
d = json.load(open(sys.argv[1]))
print(d["tag_name"])' "$TMP/release.json" 2>/dev/null) || TAG=""
    case "$URL" in
      https://*) ;;
      file://*) [ -n "${TAILORED_UPDATE_URL:-}" ] || { manual_fallback; exit 1; } ;;  # test override only
      *) manual_fallback; exit 1 ;;
    esac
    case "$TAG" in
      v[0-9]*|[0-9]*) ;;
      *) TAG="" ;;
    esac
    if ! curl -fsSL --max-time 120 -o "$TMP/release.tar.gz" "$URL"; then
      manual_fallback
      exit 1
    fi
    SRC=$(unpack "$TMP/release.tar.gz" "$TMP") || die "the downloaded release is not a safe Tailored CV + CL archive"
  fi

  [ -f "$SRC/src/tailored/__init__.py" ] || die "the package src/tailored is missing"
  [ -f "$SRC/requirements.txt" ] || die "requirements.txt is missing"
  [ -f "$SRC/bootstrap/launch.py" ] || die "bootstrap/launch.py is missing"
  find "$SRC" -name '__pycache__' -prune -exec rm -rf {} + 2>/dev/null
  if [ -n "$TAG" ]; then
    printf '%s\n' "$TAG" > "$SRC/.release-tag"
  fi

  mkdir -p "$RUNTIME" || die "cannot create $RUNTIME"
  LOG="$RUNTIME/install.log"
  : > "$LOG"

  step "Preparing Tailored CV + CL's own Python environment"
  VPY="$RUNTIME/venv/bin/python"
  # Reuse the environment only if it runs, was made by the same Python version as $PY and
  # was made at this very location; otherwise a Mac that installed with another Python, or
  # whose data folder was renamed, would keep a broken one for ever.
  if [ -d "$RUNTIME/venv" ]; then
    want=$(py_version "$PY")
    have=$(py_version "$VPY")
    if [ -z "$have" ]; then
      say "Rebuilding $APP_NAME's Python environment (the old one does not run)"
      rm -rf "$RUNTIME/venv"
    elif [ "$have" != "$want" ]; then
      say "Rebuilding $APP_NAME's Python environment for Python $want"
      rm -rf "$RUNTIME/venv"
    elif ! venv_is_here "$RUNTIME/venv"; then
      say "Rebuilding $APP_NAME's Python environment (it was made in another folder)"
      rm -rf "$RUNTIME/venv"
    fi
  fi
  if [ ! -x "$VPY" ]; then
    "$PY" -m venv "$RUNTIME/venv" >>"$LOG" 2>&1 || die "could not create the Python environment (details: $LOG)"
  fi

  step "Installing the libraries (a few minutes the first time)"
  # The pip of older Pythons cannot build pyobjc-core, so upgrade it first.
  "$VPY" -m pip install --disable-pip-version-check --upgrade pip >>"$LOG" 2>&1 \
    || say "Could not upgrade pip; trying with the one that came with Python."
  if ! "$VPY" -m pip install --disable-pip-version-check -r "$SRC/requirements.txt" >>"$LOG" 2>&1; then
    tail -n 15 "$LOG" >&2
    restore_libraries "$VPY" "$RUNTIME/current/requirements.txt" "$SRC/requirements.txt" "$LOG"
    die "the libraries could not be installed (full details: $LOG)"
  fi

  step "Checking that the libraries load"
  # Run against the new code before anything is swapped in. webview.platforms.cocoa
  # is imported too because plain "import webview" does not load pyobjc yet.
  if ! CHECK_OUT=$(cd "$TMP" && PYTHONPATH="$SRC/src" "$VPY" -c \
      'import webview, docx, pypdf, tailored.app; import webview.platforms.cocoa' 2>&1) ||
     ! CHECK_OUT=$("$VPY" "$SRC/bootstrap/launch.py" --check-ui "$SRC/src" 2>&1); then
    printf '%s\n' "$CHECK_OUT" >>"$LOG"
    printf '\n%s\n' "$CHECK_OUT" | tail -n 15 >&2
    restore_libraries "$VPY" "$RUNTIME/current/requirements.txt" "$SRC/requirements.txt" "$LOG"
    cat >&2 <<EOF

Tailored CV + CL's new libraries do not load with this Python
($("$VPY" --version 2>&1)). The program itself was not replaced, the libraries of
the installed version were put back, and the app was not rebuilt.
- If that is not Python 3.12, install Python 3.12 from
  $PYTHON_URL
  then run the install line again.
- Otherwise, or if it still fails, send this file to the person who gave
  you the app:
  $LOG
EOF
    exit 1
  fi

  step "Putting the program in place"
  if [ -f "$RUNTIME/launch.py" ]; then
    cp "$RUNTIME/launch.py" "$RUNTIME/launch.py.previous"
  fi
  cp "$SRC/bootstrap/launch.py" "$RUNTIME/launch.py.new" || die "cannot write the launcher"
  if ! CHECK_OUT=$(TAILORED_DATA_DIR="$DATA" "$VPY" "$RUNTIME/launch.py.new" --check 2>>"$LOG") ||
     [ "$CHECK_OUT" != "Tailored launcher checks passed" ]; then
    rm -f "$RUNTIME/launch.py.new"
    restore_libraries "$VPY" "$RUNTIME/current/requirements.txt" "$SRC/requirements.txt" "$LOG"
    die "the launcher in this download does not start (details: $LOG)"
  fi
  mv "$RUNTIME/launch.py.new" "$RUNTIME/launch.py" || die "cannot write the launcher"
  rm -rf "$RUNTIME/previous"
  if [ -d "$RUNTIME/current" ]; then
    mv "$RUNTIME/current" "$RUNTIME/previous" || die "cannot replace the old version"
  fi
  if ! mv "$SRC" "$RUNTIME/current"; then
    if [ -d "$RUNTIME/previous" ]; then
      mv "$RUNTIME/previous" "$RUNTIME/current"
    fi
    die "cannot put the new version in place"
  fi
  # A fresh install is not a fresh update: no rollback watch is carried over.
  rm -rf "$RUNTIME/incoming" "$RUNTIME/bad-release" "$RUNTIME/update-watch.json"

  step "Building $APP_NAME.app in ~/Applications"
  rm -rf "$APP"
  mkdir -p "$APP/Contents/MacOS" || die "cannot create $APP"
  cat > "$APP/Contents/MacOS/$APP_NAME" <<'EOF'
#!/bin/bash
# Starts Tailored CV + CL through its launcher, which looks for updates first.
# Each launcher copy is tried only after it passes its own --check, so a
# damaged launcher falls back to the previous copy instead of doing nothing.
DATA="${TAILORED_DATA_DIR:-$HOME/Library/Application Support/Tailored CV + CL}"
RUNTIME="$DATA/runtime"
PY="$RUNTIME/venv/bin/python"
# Ask macOS for its real version: some Python builds on macOS 11 see "10.16".
export SYSTEM_VERSION_COMPAT=0
for LAUNCHER in "$RUNTIME/launch.py" "$RUNTIME/launch.py.previous"; do
  if [ -x "$PY" ] && [ -f "$LAUNCHER" ] && "$PY" "$LAUNCHER" --check >/dev/null 2>&1; then
    exec "$PY" "$LAUNCHER"
  fi
done
osascript -e 'display dialog "Tailored CV + CL could not start. Please run the install line from the README again. It keeps your data." with title "Tailored CV + CL" buttons {"OK"} default button "OK" with icon stop' >/dev/null 2>&1
exit 1
EOF
  chmod 755 "$APP/Contents/MacOS/$APP_NAME"
  cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$APP_NAME</string>
  <key>CFBundleDisplayName</key><string>$APP_NAME</string>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>$APP_NAME</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOF
  # The Dock icon, when this version has one (scripts/make_icon.sh makes it).
  if [ -f "$RUNTIME/current/assets/icon.icns" ]; then
    mkdir -p "$APP/Contents/Resources" \
      && cp "$RUNTIME/current/assets/icon.icns" "$APP/Contents/Resources/icon.icns" \
      && plutil -insert CFBundleIconFile -string icon "$APP/Contents/Info.plist" \
      || say "Could not add the app icon; the app still works."
  fi
  plutil -lint "$APP/Contents/Info.plist" >/dev/null || die "the app's Info.plist is not valid"
  codesign --force --deep --sign - "$APP" >/dev/null 2>&1 \
    || say "Could not sign the app on this Mac; it should still open."

  # The previous name of this app: remove that bundle, and only if it really is this app's.
  OLD_APP="$HOME/Applications/$LEGACY_APP_NAME.app"
  if [ -d "$OLD_APP" ] && [ ! -L "$OLD_APP" ] && [ "$OLD_APP" != "$APP" ]; then
    old_id=$(bundle_id "$OLD_APP/Contents/Info.plist") || old_id=""
    if [ "$old_id" = "$LEGACY_BUNDLE_ID" ]; then
      rm -rf "$OLD_APP" && say "Removed the old $LEGACY_APP_NAME.app (the previous name of this app)."
    fi
  fi

  # Show the app in Finder. Best effort; TAILORED_NO_REVEAL=1 skips it (tests).
  if [ "${TAILORED_NO_REVEAL:-}" != "1" ]; then
    open -R "$APP" >/dev/null 2>&1 || true
  fi
  say ""
  say "Installed Tailored CV + CL ${TAG:-from $from}."
  say ""
  if [ "${TAILORED_NO_REVEAL:-}" != "1" ]; then
    say "To open it: double-click $APP_NAME in the Finder window that just opened."
  else
    say "To open it: double-click $APP_NAME in the Applications folder inside your Home folder."
  fi
  say "Next time: press Command + Space, type \"$APP_NAME\" and press Return."
  say "(It is in the Applications folder inside your Home folder, not the one in the Finder sidebar."
  say "You can drag it to the Dock to keep it close.)"
  say ""
  say "Your data stays in $DATA, and the app updates itself when a new version is out."
}

main "$@"
