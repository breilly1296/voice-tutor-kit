#!/bin/bash
# Double-click this file to start Voice Tutor on a Mac (on Linux, run it from a terminal). The first time, it
# sets the app up, which takes a minute or two; then it opens the app in the browser. Keep this window open
# while you use it; close it to stop.
cd "$(dirname "$0")" || exit 1

stop() {
  echo
  echo "$1"
  echo
  read -r -p "Press Return to close this window. " _
  exit 1
}

# The first time, and whenever requirements.txt has changed (a newer copy of the app), what the app needs is
# installed into a folder of its own here (.venv), which touches nothing else on the computer.
if [ ! -x .venv/bin/python ]; then
  # Python 3.10 or newer. python.org's installer and Homebrew are looked for first: on a Mac without Apple's
  # developer tools, the plain "python3" only offers to install those.
  PYTHON=""
  for candidate in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 /opt/homebrew/bin/python3 \
                   /usr/local/bin/python3 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 \
        && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
      PYTHON="$candidate"
      break
    fi
  done
  if [ -z "$PYTHON" ]; then
    stop "Voice Tutor needs Python (3.10 or newer), and didn't find it on this computer.
  1. Download it from https://www.python.org/downloads/ and run the installer.
  2. Start Voice Tutor again."
  fi
  echo "Setting up Voice Tutor (once): this takes a minute or two."
  "$PYTHON" -m venv .venv || stop "Python couldn't make the app's folder (.venv). The reason is above."
fi
if ! cmp -s requirements.txt .venv/requirements.installed; then
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt \
    || stop "What the app needs couldn't be installed (see above). Check the internet connection, then start it again."
  cp requirements.txt .venv/requirements.installed
fi

# The port comes from the app's own settings, so one set in the .env file counts here too.
PORT="$(.venv/bin/python -c 'from tutor import config; print(config.PORT)' 2>/dev/null | tail -n 1)"
URL="http://127.0.0.1:${PORT:-8765}"

# Open the browser once the server answers, not before. Chrome or Edge if there is one (the mic needs them);
# if the server never comes up, no browser is opened and the reason is in this window.
(
  for _ in $(seq 1 120); do
    if curl -s -o /dev/null --max-time 2 "$URL"; then
      if [ "$(uname)" = "Darwin" ]; then
        open -a "Google Chrome" "$URL" 2>/dev/null || open -a "Microsoft Edge" "$URL" 2>/dev/null || open "$URL"
      else
        xdg-open "$URL" >/dev/null 2>&1
      fi
      exit 0
    fi
    sleep 0.25
  done
) &
OPENER=$!

echo "Voice Tutor is running. Keep this window open while you use it; close it to stop."
.venv/bin/python -m tutor.server
STATUS=$?
kill "$OPENER" 2>/dev/null
# (130: stopped with Ctrl+C, which is an ordinary way to stop it.)
if [ "$STATUS" -ne 0 ] && [ "$STATUS" -ne 130 ]; then
  stop "Voice Tutor has stopped. If it didn't start, the reason is above."
fi
