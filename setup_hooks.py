"""Configure ActivityWatch and manage Claude Code/Codex lifecycle hooks."""

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
from time import monotonic, sleep
import tomllib

from agent_hook import DATA_DIR, DEFAULT_AW_URL, atomic_write, aw_request, bucket_path, loopback_url


HOOK_SCRIPT = Path(__file__).resolve().with_name("agent_hook.py")
HOOK_EVENTS = {
    "claude": ("SessionStart", "UserPromptSubmit", "PermissionRequest", "Notification", "Stop", "StopFailure"),
    "codex": ("SessionStart", "UserPromptSubmit", "PermissionRequest", "Stop", "Interrupt"),
}
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WINDOW_TABLE = "aw-watcher-window"


def hook_paths(args):
    return {
        "claude": args.claude_settings or Path.home() / ".claude/settings.json",
        "codex": args.codex_hooks or Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")) / "hooks.json",
    }


def read_settings(path):
    try:
        content = path.read_bytes()
        settings = json.loads(content.decode("utf-8-sig"))
    except FileNotFoundError:
        return None, {}
    except (ValueError, UnicodeError):
        raise ValueError(f"Invalid hook configuration in {path}") from None
    if not isinstance(settings, dict) or not isinstance(settings.get("hooks", {}), dict):
        raise ValueError(f"Expected a hooks object in {path}")
    return content, settings


def is_our_hook(handler):
    if not isinstance(handler, dict) or not isinstance(handler.get("command"), str):
        return False
    script = HOOK_SCRIPT.as_posix()
    if os.name == "nt":
        script = f'"{script}"'
    else:
        script = shlex.quote(script)
    pattern = rf"\s-B -X utf8 {re.escape(script)} --agent (?:claude|codex)$"
    return re.search(pattern, handler["command"], re.IGNORECASE if os.name == "nt" else 0) is not None


def hook_lists(groups):
    if isinstance(groups, list):
        for group in groups:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                yield group, group["hooks"]


def hook_registration(path, agent):
    try:
        _, settings = read_settings(path)
    except (OSError, ValueError):
        return {"path": str(path), "registered": None, "events": [], "error": "Cannot read hook configuration"}
    hooks = settings.get("hooks", {})
    events = [event for event, groups in hooks.items()
              if any(is_our_hook(handler) for _, handlers in hook_lists(groups) for handler in handlers)]
    return {"path": str(path), "registered": all(event in events for event in HOOK_EVENTS[agent]), "events": events}


