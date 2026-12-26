#!/bin/sh
# Build the local source or download the published image, then restart Muster. Run on the server, as root:
#   sudo -H sh /path/to/muster/update.sh
set -eu
# Where Synology keeps docker; harmless elsewhere.
PATH="$PATH:/usr/local/bin"
cd "$(dirname "$0")"
if [ -f .env ] && grep -qx 'MUSTER_IMAGE=muster:local' .env; then
  docker build --tag muster:local .
else
  docker compose -p muster pull
fi
docker compose -p muster up -d
