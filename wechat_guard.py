"""Opt-in Windows foreground guard with active confirmation, backoff, deep-focus lock and Agent return nudge."""

import argparse
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path, PureWindowsPath
import sqlite3
import sys
import tempfile
import time


DEFAULT_DATA_DIR = Path(os.environ.get("AW_FOCUS_DATA_DIR") or (Path.home() / ".aw-agent-focus"))
MUTEX_NAME = r"Local\AW_AgentFocus_Guard_Singleton"
STOP_NAME = r"Local\AW_AgentFocus_Guard_Stop"
DEFAULT_APPS = "weixin.exe,wechat.exe,wechatappex.exe,telegram.exe,discord.exe"
DEFAULT_DEBOUNCE_SECONDS = 4.0
DEFAULT_GRACE_SECONDS = 90.0
DEFAULT_WORK_CHAT_SECONDS = 900.0
DEFAULT_WORK_CHAT_IDLE_SECONDS = 300.0
DEFAULT_CONFIRM_SECONDS = 8.0
BACKOFF_STEPS = (0.0, 1.5, 3.5, 5.5)

MIN_GUARD_WIDTH = 280
MIN_GUARD_HEIGHT = 220
OVERLAY_INSET = 2
SHELL_CHROME_CLASSES = frozenset({
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "NotifyIconOverflowWindow",
    "MultitaskingViewFrame",
    "XamlExplorerHostIslandWindow",
    "TopLevelWindowForOverflowXamlIsland",
})
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
GWL_EXSTYLE = -20
GWLP_WNDPROC = -4
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WM_SYSCOMMAND = 0x0112
SC_MINIMIZE = 0xF020
SW_MINIMIZE = 6
SWP_NOACTIVATE = 0x0010
RDW_ALLOWED_REFRESH = 0x0085
VK_ESCAPE = 0x1B
VK_SHIFT = 0x10
VK_F9 = 0x78
VK_F10 = 0x79


def resolve_data_dir(explicit=None):
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("AW_FOCUS_DATA_DIR")
    return Path(env).expanduser().resolve() if env else DEFAULT_DATA_DIR


def app_key(value):
    return PureWindowsPath(str(value or "")).name.casefold().removesuffix(".exe")


def parse_apps(value):
    if isinstance(value, (set, frozenset)):
        return frozenset(app_key(item) for item in value if str(item).strip())
    return frozenset(app_key(part.strip()) for part in str(value or "").split(",") if part.strip())


def atomic_write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def focus_lock_path(data_dir=None):
    return resolve_data_dir(data_dir) / "focus_lock.json"


def read_focus_lock(data_dir=None, now_epoch=None):
    now_epoch = time.time() if now_epoch is None else float(now_epoch)
    path = focus_lock_path(data_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, ValueError):
        return {"active": False, "until": 0.0, "remaining_seconds": 0.0, "duration_minutes": 0}
    if not isinstance(payload, dict):
        return {"active": False, "until": 0.0, "remaining_seconds": 0.0, "duration_minutes": 0}
    try:
        until = float(payload.get("until") or 0.0)
        duration_minutes = int(payload.get("duration_minutes") or 0)
    except (TypeError, ValueError):
        return {"active": False, "until": 0.0, "remaining_seconds": 0.0, "duration_minutes": 0}
    remaining = max(0.0, until - now_epoch)
    return {
        "active": remaining > 0.5,
        "until": until if remaining > 0.5 else 0.0,
        "remaining_seconds": round(remaining, 1) if remaining > 0.5 else 0.0,
        "duration_minutes": duration_minutes if remaining > 0.5 else 0,
        "note": str(payload.get("note") or "深水区专注锁")[:80],
    }


def write_focus_lock(minutes, data_dir=None, note="深水区专注锁", now_epoch=None):
    now_epoch = time.time() if now_epoch is None else float(now_epoch)
    path = focus_lock_path(data_dir)
    if minutes <= 0:
        path.unlink(missing_ok=True)
        return {"active": False, "until": 0.0, "remaining_seconds": 0.0, "duration_minutes": 0}
    clamped = min(240, max(1, int(round(minutes))))
    until = round(now_epoch + clamped * 60.0, 1)
    atomic_write_json(path, {
        "started_at": round(now_epoch, 1),
        "until": until,
        "duration_minutes": clamped,
        "note": str(note or "深水区专注锁").strip()[:80] or "深水区专注锁",
    })
    return read_focus_lock(data_dir, now_epoch=now_epoch)


def is_guardable_wechat_rect(left, top, right, bottom):
    """Skip tiny tray menus / hover previews (<280x220) that can wedge popup grab."""
    return (right - left) >= MIN_GUARD_WIDTH and (bottom - top) >= MIN_GUARD_HEIGHT


def inset_overlay_bounds(left, top, right, bottom, inset=OVERLAY_INSET):
    """Inset overlay slightly so Windows DWM never marks GPU child surfaces 100% occluded."""
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        return None
    pad_x = inset if width > inset * 2 + 16 else 0
    pad_y = inset if height > inset * 2 + 16 else 0
    return left + pad_x, top + pad_y, width - pad_x * 2, height - pad_y * 2