def json_bytes(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def apply_hook_change(hooks, agent, python_exe, install):
    if install:
        executable = python_exe.resolve().as_posix() if python_exe else ("python" if os.name == "nt" else "python3")
        script = HOOK_SCRIPT.as_posix()
        if os.name == "nt":
            if any(char in script + executable for char in '%$!\x60"'):
                raise ValueError("The hook script or Python path contains shell expansion characters")
            python = f'"{executable}"' if python_exe else executable
            command = f'{python} -B -X utf8 "{script}" --agent {agent}'
        else:
            command = f'{shlex.quote(executable)} -B -X utf8 {shlex.quote(script)} --agent {agent}'
        for event in HOOK_EVENTS[agent]:
            groups = hooks.setdefault(event, [])
            if not isinstance(groups, list):
                raise ValueError(f"Expected a hook list for {agent} {event}")
            matches = [handler for _, handlers in hook_lists(groups) for handler in handlers if is_our_hook(handler)]
            if matches:
                for handler in matches:
                    handler.update(type="command", command=command, timeout=3)
            else:
                groups.append({"hooks": [{"type": "command", "command": command, "timeout": 3}]})
        return

    for event, groups in list(hooks.items()):
        for group, handlers in list(hook_lists(groups)):
            remaining = [handler for handler in handlers if not is_our_hook(handler)]
            if len(remaining) == len(handlers):
                continue
            if remaining or set(group) - {"hooks", "matcher"}:
                group["hooks"] = remaining
            else:
                groups.remove(group)
                if not groups:
                    del hooks[event]


def manage_hooks(args):
    install = args.operation == "install-hooks"
    paths = {agent: path.resolve() for agent, path in hook_paths(args).items()}
    if paths["claude"] == paths["codex"]:
        raise ValueError("Claude and Codex must use different configuration files")
    changes = []
    for agent, path in paths.items():
        content, settings = read_settings(path)
        old_hooks = settings.get("hooks", {})
        hooks = deepcopy(old_hooks)
        apply_hook_change(hooks, agent, args.python_exe, install)
        if hooks == old_hooks:
            continue
        settings["hooks"] = hooks
        # Keep unrelated settings, including credentials, out of the backup.
        backup = json_bytes({"hooks": old_hooks})
        changes.append((path, backup if content is not None else None, json_bytes(settings)))

    for path, backup, _ in changes:
        if backup is not None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            backup_path = DATA_DIR / "backups" / f"{path.name}.{stamp}.bak"
            atomic_write(backup_path, backup)
    for path, _, updated in changes:
        atomic_write(path, updated)
    print(f"Updated {len(changes)} hook configuration file(s).")


def aw_executable():
    for env, relative in (
        ("LOCALAPPDATA", "Programs/ActivityWatch/aw-qt.exe"),
        ("ProgramFiles", "ActivityWatch/aw-qt.exe"),
        ("ProgramFiles(x86)", "ActivityWatch/aw-qt.exe"),
    ):
        parent = os.environ.get(env)
        if parent:
            candidate = Path(parent) / relative
            if candidate.is_file():
                return candidate
    return None


def window_config_path():
    relative = Path("aw-watcher-window/aw-watcher-window.toml")
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")) / "activitywatch"
        legacy = root / relative
        path = root / "activitywatch" / relative
        return legacy if not path.exists() and legacy.is_file() else path
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/activitywatch" / relative
    root = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return root / "activitywatch" / relative


def update_poll_time(path, poll_time):
    original = path.read_text(encoding="utf-8") if path.is_file() else ""
    expected = tomllib.loads(original)
    section = expected.setdefault(WINDOW_TABLE, {})
    if not isinstance(section, dict):
        raise ValueError("Expected an aw-watcher-window table")
    old_poll_time = section.get("poll_time")
    if type(old_poll_time) in (int, float) and old_poll_time == poll_time:
        return False
    section["poll_time"] = poll_time
    value = str(poll_time).removesuffix(".0")
    # Match the window watcher's authored table and leave other TOML text intact.
    table = re.search(r'''(?m)^[ \t]*\[[ \t]*(?:aw-watcher-window|"aw-watcher-window"|'aw-watcher-window')[ \t]*\][ \t]*(?:#.*)?$''', original)
    if table:
        tail = original[table.end():]
        next_table = re.search(r"(?m)^[ \t]*\[", tail)
        end = table.end() + (next_table.start() if next_table else len(tail))
        body = original[table.end():end]
        setting = r'''(?m)^([ \t]*(?:poll_time|"poll_time"|'poll_time')[ \t]*=[ \t]*)[^#\n]*?(?=[ \t]*(?:#|$))'''
        body, count = re.subn(setting, lambda match: match[1] + value, body, count=1)
        if not count:
            body = "\npoll_time = " + value + (body or "\n")
        updated = original[:table.end()] + body + original[end:]
    else:
        separator = "\n\n" if original.rstrip("\n") else ""
        updated = original.rstrip("\n") + separator + f"[{WINDOW_TABLE}]\npoll_time = {value}\n"
    # Reject unusual TOML syntax if the proposed edit affects any other value.
    parsed = tomllib.loads(updated)
    if parsed != expected or type(parsed[WINDOW_TABLE]["poll_time"]) not in (int, float):
        raise ValueError("Could not update poll_time without changing other TOML settings")
    atomic_write(path, updated.encode("utf-8"))
    return True


def startup_status():
    command = None
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                command = winreg.QueryValueEx(key, "ActivityWatch")[0]
        except FileNotFoundError:
            pass
    appdata = os.environ.get("APPDATA")
    shortcuts = []
    if appdata:
        startup = Path(appdata) / "Microsoft/Windows/Start Menu/Programs/Startup"
        shortcuts = sorted(str(path) for path in startup.glob("*.lnk")
                           if re.sub(r"[^a-z]", "", path.stem.lower()) in {"activitywatch", "awqt"})
    return {"enabled": bool(command or shortcuts), "registry_command": command, "startup_shortcuts": shortcuts}


def configure_autostart(executable, enabled):
    if os.name != "nt":
        return
    import winreg

    if enabled:
        if startup_status()["startup_shortcuts"]:
            return
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.SetValueEx(key, "ActivityWatch", 0, winreg.REG_SZ, f'"{executable}"')
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, access=winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "ActivityWatch")
        except FileNotFoundError:
            pass


