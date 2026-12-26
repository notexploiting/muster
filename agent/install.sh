#!/bin/sh
# Install or update the Muster agent on this Mac:
#   curl -fsSL '<dashboard>/install.sh' | sh -s -- CODE
# Everything is inside main() so that a cut-off download runs nothing.
set -eu

main() {
  url='__MUSTER_URL__'
  code="${1:-}"
  app="$HOME/Library/Application Support/Muster"
  label=local.muster.agent
  plist="$HOME/Library/LaunchAgents/$label.plist"

  # First, before anything is downloaded or the code is used.
  [ "$(uname -s)" = Darwin ] || fail "This installer is for macOS."
  [ -n "$code" ] || fail "No code given. Press Add a device on the dashboard and paste the whole command."
  xcode-select -p >/dev/null 2>&1 || fail "Run 'xcode-select --install' first, then run this command again."

  work=$(mktemp -d)
  trap 'rm -rf "$work"' EXIT
  curl -fsS --max-time 60 "$url/agent.tar.gz" -o "$work/agent.tar.gz"
  tar -xzf "$work/agent.tar.gz" -C "$work"

  # Enrol from the temporary folder first, so a bad code leaves an existing install untouched.
  # An existing config is taken along, so that this Mac keeps its history.
  if [ -f "$app/config.json" ]; then cp "$app/config.json" "$work/config.json"; fi
  (cd "$work" && PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m agent.enrol "$url" "$code" --home "$work")

  launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1 || true
  mkdir -p "$app" "$HOME/Library/LaunchAgents"
  chmod 700 "$app"
  rm -rf "$app/agent" "$app/removed"
  cp -R "$work/agent" "$app/agent"
  cp "$app/agent/uninstall.sh" "$app/uninstall.sh"
  cp "$work/config.json" "$app/config.json"
  chmod 600 "$app/config.json"
  clang -O2 "$app/agent/temps.c" -o "$app/temps" -framework CoreFoundation -framework IOKit ||
    echo "Warning: the temperature reader did not build, so temperatures will be blank."

  xml=$(printf '%s' "$app" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g')
  cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string><string>-m</string><string>agent.main</string>
    <string>--home</string><string>$xml</string>
  </array>
  <key>WorkingDirectory</key><string>$xml</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$xml/agent.log</string>
  <key>StandardErrorPath</key><string>$xml/agent.log</string>
</dict></plist>
PLIST

  # launchd can take a moment to let go of the old agent.
  tries=0
  until launchctl bootstrap "gui/$(id -u)" "$plist"; do
    tries=$((tries + 1))
    [ "$tries" -lt 5 ] || fail "Installed, but the login item did not start. Log out and in, or run this again."
    sleep 1
  done
  echo "Muster is installed. This Mac will appear on the dashboard in a few seconds."
  echo "To remove it later: sh \"$app/uninstall.sh\""
}

fail() {
  echo "$1" >&2
  exit 1
}

main "$@"
