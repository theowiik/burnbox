# /// script
# requires-python = ">=3.11"
# dependencies = ["textual>=3"]
# ///
"""burnbox: headless ephemeral torrent client behind a VPN.

uv run burnbox.py               interactive UI
uv run burnbox.py LINK          download headless (magnet link or .torrent file)
uv run burnbox.py --set-keys    save WireGuard keys without the UI
"""

import argparse
import getpass
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from rich.markup import escape
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Input, ProgressBar, RichLog, Static

COMPOSE_FILE = Path(__file__).resolve().parent / "docker-compose.yml"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "burnbox"
KEYS_FILE = CONFIG_DIR / "keys.json"
OUTPUT_DIR = Path.cwd() / "burnbox-downloads"
# How long a VPN test may take before the keys count as not working.
TEST_TIMEOUT = 60
# Sent when the terminal closes or something asks burnbox to stop.
HANGUP_SIGNALS = [signal.SIGTERM] + ([signal.SIGHUP] if hasattr(signal, "SIGHUP") else [])


@contextmanager
def signals_ignored():
    """Keep a second Ctrl+C or a closing terminal from cutting the cleanup short."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = {s: signal.signal(s, signal.SIG_IGN) for s in [signal.SIGINT, *HANGUP_SIGNALS]}
    try:
        yield
    finally:
        for s, handler in previous.items():
            signal.signal(s, handler)


def write_private(path: Path, text: str) -> None:
    """Write a file only the current user can read."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def load_keys() -> dict | None:
    try:
        return json.loads(KEYS_FILE.read_text())
    except FileNotFoundError:
        return None


def save_keys(private_key: str, addresses: str) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    write_private(KEYS_FILE, json.dumps({"private_key": private_key, "addresses": addresses}))


def forget_keys() -> None:
    KEYS_FILE.unlink(missing_ok=True)


def wayland_socket() -> Path | None:
    """The host's Wayland socket, which the browser draws its window through."""
    display, runtime = os.environ.get("WAYLAND_DISPLAY"), os.environ.get("XDG_RUNTIME_DIR")
    if not display or not runtime:
        return None
    path = Path(runtime) / display
    return path if path.is_socket() else None


class Download:
    """One run (download, VPN test or browser): a fresh compose project, torn down and deleted afterwards."""

    def __init__(self, link: str, keys: dict):
        self.link = link
        self.keys = keys
        self.project = f"burnbox-{secrets.token_hex(4)}"
        self.env: dict | None = None
        self.tmp: Path | None = None
        # Each run gets its own folder, named after when it started.
        self.output = OUTPUT_DIR / time.strftime("%Y-%m-%dT%H-%M-%S")

    def _compose(self, *args: str) -> list[str]:
        return ["docker", "compose", "--ansi", "never", "-f", str(COMPOSE_FILE), "-p", self.project, *args]

    @contextmanager
    def _session(self):
        """Stage keys and input in a temp dir, and tear everything down afterwards."""
        self.tmp = tmp = Path(tempfile.mkdtemp(prefix="burnbox."))
        try:
            secrets_dir = tmp / "secrets"
            secrets_dir.mkdir()
            write_private(secrets_dir / "wireguard_private_key", self.keys["private_key"])
            write_private(secrets_dir / "wireguard_addresses", self.keys["addresses"])

            input_dir = tmp / "input"
            input_dir.mkdir()
            link = self.link
            if not link.startswith("magnet:") and Path(link).expanduser().is_file():
                shutil.copy(Path(link).expanduser(), input_dir / "input.torrent")
                link = "/torrent-input/input.torrent"

            self.env = os.environ | {
                "LINK": link,
                "BURNBOX_OUTPUT": str(self.output),
                "BURNBOX_INPUT": str(input_dir),
                "BURNBOX_SECRETS": str(secrets_dir),
                "BURNBOX_WAYLAND": str(wayland_socket() or "/dev/null"),
                "PUID": str(os.getuid()) if hasattr(os, "getuid") else "0",
                "PGID": str(os.getgid()) if hasattr(os, "getgid") else "0",
            }
            yield
        finally:
            self.cleanup()

    def _up(self, *args: str) -> subprocess.Popen:
        return subprocess.Popen(
            self._compose("up", *args),
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
        )

    def _follow(self, service: str, on_line) -> int:
        """Run the VPN and service until the service exits, passing each output line to on_line."""
        with self._session():
            self.output.mkdir(parents=True, exist_ok=True)
            # Name gluetun too, so its log (and the VPN status in it) is shown.
            with self._up("--abort-on-container-exit", "--exit-code-from", service, "gluetun", service) as proc:
                try:
                    for line in proc.stdout:
                        on_line(line.rstrip())
                except BaseException:
                    proc.terminate()  # don't leave `compose up` running behind us
                    raise
            return proc.returncode

    def run(self, on_line) -> int:
        """Run until the torrent finishes. Returns the exit code."""
        return self._follow("torrent", on_line)

    def browse(self, on_line) -> int:
        """Run Mullvad Browser inside the VPN until its window is closed. Returns the exit code."""
        return self._follow("browser", on_line)

    def test(self, on_line) -> re.Match | None:
        """Start only the VPN and stop once it reports its public IP. Returns that log match, or None on failure."""
        with self._session():
            timer = threading.Timer(TEST_TIMEOUT, self.stop)
            timer.start()
            try:
                with self._up("gluetun") as proc:
                    try:
                        for line in proc.stdout:
                            on_line(line.rstrip())
                            if match := PUBLIC_IP.search(line):
                                self.stop()
                                return match
                    except BaseException:
                        proc.terminate()
                        raise
            finally:
                timer.cancel()
        return None

    def stop(self) -> None:
        """Stop and remove the containers."""
        if self.env is not None:
            subprocess.run(self._compose("--profile", "browser", "down", "-v"), env=self.env, capture_output=True)

    def cleanup(self) -> None:
        """Stop the containers and delete the temp dir with the keys. Safe to call more than once."""
        with signals_ignored():
            self.stop()
            if self.tmp is not None:
                shutil.rmtree(self.tmp, ignore_errors=True)


