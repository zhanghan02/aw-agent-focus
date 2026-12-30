"""Opt-in Windows sign-in supervisor for the dashboard, guard and window watcher."""

import ctypes
from ctypes import wintypes
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import subprocess
import threading
import time


STOP_EVENT = r"Local\AW_AgentFocus_Supervisor_Stop"
CLEAN_EXITS = (0, 0xC000013A)  # Normal return or Ctrl+C.
MIN_COMMIT = 512 * 1024 * 1024
MAX_DELAY = 300


def _event(create=False, stop=False):
    """One manual-reset event per login session is also the single-instance lock."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    if create:
        create_event = kernel.CreateEventW
        create_event.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
        create_event.restype = wintypes.HANDLE
        ctypes.set_last_error(0)
        handle = create_event(None, True, False, STOP_EVENT)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
            return handle
        kernel.CloseHandle(wintypes.HANDLE(handle))
        return None
    open_event = kernel.OpenEventW
    open_event.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    open_event.restype = wintypes.HANDLE
    handle = open_event(0x0002 if stop else 0x100000, False, STOP_EVENT)
    if not handle:
        if ctypes.get_last_error() != 2:
            raise ctypes.WinError(ctypes.get_last_error())
        return False
    try:
        if stop and not kernel.SetEvent(wintypes.HANDLE(handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def running():
    return os.name == "nt" and _event()


def stop_supervisor():
    return _event(stop=True)


def available_commit():
    """GlobalMemoryStatusEx.ullAvailPageFile is remaining commit, not free RAM."""
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD)] + [
            (name, ctypes.c_uint64) for name in (
                "physical", "free_physical", "limit", "available", "virtual", "free_virtual", "extended"
            )
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise ctypes.WinError()
    return status.available


def _check_memory():
    if available_commit() < MIN_COMMIT:
        raise MemoryError("low system commit")


def launch(command, directory):
    _check_memory()
    return subprocess.Popen(
        command, cwd=directory,
        creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def wait_for_exit(owner, pid, child):
    """Hold handles so PID reuse or a missing crash log cannot hide an exit."""
    import _winapi

    handles = []
    try:
        for parent in owner:
            if parent:
                handles.append(_winapi.OpenProcess(_winapi.SYNCHRONIZE, False, parent))
        # PROCESS_QUERY_LIMITED_INFORMATION is required to read the exit code.
        handles.append(_winapi.OpenProcess(_winapi.SYNCHRONIZE | 0x1000, False, pid))
        result = _winapi.WaitForMultipleObjects(handles, False, _winapi.INFINITE)
        if result == _winapi.WAIT_OBJECT_0 + len(handles) - 1:
            return _winapi.GetExitCodeProcess(handles[-1])
        # Only a replacement we started needs help exiting with ActivityWatch.
        if child is not None and child.poll() is None:
            child.terminate()
        return 0
    finally:
        for handle in handles:
            _winapi.CloseHandle(handle)


def _companion_pid(script, data_dir, port):
    """Find existing sign-in instances only on startup or after an exit."""
    # No command arguments are interpolated into PowerShell. Match the full
    # script path so another project's server.py or a demo cannot be adopted.
    query = r"""
    $ErrorActionPreference = 'Stop'
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $session = (Get-Process -Id $PID).SessionId
    $filter = "SessionId=$session AND (Name='python.exe' OR Name='pythonw.exe')"
    $rows = Get-CimInstance Win32_Process -Filter $filter -Property ProcessId,CommandLine |
        Where-Object { $_.CommandLine -and $_.CommandLine.IndexOf($env:AW_TARGET_SCRIPT, [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
        Select-Object ProcessId,CommandLine
    ConvertTo-Json -Compress -InputObject @($rows)
    """
    output = subprocess.check_output(
        [str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
         "-NoProfile", "-NonInteractive", "-Command", query],
        env=dict(os.environ, AW_TARGET_SCRIPT=str(script)), creationflags=subprocess.CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20,
    )
    for row in json.loads(output):
        cmd = " " + row["CommandLine"].replace('"', '').casefold() + " "
        if f" {str(script).casefold()} " not in cmd or f" --data-dir {str(data_dir).casefold()} " not in cmd:
            continue
        if port is None:
            if " --run " in cmd and " --dry-run " not in cmd:
                return row["ProcessId"]
        elif f" --port {port} " in cmd and " --demo " not in cmd and " --export-json " not in cmd:
            return row["ProcessId"]
    return None


def monitor_companion(name, python, script, data_dir, port=None):
    options = ["--host", "127.0.0.1", "--port", str(port)] if port is not None else ["--run"]
    command = [str(python), "-B", "-X", "utf8", str(script), *options, "--data-dir", str(data_dir)]
    delay = 5
    paused = False
    while True:
        try:
            # Do not start a PowerShell discovery process under memory pressure.
            _check_memory()
            pid = _companion_pid(script, data_dir, port)
            if not pid and paused:
                # Re-arm when the user starts the service again.
                time.sleep(60)
                continue
            child = None
            if not pid:
                if port is not None:
                    # Avoid opening the task database when a different app
                    # (or a demo) already owns the dashboard port.
                    with socket.socket() as probe:
                        probe.bind(("127.0.0.1", port))
                child = launch(command, script.parent)
                pid = child.pid
            paused = False
            logging.info("%s %s pid=%d", name, "started" if child else "attached", pid)
            since = time.monotonic()
            code = child.wait() if child else wait_for_exit((), pid, None)
            paused = code in CLEAN_EXITS
            if time.monotonic() - since >= MAX_DELAY or paused:
                delay = 5
            logging.info("%s exited pid=%d code=%#x %s", name, pid, code,
                         "stopped" if paused else f"retry in {delay}s")
        except (OSError, MemoryError, subprocess.SubprocessError, ValueError) as exc:
            logging.warning("%s %s error=%s retry in %ds", name, type(exc).__name__,
                            getattr(exc, "winerror", None), 60 if paused else delay)
        time.sleep(60 if paused else delay)
        if not paused:
            delay = min(MAX_DELAY, delay * 2)


def run(python, server, guard, data_dir, port):
    import _winapi
    from aw_agent_focus.integrations.window_watcher import monitor_window_watcher

    handle = _event(create=True)
    if not handle:
        return
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
            handlers=[RotatingFileHandler(data_dir / "supervisor.log", maxBytes=256 * 1024,
                                          backupCount=1, encoding="utf-8")],
        )
        logging.info("supervisor started pid=%d", os.getpid())
        jobs = [
            (monitor_companion, ("dashboard", python, server, data_dir, port)),
            (monitor_companion, ("guard", python, guard, data_dir)),
            (monitor_window_watcher, (True,)),
        ]
        workers = {}
        while _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT:
            for target, args in jobs:
                worker = workers.get(args)
                if worker is None or not worker.is_alive():
                    try:
                        worker = threading.Thread(target=target, args=args, daemon=True)
                        worker.start()
                        workers[args] = worker
                    except (MemoryError, RuntimeError):
                        logging.warning("Could not start monitor, retrying in 30s")
            if _winapi.WaitForSingleObject(handle, 30_000) != _winapi.WAIT_TIMEOUT:
                break
        logging.info("supervisor stopped")
    finally:
        _winapi.CloseHandle(handle)
