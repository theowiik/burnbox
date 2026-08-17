#!/usr/bin/env bash
set -euo pipefail

REF="${BURNBOX_REF:-main}"

usage() {
  cat >&2 <<'EOF'
Usage:
  WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr ./run.sh "magnet:?xt=..."
  WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr ./run.sh ./file.torrent

Optional:
  BURNBOX_OUTPUT=/path/to/dir   where downloads land (default: ./burnbox-downloads)
  BURNBOX_REF=v1.0.0            git ref to fetch docker-compose.yml from (default: main)
EOF
  exit 1
}

if [ -z "${WIREGUARD_PRIVATE_KEY:-}" ] || [ -z "${WIREGUARD_ADDRESSES:-}" ]; then
  echo "WIREGUARD_PRIVATE_KEY and WIREGUARD_ADDRESSES are required" >&2
  usage
fi

if [ "$#" -lt 1 ] || [ -z "${1:-}" ]; then
  usage
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "docker is required but was not found in PATH" >&2
  exit 1
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "'docker compose' (v2) is required" >&2
  exit 1
fi

# Downloads must live OUTSIDE the temp dir. Previously the compose file was run
# from a mktemp dir, so ./burnbox-downloads resolved inside it and the EXIT trap
# deleted every finished download along with the scratch dir.
OUTPUT="${BURNBOX_OUTPUT:-$PWD/burnbox-downloads}"
mkdir -p "$OUTPUT"
OUTPUT="$(cd "$OUTPUT" && pwd)"
# Docker Desktop on Windows needs a native path, not an MSYS one.
if command -v cygpath >/dev/null 2>&1; then
  OUTPUT="$(cygpath -w "$OUTPUT")"
fi

DIR="$(mktemp -d)"
cleanup() {
  # cd into the project dir rather than passing -f: a bare `docker compose` uses
  # the real working directory, which survives path translation on every
  # platform. Never let cleanup be the thing that silently doesn't run.
  if [ -f "$DIR/docker-compose.yml" ]; then
    (cd "$DIR" && docker compose down -v --remove-orphans >/dev/null 2>&1) || true
  fi
  cd /
  rm -rf "$DIR"
}
trap cleanup EXIT INT TERM

curl -fsSL --proto '=https' --tlsv1.2 \
  -o "$DIR/docker-compose.yml" \
  "https://raw.githubusercontent.com/theowiik/burnbox/$REF/docker-compose.yml"

mkdir -p "$DIR/torrent-input"

if [ -f "$1" ]; then
  cp "$1" "$DIR/torrent-input/input.torrent"
  LINK="/torrent-input/input.torrent"
else
  LINK="$1"
fi

echo "🔥 burnbox"
echo "   downloads -> $OUTPUT"

export LINK WIREGUARD_PRIVATE_KEY WIREGUARD_ADDRESSES
export BURNBOX_OUTPUT="$OUTPUT"

# Git Bash / MSYS rewrites env vars that look like unix paths before handing
# them to docker.exe, turning /torrent-input/input.torrent into
# C:/Program Files/Git/torrent-input/input.torrent and breaking local .torrent
# files on Windows. Magnet links are unaffected, so this only bit the file path.
# Note: do NOT set MSYS_NO_PATHCONV here. It also disables *argument*
# conversion, which makes docker read a mktemp path like /tmp/tmp.X as
# E:\tmp\tmp.X and silently skips cleanup, leaving the VPN container running.
export MSYS2_ENV_CONV_EXCL='LINK'

cd "$DIR"
docker compose up --abort-on-container-exit --exit-code-from torrent
