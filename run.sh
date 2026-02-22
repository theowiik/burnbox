#!/bin/bash
set -e

if [ -z "$WIREGUARD_PRIVATE_KEY" ] || [ -z "$WIREGUARD_ADDRESSES" ]; then
  echo "WIREGUARD_PRIVATE_KEY and WIREGUARD_ADDRESSES are required"
  exit 1
fi

if [ -z "$1" ]; then
  echo "Usage: WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr ./run.sh \"magnet:?...\" or ./run.sh file.torrent"
  exit 1
fi

DIR=$(mktemp -d)
trap "cd /; docker compose -f $DIR/docker-compose.yml down -v 2>/dev/null; rm -rf $DIR" EXIT

curl -sO --output-dir "$DIR" https://raw.githubusercontent.com/theowiik/burnbox/main/docker-compose.yml

mkdir -p "$DIR/torrent-input"

if [ -f "$1" ]; then
  cp "$1" "$DIR/torrent-input/input.torrent"
  export LINK="/torrent-input/input.torrent"
else
  export LINK="$1"
fi

echo "🔥 burnbox"
export WIREGUARD_PRIVATE_KEY
export WIREGUARD_ADDRESSES
cd "$DIR"
docker compose up --abort-on-container-exit
