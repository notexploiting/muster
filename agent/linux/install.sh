#!/bin/sh
# Run as the login user. The service runs with that user's permissions.
set -eu
fail() { echo "$1" >&2; exit 1; }

main() {
  url='__MUSTER_URL__'
  code=${1:-}
  [ "$(uname -s)" = Linux ] || fail "This installer is for Linux."
  [ "$(id -u)" != 0 ] || fail "Run as a regular user without sudo."
  [ -n "$code" ] || fail "Get a code from Add a device."
  [ -n "${HOME:-}" ] || fail "HOME is not set."
  [ -x /usr/bin/openssl ] || fail "Install OpenSSL first."
  /usr/bin/python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 9) or sys.platform != "linux")' ||
    fail "Install Python 3.9 or newer as /usr/bin/python3."
  systemctl --user show-environment >/dev/null || fail "Sign in with a working systemd user session."
  umask 077
  base="$HOME/.local/share"
  app="$base/muster-agent"
  units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  unit=muster-agent.service
  [ ! -L "$app" ] && [ ! -L "$units/$unit" ] || fail "Refusing a linked installation."
  if [ -e "$app" ] || [ -e "$units/$unit" ]; then
    [ -f "$app/config.json" ] && [ -f "$app/agent/linux/uninstall.sh" ] ||
      fail "An unrelated or incomplete installation already exists."
    /usr/bin/python3 -I -c 'import json, sys
with open(sys.argv[1]) as f:
    sys.exit(json.load(f)["url"] != sys.argv[2])' "$app/config.json" "$url" ||
      fail "The existing agent belongs to another server. Check its address first."
  fi
  mkdir -p "$base" "$units"
  work=$(mktemp -d "$base/.muster.XXXXXXXX")
  trap 'rm -rf "$work"' EXIT
  curl -fsS --max-time 60 "$url/agent-linux.tar.gz" -o "$work/archive"
  tar -xzf "$work/archive" -C "$work"
  if [ -f "$app/config.json" ]; then cp "$app/config.json" "$work/config.json"; fi
  cat > "$work/$unit" <<'UNIT'
[Unit]
Description=Muster device monitoring agent

[Service]
WorkingDirectory=%h/.local/share/muster-agent
ExecStart=/usr/bin/python3 -E -s -B -m agent.main --home %h/.local/share/muster-agent
Restart=on-failure
RestartSec=15
NoNewPrivileges=yes
UMask=0077

[Install]
WantedBy=default.target
UNIT
  # Do not interrupt a running agent until the server accepts the code.
  (cd "$work" && /usr/bin/python3 -E -s -B -m agent.enrol "$url" "$code" --home "$work")
  if [ -f "$units/$unit" ]; then systemctl --user stop "$unit"; fi
  mkdir -p "$app"
  chmod 700 "$app"
  if [ -d "$app/agent" ]; then mv "$app/agent" "$work/previous"; fi
  if ! mv "$work/agent" "$app/agent"; then
    if [ -d "$work/previous" ]; then
      mv "$work/previous" "$app/agent"
      systemctl --user start "$unit"
    fi
    fail "Could not replace agent files."
  fi
  mv "$work/config.json" "$app/config.json"
  rm -f "$app/removed"
  mv "$work/$unit" "$units/$unit"
  systemctl --user daemon-reload
  systemctl --user enable --now "$unit"
  systemctl --user is-active --quiet "$unit" || fail "Check journalctl --user -u muster-agent.service"
  echo "Muster is running. Check the dashboard for the first report."
  echo "For monitoring after logout, see the Linux instructions in the README."
}
main "$@"