def launch_detached_aw(executable):
    subprocess.Popen(
        [str(executable)],
        cwd=executable.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=(subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0,
    )


def get_aw(path, timeout=0.6):
    try:
        return aw_request(loopback_url(os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL), path, timeout)
    except (OSError, ValueError):
        return None


def status(args):
    executable = aw_executable()
    config_path = args.config_path or window_config_path()
    poll_time = None
    config_error = None
    try:
        with config_path.open("rb") as stream:
            poll_time = tomllib.load(stream).get(WINDOW_TABLE, {}).get("poll_time")
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError):
        config_error = "Cannot read window watcher configuration"
    info = get_aw("info")
    buckets = get_aw("buckets/")
    counts = {}
    web_buckets = []
    if isinstance(buckets, dict):
        for bucket_id in sorted(buckets):
            meta = buckets.get(bucket_id)
            btype = meta.get("type") if isinstance(meta, dict) else None
            lower_id = bucket_id.casefold()
            if (lower_id == "aw-watcher-web" or lower_id.startswith(("aw-watcher-web-", "aw-watcher-web_"))
                    or str(btype or "").casefold() == "web.tab.current"):
                web_buckets.append(bucket_id)
            count = get_aw(bucket_path(bucket_id) + "/events/count")
            counts[bucket_id] = count if type(count) is int else None
    spool = DATA_DIR / "spool.jsonl"
    try:
        with spool.open("rb") as stream:
            pending = sum(bool(line.strip()) for line in stream)
    except FileNotFoundError:
        pending = 0
    result = {
        "aw_qt_path": str(executable) if executable else None,
        "window_config_path": str(config_path),
        "poll_time": poll_time,
        "config_error": config_error,
        "autostart": startup_status(),
        "api": {
            "healthy": isinstance(info, dict) and isinstance(buckets, dict),
            "info": info,
            "buckets": counts,
            "web_watcher_buckets": web_buckets,
        },
        "hooks": {agent: hook_registration(path, agent) for agent, path in hook_paths(args).items()},
        "pending_spool_events": pending,
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    print(f"ActivityWatch executable: {result['aw_qt_path'] or 'not found'}")
    print(f"Window watcher config: {config_path} (poll_time: {poll_time})")
    if config_error:
        print(config_error)
    startup = result["autostart"]
    print(f"Autostart: {startup['enabled']} (Run: {startup['registry_command']}; shortcuts: {startup['startup_shortcuts']})")
    print(f"ActivityWatch API healthy: {result['api']['healthy']}")
    for bucket_id, count in counts.items():
        print(f"  {bucket_id}: {count if count is not None else 'count unavailable'}")
    print(f"Web watcher buckets: {', '.join(web_buckets) if web_buckets else 'not detected (install aw-watcher-web extension)'}")
    for agent, registration in result["hooks"].items():
        print(f"{agent} hooks registered: {registration['registered']} ({registration['path']})")
    print(f"Pending spool events: {pending}")


def wait_for_watcher():
    deadline = monotonic() + 12
    started = datetime.now(timezone.utc) - timedelta(seconds=3)
    bucket_id = "aw-watcher-window_" + socket.gethostname()
    while (remaining := deadline - monotonic()) > 0:
        buckets = get_aw("buckets/", min(0.6, remaining))
        remaining = deadline - monotonic()
        if isinstance(buckets, dict) and bucket_id in buckets and remaining > 0:
            events = get_aw(bucket_path(bucket_id) + "/events?limit=1", min(0.6, remaining))
            if events:
                try:
                    event = events[0]
                    last_seen = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
                    last_seen += timedelta(seconds=event["duration"])
                    if last_seen >= started:
                        return True
                except (KeyError, TypeError, ValueError, OverflowError):
                    pass
        sleep(min(0.25, max(0, deadline - monotonic())))
    return False


def configure_aw(args):
    executable = aw_executable()
    running = isinstance(get_aw("info"), dict) if args.start else False
    if os.name != "nt" and (args.autostart is not None or (args.start and not running)):
        raise ValueError("Start ActivityWatch manually on this platform")
    if (args.autostart or (args.start and not running)) and executable is None:
        raise ValueError("aw-qt.exe not found in the ActivityWatch installation directories")
    path = args.config_path or window_config_path()
    changed = update_poll_time(path, args.poll_time)
    if args.autostart is not None:
        configure_autostart(executable, args.autostart)
    print(f"Configured poll_time={args.poll_time:g} in {path}.")
    if args.autostart is False and startup_status()["startup_shortcuts"]:
        print("A separate ActivityWatch Startup shortcut is still present.")
    if args.start:
        if not running:
            launch_detached_aw(executable)
        elif changed:
            print("Restart ActivityWatch to apply the new poll_time to the running watcher.")
        if not wait_for_watcher():
            raise ValueError("ActivityWatch did not report a recent window event within 12 seconds")
        print("ActivityWatch API and window watcher are live.")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    status_parser = commands.add_parser("status")
    status_parser.add_argument("--json", action="store_true")
    status_parser.add_argument("--config-path", type=Path)
    config_parser = commands.add_parser("configure-aw")
    config_parser.add_argument("--config-path", type=Path)
    config_parser.add_argument("--poll-time", type=float, default=1)
    config_parser.add_argument("--autostart", action=argparse.BooleanOptionalAction)
    config_parser.add_argument("--start", action="store_true")
    for command in (status_parser, commands.add_parser("install-hooks"), commands.add_parser("uninstall-hooks")):
        command.add_argument("--claude-settings", type=Path)
        command.add_argument("--codex-hooks", type=Path)
        if command is not status_parser:
            command.add_argument("--python-exe", type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "status":
            status(args)
        elif args.operation == "configure-aw":
            if not math.isfinite(args.poll_time) or args.poll_time <= 0:
                raise ValueError("poll_time must be a finite positive number")
            configure_aw(args)
        else:
            manage_hooks(args)
    except (OSError, ValueError) as error:
        print(f"ActivityWatch setup: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
