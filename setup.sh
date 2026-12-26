#!/bin/sh
# The server's part of install-server.sh. Runs as root, from the folder the files were copied to:
#   sudo -H sh setup.sh /folder/for/muster [your-github-name]
set -eu
# Where Synology keeps docker; harmless elsewhere.
PATH="$PATH:/usr/local/bin"
folder=$1 account=${2:-}
from=$(dirname "$0")

operation=${3:-update}
if [ "$operation" != update ]; then
  project=muster
  if [ "$operation" = private ]; then project=muster-private; fi
  volumes=$(docker volume ls -q)
  containers=$(docker ps -aq --filter "label=com.docker.compose.project=$project")
  if [ -n "$containers" ] || printf '%s\n' "$volumes" | grep -Fxq "${project}_muster-data"; then
    echo "Existing Muster project found. Follow the upgrade guide." >&2
    exit 1
  fi
  umask 077
  mkdir "$folder" || { echo "Choose a new folder with an existing parent directory." >&2; exit 1; }
else
  mkdir -p "$folder"
fi
if [ "$operation" = private ] || [ "$operation" = source ]; then
  for f in .env LICENSE Dockerfile .dockerignore compose.private.yaml VERSION hub agent web; do
    cp -R "$from/$f" "$folder/$f"
  done
  chmod 600 "$folder/.env"
  if [ -n "${SUDO_USER:-}" ]; then chown -R "$SUDO_USER" "$folder"; fi
  if [ "$operation" = private ]; then
    cd "$folder"
    exec docker compose -p muster-private -f compose.private.yaml up -d --build
  fi
fi
for f in compose.yaml update.sh serve.sh .env; do
  cp "$from/$f" "$folder/$f"
  if [ "$f" = .env ]; then chmod 600 "$folder/$f"; else chmod 644 "$folder/$f"; fi
  # Owned by whoever ran sudo, so that later changes can be copied over without it.
  if [ -n "${SUDO_USER:-}" ]; then chown "$SUDO_USER" "$folder/$f"; fi
done
if [ -n "${SUDO_USER:-}" ]; then chown "$SUDO_USER" "$folder"; fi

if [ -n "$account" ]; then
  echo "At the Password prompt, paste your GitHub token (classic, read:packages). It stays hidden."
  if ! docker login ghcr.io -u "$account"; then
    echo "Sign-in refused. Use a classic token that has not expired and has read:packages; it" >&2
    echo "starts ghp_. A fine-grained token or your server password will not work. Run the install again." >&2
    exit 1
  fi
fi
sh "$folder/update.sh"
sh "$folder/serve.sh"
