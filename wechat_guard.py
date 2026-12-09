"""Opt-in Windows foreground guard for WeChat. Run without flags for status."""

import argparse
from collections import deque
from dataclasses import dataclass
from datetime import datetime
import json
import math
import os
from pathlib import Path, PureWindowsPath
import sys
import time

DATA_DIR = Path(os.environ.get("AW_FOCUS_DATA_DIR") or (Path.home() / ".aw-agent-focus"))
LOG_PATH = DATA_DIR / "guard_events.jsonl"
MUTEX_NAME = r"Local\AW_AgentFocus_Guard_Singleton"
STOP_NAME = r"Local\AW_AgentFocus_Guard_Stop"
DEFAULT_APPS = "weixin.exe,wechat.exe,wechatappex.exe,telegram.exe,discord.exe"


def app_key(value):
    return PureWindowsPath(value).name.casefold().removesuffix(".exe")


def parse_apps(value):
    return frozenset(app_key(part.strip()) for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class Friction:
    seconds: float
    switches: int
    distraction_opens: int
    circuit_breaker: bool

    @property
    def message(self):
        if self.circuit_breaker:
            return (f"过去 10 分钟切换 {self.switches} 次，触发防抖 {self.distraction_opens} 次。"
                    "按 Esc 收起，休息片刻。")
        return f"切屏防抖 · {self.seconds:g} 秒后放行"


class FrictionPolicy:
    def __init__(self, grace_seconds=90, debounce_seconds=2.5, thrash_switches=40,
                 thrash_opens=5, window_seconds=600, apps=None):
        self.apps = parse_apps(DEFAULT_APPS) if apps is None else apps
        self.grace_seconds = grace_seconds
        self.debounce_seconds = debounce_seconds
        self.thrash_switches = thrash_switches
        self.thrash_opens = thrash_opens
        self.window_seconds = window_seconds
        self.previous_app = None
        self.switches = deque()
        self.distraction_opens = deque()
        self.unlocked = False
        self.grace_until = float("-inf")

    def _expire(self, now):
        for history in (self.switches, self.distraction_opens):
            while history and history[0][0] < now - self.window_seconds:
                history.popleft()

    def observe(self, app, now):
        """Consume a foreground observation at monotonic time and return an overlay decision."""
        self._expire(now)
        current = app_key(app)
        if current in self.apps and self.previous_app in self.apps and self.unlocked:
            # Refresh sliding lease while actively inside an unlocked conversation.
            self.grace_until = now + self.grace_seconds
        if current == self.previous_app:
            return None
        previous = self.previous_app
        self.previous_app = current
        if previous in self.apps and current not in self.apps and self.unlocked:
            # Start counting grace_seconds from the moment the user leaves the target apps.
            self.grace_until = now + self.grace_seconds
        if previous is not None:
            self.switches.append((now,))
        if current not in self.apps or previous in self.apps:
            return None
        if self.unlocked and now < self.grace_until:
            self.grace_until = now + self.grace_seconds
            return None
        self.unlocked = False
        self.grace_until = float("-inf")
        self.distraction_opens.append((now,))
        switches, opens = len(self.switches), len(self.distraction_opens)
        circuit = switches >= self.thrash_switches and opens >= self.thrash_opens
        return Friction(5.0 if circuit else self.debounce_seconds, switches, opens, circuit)

    def resolve(self, outcome, now):
        if outcome == "allowed":
            self.unlocked = True
            self.grace_until = now + self.grace_seconds
        else:
            self.unlocked = False
            self.grace_until = float("-inf")


def win32():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    hook_callback = ctypes.WINFUNCTYPE(
        None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
        wintypes.LONG, wintypes.DWORD, wintypes.DWORD,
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
    bind(user32, "GetWindowThreadProcessId", dword, hwnd, ctypes.POINTER(dword))
    bind(user32, "GetWindowRect", wintypes.BOOL, hwnd, ctypes.POINTER(wintypes.RECT))
    bind(user32, "GetAncestor", hwnd, hwnd, wintypes.UINT)
    bind(user32, "ShowWindow", wintypes.BOOL, hwnd, ctypes.c_int)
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
    return user32, kernel32, hook_callback


def run_windows(args, stop_event=None):
    import ctypes
    from ctypes import wintypes

    import tkinter as tk

    user32, kernel32, hook_callback = win32()
    policy = FrictionPolicy(args.grace_seconds, args.debounce_seconds, args.thrash_switches,
                            args.thrash_opens, apps=args.apps)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    try:
        root = tk.Tk()
    except tk.TclError as error:
        raise OSError(str(error)) from error
    root.withdraw()
    overlay = None
    countdown_timer = None
    target_hwnd = None
    foreground_events = deque()

    def process(hwnd):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value or pid.value == os.getpid():
            return None
        handle = kernel32.OpenProcess(0x1000, False, pid.value)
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

    def close_overlay():
        nonlocal overlay, target_hwnd, countdown_timer
        if overlay is not None:
            if countdown_timer is not None:
                overlay.after_cancel(countdown_timer)
                countdown_timer = None
            overlay.destroy()
            overlay = None
            target_hwnd = None

    def position(widget, hwnd, rect=None):
        if rect is None:
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return False
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return False
        widget.geometry(f"{width}x{height}+{max(0, rect.left)}+{max(0, rect.top)}")
        widget.deiconify()
        widget.update_idletasks()
        wrapper = user32.GetAncestor(widget.winfo_id(), 2) or widget.winfo_id()
        # SetWindowPos supports negative monitor origins and keeps existing foreground focus.
        return bool(user32.SetWindowPos(wrapper, None, rect.left, rect.top, width, height, 0x0014))

    def show_overlay(decision, hwnd=None):
        nonlocal overlay, target_hwnd
        target_hwnd = hwnd
        started = time.monotonic()
        keys = {key: bool(user32.GetAsyncKeyState(key) & 0x8000) for key in (0x1B, 0x20)}
        widget = overlay = tk.Toplevel(root)
        widget.withdraw()
        widget.overrideredirect(True)
        widget.attributes("-topmost", True)
        widget.attributes("-alpha", 0.92)
        widget.configure(background="#17252b")
        content = tk.Frame(widget, background="#17252b")
        content.place(relx=0.5, rely=0.5, relwidth=0.96, anchor="center")
        message = tk.Label(content, text=decision.message, background="#17252b", foreground="#f0f7f6",
                           font=("Microsoft YaHei UI", 14), justify="center")
        countdown = tk.Label(content, background="#17252b", foreground="#8ae5cf", font=("Segoe UI", 24, "bold"))
        note = tk.Label(content, text="按 Esc 收起 · 按 Space 确认", background="#17252b", foreground="#e0efed",
                        font=("Microsoft YaHei UI", 10))
        for label in (message, countdown, note):
            label.pack(pady=4)
        widget.bind("<Configure>", lambda event: message.configure(wraplength=max(1, event.width - 36))
                    if event.widget is widget else None)
        widget.bind("<Button-1>", lambda _event: widget.focus_set())

        def resolve(outcome):
            now = time.monotonic()
            if overlay is not widget or (outcome == "allowed" and now - started < 0.6):
                return "break"
            if not args.test_overlay:
                app = process(target_hwnd) if target_hwnd else None
                if app not in args.apps:
                    close_overlay()
                    return "break"
                if outcome == "dismissed_esc":
                    user32.ShowWindow(target_hwnd, 6)
                policy.resolve(outcome, now)
                entry = dict(timestamp=datetime.now().astimezone().isoformat(), event=outcome,
                             circuit_breaker=decision.circuit_breaker, switches=decision.switches,
                             wechat_opens=decision.distraction_opens, app=app)
                try:
                    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
                    with LOG_PATH.open("a", encoding="utf-8", newline="\n") as file:
                        file.write(json.dumps(entry, ensure_ascii=False) + "\n")
                except OSError as error:
                    print(f"无法写入切屏防抖日志：{error}", file=sys.stderr)
            close_overlay()
            if args.test_overlay:
                root.quit()
            return "break"

        def tick():
            nonlocal countdown_timer
            countdown_timer = None
            if not args.test_overlay:
                if user32.GetForegroundWindow() not in {target_hwnd, overlay_hwnd}:
                    close_overlay()
                    return
                for key, outcome in ((0x1B, "dismissed_esc"), (0x20, "allowed")):
                    down = bool(user32.GetAsyncKeyState(key) & 0x8000)
                    pressed = down and not keys[key]
                    keys[key] = down
                    if pressed and (key == 0x1B or time.monotonic() - started >= 0.6):
                        resolve(outcome)
                        return
            left = decision.seconds - (time.monotonic() - started)
            if left <= 0:
                resolve("allowed")
            else:
                countdown.configure(text=f"{left:.1f} 秒")
                countdown_timer = widget.after(50, tick)

        if args.test_overlay:
            widget.bind("<Escape>", lambda _event: resolve("dismissed_esc"))
            widget.bind("<space>", lambda _event: resolve("allowed"))
        if hwnd:
            placed = position(widget, hwnd)
        else:
            left = (root.winfo_screenwidth() - 620) // 2
            top = (root.winfo_screenheight() - 260) // 2
            placed = position(widget, None, wintypes.RECT(left, top, left + 620, top + 260))
        if not placed:
            close_overlay()
            if args.test_overlay:
                root.quit()
            return
        overlay_hwnd = user32.GetAncestor(widget.winfo_id(), 2) or widget.winfo_id()
        if args.test_overlay:
            widget.focus_set()
        tick()

    def handle_foreground(hwnd):
        nonlocal target_hwnd
        app = process(hwnd)
        if not app:
            return
        decision = policy.observe(app, time.monotonic())
        if app not in args.apps:
            close_overlay()
        elif overlay is not None and target_hwnd != hwnd and user32.GetForegroundWindow() == hwnd:
            target_hwnd = hwnd
            if not position(overlay, hwnd):
                close_overlay()
        elif decision is not None:
            if args.dry_run:
                print(f"[dry-run] {app} · {decision.message}", flush=True)
            elif user32.GetForegroundWindow() == hwnd:
                show_overlay(decision, hwnd)

    @hook_callback
    def on_foreground(_hook, _event, hwnd, _object, _child, _thread, _timestamp):
        if hwnd:
            foreground_events.append(hwnd)

    def drain_foreground():
        if stop_event and kernel32.WaitForSingleObject(stop_event, 0) == 0:
            root.quit()
            return
        while foreground_events:
            handle_foreground(foreground_events.popleft())
        root.after(25, drain_foreground)

    hook = None
    try:
        if args.test_overlay:
            root.after_idle(lambda: show_overlay(Friction(args.debounce_seconds, 0, 1, False)))
        else:
            # OUTOFCONTEXT and SKIPOWNPROCESS avoid injection and ignore overlay focus events.
            hook = user32.SetWinEventHook(3, 3, None, on_foreground, 0, 0, 2)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            if foreground := user32.GetForegroundWindow():
                foreground_events.append(foreground)
            root.after(0, drain_foreground)
        root.mainloop()
    finally:
        if hook:
            user32.UnhookWinEvent(hook)
        root.destroy()


def native_control(args):
    import ctypes
    from ctypes import wintypes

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
            print("已请求停止切屏防抖。")
        else:
            print("切屏防抖运行中。" if mutex else "切屏防抖未运行。")
            print(f"事件日志 {LOG_PATH}")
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
                run_windows(args, stop_event)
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
    parser.add_argument("--dry-run", action="store_true", help="仅报告防抖决策")
    parser.add_argument("--apps", type=parse_apps,
                        default=os.environ.get("AW_FOCUS_DISTRACTIONS") or DEFAULT_APPS,
                        help="以逗号分隔的目标进程名称")
    parser.add_argument("--grace-seconds", type=float, default=90)
    parser.add_argument("--debounce-seconds", type=float, default=2.5)
    parser.add_argument("--thrash-switches", type=int, default=40)
    parser.add_argument("--thrash-opens", type=int, default=5)
    args = parser.parse_args(argv)
    if not math.isfinite(args.grace_seconds) or args.grace_seconds < 0:
        parser.error("--grace-seconds 必须为非负有限数")
    if not math.isfinite(args.debounce_seconds) or args.debounce_seconds < 0.6:
        parser.error("--debounce-seconds 至少为 0.6 秒")
    if min(args.thrash_switches, args.thrash_opens) < 1 or not args.apps:
        parser.error("必须有目标进程，切换与打开阈值必须为正整数")
    if args.dry_run and not args.run:
        parser.error("--dry-run 需配合 --run")
    if os.name != "nt":
        if args.run or args.test_overlay or args.stop:
            parser.exit(1, "切屏防抖运行模式需要 Windows。\n")
        print(f"当前平台不支持切屏防抖。事件日志 {LOG_PATH}")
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
