"""Back up ActivityWatch's own crash recovery on Windows, without enabling a stopped watcher."""

import csv
import logging
import os
from pathlib import Path
import subprocess
import sys
import time

from aw_agent_focus.integrations import supervisor
from aw_agent_focus.integrations.activitywatch import find_activitywatch


def _processes():
    """Discover ActivityWatch in our login session at startup and after an exit."""
    import ctypes

    session = ctypes.c_ulong()
    if not ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        raise ctypes.WinError()
    output = subprocess.check_output(
        [str(Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"),
         "/FI", "IMAGENAME eq aw-*", "/FI", f"SESSION eq {session.value}", "/FO", "CSV", "/NH"],
        creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL, timeout=10,
    )
    rows = csv.reader(output.decode("ascii", errors="replace").splitlines())
    pids = {row[0].lower(): int(row[1]) for row in rows if len(row) >= 2 and row[1].isdigit()}
    server = pids.get("aw-server.exe") or pids.get("aw-server-rust.exe")
    owner = (server, pids.get("aw-qt.exe")) if server else None
    return owner, pids.get("aw-watcher-window.exe")


def _crashed(code, since, logs):
    if code in supervisor.CLEAN_EXITS:
        return False
    if code >= 0xC0000000:  # Native Windows exception.
        return True
    # TerminateProcess and an unhandled Python exception can both exit with 1.
    # Require a fatal log from the observed run before overriding a possible stop.
    latest = max(logs.glob("aw-watcher-window_*.log"), default=None)
    if not latest or latest.stat().st_mtime < since:
        return False
    with latest.open("rb") as stream:
        stream.seek(max(0, stream.seek(0, os.SEEK_END) - 8192))
        return b"Unhandled exception" in stream.read()


def monitor_window_watcher(managed=False):
    """Give aw-qt first chance to restart. Retry failed launches with backoff."""
    if not managed and supervisor.running():
        return
    installation = find_activitywatch(executable_path=Path(sys.executable) if getattr(sys, "frozen", False) else None)
    if not installation or not os.environ.get("LOCALAPPDATA"):
        logging.warning("window: ActivityWatch installation unavailable")
        return
    watcher = installation.executable.parent / "aw-watcher-window/aw-watcher-window.exe"
    logs = Path(os.environ["LOCALAPPDATA"]) / "activitywatch/activitywatch/Logs/aw-watcher-window"
    if not watcher.is_file():
        logging.warning("window: watcher executable unavailable")
        return
    pending = None
    # An older dashboard may already be waiting 15s to start a replacement.
    initial_delay = 20 if managed else 15
    delay = initial_delay
    while True:
        try:
            owner, pid = _processes()
            if owner != pending or pid:
                pending = None
            child = None
            since = time.time()
            if pending and not managed and supervisor.running():
                # An independently started dashboard may predate the supervisor.
                pending = None
            if pending:
                child = supervisor.launch([str(watcher)], watcher.parent)
                pid = child.pid
                logging.info("window started pid=%d", pid)
            if owner and pid:
                if managed and not child:
                    logging.info("window attached pid=%d", pid)
                if managed:
                    # The watcher can disappear between discovery and OpenProcess.
                    # Keep the retry armed until a clean exit or an owner change.
                    pending = owner
                code = supervisor.wait_for_exit(owner, pid, child)
                # Explicit supervision also covers exit 1 with no fatal log,
                # e.g. when the system could not allocate memory to log it.
                failed = code not in supervisor.CLEAN_EXITS if managed else _crashed(code, since, logs)
                pending = owner if failed else None
                if time.time() - since >= supervisor.MAX_DELAY:
                    delay = initial_delay
                logging.info("window exited pid=%d code=%#x %s", pid, code,
                             f"retry in {delay}s" if pending else "stopped or owner exited")
        except (OSError, MemoryError, subprocess.SubprocessError) as exc:
            logging.warning("window %s error=%s retry in %ds", type(exc).__name__,
                            getattr(exc, "winerror", None), delay if pending else 30)
        time.sleep(delay if pending else 30)
        delay = min(supervisor.MAX_DELAY, delay * 2) if pending else initial_delay
