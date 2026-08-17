# burnbox

Headless ephemeral torrent client behind VPN, cleaning up after itself.

## Usage

```bash
# Magnet link
curl -sL https://raw.githubusercontent.com/theowiik/burnbox/main/run.sh | WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr bash -s "magnet:?xt=..."

# Local .torrent file
curl -sL https://raw.githubusercontent.com/theowiik/burnbox/main/run.sh | WIREGUARD_PRIVATE_KEY=key WIREGUARD_ADDRESSES=addr bash -s ./file.torrent
```

Downloads land in `./burnbox-downloads/`. When the torrent finishes, everything is cleaned up automatically.

If the VPN drops, the torrent client loses all network access — it never falls back to your real connection.

## Requirements

- Docker
- [Mullvad](https://mullvad.net) WireGuard key
- On Windows: run it from Git Bash or WSL, not PowerShell or cmd