# aria2 summary line, e.g. [#2089b0 400.0MiB/1.2GiB(32%) CN:44 SD:0 DL:15MiB UL:1MiB(3MiB) ETA:52s]
SUMMARY = re.compile(r"\[#[0-9a-f]+ ([^\]]+)\]")
SIZE = re.compile(r"(\S+)/(\S+?)(?:\((\d+)%\))?$")
# Warn when a download makes no progress, or needs over a day, for this long.
STALL_AFTER = 5 * 60
SLOW_ETA = 24 * 60 * 60


def parse_duration(text: str) -> int:
    """Seconds in an aria2 duration like 1h2m3s."""
    return sum(int(n) * {"h": 3600, "m": 60, "s": 1}[unit] for n, unit in re.findall(r"(\d+)([hms])", text))


class Progress:
    """Reads aria2's progress summaries and notices downloads that won't finish."""

    def __init__(self):
        self.completed: str | None = None
        self.last_progress: float | None = None
        self.slow_since: float | None = None
        self.warning: str | None = None

    def update(self, line: str) -> dict | None:
        """Parse a progress line. Returns None for other lines."""
        match = SUMMARY.search(line)
        if not match:
            return None
        first, *rest = match[1].split()
        size = SIZE.match(first)
        if not size:  # seeding
            return None
        fields = dict(token.split(":", 1) for token in rest if ":" in token)
        speed, eta = fields.get("DL", "0B"), fields.get("ETA")

        now = time.monotonic()
        if self.last_progress is None or size[1] != self.completed or speed != "0B":
            self.last_progress = now
        self.completed = size[1]
        if eta and parse_duration(eta) >= SLOW_ETA:
            self.slow_since = self.slow_since or now
        else:
            self.slow_since = None

        previous = self.warning
        if now - self.last_progress >= STALL_AFTER:
            minutes = int(now - self.last_progress) // 60
            self.warning = f"no progress for {minutes} min, this download probably won't finish"
        elif self.slow_since is not None and now - self.slow_since >= STALL_AFTER:
            self.warning = f"ETA {eta}, this download probably won't finish in reasonable time"
        else:
            self.warning = None

        return {
            "completed": size[1],
            "total": size[2],
            "percent": int(size[3]) if size[3] else None,
            "speed": speed,
            "eta": eta,
            "seeders": fields.get("SD"),
            "warning": self.warning,
            "warning_changed": (previous is None) != (self.warning is None),
        }


PUBLIC_IP = re.compile(r"Public IP address is (\S+) \((.*) - source")
# docker compose prefix, e.g. "gluetun-1  | "
SERVICE_PREFIX = re.compile(r"^(\w+)-\d+\s+\| ?")
# gluetun timestamp, e.g. "2026-12-06T20:38:20+01:00 ", shortened to the time
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT(\d\d:\d\d:\d\d)\S* ")
# Lines the progress bar already shows, and banner separators
NOISE = re.compile(r"^(\*\*\* Download Progress Summary|FILE: |[=-]{3,})")


