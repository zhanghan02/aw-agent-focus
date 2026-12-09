"""Load and analyze local ActivityWatch, agent lifecycle and guard events."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
import json
import math
import ntpath
import os
from pathlib import Path
import re
import sqlite3
from statistics import median
import sys
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import urlopen


DEFAULT_AW_URL = "http://127.0.0.1:5600"
DISTRACTION_LABELS = {
    "wechat": "WeChat", "weixin": "WeChat", "wechatappex": "WeChat",
    "telegram": "Telegram", "discord": "Discord", "x": "X",
    "twitter": "X", "x / twitter": "X", "x/twitter": "X",
}
DEFAULT_DISTRACTIONS = ",".join(DISTRACTION_LABELS)
FLOW_DISTRACTIONS = set(DISTRACTION_LABELS.values())
FLOW_HELPERS = {"pythonw", "screenclippinghost", "searchhost", "credentialuibroker"}
FLOW_APP_NAMES = {
    "chrome": "Chrome", "google chrome": "Chrome", "msedge": "Edge", "edge": "Edge",
    "microsoft edge": "Edge", "obsidian": "Obsidian", "wps": "WPS Office", "wpspdf": "WPS Office",
    "clash-verge": "Clash Verge", "code": "VS Code", "visual studio code": "VS Code",
    "wt": "Terminal", "windowsterminal": "Terminal", "windows terminal": "Terminal",
    "terminal": "Terminal", "powershell": "PowerShell", "pwsh": "PowerShell", "explorer": "Explorer",
}
AI_HOSTS = {label.casefold(): label for label in (
    "T3 Code", "Codex", "Claude", "Cage", "Cursor", "Grok Bot",
    "DeepSeek Harness", "ChatGPT", "Magpie",
)}
AI_HOSTS.update({"t3-code": "T3 Code", "t3 code (beta)": "T3 Code", "claude code": "Claude"})
BROWSERS = {"browser", "chrome", "google chrome", "edge", "msedge", "microsoft edge",
            "firefox", "mozilla firefox", "brave", "safari", "arc", "chromium"}
WORK_APPS = {"code", "visual studio code", "devenv", "idea", "idea64", "pycharm", "pycharm64",
             "terminal", "windowsterminal", "windows terminal", "wt", "pwsh", "powershell",
             "iterm2", "gnome-terminal", "vim", "nvim", "obsidian", "notion", "winword",
             "wps", "wpspdf", "pages", "libreoffice", "soffice", "docs", "document"}
SHELL_TITLES = {"", "系统托盘溢出窗口。", "系统托盘溢出窗口", "任务栏", "taskbar",
                "system tray", "notification area", "新通知"}
WEB_AI = re.compile(r"\b(?:ChatGPT|Claude|Gemini|DeepSeek|Grok|Copilot|Perplexity)\b", re.I)
WEB_DISTRACTION = re.compile(r"(?:^|/\s*)(?:X|Twitter)$|\bTwitter$", re.I)
WEB_WORK = re.compile(r"\b(?:Google Docs|Notion|GitHub|Documentation|Stack Overflow)\b", re.I)
BROWSER_SUFFIX = re.compile(r"\s+-\s+(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Safari)$", re.I)
OBSIDIAN_SUFFIX = re.compile(r"\s+-\s+Obsidian(?:\s+v?[\d.]+.*)?$", re.I)
VSCODE_SUFFIX = re.compile(r"\s+-\s+Visual Studio Code(?:\s+-\s+Insiders)?$", re.I)
WPS_SUFFIX = re.compile(r"\s+-\s+WPS(?:\s+Office|\s+PDF)?$", re.I)
URL = re.compile(r"https?://\S+", re.I)
PHASES = {
    "userpromptsubmit": "thinking_start", "beforesubmitprompt": "thinking_start",
    "stop": "turn_end", "stopfailure": "turn_end", "interrupt": "turn_end",
    "permissionrequest": "blocked_waiting", "notification": "blocked_waiting",
}
SWITCH_GAP = 15


def parse_date(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("date must use YYYY-MM-DD")
    return day


def day_bounds(day):
    return tuple(datetime.combine(day + timedelta(days=offset), time.min).timestamp()
                 for offset in (0, 1))


def timestamp(value):
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value)
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp()
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("timestamp must be finite")
    return value


def clean(text):
    return " ".join(URL.sub("<URL>", str(text or "")).split())


def normalize_aw_url(value):
    parts = urlsplit(value.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        raise ValueError("ActivityWatch URL must be an HTTP(S) URL")
    if parts.query or parts.fragment:
        raise ValueError("ActivityWatch URL must not include a query or fragment")
    port = parts.port
    if parts.hostname == "localhost":
        parts = parts._replace(netloc=f"127.0.0.1:{port}" if port else "127.0.0.1")
    return parts.geturl().rstrip("/")


def bucket_kind(name):
    for kind in ("window", "afk", "agent"):
        prefix = f"aw-watcher-{kind}"
        if name == prefix or name.startswith(prefix + "_"):
            return kind
    return None


def read_api(url, start, end):
    def get(path):
        with urlopen(url + "/api/0/buckets/" + path, timeout=2) as response:
            return json.load(response)

    bounds = urlencode({
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "end": datetime.fromtimestamp(end, timezone.utc).isoformat(),
    })
    return {
        name: {**meta, "events": get(f"{quote(name, safe='')}/events?{bounds}")}
        for name, meta in get("").items() if bucket_kind(name)
    }


def sqlite_path():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "activitywatch" / "aw-server-rust" / "sqlite.db"


def read_sqlite(path, start, end):
    # ActivityWatch Rust stores UTC epoch nanoseconds and absolute end times.
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        buckets = {}
        for key, name, host in db.execute("SELECT id, name, hostname FROM buckets"):
            if not bucket_kind(name):
                continue
            events = []
            for left, right, data in db.execute(
                "SELECT starttime, endtime, data FROM events "
                "WHERE bucketrow = ? AND endtime >= ? AND starttime < ?",
                (key, int(start * 1e9), int(end * 1e9)),
            ):
                events.append(dict(timestamp=left / 1e9, duration=(right - left) / 1e9,
                                   data=json.loads(data)))
            buckets[name] = dict(hostname=host, events=events)
        return buckets


def state_paths(data_dir=None, extra_state_dir=None):
    configured = data_dir or os.environ.get("AW_FOCUS_DATA_DIR")
    home = Path.home() / ".aw-agent-focus"
    primary = Path(configured).expanduser() if configured else home
    paths = [primary]
    workspace = Path.cwd() / ".local" / "attention-watch"
    if not configured and workspace.is_dir():
        paths.append(workspace)
    if extra_state_dir:
        paths.append(Path(extra_state_dir).expanduser())
    return primary, list(dict.fromkeys(path.resolve() for path in paths))


def read_jsonl(path):
    try:
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue  # A concurrent writer may be appending the last record.
                if isinstance(row, dict):
                    yield row
    except FileNotFoundError:
        return


def read_annotations(path):
    try:
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return []
    if not isinstance(rows, list):
        raise ValueError("annotations.json must contain a list")
    return rows


def load_live_dataset(start, end, aw_url=None, data_dir=None, extra_state_dir=None):
    aw_url = normalize_aw_url(aw_url or os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL)
    primary, dirs = state_paths(data_dir, extra_state_dir)
    try:
        buckets = read_api(aw_url, start, end)
        healthy = True
    except (OSError, ValueError, AttributeError, TypeError):
        healthy = False
        try:
            buckets = read_sqlite(sqlite_path(), start, end)
        except (OSError, ValueError, sqlite3.Error):
            buckets = {}
    guards = {}
    for directory in dirs:
        for row in read_jsonl(directory / "spool.jsonl"):
            event = row.get("event")
            if not isinstance(event, dict):
                event = row
            bucket = row.get("bucket_id", "aw-watcher-agent")
            if isinstance(bucket, str) and bucket_kind(bucket) == "agent":
                buckets.setdefault(bucket, {"events": []})["events"].append(event)
        for row in read_jsonl(directory / "guard_events.jsonl"):
            guards[json.dumps(row, sort_keys=True)] = row
    return dict(buckets=buckets, guard_events=list(guards.values()),
                annotations=read_annotations(primary / "annotations.json"),
                aw_url=aw_url, aw_healthy=healthy)


def union(intervals):
    merged = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def subtract(start, end, pauses, pause_ends):
    for index in range(bisect_right(pause_ends, start), len(pauses)):
        left, right = pauses[index]
        if left >= end:
            break
        if start < left:
            yield start, left
        start = right
    if start < end:
        yield start, end


def covers(intervals, left, right):
    return sum(max(0, min(end, right) - max(start, left)) for start, end in intervals)


def minutes(seconds):
    return round(seconds / 60, 1)


def percent(count, total):
    return round(100 * count / total, 1) if total else 0.0


def midpoint(values):
    return round(median(values), 1) if values else 0.0


def label(at, seconds=True):
    return datetime.fromtimestamp(at).strftime("%H:%M:%S" if seconds else "%H:%M")


def format_task_title(app_type, title, browser):
    task = BROWSER_SUFFIX.sub("", title) if browser else title
    if app_type == "obsidian":
        stripped = OBSIDIAN_SUFFIX.sub("", task).strip()
        note, sep, vault = stripped.rpartition(" - ")
        if sep and note.strip() and vault.strip():
            return f"{vault.strip()} / {note.strip()}"
        task = stripped
    elif app_type in {"code", "visual studio code"}:
        stripped = VSCODE_SUFFIX.sub("", task).strip()
        if " / " not in stripped:
            item, sep, workspace = stripped.rpartition(" - ")
            if sep and item.strip() and workspace.strip():
                return f"{workspace.strip()} / {item.strip()}"
        task = stripped
    elif app_type in {"wps", "wpspdf"}:
        task = WPS_SUFFIX.sub("", task).strip()
    project, divider, topic = task.partition(" / ")
    if divider and project.strip() and topic.strip():
        return f"{project.strip()} / {topic.strip()}"
    return task


@dataclass
class Window:
    start: float
    end: float
    app: str
    title: str
    raw_title: str
    work: bool
    distraction: bool
    ai_task: tuple[str, str, str] | None
    opening: bool = True

    @property
    def duration(self):
        return self.end - self.start

    @property
    def context(self):
        return self.app.casefold(), self.raw_title


def active_windows(events, start, end, pauses, distractions):
    ordered = sorted(events, key=lambda row: row[0])
    windows = []
    for index, (left, right, data) in enumerate(ordered):
        raw_app = ntpath.basename(str(data.get("app") or "")).strip()
        key = raw_app.casefold()
        app_type = key.removesuffix(".exe")
        raw_title = str(data.get("title") or "").strip()
        if index + 1 < len(ordered):
            right = min(right, ordered[index + 1][0])
        if right < start or left >= end or not key or key == "lockapp.exe":
            continue
        if app_type in {"explorer", "shellexperiencehost"} and right - left < 5 and raw_title.casefold() in SHELL_TITLES:
            continue
        title = clean(raw_title)
        browser = app_type in BROWSERS
        web_distraction = browser and bool(WEB_DISTRACTION.search(BROWSER_SUFFIX.sub("", raw_title)))
        distraction = key in distractions or app_type in distractions or web_distraction
        host = AI_HOSTS.get(app_type)
        if browser and WEB_AI.search(title):
            host = f"{FLOW_APP_NAMES.get(app_type, raw_app.removesuffix('.exe'))} (Web AI)"
        app = ("X" if web_distraction else
               DISTRACTION_LABELS.get(app_type, AI_HOSTS.get(app_type, FLOW_APP_NAMES.get(app_type, raw_app))))
        task = format_task_title(app_type, title, browser)
        work = bool(host or app_type in WORK_APPS or (browser and WEB_WORK.search(title))) and not distraction
        if host:
            ai_task = ("ai", host, task or host)
        elif work and (task or app):
            ai_task = ("work", app, task or app)
        else:
            ai_task = None
        window = Window(left, right, app, title, raw_title, work, distraction, ai_task)
        if windows and windows[-1].context == window.context and left - windows[-1].end < 1:
            windows[-1].end = max(windows[-1].end, right)
        else:
            windows.append(window)
    pause_ends = [right for _, right in pauses]
    for window in windows:
        left, right = max(start, window.start), min(end, window.end)
        if window.duration == 0 and start <= left < end:
            index = bisect_right(pause_ends, left)
            if index == len(pauses) or left < pauses[index][0]:
                yield window
        for piece_start, piece_end in subtract(left, right, pauses, pause_ends):
            yield replace(window, start=piece_start, end=piece_end, opening=piece_start == window.start)


def collect_feeds(buckets):
    feeds = defaultdict(lambda: defaultdict(list))
    seen = set()
    for name, bucket in buckets.items():
        kind = bucket_kind(name)
        if not kind:
            continue
        host = str(bucket.get("hostname") or name.partition("_")[2]).casefold()
        for row in bucket.get("events", []):
            if not isinstance(row, dict) or not isinstance(row.get("data"), dict):
                continue
            try:
                left = timestamp(row["timestamp"])
                duration = float(row.get("duration", 0))
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if not math.isfinite(duration) or duration < 0 or not math.isfinite(left + duration):
                continue
            data = row["data"]
            if kind == "agent":
                key = (host, left, str(data.get("agent")), str(data.get("event")), str(data.get("session_id")))
                if key in seen:
                    continue
                seen.add(key)
            feeds[host][kind].append((left, left + duration, data))
    window_hosts = [host for host, feed in feeds.items() if host and feed["window"]]
    if "" in feeds and not feeds[""]["window"] and len(window_hosts) == 1:
        feeds[window_hosts[0]]["agent"].extend(feeds.pop("")["agent"])
    return feeds


def day_annotations(rows, day, start, end):
    annotations = []
    for row in rows:
        if not isinstance(row, dict) or row.get("date") != day:
            continue
        try:
            left, right = timestamp(row["start"]), timestamp(row["end"])
            identifier, note = str(row["id"]), str(row["note"])
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if start <= left < right <= end:
            annotations.append(dict(id=identifier, date=day, start=left, end=right, note=note,
                                    start_label=label(left, False), end_label=label(right, False)))
    return sorted(annotations, key=lambda row: row["start"])


def traffic(windows, pauses):
    switches, flashes, opens, escapes, bursts = set(), set(), [], [], set()
    rapid = deque()
    glance = None
    pause_ends = [right for _, right in pauses]
    for index, window in enumerate(windows):
        previous = windows[index - 1] if index else None
        adjacent = previous is not None and window.start - previous.end <= SWITCH_GAP
        if adjacent and previous.end < window.start:
            pause = bisect_right(pause_ends, previous.end)
            adjacent = pause == len(pauses) or pauses[pause][0] >= window.start
        changed = adjacent and window.opening and previous.context != window.context
        if changed:
            switches.add(index)
            if previous.duration < 15:
                flashes.add(index)
                rapid.append(index)
                while window.start - windows[rapid[0]].start > 120:
                    rapid.popleft()
                if len(rapid) >= 6:
                    bursts.update(range(rapid[0] - 1, index + int(window.duration < 15)))
            else:
                rapid.clear()
        elif not adjacent or not window.opening:
            rapid.clear()
        if window.opening and not window.work and (changed or not adjacent):
            escapes.append(window.start)
        resumed = previous is not None and not window.opening and previous.context == window.context
        same_distraction = (adjacent or resumed) and previous.distraction and previous.app == window.app
        if window.distraction and window.opening and not same_distraction:
            glance = [index, 0.0]
            opens.append(glance)
        elif not window.distraction or not same_distraction:
            glance = None
        if glance is not None:
            glance[1] += window.duration
    return switches, flashes, opens, escapes, bursts


def segment(start, end, kind, app, title, switches=0, annotation_id=None):
    return dict(start=start, end=end, kind=kind, app=app, title=title,
                switches=switches, annotation_id=annotation_id)


def work_segments(windows, switches, bursts, annotated, pauses):
    output = []
    annotation_ends = [right for _, right in annotated]
    gaps = union([*pauses, *annotated])
    gap_ends = [right for _, right in gaps]
    for index, window in enumerate(windows):
        for left, right in subtract(window.start, window.end, annotated, annotation_ends):
            if window.distraction:
                kind = "distraction_glance"
            elif index in bursts:
                kind = "thrashing_burst"
            elif window.work and right - left >= 1200:
                kind = "deep_focus"
            elif window.work and right - left >= 120:
                kind = "focused_work"
            else:
                kind = "normal_work"
            switched = int(index in switches and left == window.start)
            app, title = window.app, window.title
            if kind == "thrashing_burst":
                app, title = "Multiple apps", "Rapid context switches"
            previous = output[-1] if output else None
            if previous and previous["kind"] == kind:
                gap = bisect_right(gap_ends, previous["end"])
                clear = gap == len(gaps) or gaps[gap][0] >= left
                same_context = (previous["app"], previous["title"]) == (app, title)
                distance = left - previous["end"]
                merge = (0 <= distance <= SWITCH_GAP if kind == "thrashing_burst" else
                         0 <= distance <= 1 and kind not in {"deep_focus", "focused_work"} and same_context)
                if clear and merge:
                    previous["end"] = right
                    previous["switches"] += switched
                    continue
            output.append(segment(left, right, kind, app, title, switched))
    return output


def annotation_segments(annotations, windows):
    used = []
    for row in annotations:
        end_times = [right for _, right in used]
        for left, right in subtract(row["start"], row["end"], used, end_times):
            context = Counter()
            for window in windows:
                overlap = min(window.end, right) - max(window.start, left)
                if overlap > 0:
                    context[(window.app, window.title)] += overlap
            app, title = context.most_common(1)[0][0] if context else ("Offline", row["note"])
            yield segment(left, right, "offline_meeting", app, title, annotation_id=row["id"])
        used = union([*used, (row["start"], row["end"])])


def lifecycle(events, start, end):
    for at, _, data in sorted(events, key=lambda row: row[0]):
        event = str(data.get("event") or "")
        phase = PHASES.get(event.casefold(), data.get("phase"))
        if start <= at < end and phase in ("thinking_start", "turn_end", "blocked_waiting"):
            yield dict(timestamp=at, time_label=label(at), agent=clean(data.get("agent") or "agent"),
                       event=clean(event), phase=phase, project=clean(data.get("project")))


def idle_lags(pins, windows, pauses, annotated, switches):
    starts = [window.start for window in windows]
    work_starts = sorted({window.start for window in windows if window.work and window.opening})
    for pin in pins:
        if pin["phase"] == "thinking_start":
            continue
        at = pin["timestamp"]
        return_index = bisect_right(work_starts, at)
        if return_index == len(work_starts):
            continue
        returned = work_starts[return_index]
        if returned - at > 1800:
            continue
        current_index = bisect_right(starts, at) - 1
        current = windows[current_index] if current_index >= 0 else None
        in_window = current is not None and current.end > at
        manual = covers(annotated, at, returned) > 0
        afk = covers(pauses, at, returned)
        if not manual and ((in_window and current.work) or (not in_window and not afk)):
            continue
        stop = bisect_left(starts, returned)
        indexes = range(max(current_index, 0), stop)
        distracted = any(windows[index].distraction and windows[index].end > at for index in indexes)
        non_work = sum(max(0, min(windows[index].end, returned) - max(windows[index].start, at))
                       for index in indexes if not windows[index].work and not windows[index].distraction)
        span_switches = sum(index in switches and starts[index] >= at for index in indexes)
        wall_seconds = returned - at
        offline = manual or (non_work + afk >= 300 and non_work > 0 and afk > 0 and not distracted
                             and span_switches <= max(2, wall_seconds / 120))
        if not offline and not in_window:
            continue
        attribution = "线下讨论/业务占线" if offline else "切屏/干扰滞留"
        seconds = wall_seconds if offline else wall_seconds - afk
        if seconds <= 0:
            continue
        yield (dict(time_label=pin["time_label"], agent=pin["agent"], event=pin["event"],
                    foreground_app=current.app if in_window else "Offline",
                    lag_seconds=round(seconds, 1), attribution=attribution),
               at, returned, offline)


def sankey_source(app):
    key = app.casefold().removesuffix(".exe")
    return FLOW_APP_NAMES.get(key, re.sub(r"[-_]+", " ", app[:-4]).title() if app.casefold().endswith(".exe") else app)


def sankey_data(triggers, total):
    sources = Counter()
    for (app, _), samples in triggers.items():
        sources[app] += len(samples)
    ranked = sorted(sources, key=lambda app: (-sources[app], app))
    tail = set(ranked[6:])
    grouped = defaultdict(list)
    for (app, target), samples in triggers.items():
        grouped[("src:__other__" if app in tail else "src:" + app, "dst:" + target)].extend(samples)
    nodes = Counter()
    links = []
    for (source, destination), samples in sorted(grouped.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        count = len(samples)
        nodes[source] += count
        nodes[destination] += count
        links.append(dict(source=source, target=destination, count=count,
                          share_percent=percent(count, total),
                          median_preceding_seconds=midpoint([dwell for dwell, _ in samples]),
                          within_30s_of_prompt=sum(near for _, near in samples)))
    return dict(nodes=[dict(id=identifier, label=f"其他应用 ({len(tail)})" if identifier == "src:__other__" else identifier[4:],
                            side="source" if identifier.startswith("src:") else "target", value=value)
                       for identifier, value in nodes.items()], links=links)


def ai_sessions(durations):
    total = sum(sum(values) for values in durations.values())
    sessions = []
    for (category, host, task), values in sorted(durations.items(), key=lambda pair: (-sum(pair[1]), pair[0])):
        spent = sum(values)
        average = spent / len(values)
        sessions.append(dict(category=category, host=host, task=task, active_minutes=minutes(spent),
                             share_percent=percent(spent, total), segments=len(values),
                             avg_dwell_seconds=round(average, 1),
                             over_polling=category == "ai" and len(values) >= 5 and average < 15))
    return sessions


class Analyzer:
    def __init__(self, dataset, mode="live", aw_url=DEFAULT_AW_URL):
        self.mode = mode
        self.aw_url = dataset.get("aw_url", aw_url)
        self.aw_healthy = dataset.get("aw_healthy", mode == "demo")
        self.feeds = collect_feeds(dataset.get("buckets", {}))
        self.annotations = dataset.get("annotations", [])
        self.guard_events = dataset.get("guard_events", [])
        apps = os.environ.get("AW_FOCUS_DISTRACTIONS", DEFAULT_DISTRACTIONS)
        self.distractions = {app.strip().casefold() for app in apps.split(",") if app.strip()}

    def day(self, day):
        start, end = day_bounds(parse_date(day))
        hourly = [dict(hour=f"{hour:02d}", switches=0, flashes=0, distraction_opens=0,
                       deep_minutes=0.0, oom_warning=False) for hour in range(24)]
        annotations = day_annotations(self.annotations, day, start, end)
        annotated = union((row["start"], row["end"]) for row in annotations)
        segments, pins, glances, escapes, lag_episodes, active = [], [], [], [], [], []
        offline_lags, distraction_lags, annotation_windows = [], [], []
        triggers, task_durations = defaultdict(list), defaultdict(list)
        distraction_seconds = 0.0
        for feed in self.feeds.values():
            pauses = union((max(left, start), min(right, end)) for left, right, data in feed["afk"]
                           if data.get("status") == "afk" and max(left, start) < min(right, end))
            windows = list(active_windows(feed["window"], start, end, pauses, self.distractions))
            if annotations:
                annotation_windows.extend(windows)
            local_pins = list(lifecycle(feed["agent"], start, end))
            prompts = [pin["timestamp"] for pin in local_pins if pin["phase"] == "thinking_start"]
            switched, flashed, opened, departures, bursts = traffic(windows, pauses)
            segments.extend(work_segments(windows, switched, bursts, annotated, pauses))
            pins.extend(local_pins)
            opening_indices = {index for index, _ in opened}
            rolling = deque()
            rolling_switches = rolling_opens = 0
            task_session = None
            flow_previous = None
            pause_ends = [right for _, right in pauses]
            for index, window in enumerate(windows):
                active.append((window.start, window.end))
                if window.distraction:
                    distraction_seconds += window.duration
                if window.ai_task:
                    if window.opening or task_session != window.ai_task:
                        task_durations[window.ai_task].append(0.0)
                    task_durations[window.ai_task][-1] += window.duration
                task_session = window.ai_task
                changed, opening = index in switched, index in opening_indices
                if flow_previous is not None:
                    pause = bisect_right(pause_ends, flow_previous.end)
                    if window.start - flow_previous.end > SWITCH_GAP or (pause < len(pauses) and pauses[pause][0] < window.start):
                        flow_previous = None
                if (opening and changed and flow_previous is not None
                        and not flow_previous.distraction and flow_previous.app not in FLOW_DISTRACTIONS):
                    earlier = bisect_right(prompts, window.start)
                    near = earlier > 0 and window.start - prompts[earlier - 1] <= 30
                    triggers[(sankey_source(flow_previous.app), window.app)].append((flow_previous.duration, near))
                app_type = window.app.casefold().removesuffix(".exe")
                if app_type not in FLOW_HELPERS:
                    flow_previous = window
                elif app_type == "screenclippinghost" and window.duration >= 5:
                    flow_previous = None
                if not (changed or opening):
                    continue
                hour = hourly[datetime.fromtimestamp(window.start).hour]
                hour["switches"] += int(changed)
                hour["flashes"] += int(index in flashed)
                hour["distraction_opens"] += int(opening)
                rolling.append((window.start, changed, opening))
                rolling_switches += changed
                rolling_opens += opening
                while window.start - rolling[0][0] > 1800:
                    _, old_switch, old_open = rolling.popleft()
                    rolling_switches -= old_switch
                    rolling_opens -= old_open
                if rolling_switches >= 35 and rolling_opens >= 4:
                    hour["oom_warning"] = True
            glances.extend(duration for _, duration in opened)
            for at in prompts:
                index = bisect_left(departures, at)
                if index < len(departures) and departures[index] - at <= 60:
                    escapes.append(departures[index] - at)
            for episode, left, right, offline in idle_lags(local_pins, windows, pauses, annotated, switched):
                lag_episodes.append((left, episode))
                if offline:
                    offline_lags.append((left, right))
                else:
                    distraction_lags.extend(subtract(left, right, pauses, pause_ends))

        segments.extend(annotation_segments(annotations, annotation_windows))
        segments.sort(key=lambda row: (row["start"], row["end"]))
        for row in segments:
            row.update(duration_seconds=round(row["end"] - row["start"], 1),
                       start_label=label(row["start"]), end_label=label(row["end"]))
        deep = [row for row in segments if row["kind"] == "deep_focus"]
        focused = [row for row in segments if row["kind"] == "focused_work"]
        deep_intervals = union((row["start"], row["end"]) for row in deep)
        focused_intervals = union((row["start"], row["end"]) for row in focused)
        # UTC hour steps preserve elapsed time on 23- and 25-hour local days.
        at = start
        while at < end:
            stop = min(at + 3600, end)
            hourly[datetime.fromtimestamp(at).hour]["deep_minutes"] += covers(deep_intervals, at, stop) / 60
            at = stop
        for hour in hourly:
            hour["deep_minutes"] = round(hour["deep_minutes"], 1)
        active_seconds = covers(union(active), start, end)
        prompt_count = sum(pin["phase"] == "thinking_start" for pin in pins)
        switches = sum(hour["switches"] for hour in hourly)
        guard = Counter()
        for row in self.guard_events:
            try:
                at = timestamp(row["timestamp"])
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if start <= at < end:
                event = str(row.get("event") or row.get("outcome") or "")
                guard[event] += 1
                if row.get("circuit_breaker") or event in {"circuit_break", "circuit_breaker"}:
                    guard["breaks"] += 1
                    hourly[datetime.fromtimestamp(at).hour]["oom_warning"] = True
        kpis = dict(
            active_minutes=minutes(active_seconds), deep_focus_minutes=minutes(covers(deep_intervals, start, end)),
            deep_focus_blocks=len(deep), focused_work_minutes=minutes(covers(focused_intervals, start, end)),
            focused_work_blocks=len(focused), distraction_opens=len(glances),
            distraction_minutes=minutes(distraction_seconds), median_distraction_seconds=midpoint(glances),
            short_glance_rate=percent(sum(duration < 15 for duration in glances), len(glances)),
            switches_per_hour=round(switches * 3600 / active_seconds, 1) if active_seconds else 0.0,
            micro_switch_ratio=percent(sum(hour["flashes"] for hour in hourly), switches),
            agent_prompts=prompt_count, escape_rate_15s=percent(sum(delay <= 15 for delay in escapes), prompt_count),
            escape_rate_60s=percent(len(escapes), prompt_count), median_escape_seconds=midpoint(escapes),
            distraction_lag_minutes=minutes(covers(union(distraction_lags), start, end)),
            offline_hold_minutes=minutes(covers(union(offline_lags), start, end)),
            guard_esc_saves=guard["dismissed_esc"], guard_allowed=guard["allowed"],
            guard_circuit_breaks=guard["breaks"],
        )
        if active_seconds:
            focus_tail = (f"形成 {len(deep)} 段深水区专注。"
                          if deep else
                          f"形成 0 段 ≥20 分钟深水区（另有 {len(focused)} 段 2–20 分钟沉浸专注，共 {kpis['focused_work_minutes']:g} 分钟）。"
                          if focused else
                          "形成 0 段深度专注。")
            diagnosis = f"每小时切换 {kpis['switches_per_hour']:g} 次，打开干扰应用 {len(glances)} 次，{focus_tail}"
            if prompt_count:
                diagnosis += f"提交提示词后 60 秒内切离工作应用的比例为 {kpis['escape_rate_60s']:g}%。"
        else:
            diagnosis = "当天没有可分析的前台活动记录。"
        visible = [*active, *annotated]
        return dict(
            date=day, mode=self.mode, diagnosis=diagnosis, kpis=kpis,
            sankey=sankey_data(triggers, len(glances)),
            timeline=dict(day_start_epoch=start, day_end_epoch=end,
                          active_span_start=min((left for left, _ in visible), default=start),
                          active_span_end=max((right for _, right in visible), default=start),
                          segments=segments, agent_pins=sorted(pins, key=lambda pin: pin["timestamp"]),
                          annotations=annotations),
            ai_sessions=ai_sessions(task_durations),
            lag_episodes=[episode for _, episode in sorted(lag_episodes, key=lambda item: item[0])],
            hourly=hourly,
        )

    def dates(self, reports):
        fields = ("active_minutes", "deep_focus_minutes", "switches_per_hour", "micro_switch_ratio",
                  "distraction_opens", "guard_esc_saves", "guard_allowed")
        days = []
        for day, report in sorted(reports.items()):
            days.append(dict(date=day, **{key: report["kpis"][key] for key in fields},
                             oom_hours=sum(hour["oom_warning"] for hour in report["hourly"])))
        selected = next((row["date"] for row in reversed(days) if row["active_minutes"]),
                        days[-1]["date"] if days else date.today().isoformat())
        return dict(mode=self.mode, aw_url=self.aw_url, aw_healthy=self.aw_healthy,
                    selected_date=selected, days=days)
