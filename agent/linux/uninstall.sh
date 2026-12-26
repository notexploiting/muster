#!/bin/sh
# Run from the account that installed the agent. Leave the user's login settings alone.
set -eu
[ "$(uname -s)" = Linux ] && [ "$(id -u)" != 0 ] && [ -n "${HOME:-}" ] || exit 1
app="$HOME/.local/share/muster-agent"
unit=muster-agent.service
file="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$unit"
[ ! -L "$app" ] && [ -f "$app/agent/linux/uninstall.sh" ] || exit 1
if [ -f "$file" ]; then
  systemctl --user disable --now "$unit"
  rm -f "$file"
  systemctl --user daemon-reload
fi
rm -rf "$app"
echo "Muster removed. Retire or delete this device in the dashboard if needed."