class KeysScreen(ModalScreen):
    BINDINGS = [("escape", "dismiss", "Cancel")]
    CSS = """
    KeysScreen { align: center middle; }
    #dialog { width: 72; height: auto; border: round $primary; background: $surface; padding: 1 2; }
    #dialog Input { margin-bottom: 1; }
    #dialog Horizontal { height: auto; align-horizontal: right; }
    #dialog Button { margin-left: 1; }
    """

    def compose(self) -> ComposeResult:
        saved = load_keys()
        with Vertical(id="dialog"):
            yield Input(
                password=True,
                id="private-key",
                placeholder="Private key (saved, leave empty to keep)" if saved else "Private key",
            )
            yield Input(
                value=saved["addresses"] if saved else "",
                placeholder="Addresses, e.g. 10.64.0.1/32",
                id="addresses",
            )
            with Horizontal():
                yield Button("Forget", variant="error", id="forget", disabled=not saved)
                yield Button("Cancel", id="cancel")
                yield Button("Save", variant="primary", id="save")

    def on_mount(self) -> None:
        self.query_one("#dialog").border_title = "WireGuard keys"

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "save":
            self.save()
        elif event.button.id == "forget":
            forget_keys()
            self.notify("Keys deleted.")
            self.dismiss()
        else:
            self.dismiss()

    def on_input_submitted(self) -> None:
        self.save()

    def save(self) -> None:
        saved = load_keys() or {}
        private_key = self.query_one("#private-key", Input).value.strip() or saved.get("private_key", "")
        addresses = self.query_one("#addresses", Input).value.strip()
        if not private_key or not addresses:
            self.notify("Both the private key and the addresses are needed.", severity="error")
            return
        save_keys(private_key, addresses)
        self.notify("Keys saved.")
        self.dismiss()


