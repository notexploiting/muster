#!/bin/sh
# Give Muster an HTTPS address on your tailnet. Run on the server, as root, after the first start
# and whenever MUSTER_PROXY_KEY changes. Tailscale remembers it across restarts.
#   sudo sh /path/to/muster/serve.sh
set -eu
# Where Synology keeps tailscale; harmless elsewhere.
PATH="$PATH:/usr/local/bin:/var/packages/Tailscale/target/bin"
env_file="$(dirname "$0")/.env"
key=$(sed -n 's/^MUSTER_PROXY_KEY=//p' "$env_file" | tr -d '\r')
if [ -z "$key" ]; then
  echo "MUSTER_PROXY_KEY is empty in $env_file" >&2
  exit 1
fi
# Tailscale repeats the address, key included, so the key is hidden from what it prints. The
# braces pass on whether tailscale itself worked, which a plain pipe would lose.
exec 4>&1
result=$({ { tailscale serve --bg --https=8443 "http://127.0.0.1:8787/$key" 2>&1 && echo ok >&3; } |
  sed "s|$key|(key hidden)|g" >&4; } 3>&1)
[ "$result" = ok ]
