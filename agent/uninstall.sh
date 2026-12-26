#!/bin/sh
# Remove the Muster agent from this Mac and check that nothing is left.
main() {
  [ -n "${HOME:-}" ] || { echo "HOME is not set." >&2; exit 1; }
  app="$HOME/Library/Application Support/Muster"
  label=local.muster.agent
  plist="$HOME/Library/LaunchAgents/$label.plist"
  # The agent's command line, with the folder's characters taken literally.
  running="agent\.main --home $(printf '%s' "$app" | sed 's/[][\.*^$+?(){}|]/\\&/g')"

  launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1
  rm -f "$plist"
  pkill -f "$running"
  for _ in 1 2 3 4 5; do
    pgrep -f "$running" >/dev/null || break
    sleep 1
  done
  rm -rf "$app"

  left=0
  [ ! -e "$plist" ] || { echo "Still there: $plist" >&2; left=1; }
  [ ! -e "$app" ] || { echo "Still there: $app" >&2; left=1; }
  ! pgrep -f "$running" >/dev/null || { echo "The agent is still running." >&2; left=1; }
  [ "$left" = 0 ] || exit 1
  echo "Muster has been removed from this Mac. If it still shows on the dashboard, retire or delete it in the dashboard's Settings."
}

main