class Burnbox(App):
    TITLE = "burnbox"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [
        ("f2", "keys", "Keys"),
        ("f3", "test_vpn", "Test VPN"),
        ("f4", "browser", "Browser"),
        ("ctrl+q", "quit", "Quit"),
    ]
    CSS = """
    Screen { padding: 0 1; }
    .box { border: round $panel-lighten-2; border-title-color: $text; padding: 0 1; height: auto; }
    .row { height: auto; }
    #link { width: 1fr; }
    #toggle { min-width: 14; }
    #progress { height: 1; margin: 1 0 0 1; }
    #bar { width: 1fr; }
    #bar Bar { width: 1fr; }
    #stats { width: auto; padding-left: 2; color: $text-muted; }
    #warning { color: $warning; padding-left: 1; display: none; }
    #log { height: 1fr; background: $background; scrollbar-size-vertical: 1; }
    """

    def __init__(self):
        super().__init__()
        self.download: Download | None = None
        self.browsing = False
        self.progress = Progress()

    def compose(self) -> ComposeResult:
        with Vertical(id="status", classes="box"):
            yield Static(id="vpn")
            yield Static(id="keys")
        with Vertical(id="download", classes="box"):
            with Horizontal(classes="row"):
                yield Input(placeholder="Magnet link or path to .torrent file", id="link")
                yield Button("Download", variant="primary", id="toggle")
            with Horizontal(id="progress"):
                yield ProgressBar(total=100, show_eta=False, id="bar")
                yield Static(id="stats")
            yield Static(id="warning")
        yield RichLog(id="log", wrap=True, classes="box")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#status").border_title = "🔥 burnbox"
        self.query_one("#download").border_title = "Download"
        self.query_one("#log").border_title = "Log"
        self.set_vpn("dim", "off", "F3 to test")
        self.set_stats("idle")
        self.refresh_keys()
        for s in HANGUP_SIGNALS:
            signal.signal(s, self.on_hangup)
        if load_keys() is None:
            self.action_keys()

    def set_vpn(self, color: str, state: str, detail: str = "") -> None:
        text = f"[b]VPN [/]  [{color}]●[/] {state}"
        if detail:
            text += f"  [dim]{escape(detail)}[/]"
        self.query_one("#vpn", Static).update(text)

    def set_stats(self, text: str) -> None:
        self.query_one("#stats", Static).update(escape(text))

    def set_warning(self, text: str | None) -> None:
        warning = self.query_one("#warning", Static)
        warning.update(f"⚠ {escape(text)}" if text else "")
        warning.display = bool(text)

    def refresh_keys(self) -> None:
        if load_keys():
            text = "[b]Keys[/]  [green]●[/] saved  [dim]F2 to change[/]"
        else:
            text = "[b]Keys[/]  [red]●[/] missing  [dim]F2 to add[/]"
        self.query_one("#keys", Static).update(text)

    def action_keys(self) -> None:
        self.push_screen(KeysScreen(), lambda _: self.refresh_keys())

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "toggle":
            self.stop() if self.download else self.start()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "link" and self.download is None:
            self.start()

    def start(self) -> None:
        link = self.query_one("#link", Input).value.strip()
        keys = load_keys()
        if not keys:
            self.action_keys()
            return
        if not link:
            self.notify("Paste a magnet link or a .torrent path first.", severity="error")
            return
        self.download = Download(link, keys)
        self.progress = Progress()
        self.set_warning(None)
        toggle = self.query_one("#toggle", Button)
        toggle.label, toggle.variant = "Stop", "error"
        self.query_one("#link", Input).disabled = True
        self.query_one("#log", RichLog).clear()
        self.query_one("#bar", ProgressBar).update(progress=0)
        self.set_vpn("yellow", "connecting…")
        self.set_stats("waiting for VPN")
        self.run_download(self.download)

    def stop(self) -> None:
        self.query_one("#toggle", Button).disabled = True
        self.set_vpn("yellow", "stopping…")
        self.stop_download()

    def from_thread(self, callback, *args) -> None:
        """Run callback on the UI thread, unless the app is already closing."""
        try:
            self.call_from_thread(callback, *args)
        except RuntimeError:
            pass

    def emit(self, line: str) -> None:
        self.from_thread(self.on_output, line)

    @work(thread=True)
    def run_download(self, download: Download) -> None:
        try:
            code = download.run(self.emit)
        except Exception as e:
            self.emit(f"burnbox: {e}")
            code = 1
        self.from_thread(self.finished, code)

    def action_test_vpn(self) -> None:
        if self.download is not None:
            return
        keys = load_keys()
        if not keys:
            self.action_keys()
            return
        self.download = Download("", keys)
        self.query_one("#toggle", Button).disabled = True
        self.query_one("#log", RichLog).clear()
        self.set_vpn("yellow", "testing keys…")
        self.run_vpn_test(self.download)

    @work(thread=True)
    def run_vpn_test(self, download: Download) -> None:
        try:
            match = download.test(self.emit)
        except Exception as e:
            self.emit(f"burnbox: {e}")
            match = None
        self.from_thread(self.test_finished, match)

    def action_browser(self) -> None:
        if self.download is not None:
            return
        keys = load_keys()
        if not keys:
            self.action_keys()
            return
        if wayland_socket() is None:
            self.notify("The browser needs a Wayland session.", severity="error")
            return
        self.download = Download("", keys)
        self.browsing = True
        toggle = self.query_one("#toggle", Button)
        toggle.label, toggle.variant = "Stop", "error"
        self.query_one("#link", Input).disabled = True
        self.query_one("#log", RichLog).clear()
        self.set_vpn("yellow", "connecting…")
        self.set_stats("starting browser (the first time builds it)")
        self.run_browser(self.download)

    @work(thread=True)
    def run_browser(self, download: Download) -> None:
        try:
            code = download.browse(self.emit)
        except Exception as e:
            self.emit(f"burnbox: {e}")
            code = 1
        self.from_thread(self.finished, code)

    def test_finished(self, match: re.Match | None) -> None:
        self.download = None
        self.query_one("#toggle", Button).disabled = False
        self.set_stats("idle")
        if match:
            self.set_vpn("dim", "off", f"keys work, tested as {match[1]} · {match[2]}")
            self.notify(f"Keys work. Connected as {match[1]} ({match[2]}).")
        else:
            self.set_vpn("red", "test failed", "check your keys and the log")
            self.notify(f"Couldn't connect within {TEST_TIMEOUT} s. Check your keys.", severity="error")

    @work(thread=True)
    def stop_download(self) -> None:
        if self.download is not None:
            self.download.stop()

    def on_output(self, line: str) -> None:
        service, text = None, line
        if match := SERVICE_PREFIX.match(line):
            service = "vpn" if match[1] == "gluetun" else match[1]
            text = line[match.end() :]

        if match := PUBLIC_IP.search(text):
            self.set_vpn("green", "connected", f"{match[1]} · {match[2]}")
            self.set_stats("browser open" if self.browsing else "finding peers")
        elif "restarting VPN" in text:
            self.set_vpn("yellow", "reconnecting…", "no network meanwhile")
        elif progress := self.progress.update(text):
            if progress["percent"] is not None:
                self.query_one("#bar", ProgressBar).update(progress=progress["percent"])
            stats = [f"{progress['completed']}/{progress['total']}", f"{progress['speed']}/s"]
            if progress["eta"]:
                stats.append(f"ETA {progress['eta']}")
            if progress["seeders"] is not None:
                stats.append(f"{progress['seeders']} seeders")
            self.set_stats("  ·  ".join(stats))
            self.set_warning(progress["warning"])
            if progress["warning_changed"] and progress["warning"]:
                self.notify(progress["warning"].capitalize(), severity="warning", timeout=30)
            return

        if NOISE.match(text):
            return
        log = self.query_one("#log", RichLog)
        if service is None:
            log.write(Text(text, style="dim"))
        else:
            log.write(Text.assemble((f"{service:<8}", "dim"), TIMESTAMP.sub(r"\1 ", text)))

    def finished(self, code: int) -> None:
        output = self.download.output if self.download else OUTPUT_DIR
        self.download = None
        toggle = self.query_one("#toggle", Button)
        toggle.label, toggle.variant, toggle.disabled = "Download", "primary", False
        self.query_one("#link", Input).disabled = False
        self.set_vpn("dim", "off", "F3 to test")
        self.set_warning(None)
        if self.browsing:
            self.browsing = False
            self.set_stats("idle")
            if code != 0:
                self.notify(f"Browser exited with code {code}, see the log.", severity="warning")
        elif code == 0:
            self.query_one("#bar", ProgressBar).update(progress=100)
            self.set_stats(f"done, saved in {output}")
            self.notify("Download complete.")
        else:
            self.set_stats(f"stopped (exit code {code})")

    def on_hangup(self, signum, frame) -> None:
        # The terminal closed: clean up first, since drawing the UI may fail from here on.
        if self.download is not None:
            self.download.cleanup()
        self.exit()

    def on_unmount(self) -> None:
        # Never leave containers or keys behind after quitting.
        if self.download is not None:
            self.download.cleanup()


