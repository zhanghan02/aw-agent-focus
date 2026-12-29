"""Start the bundled ActivityWatch and aw-agent-focus dashboard."""

from __future__ import annotations

import argparse
from contextlib import suppress
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen
import webbrowser


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aw_agent_focus.integrations.activitywatch import ActivityWatchInstallation, find_activitywatch, launch_activitywatch


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_AW_URL = "http://127.0.0.1:5600"


def application_root() -> Path:
    executable = Path(sys.executable).resolve()
    if sys.platform == "darwin":
        for parent in (executable.parent, *executable.parents):
            if parent.name.endswith(".app"):
                return parent
    return executable.parent


def bundled_resource_root() -> Path:
    root = application_root()
    if sys.platform == "darwin" and root.name.endswith(".app"):
        return root / "Contents/Resources"
    return root


def bundled_server() -> Path | None:
    root = bundled_resource_root()
    names = ("aw-agent-focus-server.exe", "aw-agent-focus-server")
    for directory in (root / "server", root):
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def bundled_activitywatch() -> ActivityWatchInstallation | None:
    return find_activitywatch(executable_path=Path(sys.executable))


def healthy(url: str, timeout: float = 1.0) -> bool:
    try:
        with urlopen(url.rstrip("/") + "/api/0/info", timeout=timeout) as response:
            return response.status == 200
    except (OSError, URLError, ValueError):
        return False


def dashboard_healthy(url: str, timeout: float = 1.0) -> bool:
    try:
        with urlopen(url.rstrip("/") + "/api/dates", timeout=timeout) as response:
            return response.status == 200
    except (OSError, URLError, ValueError):
        return False


def wait_until(url: str, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if healthy(url, timeout=0.8):
            return True
        time.sleep(0.25)
    return False


def spawn_dashboard(server: Path, host: str, port: int, log_path: Path) -> subprocess.Popen:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = log_path.open("ab")
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(
            [str(server), "--host", host, "--port", str(port)],
            cwd=server.parent,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=flags,
            start_new_session=(os.name != "nt"),
        )
    finally:
        log.close()


def start(args: argparse.Namespace) -> int:
    aw_url = os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL
    installation = bundled_activitywatch()
    if installation is None:
        raise RuntimeError("Bundled ActivityWatch was not found")
    if not healthy(aw_url):
        launch_activitywatch(installation)
        if not wait_until(aw_url, 30):
            raise RuntimeError("ActivityWatch did not become ready within 30 seconds")

    dashboard_url = f"http://{args.host}:{args.port}"
    server = bundled_server()
    if server is None:
        raise RuntimeError("Bundled aw-agent-focus server was not found")
    if not dashboard_healthy(dashboard_url):
        data_dir = Path(os.environ.get("AW_FOCUS_DATA_DIR") or (Path.home() / ".aw-agent-focus"))
        spawn_dashboard(server, args.host, args.port, data_dir / "launcher.log")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not dashboard_healthy(dashboard_url, timeout=0.8):
            time.sleep(0.25)
        if not dashboard_healthy(dashboard_url, timeout=0.8):
            raise RuntimeError("aw-agent-focus did not become ready within 20 seconds")
    if not args.no_browser:
        webbrowser.open(dashboard_url + "/")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("AW_FOCUS_HOST") or DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=os.environ.get("AW_FOCUS_PORT") or DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    try:
        return start(args)
    except Exception as error:
        data_dir = Path(os.environ.get("AW_FOCUS_DATA_DIR") or (Path.home() / ".aw-agent-focus"))
        with suppress(OSError):
            data_dir.mkdir(parents=True, exist_ok=True)
            (data_dir / "launcher-error.log").write_text(
                f"{type(error).__name__}: {error}\n", encoding="utf-8"
            )
        print(f"AW Agent Focus launcher: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