def dismiss_target_window(user32, target_hwnd, prev_hwnd, is_target_fn, schedule_after=None):
    """Minimize guarded app asynchronously and bounce focus back to previous work window."""
    if target_hwnd and user32.IsWindow(target_hwnd) and is_target_fn(target_hwnd):
        user32.PostMessageW(target_hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
        if schedule_after is not None:
            def _fallback():
                if (user32.IsWindow(target_hwnd) and user32.IsWindowVisible(target_hwnd)
                        and not user32.IsIconic(target_hwnd)):
                    user32.ShowWindowAsync(target_hwnd, SW_MINIMIZE)
            schedule_after(80, _fallback)
    if (prev_hwnd and user32.IsWindow(prev_hwnd) and user32.IsWindowVisible(prev_hwnd)
            and not user32.IsIconic(prev_hwnd)):
        user32.SetForegroundWindow(prev_hwnd)


def refresh_allowed_window(user32, target_hwnd, is_target_fn, is_own_or_empty_fg_fn):
    if not (target_hwnd and user32.IsWindow(target_hwnd) and user32.IsWindowVisible(target_hwnd)
            and not user32.IsIconic(target_hwnd) and is_target_fn(target_hwnd)):
        return
    fg = user32.GetForegroundWindow()
    if is_own_or_empty_fg_fn(fg):
        user32.SetForegroundWindow(target_hwnd)
    user32.RedrawWindow(target_hwnd, None, None, RDW_ALLOWED_REFRESH)


@dataclass(frozen=True)
class Friction:
    seconds: float
    switches: int
    distraction_opens: int
    circuit_breaker: bool
    backoff_level: int = 0
    hard_locked: bool = False
    lock_remaining_seconds: float = 0.0

    @property
    def message(self):
        if self.hard_locked:
            mins = int(self.lock_remaining_seconds // 60)
            secs = int(self.lock_remaining_seconds % 60)
            return f"🔒 深水区硬锁进行中（剩余 {mins:02d}:{secs:02d}）· 自动退回专注窗口"
        if self.circuit_breaker:
            return (f"⚠ 过去 10 分钟切换 {self.switches} 次、点开干扰 {self.distraction_opens} 次"
                    f" · 冷却 {self.seconds:g} 秒后确认")
        suffix = f"（连续放行退避 #{self.backoff_level + 1}）" if self.backoff_level > 0 else ""
        return f"切屏微摩擦{suffix} · 冷却 {self.seconds:g} 秒后选择放行方式"


class FrictionPolicy:
    def __init__(self, grace_seconds=DEFAULT_GRACE_SECONDS, debounce_seconds=DEFAULT_DEBOUNCE_SECONDS,
                 thrash_switches=40, thrash_opens=5, window_seconds=600, apps=None, backoff=False,
                 work_chat_seconds=DEFAULT_WORK_CHAT_SECONDS,
                 work_chat_idle_seconds=DEFAULT_WORK_CHAT_IDLE_SECONDS):
        self.apps = parse_apps(DEFAULT_APPS) if apps is None else parse_apps(apps)
        self.grace_seconds = grace_seconds
        self.debounce_seconds = debounce_seconds
        self.thrash_switches = thrash_switches
        self.thrash_opens = thrash_opens
        self.window_seconds = window_seconds
        self.backoff = backoff
        self.work_chat_seconds = work_chat_seconds
        self.work_chat_idle_seconds = work_chat_idle_seconds
        self.previous_app = None
        self.switches = deque()
        self.distraction_opens = deque()
        self.allowed_history = deque()
        self.outcomes = deque()
        self.unlocked = False
        self.grace_until = float("-inf")
        self.work_chat_until = float("-inf")
        self.work_chat_idle_until = float("-inf")

    def _expire(self, now):
        for history in (self.switches, self.distraction_opens, self.allowed_history, self.outcomes):
            while history and history[0][0] < now - self.window_seconds:
                history.popleft()
        if now >= self.work_chat_until or now >= self.work_chat_idle_until:
            self.work_chat_until = float("-inf")
            self.work_chat_idle_until = float("-inf")

    def is_work_chat_active(self, now):
        self._expire(now)
        return now < self.work_chat_until and now < self.work_chat_idle_until

    def is_in_grace(self, now):
        self._expire(now)
        return (self.unlocked and now < self.grace_until) or self.is_work_chat_active(now)

    def current_delay(self, circuit):
        level = min(len(self.allowed_history), len(BACKOFF_STEPS) - 1) if self.backoff else 0
        delay = round(self.debounce_seconds + (BACKOFF_STEPS[level] if self.backoff else 0.0), 1)
        if circuit and self.backoff:
            delay = max(delay, 8.0)
        return delay, level

    def observe(self, app, now, lock_remaining=0.0):
        """Consume a foreground observation at monotonic time and return an overlay decision."""
        self._expire(now)
        current = app_key(app)
        if lock_remaining > 0.5:
            self.unlocked = False
            self.grace_until = float("-inf")
            self.work_chat_until = float("-inf")
            self.work_chat_idle_until = float("-inf")
        if current in self.apps and lock_remaining <= 0.5:
            if self.is_work_chat_active(now):
                # Inside target app during 15m work-chat pass: keep idle timer suspended until leaving.
                self.work_chat_idle_until = self.work_chat_until
            if self.previous_app in self.apps and self.unlocked:
                self.grace_until = now + self.grace_seconds
        if current == self.previous_app:
            return None
        previous = self.previous_app
        self.previous_app = current
        if previous in self.apps and current not in self.apps:
            if self.unlocked:
                self.grace_until = now + self.grace_seconds
            if self.is_work_chat_active(now):
                # Start 5-minute continuous-work auto-close timer upon leaving target app.
                self.work_chat_idle_until = min(self.work_chat_until, now + self.work_chat_idle_seconds)
        if previous is not None:
            self.switches.append((now,))
        if current not in self.apps or previous in self.apps:
            return None
        if lock_remaining > 0.5:
            self.distraction_opens.append((now,))
            return Friction(
                2.2, len(self.switches), len(self.distraction_opens), False,
                backoff_level=0, hard_locked=True, lock_remaining_seconds=lock_remaining,
            )
        if self.is_work_chat_active(now):
            self.work_chat_idle_until = self.work_chat_until
            return None
        if self.unlocked and now < self.grace_until:
            self.grace_until = now + self.grace_seconds
            return None
        self.unlocked = False
        self.grace_until = float("-inf")
        self.distraction_opens.append((now,))
        switches, opens = len(self.switches), len(self.distraction_opens)
        circuit = switches >= self.thrash_switches and opens >= self.thrash_opens
        delay, level = self.current_delay(circuit)
        return Friction(delay, switches, opens, circuit, backoff_level=level)

    def resolve(self, outcome, now):
        self._expire(now)
        self.outcomes.append((now, outcome))
        if outcome == "allowed_work_chat":
            self.unlocked = True
            self.grace_until = now + self.grace_seconds
            self.work_chat_until = now + self.work_chat_seconds
            self.work_chat_idle_until = self.work_chat_until
        elif outcome == "allowed":
            self.unlocked = True
            self.grace_until = now + self.grace_seconds
            self.allowed_history.append((now,))
        else:
            self.unlocked = False
            self.grace_until = float("-inf")
            if self.allowed_history:
                self.allowed_history.pop()


def clean_t3_provider(raw_provider):
    base = str(raw_provider or "").strip().split("_", 1)[0].casefold()
    mapping = {
        "antigravity": "T3 Code",
        "claude": "T3 Code",
        "claudeagent": "T3 Code",
        "codex": "T3 Code",
        "cursor": "T3 Code",
        "grok": "T3 Code",
        "opencode": "T3 Code",
        "pi": "T3 Code",
    }
    return mapping.get(base, "T3 Code")


class AgentIdleMonitor:
    """Detect completed or blocked T3 Code / CLI Agent turns while user lingers in a distraction app."""

    def __init__(self, t3_db_path=None):
        env_db = os.environ.get("AW_FOCUS_T3_DB")
        default_db = Path.home() / ".t3/userdata/statev2.sqlite"
        self.db_path = Path(env_db).expanduser() if env_db else (t3_db_path or default_db)
        self.notified_ids = set()
        self.last_poll = 0.0
        self.last_mtime = -1.0
        self.cached_candidates = []

    def _db_mtime(self):
        best = -1.0
        for suffix in ("", "-wal"):
            candidate = Path(str(self.db_path) + suffix)
            try:
                best = max(best, candidate.stat().st_mtime)
            except OSError:
                continue
        return best

    def poll_ready_event(self, distraction_entered_epoch, now_epoch=None):
        now_epoch = time.time() if now_epoch is None else float(now_epoch)
        if now_epoch - distraction_entered_epoch < 18.0:
            return None
        if now_epoch - self.last_poll < 3.0:
            return None
        self.last_poll = now_epoch
        if not self.db_path.is_file():
            return None
        mtime = self._db_mtime()
        if mtime != self.last_mtime:
            self.last_mtime = mtime
            self.cached_candidates = self._query_recent(now_epoch)
        for item in self.cached_candidates:
            uid = item["id"]
            if uid in self.notified_ids:
                continue
            if item["kind"] == "blocked" or item["at"] >= distraction_entered_epoch - 12.0:
                self.notified_ids.add(uid)
                if len(self.notified_ids) > 512:
                    self.notified_ids = set(list(self.notified_ids)[-256:])
                return item
        return None

    def _query_recent(self, now_epoch):
        cutoff_iso = datetime.fromtimestamp(now_epoch - 180.0, timezone.utc).isoformat().replace("+00:00", "Z")
        items = []
        try:
            uri = self.db_path.resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.6)) as conn:
                for req_id, kind, created_at, proj_title, ws_root in conn.execute(
                    """
                    SELECT r.runtime_request_id, r.kind, r.created_at, p.title, p.workspace_root
                    FROM orchestration_v2_projection_runtime_requests r
                    LEFT JOIN orchestration_v2_projection_threads t ON t.thread_id = r.thread_id
                    LEFT JOIN projection_projects p ON p.project_id = t.project_id
                    WHERE r.status = 'pending'
                    ORDER BY r.created_at DESC LIMIT 3
                    """
                ):
                    at = _iso_epoch(created_at)
                    if at and now_epoch - at <= 1800:
                        project = Path(ws_root).name if ws_root else (proj_title or "当前任务")
                        items.append({
                            "id": f"req:{req_id}",
                            "kind": "blocked",
                            "at": at,
                            "host": "T3 Code",
                            "project": str(project)[:36],
                            "label": "等待你的确认/输入",
                        })
                for run_id, provider, status, completed_at, proj_title, ws_root in conn.execute(
                    """
                    SELECT r.run_id, r.provider, r.status, r.completed_at, p.title, p.workspace_root
                    FROM orchestration_v2_projection_runs r
                    LEFT JOIN orchestration_v2_projection_threads t ON t.thread_id = r.thread_id
                    LEFT JOIN projection_projects p ON p.project_id = t.project_id
                    WHERE r.completed_at IS NOT NULL AND r.completed_at >= ?
                    ORDER BY r.completed_at DESC LIMIT 5
                    """,
                    (cutoff_iso,),
                ):
                    at = _iso_epoch(completed_at)
                    if at and 0 <= now_epoch - at <= 150:
                        project = Path(ws_root).name if ws_root else (proj_title or "当前任务")
                        items.append({
                            "id": f"run:{run_id}",
                            "kind": "completed",
                            "at": at,
                            "host": clean_t3_provider(provider),
                            "project": str(project)[:36],
                            "label": "回合已执行完毕" if status == "completed" else f"回合已结束 ({status})",
                        })
        except (OSError, sqlite3.Error, ValueError):
            return []
        return items


