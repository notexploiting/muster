#!/bin/sh
# Install Muster on your server over SSH. Run on your own computer, after filling in .env:
#   sh install-server.sh --new you@your-server /opt/muster
# Leave out the GitHub name if the image is public. You are asked for your SSH password, your
# sudo password and, with a GitHub name, your read:packages token.
set -eu

main() {
  operation=update
  if [ "${1:-}" = --new ]; then operation=new; shift; fi
  if [ $# -lt 2 ] || [ $# -gt 3 ]; then
    fail "Usage: sh install-server.sh [--new] you@your-server /folder/on/server [your-github-name]"
  fi
  server=$1 folder=$2 account=${3:-}
  case $server in
    -*|"") fail "Use an SSH destination such as you@your-server." ;;
  esac
  # Both are passed through the server's shell, so only plain characters are accepted.
  case $folder in
    *[!A-Za-z0-9._/-]*) fail "The folder may hold only letters, digits and . _ / -" ;;
    /*) ;;
    *) fail "Give the folder on the server as a full path, such as /opt/muster." ;;
  esac
  case $account in
    *[!A-Za-z0-9-]*) fail "A GitHub name holds only letters, digits and hyphens." ;;
  esac
  cd "$(dirname "$0")"
  files="compose.yaml setup.sh update.sh serve.sh .env"
  if [ "$operation" = new ] && grep -Eq '^MUSTER_(SETUP|ADMIN)_HASH=.' .env && ! grep -q '^MUSTER_OWNER=.' .env; then
    [ -z "$account" ] || fail "The source build takes no registry account."
    operation=private
    files="setup.sh .env"
  elif [ "$operation" = new ] && grep -qx 'MUSTER_IMAGE=muster:local' .env; then
    [ -z "$account" ] || fail "The source build takes no registry account."
    operation=source
  fi
  for f in $files; do
    [ -f "$f" ] || fail "$f is missing from $(pwd). Copy .env.example to .env and fill it in."
  done
  [ "$operation" = private ] || grep -q '^MUSTER_PROXY_KEY=.' .env || fail "MUSTER_PROXY_KEY is empty in .env (see .env.example)."

  # One SSH connection is reused, so the SSH password is asked once. The path must be short.
  control=$(/usr/bin/mktemp -d /tmp/muster-ssh.XXXXXX)
  staging=
  trap finish EXIT

  if [ "$operation" = private ] || [ "$operation" = source ]; then
    git archive --output="$control/source.tar" HEAD LICENSE Dockerfile .dockerignore compose.private.yaml VERSION hub agent web
    if [ -f hub/agent-release.json ]; then
      # The release manifest is distributed separately from the tagged source.
      [ ! -L hub/agent-release.json ] || fail "Use a regular release manifest file."
      git diff --quiet HEAD -- agent VERSION tools/release-cert.sha256 || fail "Use a clean release checkout."
      python3 -m tools.verify_release
      COPYFILE_DISABLE=1 tar --no-xattrs -rf "$control/source.tar" hub/agent-release.json
    fi
  fi
  staging=$(remote 'mktemp -d')
  # Without the Mac's own file labels, which a Linux tar warns about.
  COPYFILE_DISABLE=1 tar --no-xattrs -cf - $files | remote "tar -xf - -C '$staging'"
  if [ "$operation" = private ] || [ "$operation" = source ]; then
    remote "tar -xf - -C '$staging'" < "$control/source.tar"
  fi
  remote_terminal "sudo -H sh '$staging/setup.sh' '$folder' '$account' '$operation'"
  echo "Muster is installed. Open the address in MUSTER_URL."
}

remote() {
  ssh -o ControlMaster=auto -o "ControlPath=$control/%C" -o ControlPersist=120 "$server" "$1"
}

remote_terminal() {  # with a terminal, so that sudo and docker can ask questions
  ssh -t -o ControlMaster=auto -o "ControlPath=$control/%C" -o ControlPersist=120 "$server" "$1"
}

finish() {
  # The copy holds .env, so it is removed however the install ends.
  if [ -n "$staging" ]; then
    remote "rm -rf '$staging'" || echo "Remove $staging on the server: it holds a copy of .env." >&2
  fi
  ssh -o "ControlPath=$control/%C" -O exit "$server" >/dev/null 2>&1 || true
  rm -rf "$control"
}

fail() {
  echo "$1" >&2
  exit 1
}

main "$@"