def keys_from_env() -> dict | None:
    private_key = os.environ.get("WIREGUARD_PRIVATE_KEY")
    addresses = os.environ.get("WIREGUARD_ADDRESSES")
    if private_key and addresses:
        return {"private_key": private_key, "addresses": addresses}
    return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Ephemeral torrent client behind a VPN. Run without arguments for the interactive UI."
    )
    parser.add_argument("link", nargs="?", help="magnet link or .torrent file to download headless")
    parser.add_argument("--set-keys", action="store_true", help="save WireGuard keys and exit")
    parser.add_argument("--test-keys", action="store_true", help="connect to the VPN without torrenting, then exit")
    parser.add_argument("--browser", action="store_true", help="open Mullvad Browser inside the VPN")
    args = parser.parse_args()

    if args.set_keys:
        private_key = getpass.getpass("WireGuard private key: ").strip()
        addresses = input("WireGuard addresses: ").strip()
        if not private_key or not addresses:
            sys.exit("burnbox: both the private key and the addresses are needed")
        save_keys(private_key, addresses)
        print(f"Saved in {KEYS_FILE}")
        return

    if shutil.which("docker") is None:
        sys.exit("burnbox: docker not found")

    if args.link is None and not args.test_keys and not args.browser:
        Burnbox().run()
        return

    # A closing terminal cleans up like Ctrl+C does.
    def interrupt(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, signal.default_int_handler)
    for s in HANGUP_SIGNALS:
        signal.signal(s, interrupt)

    keys = keys_from_env() or load_keys()
    if not keys:
        sys.exit(
            "burnbox: no WireGuard keys. Run `uv run burnbox.py --set-keys`, "
            "or set WIREGUARD_PRIVATE_KEY and WIREGUARD_ADDRESSES."
        )

    if args.test_keys:
        print("burnbox: testing VPN connection…", flush=True)
        lines: list[str] = []
        try:
            match = Download("", keys).test(lines.append)
        except KeyboardInterrupt:
            sys.exit(130)
        if match:
            print(f"burnbox: keys work, connected as {match[1]} ({match[2]})")
            return
        print("\n".join(lines[-30:]), file=sys.stderr)
        sys.exit(f"burnbox: couldn't connect within {TEST_TIMEOUT} s, check your keys")

    if args.browser:
        if wayland_socket() is None:
            sys.exit("burnbox: the browser needs a Wayland session")
        try:
            sys.exit(Download("", keys).browse(lambda line: print(line, flush=True)))
        except KeyboardInterrupt:
            sys.exit(130)

    progress = Progress()

    def on_line(line: str) -> None:
        print(line, flush=True)
        state = progress.update(line)
        if state and state["warning_changed"]:
            if state["warning"]:
                print(f"burnbox: warning: {state['warning']}", file=sys.stderr, flush=True)
            else:
                print("burnbox: progress resumed", file=sys.stderr, flush=True)

    try:
        sys.exit(Download(args.link, keys).run(on_line))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