def _iso_epoch(value):
    if not value or not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def win32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    lresult = ctypes.c_ssize_t
    hook_callback = ctypes.WINFUNCTYPE(
        None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
        wintypes.LONG, wintypes.DWORD, wintypes.DWORD,
    )
    wndproc_callback = ctypes.WINFUNCTYPE(
        lresult, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    )

    def bind(dll, name, result, *args):
        function = getattr(dll, name)
        function.restype = result
        function.argtypes = args
        return function

    hwnd, dword, handle = wintypes.HWND, wintypes.DWORD, wintypes.HANDLE
    bind(user32, "SetWinEventHook", handle, dword, dword, wintypes.HMODULE, hook_callback, dword, dword, dword)
    bind(user32, "UnhookWinEvent", wintypes.BOOL, handle)
    bind(user32, "GetForegroundWindow", hwnd)
    bind(user32, "SetForegroundWindow", wintypes.BOOL, hwnd)
    bind(user32, "GetWindowThreadProcessId", dword, hwnd, ctypes.POINTER(dword))
    bind(user32, "GetWindowRect", wintypes.BOOL, hwnd, ctypes.POINTER(wintypes.RECT))
    bind(user32, "GetAncestor", hwnd, hwnd, wintypes.UINT)
    bind(user32, "GetClassNameW", ctypes.c_int, hwnd, wintypes.LPWSTR, ctypes.c_int)
    bind(user32, "IsWindow", wintypes.BOOL, hwnd)
    bind(user32, "IsWindowVisible", wintypes.BOOL, hwnd)
    bind(user32, "IsIconic", wintypes.BOOL, hwnd)
    bind(user32, "ShowWindow", wintypes.BOOL, hwnd, ctypes.c_int)
    bind(user32, "ShowWindowAsync", wintypes.BOOL, hwnd, ctypes.c_int)
    bind(user32, "PostMessageW", wintypes.BOOL, hwnd, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    bind(user32, "RedrawWindow", wintypes.BOOL, hwnd, wintypes.LPVOID, handle, wintypes.UINT)
    bind(user32, "GetWindowLongW", dword, hwnd, ctypes.c_int)
    bind(user32, "SetWindowLongW", dword, hwnd, ctypes.c_int, dword)
    set_long_ptr = "SetWindowLongPtrW" if hasattr(user32, "SetWindowLongPtrW") else "SetWindowLongW"
    bind(user32, set_long_ptr, ctypes.c_void_p, hwnd, ctypes.c_int, ctypes.c_void_p)
    user32._set_window_long_ptr = getattr(user32, set_long_ptr)
    bind(user32, "CallWindowProcW", lresult, ctypes.c_void_p, hwnd, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    bind(user32, "SetWindowPos", wintypes.BOOL, hwnd, hwnd, ctypes.c_int, ctypes.c_int,
         ctypes.c_int, ctypes.c_int, wintypes.UINT)
    bind(user32, "GetAsyncKeyState", ctypes.c_short, ctypes.c_int)
    bind(kernel32, "OpenProcess", handle, dword, wintypes.BOOL, dword)
    bind(kernel32, "QueryFullProcessImageNameW", wintypes.BOOL, handle, dword, wintypes.LPWSTR,
         ctypes.POINTER(dword))
    bind(kernel32, "CloseHandle", wintypes.BOOL, handle)
    try:
        bind(user32, "SetProcessDpiAwarenessContext", wintypes.BOOL, handle)(handle(-4))
    except AttributeError:
        bind(user32, "SetProcessDPIAware", wintypes.BOOL)()
    return user32, kernel32, hook_callback, wndproc_callback


def append_guard_log(log_path, entry):
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as error:
        if sys.stderr is not None:
            print(f"无法写入切屏防抖日志：{error}", file=sys.stderr)


def run_windows(args, stop_event=None):
    import ctypes
    from ctypes import wintypes
    import tkinter as tk

    data_dir = resolve_data_dir(args.data_dir)
    log_path = data_dir / "guard_events.jsonl"
    require_confirm = not args.auto_allow
    user32, kernel32, hook_callback, wndproc_callback = win32()
    policy = FrictionPolicy(
        args.grace_seconds, args.debounce_seconds, args.thrash_switches,
        args.thrash_opens, apps=args.apps, backoff=args.backoff,
        work_chat_seconds=args.work_chat_seconds,
        work_chat_idle_seconds=args.work_chat_idle_seconds,
    )
    idle_monitor = AgentIdleMonitor()
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise OSError(str(error)) from error
    root.withdraw()

    overlay = None
    overlay_wrapper = None
    overlay_orig_wndproc = None
    overlay_wndproc_ref = None
    overlay_last_bounds = None
    countdown_timer = None
    pending_guard_timer = None
    nudge_toast = None
    nudge_timer = None
    target_hwnd = None
    last_work_hwnd = None
    distraction_entered_epoch = None
    foreground_events = deque()
    hwnd_topmost = wintypes.HWND(-1)

    def window_pid(hwnd):
        if not hwnd:
            return 0
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def process(hwnd):
        pid = window_pid(hwnd)
        if not pid or pid == os.getpid():
            return None
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return None
        try:
            image = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(image))
            if kernel32.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
                return app_key(image.value)
            return None
        finally:
            kernel32.CloseHandle(handle)

    def window_class(hwnd):
        if not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(256)
        return buf.value if user32.GetClassNameW(hwnd, buf, len(buf)) else ""

    def cancel_pending_guard():
        nonlocal pending_guard_timer
        if pending_guard_timer is not None:
            root.after_cancel(pending_guard_timer)
            pending_guard_timer = None

    def close_nudge():
        nonlocal nudge_toast, nudge_timer
        if nudge_timer is not None:
            root.after_cancel(nudge_timer)
            nudge_timer = None
        if nudge_toast is not None:
            try:
                nudge_toast.withdraw()
                nudge_toast.destroy()
            except tk.TclError:
                pass
            nudge_toast = None

    def close_overlay():
        nonlocal overlay, overlay_wrapper, overlay_orig_wndproc, overlay_wndproc_ref
        nonlocal overlay_last_bounds, target_hwnd, countdown_timer
        if overlay is not None:
            if countdown_timer is not None:
                overlay.after_cancel(countdown_timer)
                countdown_timer = None
            if overlay_wrapper and overlay_orig_wndproc and user32.IsWindow(overlay_wrapper):
                user32._set_window_long_ptr(overlay_wrapper, GWLP_WNDPROC, overlay_orig_wndproc)
            try:
                overlay.withdraw()
                overlay.destroy()
            except tk.TclError:
                pass
            overlay = None
            overlay_wrapper = None
            overlay_orig_wndproc = None
            overlay_wndproc_ref = None
            overlay_last_bounds = None
            target_hwnd = None

    def configure_noactivate(wrapper, store_overlay=True):
        nonlocal overlay_wrapper, overlay_orig_wndproc, overlay_wndproc_ref
        exstyle = user32.GetWindowLongW(wrapper, GWL_EXSTYLE)
        user32.SetWindowLongW(wrapper, GWL_EXSTYLE, exstyle | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        if args.test_overlay or not store_overlay:
            return
        orig_proc = None

        @wndproc_callback
        def noactivate_proc(hwnd, msg, wparam, lparam):
            if msg == WM_MOUSEACTIVATE:
                # MA_NOACTIVATE avoids focus-steal loops while allowing Tkinter button clicks.
                return MA_NOACTIVATE
            return user32.CallWindowProcW(orig_proc, hwnd, msg, wparam, lparam)

        orig_proc = user32._set_window_long_ptr(
            wrapper, GWLP_WNDPROC, ctypes.cast(noactivate_proc, ctypes.c_void_p),
        )
        overlay_wrapper = wrapper
        overlay_orig_wndproc = orig_proc
        overlay_wndproc_ref = noactivate_proc

    def position(widget, hwnd, rect=None, first_show=False):
        nonlocal overlay_last_bounds
        if rect is None:
            if not hwnd or not user32.IsWindow(hwnd) or user32.IsIconic(hwnd):
                return False
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False
        inset = OVERLAY_INSET if hwnd else 0
        bounds = inset_overlay_bounds(rect.left, rect.top, rect.right, rect.bottom, inset=inset)
        if bounds is None:
            return False
        left, top, width, height = bounds
        if not first_show and overlay_last_bounds == bounds:
            return True
        widget.update_idletasks()
        wrapper = user32.GetAncestor(widget.winfo_id(), 2) or widget.winfo_id()
        if first_show:
            configure_noactivate(wrapper, store_overlay=True)
            widget.deiconify()
            widget.update_idletasks()
        placed = bool(user32.SetWindowPos(wrapper, hwnd_topmost, left, top, width, height, SWP_NOACTIVATE))
        if placed:
            overlay_last_bounds = bounds
            if first_show:
                widget.attributes("-alpha", 0.94)
        return placed

    def show_nudge_toast(item):
        nonlocal nudge_toast, nudge_timer
        close_nudge()
        toast = nudge_toast = tk.Toplevel(root)
        toast.withdraw()
        toast.overrideredirect(True)
        toast.attributes("-topmost", True)
        toast.configure(background="#102329", highlightthickness=1, highlightbackground="#2dd4bf")
        frame = tk.Frame(toast, background="#102329", padx=14, pady=10)
        frame.pack(fill="both", expand=True)
        title_lbl = tk.Label(
            frame, text=f"⚡ {item['host']} · {item['label']}",
            background="#102329", foreground="#5eead4", font=("Microsoft YaHei UI", 10, "bold"), anchor="w",
        )
        title_lbl.pack(fill="x")
        sub_lbl = tk.Label(
            frame, text=f"项目：{item['project']}（你已在干扰窗口停留超过 18 秒）",
            background="#102329", foreground="#d9f2ee", font=("Microsoft YaHei UI", 9), anchor="w",
        )
        sub_lbl.pack(fill="x", pady=(2, 6))
        btn_row = tk.Frame(frame, background="#102329")
        btn_row.pack(fill="x")

        def jump_back():
            fg = user32.GetForegroundWindow()
            is_target = lambda h: process(h) in args.apps
            if fg and is_target(fg):
                dismiss_target_window(user32, fg, last_work_hwnd, is_target, root.after)
            elif last_work_hwnd and user32.IsWindow(last_work_hwnd):
                user32.SetForegroundWindow(last_work_hwnd)
            close_nudge()

        tk.Button(
            btn_row, text="立即切回工作窗口", command=jump_back,
            background="#14b8a6", foreground="#062024", activebackground="#2dd4bf",
            relief="flat", padx=10, pady=3, font=("Microsoft YaHei UI", 9, "bold"), cursor="hand2",
        ).pack(side="left")
        tk.Button(
            btn_row, text="忽略", command=close_nudge,
            background="#1b353d", foreground="#b8dad5", activebackground="#254752",
            relief="flat", padx=8, pady=3, font=("Microsoft YaHei UI", 9), cursor="hand2",
        ).pack(side="left", padx=(8, 0))

        toast.update_idletasks()
        width, height = 360, 108
        left = max(16, root.winfo_screenwidth() - width - 24)
        top = 28
        toast.geometry(f"{width}x{height}+{left}+{top}")
        wrapper = user32.GetAncestor(toast.winfo_id(), 2) or toast.winfo_id()
        configure_noactivate(wrapper, store_overlay=False)
        toast.deiconify()
        user32.SetWindowPos(wrapper, hwnd_topmost, left, top, width, height, SWP_NOACTIVATE)
        append_guard_log(log_path, {
            "timestamp": datetime.now().astimezone().isoformat(),
            "event": "agent_nudge",
            "host": item["host"],
            "project": item["project"],
            "nudge_kind": item["kind"],
        })
        nudge_timer = root.after(10000, close_nudge)

    def show_overlay(decision, hwnd=None):
        nonlocal overlay, target_hwnd
        close_overlay()
        target_hwnd = hwnd
        started = time.monotonic()
        bg = "#241722" if decision.hard_locked else "#132228"
        accent = "#fb7185" if decision.hard_locked else ("#fbbf24" if decision.circuit_breaker else "#5eead4")

        widget = overlay = tk.Toplevel(root)
        widget.withdraw()
        widget.overrideredirect(True)
        widget.attributes("-topmost", True)
        widget.attributes("-alpha", 0.0)
        widget.configure(background=bg)
        content = tk.Frame(widget, background=bg)
        content.place(relx=0.5, rely=0.5, relwidth=0.92, anchor="center")

        message = tk.Label(
            content, text=decision.message, background=bg, foreground="#f1f8f7",
            font=("Microsoft YaHei UI", 13, "bold"), justify="center",
        )
        countdown = tk.Label(content, background=bg, foreground=accent, font=("Segoe UI", 24, "bold"))
        work_mins = max(1, int(round(args.work_chat_seconds / 60)))
        grace_secs = int(round(args.grace_seconds))
        note = tk.Label(
            content,
            text=("深水区锁定期间自动拦截 · 按 Shift+F9 紧急临时放行"
                  if decision.hard_locked
                  else f"F9 常规看一眼（{grace_secs}s 免检） · F10 工作沟通（{work_mins}m 跨网页往返免拦，离开 5m 自动恢复）"
                  if require_confirm
                  else "等待冷却结束自动放行 · 按 Esc 立即退回"),
            background=bg, foreground="#c4deda", font=("Microsoft YaHei UI", 10),
        )
        btn_row = tk.Frame(content, background=bg)
        for item in (message, countdown, note, btn_row):
            item.pack(pady=5)

        widget.bind("<Configure>", lambda event: message.configure(wraplength=max(1, event.width - 48))
                    if event.widget is widget else None)

        def resolve(outcome, force_unlock=False):
            now = time.monotonic()
            elapsed = now - started
            if overlay is not widget:
                return "break"
            is_allow = outcome in {"allowed", "allowed_work_chat"}
            if is_allow and not force_unlock and elapsed < decision.seconds:
                return "break"
            saved_target = target_hwnd
            saved_prev = last_work_hwnd
            close_overlay()
            if not args.test_overlay:
                is_target = lambda h: process(h) in args.apps
                app_name = process(saved_target) if saved_target else None
                dismissed = outcome in {"dismissed_esc", "dismissed_timeout", "dismissed_lock"}
                if dismissed:
                    if saved_target and is_target(saved_target):
                        dismiss_target_window(user32, saved_target, saved_prev, is_target, root.after)
                elif is_allow:
                    is_own_or_empty = lambda fg: (not fg) or (window_pid(fg) == os.getpid())
                    refresh_allowed_window(user32, saved_target, is_target, is_own_or_empty)
                policy.resolve("dismissed_esc" if dismissed else outcome, now)
                append_guard_log(log_path, {
                    "timestamp": datetime.now().astimezone().isoformat(),
                    "event": "dismissed_esc" if dismissed else "allowed",
                    "detail": outcome,
                    "circuit_breaker": decision.circuit_breaker,
                    "hard_locked": decision.hard_locked,
                    "backoff_level": decision.backoff_level,
                    "delay_seconds": decision.seconds,
                    "switches": decision.switches,
                    "wechat_opens": decision.distraction_opens,
                    "app": app_name,
                })
            if args.test_overlay:
                root.quit()
            return "break"

        esc_btn = tk.Button(
            btn_row, text="← 退回专注 (Esc)", command=lambda: resolve("dismissed_esc"),
            background="#14b8a6", foreground="#052024", activebackground="#2dd4bf",
            relief="flat", padx=13, pady=6, font=("Microsoft YaHei UI", 10, "bold"), cursor="hand2",
        )
        esc_btn.pack(side="left", padx=5)

        allow_btn = None
        work_chat_btn = None
        if decision.hard_locked:
            emergency_btn = tk.Button(
                btn_row, text="紧急临时放行 (Shift+F9)", command=lambda: resolve("allowed", force_unlock=True),
                background="#3b2334", foreground="#fda4af", activebackground="#4c2c43",
                relief="flat", padx=12, pady=6, font=("Microsoft YaHei UI", 9), cursor="hand2",
            )
            emergency_btn.pack(side="left", padx=5)
        elif require_confirm:
            allow_btn = tk.Button(
                btn_row, text=f"冷却中 ({decision.seconds:.1f}s)…", state="disabled",
                command=lambda: resolve("allowed"),
                background="#233840", foreground="#8AA7A3", disabledforeground="#75928e",
                activebackground="#2f4d58", activeforeground="#f0fdfa",
                relief="flat", padx=13, pady=6, font=("Microsoft YaHei UI", 10), cursor="hand2",
            )
            allow_btn.pack(side="left", padx=5)
            work_chat_btn = tk.Button(
                btn_row, text=f"💬 工作沟通 · {work_mins}m免拦", state="disabled",
                command=lambda: resolve("allowed_work_chat"),
                background="#1f2c42", foreground="#93b4e8", disabledforeground="#6d82a3",
                activebackground="#304870", activeforeground="#eff6ff",
                relief="flat", padx=13, pady=6, font=("Microsoft YaHei UI", 10, "bold"), cursor="hand2",
            )
            work_chat_btn.pack(side="left", padx=5)

        user32.GetAsyncKeyState(VK_ESCAPE)
        user32.GetAsyncKeyState(VK_F9)
        user32.GetAsyncKeyState(VK_F10)

        def tick():
            nonlocal countdown_timer
            countdown_timer = None
            if overlay is not widget:
                return
            if not args.test_overlay:
                if target_hwnd:
                    if (not user32.IsWindow(target_hwnd) or not user32.IsWindowVisible(target_hwnd)
                            or user32.IsIconic(target_hwnd)):
                        close_overlay()
                        return
                    fg = user32.GetForegroundWindow()
                    if fg and window_pid(fg) != os.getpid():
                        fg_app = process(fg)
                        if fg_app is not None and fg_app not in args.apps:
                            close_overlay()
                            return
                    if not position(widget, target_hwnd):
                        close_overlay()
                        return
                if user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000:
                    resolve("dismissed_esc")
                    return
                f9_down = bool(user32.GetAsyncKeyState(VK_F9) & 0x8000)
                if f9_down:
                    if decision.hard_locked and (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000):
                        resolve("allowed", force_unlock=True)
                        return
                    if not decision.hard_locked and (time.monotonic() - started) >= decision.seconds:
                        resolve("allowed")
                        return
                if not decision.hard_locked and bool(user32.GetAsyncKeyState(VK_F10) & 0x8000):
                    if (time.monotonic() - started) >= decision.seconds:
                        resolve("allowed_work_chat")
                        return

            elapsed = time.monotonic() - started
            left = decision.seconds - elapsed
            if decision.hard_locked:
                if left <= 0:
                    resolve("dismissed_lock")
                    return
                countdown.configure(text=f"{left:.1f} 秒后自动退回")
            elif left > 0:
                countdown.configure(text=f"{left:.1f} 秒")
                if allow_btn is not None:
                    allow_btn.configure(text=f"冷却中 ({left:.1f}s)…", state="disabled")
            elif not require_confirm:
                resolve("allowed")
                return
            else:
                confirm_left = args.confirm_seconds - (elapsed - decision.seconds)
                if confirm_left <= 0:
                    resolve("dismissed_timeout")
                    return
                countdown.configure(text=f"请选择 · {confirm_left:.1f}s 未选自动收起", foreground="#fbbf24")
                if allow_btn is not None and str(allow_btn["state"]) == "disabled":
                    allow_btn.configure(
                        text=f"确认进入 · {grace_secs}s (F9)", state="normal",
                        background="#2b4c57", foreground="#f0fdfa",
                    )
                if work_chat_btn is not None and str(work_chat_btn["state"]) == "disabled":
                    work_chat_btn.configure(
                        text=f"💬 工作沟通 · {work_mins}m免拦 (F10)", state="normal",
                        background="#29436e", foreground="#eff6ff",
                    )
            countdown_timer = widget.after(50, tick)

        widget.bind("<Escape>", lambda _event: resolve("dismissed_esc"))
        widget.bind("<F9>", lambda _event: resolve("allowed"))
        widget.bind("<F10>", lambda _event: resolve("allowed_work_chat"))
        if hwnd:
            placed = position(widget, hwnd, first_show=True)
        else:
            left = (root.winfo_screenwidth() - 640) // 2
            top = (root.winfo_screenheight() - 280) // 2
            placed = position(widget, None, wintypes.RECT(left, top, left + 640, top + 280), first_show=True)
        if not placed:
            close_overlay()
            if args.test_overlay:
                root.quit()
            return
        if args.test_overlay:
            widget.focus_set()
        tick()

    def schedule_guard(initial_hwnd):
        nonlocal pending_guard_timer
        cancel_pending_guard()
        wait_started = time.monotonic()
        was_iconic = bool(user32.IsIconic(initial_hwnd))
        unminimized_at = None if was_iconic else wait_started

        def attempt():
            nonlocal pending_guard_timer, unminimized_at
            pending_guard_timer = None
            now = time.monotonic()
            fg = user32.GetForegroundWindow()
            if not fg:
                if now - wait_started < 0.35:
                    pending_guard_timer = root.after(20, attempt)
                return
            fg_app = process(fg)
            if fg_app not in args.apps:
                return
            if user32.IsIconic(fg):
                if now - wait_started < 0.8:
                    pending_guard_timer = root.after(25, attempt)
                return
            if unminimized_at is None:
                unminimized_at = now
            mouse_down = bool((user32.GetAsyncKeyState(0x01) & 0x8000) or (user32.GetAsyncKeyState(0x02) & 0x8000))
            if mouse_down and (now - wait_started) < 0.25:
                pending_guard_timer = root.after(20, attempt)
                return
            settle_needed = 0.08 if was_iconic else 0.025
            if (now - unminimized_at) < settle_needed:
                pending_guard_timer = root.after(20, attempt)
                return
            if not user32.IsWindowVisible(fg):
                return
            rect = wintypes.RECT()
            if not user32.GetWindowRect(fg, ctypes.byref(rect)):
                return
            if not is_guardable_wechat_rect(rect.left, rect.top, rect.right, rect.bottom):
                return
            lock_state = read_focus_lock(data_dir)
            decision = policy.observe(fg_app, now, lock_remaining=lock_state["remaining_seconds"])
            if decision is None:
                return
            if args.dry_run:
                print(f"[dry-run] {fg_app} · {decision.message}", flush=True)
                return
            show_overlay(decision, fg)

        pending_guard_timer = root.after(15, attempt)

    def handle_foreground(hwnd):
        nonlocal target_hwnd, last_work_hwnd, distraction_entered_epoch
        app = process(hwnd)
        if not app:
            return
        now = time.monotonic()
        if app not in args.apps:
            distraction_entered_epoch = None
            cancel_pending_guard()
            close_nudge()
            if window_class(hwnd) not in SHELL_CHROME_CLASSES and user32.IsWindowVisible(hwnd):
                last_work_hwnd = hwnd
            policy.observe(app, now)
            close_overlay()
            return
        if distraction_entered_epoch is None:
            distraction_entered_epoch = time.time()
        if not user32.IsIconic(hwnd):
            if not user32.IsWindowVisible(hwnd):
                return
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return
            if not is_guardable_wechat_rect(rect.left, rect.top, rect.right, rect.bottom):
                return
        if overlay is not None:
            if target_hwnd != hwnd and not user32.IsIconic(hwnd):
                target_hwnd = hwnd
                if not position(overlay, hwnd):
                    close_overlay()
            return
        lock_state = read_focus_lock(data_dir)
        if not lock_state["active"] and policy.is_in_grace(now):
            cancel_pending_guard()
            policy.observe(app, now)
            return
        schedule_guard(hwnd)

    @hook_callback
    def on_foreground(_hook, _event, hwnd, _object, _child, _thread, _timestamp):
        if hwnd:
            foreground_events.append(hwnd)

    def drain_foreground():
        nonlocal distraction_entered_epoch
        if stop_event and kernel32.WaitForSingleObject(stop_event, 0) == 0:
            close_nudge()
            close_overlay()
            root.quit()
            return
        while foreground_events:
            handle_foreground(foreground_events.popleft())
        if not args.no_nudge and distraction_entered_epoch is not None and overlay is None and nudge_toast is None:
            fg = user32.GetForegroundWindow()
            if fg and process(fg) in args.apps:
                ready = idle_monitor.poll_ready_event(distraction_entered_epoch)
                if ready is not None:
                    show_nudge_toast(ready)
            else:
                distraction_entered_epoch = None
        root.after(40, drain_foreground)

    hook = None
    try:
        if args.test_overlay:
            lock_state = read_focus_lock(data_dir)
            sample = Friction(
                args.debounce_seconds, 0, 1, False,
                hard_locked=lock_state["active"],
                lock_remaining_seconds=lock_state["remaining_seconds"],
            )
            root.after_idle(lambda: show_overlay(sample))
        else:
            hook = user32.SetWinEventHook(3, 3, None, on_foreground, 0, 0, 2)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            if foreground := user32.GetForegroundWindow():
                foreground_events.append(foreground)
            root.after(0, drain_foreground)
        root.mainloop()
    finally:
        close_nudge()
        close_overlay()
        if hook:
            user32.UnhookWinEvent(hook)
        root.destroy()


def native_control(args):
    import ctypes
    from ctypes import wintypes

    data_dir = resolve_data_dir(args.data_dir)
    log_path = data_dir / "guard_events.jsonl"
    pid_path = data_dir / "wechat_guard.pid"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    def bind(name, result, *parameters):
        function = getattr(kernel32, name)
        function.restype = result
        function.argtypes = parameters
        return function

    close = bind("CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    if not args.run:
        open_mutex = bind("OpenMutexW", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
        mutex = open_mutex(0x100000, False, MUTEX_NAME)
        if mutex:
            close(mutex)
        elif ctypes.get_last_error() != 2:
            raise ctypes.WinError(ctypes.get_last_error())
        if args.stop and mutex:
            open_event = bind("OpenEventW", wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
            set_event = bind("SetEvent", wintypes.BOOL, wintypes.HANDLE)
            event = open_event(0x0002, False, STOP_NAME)
            if not event:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not set_event(event):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                close(event)
            pid_path.unlink(missing_ok=True)
            print("已请求停止切屏防抖。")
        else:
            lock_state = read_focus_lock(data_dir)
            lock_note = (f" · 深水区硬锁剩余 {lock_state['remaining_seconds']:.0f}s"
                         if lock_state["active"] else "")
            print(("切屏防抖运行中" if mutex else "切屏防抖未运行") + lock_note + "。")
            print(f"事件日志 {log_path}")
        return

    create_event = bind("CreateEventW", wintypes.HANDLE, wintypes.LPVOID, wintypes.BOOL,
                        wintypes.BOOL, wintypes.LPCWSTR)
    create_mutex = bind("CreateMutexW", wintypes.HANDLE, wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    stop_event = create_event(None, False, False, STOP_NAME)
    if not stop_event:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ctypes.set_last_error(0)
        mutex = create_mutex(None, False, MUTEX_NAME)
        error = ctypes.get_last_error()
        if not mutex:
            raise ctypes.WinError(error)
        try:
            if error == 183:
                print("切屏防抖已在运行。")
            else:
                pid_path.parent.mkdir(parents=True, exist_ok=True)
                pid_path.write_text(str(os.getpid()), encoding="utf-8")
                try:
                    run_windows(args, stop_event)
                finally:
                    pid_path.unlink(missing_ok=True)
        finally:
            close(mutex)
    finally:
        close(stop_event)


def main(argv=None):
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="启动切屏防抖")
    mode.add_argument("--stop", action="store_true", help="请求停止运行中的实例")
    mode.add_argument("--status", action="store_true", help="显示运行状态和日志路径")
    mode.add_argument("--test-overlay", action="store_true", help="单独预览覆盖层")
    mode.add_argument("--lock", type=float, metavar="MINUTES", help="开启 N 分钟深水区硬锁（如 25）")
    mode.add_argument("--unlock", action="store_true", help="解除当前深水区硬锁")
    parser.add_argument("--data-dir", type=Path, default=None, help="状态与日志目录")
    parser.add_argument("--dry-run", action="store_true", help="仅报告防抖决策")
    parser.add_argument("--auto-allow", action="store_true", help="倒计时结束后自动放行（关闭主动确认）")
    parser.add_argument("--backoff", action="store_true", help="启用连续放行阶梯加秒（默认关闭，固定冷却秒数）")
    parser.add_argument("--no-backoff", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--no-nudge", action="store_true", help="关闭 Agent 完成闲置召回提醒")
    parser.add_argument("--confirm-seconds", type=float, default=DEFAULT_CONFIRM_SECONDS,
                        help="冷却结束后等待主动确认的超时秒数（超时自动收起退回）")
    parser.add_argument("--work-chat-seconds", type=float, default=DEFAULT_WORK_CHAT_SECONDS,
                        help="点击「工作沟通」按钮开启的自由往返通行证总时长（默认 900 秒 = 15 分钟）")
    parser.add_argument("--work-chat-idle-seconds", type=float, default=DEFAULT_WORK_CHAT_IDLE_SECONDS,
                        help="工作沟通模式下连续离开聊天窗口超过该秒数自动提前结束免检（默认 300 秒 = 5 分钟）")
    parser.add_argument("--apps", type=parse_apps,
                        default=os.environ.get("AW_FOCUS_DISTRACTIONS") or DEFAULT_APPS,
                        help="以逗号分隔的目标进程名称")
    parser.add_argument("--grace-seconds", type=float, default=DEFAULT_GRACE_SECONDS)
    parser.add_argument("--debounce-seconds", type=float, default=DEFAULT_DEBOUNCE_SECONDS)
    parser.add_argument("--thrash-switches", type=int, default=40)
    parser.add_argument("--thrash-opens", type=int, default=5)
    args = parser.parse_args(argv)
    if args.lock is not None:
        if not math.isfinite(args.lock) or args.lock <= 0:
            parser.error("--lock 必须为正数分钟")
        state = write_focus_lock(args.lock, args.data_dir)
        print(f"已开启 {state['duration_minutes']} 分钟深水区硬锁。")
        return 0
    if args.unlock:
        write_focus_lock(0, args.data_dir)
        print("已解除深水区硬锁。")
        return 0
    if not math.isfinite(args.grace_seconds) or args.grace_seconds < 0:
        parser.error("--grace-seconds 必须为非负有限数")
    if not math.isfinite(args.debounce_seconds) or args.debounce_seconds < 0.6:
        parser.error("--debounce-seconds 至少为 0.6 秒")
    if not math.isfinite(args.confirm_seconds) or args.confirm_seconds < 1.0:
        parser.error("--confirm-seconds 至少为 1.0 秒")
    if min(args.thrash_switches, args.thrash_opens) < 1 or not args.apps:
        parser.error("必须有目标进程，切换与打开阈值必须为正整数")
    if args.dry_run and not args.run:
        parser.error("--dry-run 需配合 --run")
    if os.name != "nt":
        if args.run or args.test_overlay or args.stop:
            parser.exit(1, "切屏防抖运行模式需要 Windows。\n")
        print(f"当前平台不支持切屏防抖。事件日志 {resolve_data_dir(args.data_dir) / 'guard_events.jsonl'}")
        return 0
    try:
        if args.test_overlay:
            run_windows(args)
        else:
            native_control(args)
    except KeyboardInterrupt:
        return 0
    except (OSError, ImportError) as error:
        parser.exit(1, f"切屏防抖失败：{error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
