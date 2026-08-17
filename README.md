# burnbox

Headless ephemeral torrent client behind VPN, cleaning up after itself.

## Usage

```bash
# Magnet link
curl -sL https://raw.githubusercontent.com/theowiik/burnbox/main/run.sh | WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr bash -s "magnet:?xt=..."

# Local .torrent file
curl -sL https://raw.githubusercontent.com/theowiik/burnbox/main/run.sh | WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr bash -s ./file.torrent
```

Downloads land in `./burnbox-downloads/` (override with `BURNBOX_OUTPUT=/some/dir`).
When the torrent finishes, the container, the VPN and the scratch directory are
all torn down.

To avoid putting your key in shell history, keep it in a file instead:

```bash
set -a; . ./.env; set +a
./run.sh "magnet:?xt=..."
```

## Requirements

- Docker (with `docker compose` v2)
- [Mullvad](https://mullvad.net) WireGuard key

## How the kill switch works

The torrent container is started with `network_mode: service:gluetun`, so it has
**no network interface of its own** — it lives inside gluetun's network
namespace. gluetun sets `iptables`/`ip6tables` to `policy DROP` on INPUT, OUTPUT
and FORWARD, and only allows:

- loopback,
- established/related traffic,
- UDP to the WireGuard endpoint on port 51820,
- anything leaving via `wg0`,
- the local docker bridge subnet.

There is no `ports:` mapping, so nothing from outside can reach the torrent
client except through the tunnel.

Verified behaviour with the tunnel down:

| Scenario | Result |
| --- | --- |
| HTTP to a raw public IP | times out |
| DNS lookup | no servers reachable |
| `apk add aria2` (the first thing the container does) | fails, so aria2 never starts |
| gluetun container killed mid-run | `eth0` vanishes from the namespace, container fully isolated |

DNS is pinned to gluetun's DNS-over-TLS resolver at `127.0.0.1` by the
entrypoint, because a container sharing another's namespace otherwise inherits
the *host's* `resolv.conf`, and docker refuses a `dns:` setting on
`network_mode: service:`.

`--seed-time=0` means burnbox never seeds; it exits the moment the download
completes. Mullvad removed port forwarding in 2023, so inbound peer connections
are not possible regardless.
