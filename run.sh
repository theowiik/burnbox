#!/usr/bin/env bash
set -euo pipefail

if [ -z "${WIREGUARD_PRIVATE_KEY:-}" ] || [ -z "${WIREGUARD_ADDRESSES:-}" ] || [ -z "${1:-}" ]; then
  echo 'Usage: WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr ./run.sh "magnet:?..." | ./run.sh file.torrent' >&2
  exit 1
fi

# Downloads go next to the user, not into the scratch dir that gets deleted.
OUTPUT="$PWD/burnbox-downloads"
mkdir -p "$OUTPUT"
if command -v cygpath >/dev/null 2>&1; then
  OUTPUT="$(cygpath -w "$OUTPUT")"
fi

# Explicit template: bare `mktemp -d` is GNU-only, and -t differs on BSD/macOS.
DIR="$(mktemp -d "${TMPDIR:-/tmp}/burnbox.XXXXXX")"
trap '(cd "$DIR" && docker compose down -v >/dev/null 2>&1) || true; cd /; rm -rf "$DIR"' EXIT INT TERM

curl -fsSL --proto '=https' -o "$DIR/docker-compose.yml" \
  https://raw.githubusercontent.com/theowiik/burnbox/main/docker-compose.yml

mkdir -p "$DIR/torrent-input"

if [ -f "$1" ]; then
  cp "$1" "$DIR/torrent-input/input.torrent"
  LINK="/torrent-input/input.torrent"
else
  LINK="$1"
fi

echo "🔥 burnbox"

export LINK WIREGUARD_PRIVATE_KEY WIREGUARD_ADDRESSES
export BURNBOX_OUTPUT="$OUTPUT"
export MSYS2_ENV_CONV_EXCL=LINK # stop Git Bash mangling /torrent-input

cd "$DIR"
docker compose up --abort-on-container-exit --exit-code-from torrent
