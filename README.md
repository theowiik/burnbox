# burnbox

Headless ephemeral torrent client behind VPN, cleaning up after itself.

## Usage

```bash
# Interactive UI: VPN status, key management and downloads
uv run burnbox.py

# Headless
uv run burnbox.py --set-keys          # save your WireGuard keys once
uv run burnbox.py --test-keys         # connect to the VPN without torrenting
uv run burnbox.py --browser           # Mullvad Browser inside the VPN
uv run burnbox.py "magnet:?xt=..."    # magnet link
uv run burnbox.py ./file.torrent      # local .torrent file
```

With [mise](https://mise.jdx.dev): `mise run ui`, `mise run download "magnet:?xt=..."`, `mise run browser`, `mise run set-keys`, `mise run test-keys` and `mise run clean` (stops and removes anything burnbox left behind).

The browser runs in a container that shares the VPN's network, like the torrent client, so it has no way online without the VPN.
It only gets your Wayland socket, no X11 or D-Bus, so it can't make your desktop open links outside the VPN.
Everything but its downloads, which land in `./burnbox-downloads/`, is thrown away when you close it.

Each download lands in its own folder in `./burnbox-downloads/`, named after when it started, like `2026-12-08T21-30-00`. When the torrent finishes, everything is cleaned up automatically.

If a download makes no progress for 5 minutes, or would take over a day, burnbox warns that it probably won't finish.

Keys are saved in `~/.config/burnbox/keys.json`, readable only by you.
Headless runs can also take them from `WIREGUARD_PRIVATE_KEY` and `WIREGUARD_ADDRESSES` instead.

If the VPN drops, the torrent client loses all network access — it never falls back to your real connection.

## Requirements

- Docker
- [uv](https://docs.astral.sh/uv/)
- [Mullvad](https://mullvad.net) WireGuard key
- For the browser: Linux with a Wayland desktop
