"""Load and analyze local ActivityWatch, agent lifecycle and guard events."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import ipaddress
import json
import math
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import sqlite3
from statistics import median
import sys
from urllib.parse import quote, unquote, urlencode, urlsplit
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
    "chrome": "Chrome", "google chrome": "Chrome", "chromium": "Chrome",
    "msedge": "Edge", "edge": "Edge", "microsoft edge": "Edge",
    "firefox": "Firefox", "mozilla firefox": "Firefox", "brave": "Brave",
    "safari": "Safari", "arc": "Arc", "vivaldi": "Vivaldi", "opera": "Opera", "browser": "Browser",
    "obsidian": "Obsidian", "wps": "WPS Office", "wpspdf": "WPS Office",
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
            "firefox", "mozilla firefox", "brave", "safari", "arc", "vivaldi", "opera", "chromium"}
CHROMIUM_TAGS = {"chrome", "edge", "brave", "arc", "vivaldi", "opera"}
WORK_APPS = {"code", "visual studio code", "devenv", "idea", "idea64", "pycharm", "pycharm64",
             "terminal", "windowsterminal", "windows terminal", "wt", "pwsh", "powershell",
             "iterm2", "gnome-terminal", "vim", "nvim", "obsidian", "notion", "winword",
             "wps", "wpspdf", "pages", "libreoffice", "soffice", "docs", "document"}
AUX_APPS = {"clash-verge", "clash verge", "clash", "v2rayn", "flclash", "fleurdict", "eudic",
            "goldendict", "1password", "bitwarden", "keepassxc", "snipaste", "pixpin",
            "everything", "listary", "powertoys"}
WEB_AUX_DOMAINS = {"translate.google.com", "deepl.com", "fanyi.baidu.com", "fanyi.youdao.com"}
VALID_RULE_ROLES = {"work", "aux", "distraction"}
SHELL_TITLES = {"", "系统托盘溢出窗口。", "系统托盘溢出窗口", "任务栏", "taskbar",
                "system tray", "notification area", "新通知"}
NEWTAB_TITLES = {"", "新标签页", "new tab", "无标题", "untitled", "空白页", "about:blank", "start page"}
WEB_AI_DOMAINS = {
    "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "claude.ai": "Claude",
    "gemini.google.com": "Gemini", "aistudio.google.com": "Google AI Studio",
    "notebooklm.google.com": "NotebookLM", "chat.deepseek.com": "DeepSeek",
    "grok.com": "Grok", "perplexity.ai": "Perplexity", "copilot.microsoft.com": "Copilot",
    "kimi.moonshot.cn": "Kimi", "kimi.com": "Kimi", "tongyi.aliyun.com": "Qwen",
    "qianwen.com": "Qwen", "chat.qwen.ai": "Qwen", "doubao.com": "Doubao",
    "yuanbao.tencent.com": "Yuanbao", "poe.com": "Poe", "v0.dev": "v0",
    "bolt.new": "Bolt", "lovable.dev": "Lovable",
}
WEB_DISTRACTION_DOMAINS = {
    "x.com": "X", "twitter.com": "X", "bilibili.com": "Bilibili", "b23.tv": "Bilibili",
    "youtube.com": "YouTube", "youtu.be": "YouTube", "zhihu.com": "Zhihu",
    "xiaohongshu.com": "小红书", "xhslink.com": "小红书", "weibo.com": "Weibo",
    "weibo.cn": "Weibo", "douyin.com": "抖音", "tiktok.com": "TikTok",
    "reddit.com": "Reddit", "instagram.com": "Instagram", "facebook.com": "Facebook",
    "threads.net": "Threads", "twitch.tv": "Twitch", "tieba.baidu.com": "贴吧",
    "douban.com": "豆瓣", "hupu.com": "虎扑", "nga.cn": "NGA",
    "iqiyi.com": "爱奇艺", "youku.com": "优酷", "v.qq.com": "腾讯视频", "netflix.com": "Netflix",
}
WEB_WORK_DOMAINS = {
    "github.com", "github.io", "gitlab.com", "bitbucket.org", "gitee.com", "gitcode.com",
    "codeberg.org", "sourceforge.net", "sr.ht", "huggingface.co", "kaggle.com",
    "colab.research.google.com", "replit.com", "codesandbox.io", "stackblitz.com",
    "codepen.io", "jsfiddle.net", "stackoverflow.com", "stackexchange.com", "serverfault.com",
    "superuser.com", "askubuntu.com", "segmentfault.com", "npmjs.com", "pypi.org",
    "crates.io", "pkg.go.dev", "mvnrepository.com", "nuget.org", "rubygems.org",
    "hub.docker.com", "vercel.com", "cloudflare.com", "netlify.com", "render.com",
    "railway.app", "fly.io", "supabase.com", "neon.tech", "planetscale.com",
    "firebase.google.com", "console.cloud.google.com", "cloud.google.com", "aws.amazon.com",
    "console.aws.amazon.com", "portal.azure.com", "azure.microsoft.com", "aliyun.com",
    "alibabacloud.com", "cloud.tencent.com", "volcengine.com", "platform.openai.com",
    "openai.com", "anthropic.com", "docs.anthropic.com", "console.anthropic.com",
    "platform.deepseek.com", "openrouter.ai", "together.ai", "groq.com", "replicate.com",
    "grafana.com", "sentry.io", "datadoghq.com", "linear.app", "developer.mozilla.org",
    "learn.microsoft.com", "developer.apple.com", "developer.android.com",
    "developer.chrome.com", "web.dev", "w3.org", "ietf.org", "rfc-editor.org",
    "python.org", "rust-lang.org", "go.dev", "nodejs.org", "typescriptlang.org",
    "react.dev", "vuejs.org", "svelte.dev", "nextjs.org", "tailwindcss.com", "vite.dev",
    "astro.build", "pytorch.org", "tensorflow.org", "scikit-learn.org", "langchain.com",
    "llamaindex.ai", "activitywatch.net", "readthedocs.io", "readthedocs.org", "gitbook.io",
    "mintlify.app", "docusaurus.io", "arxiv.org", "openreview.net", "scholar.google.com",
    "semanticscholar.org", "acm.org", "ieee.org", "springer.com", "sciencedirect.com",
    "nature.com", "research.google", "deepmind.google", "wikipedia.org", "juejin.cn",
    "cnblogs.com", "csdn.net", "infoq.cn", "infoq.com", "oschina.net", "medium.com",
    "substack.com", "dev.to", "hashnode.dev", "docs.google.com", "drive.google.com",
    "sheets.google.com", "slides.google.com", "notion.so", "notion.site", "feishu.cn",
    "larksuite.com", "dingtalk.com", "yuque.com", "kdocs.cn", "wps.cn", "docs.qq.com",
    "exmail.qq.com", "shimo.im", "atlassian.net", "atlassian.com", "trello.com",
    "asana.com", "monday.com", "clickup.com", "miro.com", "figma.com", "excalidraw.com",
    "mermaid.live", "draw.io", "diagrams.net",
}
CODE_FORGE_DOMAINS = {"github.com", "gitlab.com", "gitee.com", "bitbucket.org", "codeberg.org", "huggingface.co"}
FORGE_RESERVED_ROOTS = {
    "settings", "notifications", "explore", "trending", "marketplace", "pulls", "issues",
    "orgs", "users", "topics", "search", "login", "signup", "pricing", "features", "about",
    "new", "codespaces", "sponsors", "dashboard", "stars", "gist",
}
WORK_SUBDOMAIN_PREFIXES = {
    "docs", "doc", "developer", "developers", "dev", "api", "wiki", "kb", "manual",
    "reference", "spec", "specs", "rfc", "paper", "papers", "research", "engineering",
    "console", "dashboard", "admin", "monitor", "grafana", "gitlab", "jira", "confluence",
}
WORK_PATH_PREFIXES = (
    "docs", "doc", "documentation", "reference", "api", "manual", "guide", "guides",
    "tutorial", "tutorials", "spec", "specs", "research", "paper", "papers", "blog",
    "posts", "articles", "rfc",
)
SEARCH_ENGINES = {
    "google.com": "/search", "bing.com": "/search", "baidu.com": "/s",
    "duckduckgo.com": "/", "kagi.com": "/search",
}
GENERIC_AI_TITLES = {
    "", "new chat", "新对话", "新建对话", "chatgpt", "claude", "gemini", "google gemini",
    "google ai studio", "ai studio", "notebooklm", "deepseek", "grok", "perplexity",
    "copilot", "kimi", "qwen", "doubao", "poe",
}
AI_BRAND_SUFFIX = re.compile(
    r"\s+[-|·]\s+(?:Google\s+Gemini|Gemini|Google\s+AI\s+Studio|ChatGPT|Claude|DeepSeek|Grok|Perplexity|Copilot|Kimi|NotebookLM)$",
    re.I,
)
WEB_AI = re.compile(
    r"(?:\b(?:ChatGPT|Claude|Gemini|DeepSeek|Grok|Copilot|Perplexity|NotebookLM|Kimi|Doubao)\b"
    r"|Google\s+AI\s+Studio|\bAI\s+Studio\b|豆包|通义千问|腾讯元宝)",
    re.I,
)
WEB_DISTRACTION = re.compile(
    r"(?:(?:^|/\s*|[-|·]\s*)(?:X|Twitter|bilibili|哔哩哔哩|YouTube|知乎|小红书|微博|抖音|TikTok|Reddit)$|\bTwitter$)",
    re.I,
)
WEB_WORK = re.compile(
    r"(?:\b(?:Google\s+Docs|Notion|GitHub|GitLab|Documentation|Stack\s+Overflow|ArXiv|Hugging\s+Face"
    r"|ActivityWatch|Sub2API|Feishu|Jira|Confluence|Figma|Linear|Grafana|PDF|RFC|localhost)\b"
    r"|127\.0\.0\.1|AW\s+Agent\s+Focus|飞书|语雀|技术设计|架构|方案|文档|接口|联调|运维|监控|看板|遥测|简历|面试)",
    re.I,
)
BROWSER_SUFFIX = re.compile(
    r"\s+-\s+(?:Google Chrome|Microsoft Edge|Mozilla Firefox|Brave|Safari|Arc|Vivaldi|Opera|Chromium)(?:\s+-\s+.*)?$",
    re.I,
)
OBSIDIAN_SUFFIX = re.compile(r"\s+-\s+Obsidian(?:\s+v?[\d.]+.*)?$", re.I)
VSCODE_SUFFIX = re.compile(r"\s+-\s+Visual Studio Code(?:\s+-\s+Insiders)?$", re.I)
WPS_SUFFIX = re.compile(r"\s+-\s+WPS(?:\s+Office|\s+PDF)?$", re.I)
URL = re.compile(r"https?://\S+", re.I)
TAB_BADGE_PREFIX = re.compile(r"^\(\d+\)\s*")
TOPIC_TERM_RE = re.compile(r"[a-z][a-z0-9_-]{4,}")
BUSINESS_CODE_RE = re.compile(r"(?<![a-z0-9])(?:[a-z]{2,12}[-_]\d{2,}|[a-z]{2,8}\d{5,})(?![a-z0-9])")
BUSINESS_LABEL_RE = re.compile(r"(工单|订单|报表|单据|合同|批次|tickets?|orders?|issues?)\s*(?:号|编号|id)?[ /#：:]*([0-9]{4,})")
TASK_FILE_RE = re.compile(r"[\w.-]{3,}\.(?:xlsx?|docx?|pdf|csv|pptx?|md|txt|py|js|ts|java|sql|dwg|step|json)\b")
CHINESE_PHRASE_RE = re.compile(r"[\u4e00-\u9fff]{4,}")
PHASES = {
    "userpromptsubmit": "thinking_start", "beforesubmitprompt": "thinking_start",
    "stop": "turn_end", "stopfailure": "turn_end", "interrupt": "turn_end",
    "permissionrequest": "blocked_waiting", "notification": "blocked_waiting",
}
SWITCH_GAP = 15
HEATMAP_WEEKS = 53


def parse_date(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("date must use YYYY-MM-DD")
    return day


def heatmap_dates_for(anchor_day, weeks=HEATMAP_WEEKS):
    current_monday = anchor_day - timedelta(days=anchor_day.weekday())
    start_monday = current_monday - timedelta(weeks=max(1, weeks) - 1)
    span = (anchor_day - start_monday).days + 1
    return [(start_monday + timedelta(days=offset)).isoformat() for offset in range(span)]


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


def bucket_kind(name, bucket_type=None):
    lower = str(name or "").casefold()
    if (lower == "aw-watcher-web" or lower.startswith(("aw-watcher-web-", "aw-watcher-web_"))
            or str(bucket_type or "").casefold() == "web.tab.current"):
        return "web"
    for kind in ("window", "afk", "agent"):
        prefix = f"aw-watcher-{kind}"
        if lower == prefix or lower.startswith(prefix + "_"):
            return kind
    return None


def web_bucket_browser(name, client=""):
    source = f"{name} {client}".casefold()
    for token, tag in (
        ("firefox", "firefox"), ("safari", "safari"), ("edge", "edge"), ("brave", "brave"),
        ("vivaldi", "vivaldi"), ("opera", "opera"), ("arc", "arc"), ("chromium", "chrome"), ("chrome", "chrome"),
    ):
        if f"web-{token}" in source:
            return tag
    return "any"


def app_browser_tag(app_type):
    if app_type in {"msedge", "edge", "microsoft edge"}:
        return "edge"
    if app_type in {"firefox", "mozilla firefox"}:
        return "firefox"
    if app_type == "safari":
        return "safari"
    if app_type in {"brave", "arc", "vivaldi", "opera"}:
        return app_type
    if app_type in {"chrome", "google chrome", "chromium"}:
        return "chrome"
    return "any"


def read_api(url, start, end):
    def get(path):
        with urlopen(url + "/api/0/buckets/" + path, timeout=2) as response:
            return json.load(response)

    bounds = urlencode({
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "end": datetime.fromtimestamp(end, timezone.utc).isoformat(),
    })
    previous = urlencode({'end': datetime.fromtimestamp(start, timezone.utc).isoformat(), 'limit': 1})
    buckets = {}
    for name, meta in get('').items():
        kind = bucket_kind(name, meta.get('type')) if isinstance(meta, dict) else None
        if not kind:
            continue
        path = f"{quote(name, safe='')}/events?"
        query = bounds
        if kind == 'afk':
            for event in get(path + previous):
                left = timestamp(event['timestamp'])
                if left < start and event['data'].get('status') == 'afk' and left + float(event['duration']) >= start - .001:
                    query = urlencode({'start': datetime.fromtimestamp(left - 1, timezone.utc).isoformat(),
                                       'end': datetime.fromtimestamp(end, timezone.utc).isoformat()})
        buckets[name] = {**meta, 'events': get(path + query)}
    return buckets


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
        raise ValueError(f"{path.name} must contain a list")
    return rows


def normalize_rule_target(kind, target):
    text = str(target or "").strip().casefold()
    if not text:
        return ""
    if kind == "domain":
        text = text.lstrip(".").removeprefix("www.").split("/", 1)[0]
    elif kind == "app":
        text = ntpath.basename(text).removesuffix(".exe").strip()
    return text


def read_domain_rules(path):
    empty_rules = {"domains": {}, "apps": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, OSError, ValueError):
        return empty_rules
    if not isinstance(raw, dict):
        return empty_rules
    cleaned = {"domains": {}, "apps": {}}
    for section, kind in (("domains", "domain"), ("apps", "app")):
        mapping = raw.get(section)
        if not isinstance(mapping, dict):
            continue
        for key, role in mapping.items():
            norm_key = normalize_rule_target(kind, key)
            norm_role = str(role or "").strip().casefold()
            if norm_key and norm_role in VALID_RULE_ROLES:
                cleaned[section][norm_key] = norm_role
    return cleaned


def fingerprint(value):
    return sha256(value.encode('utf-8')).hexdigest()[:24]


def local_file_key(path):
    # Normalize the /C:/... form of a file URL and the native T3 path alike.
    if re.match(r"^/[a-zA-Z]:[/\\]", path):
        path = path[1:]
    return fingerprint(ntpath.normcase(ntpath.normpath(path)))


def read_t3_lifecycle(start, end, db_path=None, thread_index=None, objectives=None):
    """Read local T3 Code turn lifecycle timestamps in read-only mode without message content or account IDs."""
    env_db = os.environ.get("AW_FOCUS_T3_DB")
    if env_db is not None and env_db.strip().casefold() in {"", "0", "none", "off", "false"}:
        return []
    path = Path(env_db).expanduser() if env_db else (db_path or (Path.home() / ".t3/userdata/statev2.sqlite"))
    if not path.is_file():
        return []
    lower_iso = datetime.fromtimestamp(max(0.0, start - 7200), timezone.utc).isoformat().replace("+00:00", "Z")
    upper_iso = datetime.fromtimestamp(end + 60, timezone.utc).isoformat().replace("+00:00", "Z")
    events = []
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.0)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if objectives is not None:
                try:
                    objectives.read(conn, tables, start, end)
                except (sqlite3.Error, TypeError, ValueError, OverflowError, OSError):
                    # Legacy T3 versions need only the original lifecycle tables.
                    objectives.reset()
            if thread_index is not None and 'orchestration_v2_projection_threads' in tables:
                for thread, title, alias, root in conn.execute('''
                    SELECT t.thread_id, t.title, p.title, p.workspace_root
                    FROM orchestration_v2_projection_threads t
                    LEFT JOIN projection_projects p ON p.project_id = t.project_id
                '''):
                    if not thread or not title:
                        continue
                    for project in {alias, ntpath.basename((root or '').rstrip('\\/'))}:
                        if project:
                            key = fingerprint(clean(f'{project} / {title}').casefold())
                            thread_index.setdefault(key, set()).add(fingerprint(thread))
            if "orchestration_v2_projection_runs" in tables:
                for run_id, thread, status, requested_at, completed_at, proj_title, ws_root in conn.execute(
                    """
                    SELECT r.run_id, r.thread_id, r.status, r.requested_at, r.completed_at, p.title, p.workspace_root
                    FROM orchestration_v2_projection_runs r
                    LEFT JOIN orchestration_v2_projection_threads t ON t.thread_id = r.thread_id
                    LEFT JOIN projection_projects p ON p.project_id = t.project_id
                    WHERE (r.requested_at >= ? AND r.requested_at <= ?)
                       OR (r.completed_at IS NOT NULL AND r.completed_at >= ? AND r.completed_at <= ?)
                    """,
                    (lower_iso, upper_iso, lower_iso, upper_iso),
                ):
                    project = ntpath.basename(str(ws_root).rstrip("\\/")) if ws_root else clean(proj_title or "")
                    session_id = 't3:' + fingerprint(str(run_id))
                    thread_key = fingerprint(thread) if thread else ''
                    if requested_at:
                        try:
                            req_ts = timestamp(requested_at.replace("Z", "+00:00"))
                            if start <= req_ts < end:
                                events.append({
                                    "timestamp": req_ts,
                                    "duration": 0.0,
                                    "data": {
                                        "agent": "T3 Code",
                                        "event": "UserPromptSubmit",
                                        "phase": "thinking_start",
                                        "session_id": session_id,
                                        "thread_key": thread_key,
                                        "project": project,
                                    },
                                })
                        except (TypeError, ValueError, OSError):
                            pass
                    if completed_at:
                        try:
                            done_ts = timestamp(completed_at.replace("Z", "+00:00"))
                            if start <= done_ts < end:
                                st = str(status or "").casefold()
                                ev_name = ("StopFailure" if st == "failed"
                                           else "Interrupt" if st in {"cancelled", "canceled", "interrupted"}
                                           else "Stop")
                                events.append({
                                    "timestamp": done_ts,
                                    "duration": 0.0,
                                    "data": {
                                        "agent": "T3 Code",
                                        "event": ev_name,
                                        "phase": "turn_end",
                                        "session_id": session_id,
                                        "thread_key": thread_key,
                                        "project": project,
                                    },
                                })
                        except (TypeError, ValueError, OSError):
                            pass
            if "orchestration_v2_projection_runtime_requests" in tables:
                for req_id, thread, created_at, proj_title, ws_root in conn.execute(
                    """
                    SELECT r.runtime_request_id, r.thread_id, r.created_at, p.title, p.workspace_root
                    FROM orchestration_v2_projection_runtime_requests r
                    LEFT JOIN orchestration_v2_projection_threads t ON t.thread_id = r.thread_id
                    LEFT JOIN projection_projects p ON p.project_id = t.project_id
                    WHERE r.created_at >= ? AND r.created_at <= ?
                    """,
                    (lower_iso, upper_iso),
                ):
                    if not created_at:
                        continue
                    try:
                        req_ts = timestamp(created_at.replace("Z", "+00:00"))
                    except (TypeError, ValueError, OSError):
                        continue
                    if start <= req_ts < end:
                        project = ntpath.basename(str(ws_root).rstrip("\\/")) if ws_root else clean(proj_title or "")
                        events.append({
                            "timestamp": req_ts,
                            "duration": 0.0,
                            "data": {
                                "agent": "T3 Code",
                                "event": "PermissionRequest",
                                "phase": "blocked_waiting",
                                "session_id": 't3req:' + fingerprint(str(req_id)),
                                "thread_key": fingerprint(thread) if thread else '',
                                "project": project,
                            },
                        })
    except (OSError, sqlite3.Error, ValueError):
        return []
    return events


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
    from aw_agent_focus.integrations.t3_objectives import T3Objectives
    objectives = T3Objectives()
    thread_index = {}
    t3_events = read_t3_lifecycle(start, end, thread_index=thread_index, objectives=objectives)
    if t3_events:
        buckets.setdefault("aw-watcher-agent_unknown", {"hostname": "unknown", "events": []})["events"].extend(t3_events)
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
                thread_index=thread_index, t3_objectives=objectives, task_reviews=read_annotations(primary / 'task_reviews.json'),
                annotations=read_annotations(primary / "annotations.json"),
                domain_rules=read_domain_rules(primary / "domain_rules.json"),
                t3_probe=bool(t3_events) or (Path.home() / ".t3/userdata/statev2.sqlite").is_file(),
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
    if right <= left or not intervals:
        return 0
    total = 0
    for start, end in intervals:
        if end > left and start < right:
            a = start if start > left else left
            b = end if end < right else right
            if b > a:
                total += b - a
    return total


def minutes(seconds):
    return round(seconds / 60, 1)


def percent(count, total):
    return round(100 * count / total, 1) if total else 0.0


def midpoint(values):
    return round(median(values), 1) if values else 0.0


def label(at, seconds=True):
    return datetime.fromtimestamp(at).strftime("%H:%M:%S" if seconds else "%H:%M")


def parse_domain_overrides(work_env=None, distraction_env=None):
    work_raw = os.environ.get("AW_FOCUS_WEB_WORK", "") if work_env is None else work_env
    dist_raw = os.environ.get("AW_FOCUS_WEB_DISTRACTIONS", "") if distraction_env is None else distraction_env
    work_domains = {
        part.strip().casefold().lstrip(".").removeprefix("www.")
        for part in work_raw.split(",") if part.strip()
    }
    distraction_domains = {}
    for item in dist_raw.split(","):
        item = item.strip()
        if not item:
            continue
        domain, sep, custom = item.partition("=")
        domain = domain.strip().casefold().lstrip(".").removeprefix("www.")
        if domain:
            distraction_domains[domain] = custom.strip() if sep and custom.strip() else domain
    return work_domains, distraction_domains


def domain_suffixes(host):
    parts = [part for part in host.split(".") if part]
    for index in range(len(parts)):
        yield ".".join(parts[index:])


def lookup_domain(host, mapping):
    for candidate in domain_suffixes(host):
        if candidate in mapping:
            return candidate, mapping[candidate]
    return None, None


def domain_in(host, domains):
    return any(candidate in domains for candidate in domain_suffixes(host))


def classify_web_url(raw_url, page_title, browser_label, work_overrides=frozenset(),
                     distraction_overrides=None, aux_overrides=frozenset()):
    """Parse an aw-watcher-web URL without retaining query, fragment or credentials."""
    distraction_overrides = distraction_overrides or {}
    text = str(raw_url or "").strip()
    if not text:
        return None
    forced_work = False
    if text.casefold().startswith("view-source:"):
        text = text[12:].strip()
        forced_work = True
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    scheme = parts.scheme.casefold()
    title = clean(BROWSER_SUFFIX.sub("", page_title or ""))
    if scheme == "devtools":
        label_title = title or "DevTools"
        return dict(kind="work", app=browser_label, title=f"devtools / {label_title}",
                    task=("work", browser_label, "devtools"), display_task=f"devtools / {label_title}",
                    context=("web-work", browser_label.casefold(), "devtools"), transient_newtab=False)
    if scheme in {"chrome", "edge", "brave", "vivaldi", "opera", "about", "chrome-extension", "moz-extension"}:
        target = (parts.netloc or parts.path).strip("/").casefold()
        if target in {"newtab", "blank", "home", "startpageshared"} or title.casefold() in NEWTAB_TITLES:
            return dict(kind="neutral", app=browser_label, title=title or "New Tab",
                        task=None, display_task="", context=("web-internal", browser_label.casefold(), "newtab"),
                        transient_newtab=True)
        if target in {"inspect", "tracing", "net-internals", "webrtc-internals", "gpu", "serviceworker-internals"}:
            display = f"{scheme}://{target}"
            return dict(kind="work", app=browser_label, title=display,
                        task=("work", browser_label, display), display_task=display,
                        context=("web-work", browser_label.casefold(), display), transient_newtab=False)
        return dict(kind="neutral", app=browser_label, title=title or f"{scheme}://{target}",
                    task=None, display_task="", context=("web-internal", browser_label.casefold(), target or scheme),
                    transient_newtab=False)
    if scheme == "file":
        filename = PurePosixPath(unquote(parts.path or "")).name or title or "Local Document"
        display = f"local-file / {clean(filename)}"
        return dict(kind="work", app=browser_label, title=display,
                    task=("work", browser_label, f"local-file::{clean(filename)}"), display_task=display,
                    context=("web-work", browser_label.casefold(), f"local-file::{clean(filename).casefold()}"),
                    transient_newtab=False)
    if scheme not in {"http", "https"}:
        return None

    hostname = (parts.hostname or "").casefold().strip(".")
    if not hostname:
        return None
    host = hostname[4:] if hostname.startswith("www.") and "." in hostname[4:] else hostname
    try:
        port = parts.port
    except ValueError:
        port = None
    segments = [clean(unquote(seg)) for seg in parts.path.split("/") if seg and seg not in {".", ".."}]
    lower_segments = [seg.casefold() for seg in segments]

    local_scope = None
    if host in {"localhost", "0.0.0.0"} or host.endswith((".localhost", ".local", ".internal", ".lan", ".test", ".home.arpa")):
        local_scope = f"localhost:{port}" if port and host in {"localhost", "0.0.0.0"} else (f"{host}:{port}" if port else host)
    else:
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_loopback:
                local_scope = f"localhost:{port}" if port else "localhost"
            elif ip.is_private or ip.is_link_local:
                local_scope = f"intranet:{port}" if port else "intranet"
        except ValueError:
            if "." not in host and host.isalnum():
                local_scope = f"{host}:{port}" if port else host

    # Check user overrides first (work / aux overrides beat default distractions)
    user_work = domain_in(host, work_overrides)
    user_aux = not user_work and domain_in(host, aux_overrides)
    _, user_distraction = (None, None) if (user_work or user_aux) else lookup_domain(host, distraction_overrides)
    if user_distraction:
        label_dist = DISTRACTION_LABELS.get(user_distraction.casefold(), user_distraction)
        return dict(kind="distraction", app=label_dist, title=title or host,
                    task=None, display_task="", rule_target=("domain", host),
                    context=("web-distraction", label_dist.casefold(), host), transient_newtab=False)

    # Web AI hosts (including x.com/i/grok and github.com/copilot)
    _, ai_brand = lookup_domain(host, WEB_AI_DOMAINS)
    if not ai_brand and host in {"x.com", "twitter.com"} and lower_segments[:2] == ["i", "grok"]:
        ai_brand = "Grok"
    elif not ai_brand and host == "github.com" and lower_segments[:1] == ["copilot"]:
        ai_brand = "Copilot"
    if ai_brand:
        ai_host = f"{browser_label} (Web AI)"
        thread_tail = "/".join(lower_segments[:3])
        thread_scope = f"{host}/{thread_tail}" if thread_tail else host
        cleaned_ai = AI_BRAND_SUFFIX.sub("", title).strip()
        generic = cleaned_ai.casefold() in GENERIC_AI_TITLES
        topic = "新对话" if generic else cleaned_ai
        display = f"{ai_brand} / {topic}"
        return dict(kind="ai", app=ai_host, title=display,
                    task=("ai", ai_host, f"{ai_brand}::{thread_scope}"), display_task=display,
                    generic_title=generic,
                    context=("web-ai", ai_host.casefold(), thread_scope), transient_newtab=False)

    if not user_work and not user_aux and not local_scope:
        _, dist_label = lookup_domain(host, WEB_DISTRACTION_DOMAINS)
        if dist_label:
            return dict(kind="distraction", app=dist_label, title=title or host,
                        task=None, display_task="", rule_target=("domain", host),
                        context=("web-distraction", dist_label.casefold(), host), transient_newtab=False)

    matched_forge, _ = lookup_domain(host, {d: d for d in CODE_FORGE_DOMAINS})
    if matched_forge and len(segments) >= 2 and lower_segments[0] not in FORGE_RESERVED_ROOTS:
        site_scope = f"{matched_forge}/{segments[0]}/{segments[1]}"
    elif local_scope:
        site_scope = local_scope
    else:
        site_scope = f"{host}:{port}" if port and port not in {80, 443} else host

    if user_aux or (not user_work and domain_in(host, WEB_AUX_DOMAINS)):
        aux_title = f"{site_scope} / {title}" if title and title.casefold() != site_scope.casefold() else site_scope
        return dict(kind="aux", app=browser_label, title=aux_title,
                    task=None, display_task="", rule_target=("domain", host),
                    context=("web-aux", browser_label.casefold(), site_scope.casefold()), transient_newtab=False)

    first_label = host.split(".", 1)[0]
    raw_path = parts.path.casefold()
    search_prefix = next((prefix for domain, prefix in SEARCH_ENGINES.items() if domain_in(host, {domain})), None)
    is_search = bool(search_prefix and (search_prefix == "/" and segments or raw_path.startswith(search_prefix)))
    is_work = bool(
        forced_work or user_work or local_scope or is_search
        or domain_in(host, WEB_WORK_DOMAINS)
        or first_label in WORK_SUBDOMAIN_PREFIXES
        or (lower_segments and lower_segments[0] in WORK_PATH_PREFIXES)
        or raw_path.endswith((".pdf", ".md", ".ipynb"))
        or WEB_WORK.search(title)
    )
    if is_work:
        page_label = title if title and title.casefold() != site_scope.casefold() else ""
        if page_label:
            display = page_label if page_label.casefold().startswith(site_scope.casefold() + " / ") else f"{site_scope} / {page_label}"
            generic = False
        else:
            tail = "/".join(segments[:2])
            display = f"{site_scope} / {tail}" if tail and not site_scope.endswith(tail) else site_scope
            generic = True
        return dict(kind="work", app=browser_label, title=display,
                    task=("work", browser_label, site_scope), display_task=display,
                    generic_title=generic, rule_target=("domain", host),
                    context=("web-work", browser_label.casefold(), site_scope.casefold()), transient_newtab=False)

    neutral_title = f"{site_scope} / {title}" if title and title.casefold() != site_scope.casefold() else site_scope
    return dict(kind="neutral", app=browser_label, title=neutral_title,
                task=None, display_task="", rule_target=("domain", host),
                context=("web-neutral", browser_label.casefold(), site_scope.casefold()), transient_newtab=False)


def normalize_match_title(value):
    stripped = TAB_BADGE_PREFIX.sub("", BROWSER_SUFFIX.sub("", str(value or ""))).strip().casefold()
    return " ".join(stripped.split())


def titles_compatible(window_title, tab_title):
    left, right = normalize_match_title(window_title), normalize_match_title(tab_title)
    if not left or not right:
        return False
    return left == right or left in right or right in left


def prepare_web_tabs(web_events):
    grouped = defaultdict(list)
    for item in web_events:
        left, right, data = item[0], item[1], item[2]
        browser_tag = item[3] if len(item) > 3 else "any"
        url = str(data.get("url") or "").strip()
        if not url:
            continue
        grouped[browser_tag].append([left, max(left, right), url, str(data.get("title") or "").strip()])
    prepared = {}
    for tag, rows in grouped.items():
        rows.sort(key=lambda row: (row[0], row[1]))
        merged = []
        for index, (left, right, url, title) in enumerate(rows):
            next_start = rows[index + 1][0] if index + 1 < len(rows) else float("inf")
            right = min(right, next_start)
            if merged and merged[-1][2] == url and merged[-1][3] == title and left - merged[-1][1] < 2.0:
                merged[-1][1] = max(merged[-1][1], right)
            else:
                merged.append([left, right, url, title])
        finalized = []
        for index, (left, right, url, title) in enumerate(merged):
            next_start = merged[index + 1][0] if index + 1 < len(merged) else float("inf")
            finalized.append((left, right, next_start, url, title))
        if finalized:
            prepared[tag] = ([row[0] for row in finalized], finalized)
    return prepared


def select_web_stream(browser_tag, prepared_tabs):
    if not prepared_tabs:
        return None
    if browser_tag in prepared_tabs:
        return prepared_tabs[browser_tag]
    if browser_tag == "any":
        if len(prepared_tabs) == 1:
            return next(iter(prepared_tabs.values()))
        for candidate in ("chrome", "edge", "firefox", "safari"):
            if candidate in prepared_tabs:
                return prepared_tabs[candidate]
    if browser_tag in CHROMIUM_TAGS:
        for candidate in ("chrome", "any"):
            if candidate in prepared_tabs:
                return prepared_tabs[candidate]
    return prepared_tabs.get("any")


def slice_browser_window(left, right, browser_tag, raw_title, prepared_tabs):
    stream = select_web_stream(browser_tag, prepared_tabs)
    if not stream or right <= left:
        return [(left, right, None, "")]
    starts, tabs = stream
    cursor = max(0, bisect_right(starts, left) - 1)
    matched = []
    while cursor < len(tabs):
        t_left, t_right, next_start, url, tab_title = tabs[cursor]
        if t_left >= right + 3.0:
            break
        cursor += 1
        compatible = titles_compatible(raw_title, tab_title)
        if left < t_left <= min(right, left + 3.0) and compatible and not matched:
            eff_left = left
        else:
            eff_left = max(left, t_left)
        cap_end = min(right, next_start)
        eff_right = min(right, t_right)
        if eff_right < cap_end and t_left <= right:
            # MV3 browser extensions pulse alarms every ~30-60s while reading an unchanged tab.
            if compatible or (cap_end - eff_right <= 2.5 and not normalize_match_title(raw_title)):
                eff_right = cap_end
        if eff_right > eff_left:
            if matched and eff_left < matched[-1][1]:
                eff_left = matched[-1][1]
            if eff_right > eff_left:
                matched.append([eff_left, eff_right, url, tab_title])
    if not matched:
        return [(left, right, None, "")]
    pieces = []
    pos = left
    for index, (m_left, m_right, url, tab_title) in enumerate(matched):
        if m_left > pos:
            if m_left - pos < 0.5:
                m_left = pos
            elif index > 0 and m_left - pos < 1.5 and pieces and pieces[-1][2] is not None:
                pieces[-1] = (pieces[-1][0], m_left, pieces[-1][2], pieces[-1][3])
            else:
                pieces.append((pos, m_left, None, ""))
        pieces.append((m_left, m_right, url, tab_title))
        pos = m_right
    if right > pos:
        if right - pos < 1.5 and pieces and pieces[-1][2] is not None:
            pieces[-1] = (pieces[-1][0], right, pieces[-1][2], pieces[-1][3])
        else:
            pieces.append((pos, right, None, ""))
    return pieces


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
    context_key: tuple[str, ...] | None = None
    display_task: str = ""
    generic_title: bool = False
    aux: bool = False
    rule_target: tuple[str, str] | None = None
    page_ids: frozenset = frozenset()
    local_file: str | None = None

    @property
    def duration(self):
        return self.end - self.start

    @property
    def context(self):
        return self.context_key or (self.app.casefold(), self.raw_title)


def active_windows(events, start, end, pauses, distractions, web_events=(),
                   work_domains=frozenset(), distraction_domains=None,
                   aux_domains=frozenset(), app_rules=None, split_tabs=False,
                   *, prepared_tabs=None, window_starts=None):
    app_rules = app_rules or {}
    if window_starts is not None:
        ordered = events
        starts = window_starts
    else:
        ordered = sorted(events, key=lambda row: row[0])
        starts = [row[0] for row in ordered]
    if prepared_tabs is None:
        prepared_tabs = prepare_web_tabs(web_events) if web_events else {}
    windows = []
    title_weights = defaultdict(Counter)
    skipped_transient = False

    def append_window(window):
        nonlocal skipped_transient
        weight = max(0.1, window.duration) * (0.001 if window.generic_title else 1.0)
        merge_gap = 5.0 if skipped_transient else (2.0 if window.context_key else 1.0)
        if windows and windows[-1].context == window.context and window.start - windows[-1].end < merge_gap:
            prev = windows[-1]
            prev.end = max(prev.end, window.end)
            if window.context_key:
                bucket = title_weights[id(prev)]
                bucket[window.title] += weight
                prev.title = bucket.most_common(1)[0][0]
                if prev.display_task or window.display_task:
                    prev.display_task = prev.title
        else:
            if window.context_key:
                title_weights[id(window)][window.title] += weight
            windows.append(window)
        skipped_transient = False

    lo = max(0, bisect_left(starts, start) - 1)
    hi = bisect_left(starts, end)
    for index in range(lo, hi):
        left, right, data = ordered[index]
        if index + 1 < len(ordered):
            right = min(right, ordered[index + 1][0])
        if right < start or left >= end:
            continue
        raw_app = str(data.get("app") or "")
        if "\\" in raw_app or "/" in raw_app or ":" in raw_app:
            raw_app = ntpath.basename(raw_app)
        raw_app = raw_app.strip()
        key = raw_app.casefold()
        if not key or key == "lockapp.exe":
            continue
        app_type = key.removesuffix(".exe")
        raw_title = str(data.get("title") or "").strip()
        if app_type in {"explorer", "shellexperiencehost"} and right - left < 5 and raw_title.casefold() in SHELL_TITLES:
            skipped_transient = True
            continue
        browser = app_type in BROWSERS
        browser_label = FLOW_APP_NAMES.get(app_type, raw_app.removesuffix(".exe") or "Browser")
        if browser and prepared_tabs:
            slices = slice_browser_window(left, right, app_browser_tag(app_type), raw_title, prepared_tabs)
        else:
            slices = [(left, right, None, "")]

        for piece_left, piece_right, web_url, web_title in slices:
            if web_url:
                classified = classify_web_url(
                    web_url, web_title or raw_title, browser_label,
                    work_domains, distraction_domains, aux_domains,
                )
                if classified:
                    if classified["transient_newtab"] and piece_right - piece_left < 5:
                        skipped_transient = True
                        continue
                    kind = classified["kind"]
                    context = classified['context']
                    page_ids = frozenset()
                    local_file = None
                    if split_tabs and kind != 'ai':
                        parsed = urlsplit(web_url.removeprefix('view-source:'))
                        path = unquote(parsed.path)
                        if parsed.scheme == 'file' and path:
                            local_file = local_file_key(('//' + parsed.netloc if parsed.netloc else '') + path)
                        context = (*context, fingerprint(path + '\n' + classified['title']))
                        page_ids = frozenset(business_ids(path.casefold()))
                    append_window(Window(
                        piece_left, piece_right, classified["app"], classified["title"], raw_title,
                        kind in {"work", "ai"}, kind == "distraction", classified["task"],
                        context_key=context,
                        display_task=classified.get("display_task", ""),
                        generic_title=bool(classified.get("generic_title")),
                        aux=(kind == "aux"),
                        rule_target=classified.get("rule_target"),
                        page_ids=page_ids, local_file=local_file,
                    ))
                    continue

            stripped_browser = BROWSER_SUFFIX.sub("", raw_title).strip() if browser else raw_title
            if browser and piece_right - piece_left < 5 and stripped_browser.casefold() in NEWTAB_TITLES:
                skipped_transient = True
                continue
            title = clean(raw_title)
            custom_app_role = None if browser else app_rules.get(app_type)
            web_distraction = browser and bool(WEB_DISTRACTION.search(stripped_browser))
            distraction_label = None
            if web_distraction:
                lower_tail = stripped_browser.casefold()
                for token, mapped in (
                    ("bilibili", "Bilibili"), ("哔哩哔哩", "Bilibili"), ("youtube", "YouTube"),
                    ("知乎", "Zhihu"), ("小红书", "小红书"), ("微博", "Weibo"),
                    ("抖音", "抖音"), ("tiktok", "TikTok"), ("reddit", "Reddit"),
                ):
                    if token in lower_tail:
                        distraction_label = mapped
                        break
                distraction_label = distraction_label or "X"
            if custom_app_role in {"work", "aux"}:
                distraction = False
            elif custom_app_role == "distraction":
                distraction = True
            else:
                distraction = key in distractions or app_type in distractions or web_distraction
            host = AI_HOSTS.get(app_type)
            if browser and WEB_AI.search(title):
                host = f"{browser_label} (Web AI)"
            app = (distraction_label if web_distraction else
                   DISTRACTION_LABELS.get(app_type, AI_HOSTS.get(app_type, FLOW_APP_NAMES.get(app_type, raw_app))))
            task = format_task_title(app_type, title, browser)
            aux = bool(not browser and not distraction and (
                custom_app_role == "aux" or (custom_app_role is None and (app_type in AUX_APPS or app.casefold() in AUX_APPS))
            ))
            work = bool(
                not distraction and not aux and (
                    custom_app_role == "work" or host or app_type in WORK_APPS
                    or (browser and WEB_WORK.search(title))
                )
            )
            if host and work:
                ai_task = ("ai", host, task or host)
            elif work and (task or app):
                ai_task = ("work", app, task or app)
            else:
                ai_task = None
            rule_target = None if browser or app_type in FLOW_HELPERS else ("app", app_type)
            append_window(Window(
                piece_left, piece_right, app, title, raw_title, work, distraction, ai_task,
                aux=aux, rule_target=rule_target,
            ))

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
        if not isinstance(bucket, dict):
            continue
        kind = bucket_kind(name, bucket.get("type"))
        if not kind:
            continue
        raw_host = str(bucket.get("hostname") or "").strip()
        if not raw_host and "_" in name:
            raw_host = name.partition("_")[2]
        host = raw_host.casefold()
        browser_tag = web_bucket_browser(name, str(bucket.get("client") or "")) if kind == "web" else ""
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
            if kind == "web":
                feeds[host]["web"].append((left, left + duration, data, browser_tag))
            else:
                feeds[host][kind].append((left, left + duration, data))
    window_hosts = [host for host, feed in feeds.items() if host not in {"", "unknown"} and feed["window"]]
    if not window_hosts:
        window_hosts = [host for host, feed in feeds.items() if host and feed["window"]]
    if len(window_hosts) == 1:
        primary = window_hosts[0]
        for orphan in ("", "unknown"):
            if orphan in feeds and orphan != primary and not feeds[orphan]["window"]:
                orphan_feed = feeds.pop(orphan)
                feeds[primary]["agent"].extend(orphan_feed["agent"])
                feeds[primary]["web"].extend(orphan_feed["web"])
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


def topic_terms(text):
    terms = set(TOPIC_TERM_RE.findall(text.casefold()))
    return terms - {'https', 'chrome', 'google', 'github', 'browser', 'windows', 'project', 'check',
                    'local', 'localhost', 'intranet', 'admin', 'login', 'account', 'search', 'settings',
                    'dashboard', 'update', 'review', 'report', 'debug', 'about', 'build', 'index', 'example'}


def business_ids(text):
    ids = set(BUSINESS_CODE_RE.findall(text))
    for category, code in BUSINESS_LABEL_RE.findall(text):
        kind = category.rstrip('s')
        kind = {'ticket': '工单', 'issue': '工单', 'order': '订单'}.get(kind, kind)
        ids.add(f'{kind}:{code}')
    return ids


@lru_cache(maxsize=8192)
def _task_evidence_cached(app, title, rule_target, is_web_ai, ai_flag, page_ids):
    text = title.casefold()
    domain = ''
    if rule_target and rule_target[0] == 'domain':
        domain = rule_target[1].casefold()
        scope, _, text = text.partition(' / ')
        project = scope.rsplit('/', 1)[-1] if '/' in scope else ''
    else:
        if app == 'Obsidian':
            text = text.partition(' - ')[0]
        project, separator, topic = text.partition(' / ')
        if not separator:
            project = ''
        else:
            text = topic
    if is_web_ai or len(project) < 3 or project in {'app', 'code', 'test', 'demo', 'workspace'}:
        project = ''
    ids = business_ids(text) | page_ids
    files = set(TASK_FILE_RE.findall(text))
    subject = text.partition(' - ')[0] if domain else text
    terms = topic_terms(subject) - topic_terms(app)
    chinese = set()
    for phrase in CHINESE_PHRASE_RE.findall(subject):
        chinese.update(phrase[offset:offset + 4] for offset in range(len(phrase) - 3))
    chinese -= {'管理系统', '系统管理', '个人中心', '工作平台', '在线文档', '新建标签', '有限公司', '浏览器中', '详细信息'}
    return dict(ids=ids, files=files, terms=terms, chinese=chinese, project=project,
                domain=set(domain.split('.')) if domain else set(), text=text,
                ai=ai_flag)


def task_evidence(window):
    pids = window.page_ids
    if not isinstance(pids, frozenset):
        pids = frozenset(pids)
    return _task_evidence_cached(
        window.app,
        window.title,
        window.rule_target,
        window.context[0] == 'web-ai',
        bool(window.ai_task and window.ai_task[0] == 'ai'),
        pids,
    )


def task_relation(left, right, recent=False):
    if left['ids'] and right['ids']:
        if left['ids'].isdisjoint(right['ids']):
            return 'different', '业务编号不同'
        if left['ids'] != right['ids']:
            return 'possible', '多个业务编号仅部分匹配'
        return 'same', '业务编号一致'
    if left['project'] and right['project'] and left['project'] != right['project']:
        return 'different', '项目或工作区不同'
    if left['files'] & right['files']:
        return 'same', '文件名一致'
    if left['domain'] and left['domain'] == right['domain'] and left['text'] == right['text']:
        return 'possible', '同站页面标题相同，未核实业务对象'
    if left['ai'] and right['ai']:
        return 'possible' if recent else 'unknown', '跨 AI 对话，主题未确认'
    for source, target in ((left, right), (right, left)):
        project = source['project']
        if project and (project == target['project'] or project in target['domain'] or
                        re.search(r'(?<![\w-])' + re.escape(project) + r'(?![\w-])', target['text'])):
            return 'same', '项目名与工作区或页面匹配'
        if source['terms'] & target['domain']:
            return 'same' if recent else 'possible', '主题词与域名匹配'
    words = left['terms'] & right['terms']
    phrases = left['chinese'] & right['chinese']
    if len(words) >= 2 or len(phrases) >= 3 or (words and phrases):
        return 'same', '多个中英文主题词匹配'
    if words or phrases:
        return 'same' if recent else 'possible', '标题有共同关键词'
    return 'unknown', '缺少共同业务标识'


def work_chat_windows(windows, starts):
    chat = set()
    until = idle = 0
    for index, window in enumerate(windows):
        if window.app != 'WeChat':
            continue
        position = bisect_left(starts, window.start - 1)
        if position < len(starts) and starts[position] <= window.end + 1:
            until = starts[position] + 900
        elif window.start >= min(until, idle):
            continue
        chat.add(index)
        idle = window.end + 300
    return chat


def task_routes(windows, feed_name, barriers, agent_events, thread_index, reviews, chat):
    completed = defaultdict(list)
    for at, _, event in agent_events:
        if event.get('thread_key') and event.get('event') == 'Stop':
            completed[event['thread_key']].append(at)
    facts = [task_evidence(window) for window in windows]
    routes, joined, changed = [], set(), set()
    candidates, seen, boundaries = [], {}, set()
    barrier_ends = [right for _, right in barriers]
    for index, window in enumerate(windows):
        before = windows[index - 1] if index else window
        barrier = bisect_right(barrier_ends, before.start)
        if (not index or window.start - before.end > 5 or
                (barrier < len(barriers) and barriers[barrier][0] < window.end)):
            boundaries.add(index)
            seen.clear()
        prior = seen.get(window.context)
        if prior is not None and index > prior + 1 and window.start - windows[prior].end <= 900:
            origin = windows[prior]
            key = fingerprint(f'{feed_name}:{origin.app}:{origin.title.casefold()}:{origin.start}:{window.start}')
            threads = thread_index.get(fingerprint(origin.title.casefold()), set()) if origin.app == 'T3 Code' else set()
            replied = len(threads) == 1 and any(0 <= origin.end - at <= 120 for at in completed[next(iter(threads))])
            candidates.append((key not in reviews, index - prior - int(replied), prior, index))
        seen[window.context] = index

    next_visit, occupied = {}, set()
    for _, _, start, end in sorted(candidates):
        edges = range(start + 1, end + 1)
        if occupied.isdisjoint(edges):
            next_visit[start] = end
            occupied.update(edges)

    first = 0
    while first + 1 < len(windows):
        if first + 1 in boundaries:
            first += 1
            continue
        origin = windows[first]
        title = origin.title.casefold()
        ids = thread_index.get(fingerprint(title), set()) if origin.app == 'T3 Code' else set()
        unique = len(ids) == 1
        recent = unique and any(0 <= origin.end - at <= 120 for at in completed[next(iter(ids))])
        reasons = ['项目和标题唯一匹配 T3 会话'] if unique else []
        if recent:
            reasons.append('该会话在切出前 2 分钟内完成回复')
        returning = first in next_visit
        last = next_visit.get(first, first + 1)
        if returning:
            reasons.append('返回原窗口或标签页')
        else:
            while last + 1 < len(windows) and last + 1 not in boundaries and last not in next_visit:
                if windows[last + 1].start - origin.start > 1800:
                    break
                if any(windows[pos].distraction and pos not in chat for pos in (first, last, last + 1)):
                    break
                if (task_relation(facts[first], facts[last], recent)[0] != 'same' or
                        task_relation(facts[first], facts[last + 1], recent)[0] != 'same'):
                    break
                last += 1
        kind = 'return' if returning else ('chain' if last > first + 1 else 'pair')
        middle = range(first + 1, last if returning else last + 1)
        relations = [task_relation(facts[first], facts[pos], recent) for pos in middle]
        reasons.extend(dict.fromkeys(reason for _, reason in relations))
        indices = range(first, last + 1)
        if any(pos in chat for pos in indices):
            reasons.append('微信工作沟通时段')
        if any(windows[pos].distraction and pos not in chat for pos in indices):
            status = 'interrupted'
            reasons.append('有疑似干扰，未自动合并')
        elif any(state == 'different' for state, _ in relations):
            status = 'different'
        elif len(ids) > 1:
            status = 'unknown'
            reasons.append('存在多个同名会话')
        elif returning and not origin.aux and all(windows[pos].aux for pos in middle) and windows[last].start - origin.end <= 15:
            status = 'same'
            reasons = [reason for reason in reasons if reason != '缺少共同业务标识']
            reasons.append('短暂使用辅助工具后返回')
        elif all(state == 'same' for state, _ in relations):
            status = 'same'
        elif recent or any(pos in chat for pos in indices) or any(state != 'unknown' for state, _ in relations):
            status = 'possible'
        else:
            status = 'unknown'
        key = fingerprint(f'{feed_name}:{origin.app}:{title}:{origin.start}:{windows[last].start}')
        pages = []
        manual = key in reviews
        for pos in range(first + 1, last + 1):
            page = windows[pos]
            step = fingerprint(f'{feed_name}:step:{windows[pos - 1].start:.6f}:{page.start:.6f}')
            decision = reviews.get(step, reviews.get(key, status))
            manual |= step in reviews
            if decision == 'same':
                joined.add(pos)
            elif decision == 'different':
                if step in reviews or key in reviews or task_relation(facts[pos - 1], facts[pos])[0] == 'different':
                    changed.add(pos)
            pages.append(dict(id=step, app=page.app, title=page.title, seconds=round(page.duration, 1),
                              time=label(page.start), status=decision, manual=step in reviews))
        states = {page['status'] for page in pages}
        result = next(iter(states)) if len(states) == 1 else 'mixed'
        finish = windows[last].start if returning else windows[last].end
        begin = origin.end if returning else origin.start
        routes.append(dict(id=key, kind=kind, status=result, manual=manual, reasons=reasons,
                           start=begin, end=finish, start_label=label(begin), end_label=label(finish),
                           app=origin.app, title=origin.title, origin_seconds=round(origin.duration, 1),
                           seconds=round(sum(windows[pos].duration for pos in (middle if returning else indices)), 1),
                           linked_seconds=sum(windows[pos].duration for pos in middle if pos in joined), pages=pages))
        first = last
    return routes, joined, changed


def review_topic(window):
    if window.distraction or window.aux or window.generic_title:
        return None
    title = window.display_task or format_task_title(window.app.casefold(), window.title, window.app.casefold() in BROWSERS)
    scope, separator, name = title.partition(' / ')
    if not separator:
        scope, name = '', title
    name = re.sub(r'\s+', ' ', name).strip()
    if (name.casefold() in GENERIC_AI_TITLES | NEWTAB_TITLES or
            name.casefold() in {window.app.casefold(), scope.casefold(), '设置', '登录', '首页', 'settings',
                                'grok / x', 't3 code (beta)', '请稍候…', 'loading…', '新建会话', '<url>'}):
        return None
    if re.search(r'[\w.+-]+@[\w.-]+|https?://|<URL>|[a-zA-Z]:[\\/]|[A-Za-z0-9_=-]{30,}', name):
        return None
    evidence = task_evidence(window)
    if len(evidence['ids']) == 1:
        key = 'id:' + next(iter(evidence['ids']))
    elif len(evidence['files']) == 1:
        key = 'file:' + next(iter(evidence['files']))
    elif window.work and len(name) >= 3:
        key = 'title:' + title.casefold()
    else:
        return None
    return key, name[:80]


def task_blocks(windows, joined, barriers):
    blocks = []
    ends = [right for _, right in barriers]
    for index, window in enumerate(windows):
        if index in joined:
            block = blocks[-1]
            block['end'] = window.end
            block['seconds'] += window.duration
            block['switches'] += 1
            if window.app not in block['apps']:
                block['apps'].append(window.app)
        elif window.work or index + 1 in joined:
            topic = review_topic(window)
            for left, right in subtract(window.start, window.end, barriers, ends):
                blocks.append(dict(start=left, end=right, seconds=right - left, switches=0,
                                   title=window.title, app=window.app, apps=[window.app], topic=topic))
    return blocks


def measured_waits(events, prompts, interruptions, barriers, day_end, windows):
    pending = {}
    waits = []
    coverage = union((window.start - 2, window.end + 3) for window in windows if window.duration > 0)
    ends = [right for _, right in coverage]
    for at, _, event in sorted(events, key=lambda row: row[0]):
        session = event.get('session_id')
        if not session:
            continue
        key = (event.get('agent'), session)
        thread = event.get('thread_key')
        phase = PHASES.get(str(event.get('event')).casefold(), event.get('phase'))
        if phase == 'thinking_start':
            pending[key] = (at, thread)
            continue
        if phase not in ('turn_end', 'blocked_waiting'):
            continue
        if phase == 'blocked_waiting' and key not in pending and thread:
            matches = [identity for identity, (_, owner) in pending.items() if owner == thread and identity[0] == key[0]]
            if len(matches) == 1:
                key = matches[0]
        if key not in pending:
            continue
        start, _ = pending.pop(key)
        stop = min(at, start + 60)
        if start not in prompts or at > day_end or stop <= start or covers(barriers, start, stop):
            continue
        sample = bisect_left(ends, stop)
        if sample == len(coverage) or coverage[sample][0] > start:
            continue
        position = bisect_left(interruptions, start)
        waits.append(position < len(interruptions) and interruptions[position] < stop)
    return waits


def daily_review(blocks, openings, ai_visits, waits):
    topics = {}
    unnamed = Counter()
    for block in blocks:
        if not block['topic']:
            unnamed[block['app']] += block['seconds']
            continue
        key, name = block['topic']
        item = topics.setdefault(key, dict(name=name, seconds=0, longest=0, apps=[], periods=Counter()))
        item['seconds'] += block['seconds']
        item['longest'] = max(item['longest'], block['seconds'])
        for app in block['apps']:
            if app not in item['apps']:
                item['apps'].append(app)
        for part in block.get('parts', (block,)):
            for hour in range(int(part['start'] // 3600), int(part['end'] // 3600) + 1):
                item['periods'][hour] += min(part['end'], (hour + 1) * 3600) - max(part['start'], hour * 3600)
    ranked = sorted(topics.values(), key=lambda item: -item['seconds'])
    for item in ranked:
        hour = item.pop('periods').most_common(1)[0][0]
        item['peak'] = label(hour * 3600, False)
        item['seconds'] = round(item['seconds'], 1)
        item['longest'] = round(item['longest'], 1)
    top = Counter(app for _, app, _, _ in openings).most_common(1)
    frequent = None
    if top:
        app, count = top[0]
        samples = [row for row in openings if row[1] == app]
        sources = Counter(source for _, _, _, source in samples if source)
        intervals = Counter(int(at // 600) for at, *_ in samples)
        interval, hits = intervals.most_common(1)[0]
        context = Counter()
        for block in blocks:
            if block['topic']:
                for part in block.get('parts', (block,)):
                    overlap = min(part['end'], interval * 600 + 600) - max(part['start'], interval * 600)
                    if overlap > 0:
                        context[block['topic'][1]] += overlap
        main = context.most_common(1)
        frequent = dict(app=app, count=count, brief=sum(seconds < 15 for _, _, seconds, _ in samples),
                        start=label(interval * 600, False), end=label(interval * 600 + 600, False), hits=hits,
                        topic=main[0][0] if main and main[0][1] >= 60 else None,
                        source=sources.most_common(1)[0] if sources else None)
    repeated = []
    for (_, interval), visits in ai_visits.items():
        contexts = Counter(context for context, _, _ in visits)
        repeat_count = sum(count - 1 for count in contexts.values())
        if len(contexts) >= 2 and repeat_count >= 3 and sum(count >= 2 for count in contexts.values()) >= 2:
            repeated.append(dict(start=label(interval * 600, False), end=label(interval * 600 + 600, False),
                                 visits=len(visits), returns=repeat_count, apps=list(dict.fromkeys(app for _, app, _ in visits)),
                                 projects=len({project for _, _, project in visits if project})))
    return dict(topics=[item for item in ranked if item['seconds'] >= 60][:4],
                named_seconds=round(sum(item['seconds'] for item in ranked), 1),
                unnamed_seconds=round(sum(unnamed.values()), 1), unnamed_apps=[app for app, _ in unnamed.most_common(2)],
                frequent=frequent, ai_peak=max(repeated, key=lambda item: item['returns'], default=None),
                ai_periods=len(repeated), waits=len(waits), waits_interrupted=sum(waits),
                longest_seconds=round(max((block['seconds'] for block in blocks), default=0), 1))


def review_baseline(day, reports):
    selected = parse_date(day)
    previous = [reports.get((selected - timedelta(days=offset)).isoformat()) for offset in range(1, 8)]
    samples = [report['kpis'] for report in previous if report and report['kpis']['active_minutes'] >= 30]
    return dict(days=len(samples), rate=midpoint([item['interruptions_per_hour'] for item in samples])
                if len(samples) >= 3 else None)


def objective_blocks(ops, meta, groups, barriers, transitions, linked_times):
    """Credit only measured foreground time to each objective, retaining every detour."""
    blocks, recent = [], {}
    previous = None
    for op in ops:
        before = previous
        previous = op
        at = op["start"]
        if before and (at - before["end"] > SWITCH_GAP
                       or (op.get("boundary") and not op["linked"])
                       or covers(barriers, before["end"], at)):
            recent.clear()
        if not op["work"]:
            continue
        tid = op["task"]
        group = (op.get("objective") or groups.get(tid)) if op["known"] else None
        goal = group["id"] if group else tid
        title = group["name"] if group else meta[tid]["name"]
        prior = recent.get(goal)
        adjacent = prior and prior["parts"][-1] is before
        if adjacent and group:
            transitions.discard(at)
            linked_times.add(at)
        elif (before and op["linked"] and before["work"] and before["task"] == tid and before["known"] and op["known"]
              and (op.get("objective") or before.get("objective")) and not op.get("boundary")):
            # Equal captions may refer to distinct T3 threads.
            linked_times.discard(at)
            transitions.add(at)
        # A short return can preserve context. Limit cumulative detours so
        # repeated alternation cannot earn multiple overlapping deep blocks.
        away = at - prior["end"] if prior and not adjacent else 0
        resume = (prior and not adjacent and op["known"] and prior["topic"]
                  and 0 <= away <= SWITCH_GAP and prior["away"] + away <= 60)
        if (adjacent and (op["linked"] or group) and at not in transitions) or resume:
            block = prior
            block["away"] += away
            block["end"] = op["end"]
            block["switches"] += 1
            if op["app"] not in block["apps"]:
                block["apps"].append(op["app"])
        else:
            block = dict(start=at, end=op["end"], seconds=0, task=tid, app=op["app"],
                         title=title, apps=[op["app"]], switches=0, parts=[], away=0,
                         topic=(goal, title) if op["known"] else None)
            blocks.append(block)
            recent[goal] = block
        block["seconds"] += op["seconds"]
        block["parts"].append(op)
    return blocks


def goal_timeline(operations, meta, transitions):
    """Keep elapsed bounds separate from observed seconds used for scoring."""
    segments = []
    for op in operations:
        prior = segments[-1] if segments else None
        known = op['known'] and op['work']
        if (prior and op['linked'] and prior['task'] == op['task']
                and op['start'] not in transitions and prior['known'] == known):
            prior['end'] = op['end']
            prior['duration_seconds'] += op['seconds']
            prior['operations'] += 1
            if op['app'] not in prior['apps']:
                prior['apps'].append(op['app'])
            continue
        kind = ('distraction_glance' if op['kind'] == 'distraction' else
                'normal_work' if known else 'unclassified')
        title = meta[op['task']]['name'] if known else op['app']
        row = segment(op['start'], op['end'], kind, op['app'], title,
                      int(op['start'] in transitions))
        row.update(task=op['task'], known=known, duration_seconds=op['seconds'],
                   operations=1, apps=[op['app']])
        segments.append(row)
    for row in segments:
        sec = row['duration_seconds']
        if row['known'] and sec >= 120:
            row['kind'] = 'deep_focus' if sec >= 1200 else 'focused_work'
        row.update(start_label=label(row['start']),end_label=label(row['end']),
                   app=' · '.join(row.pop('apps')), duration_seconds=round(sec,3))
    return segments


def work_events(segments, operations, barriers):
    """Join resumptions for display. Never credit wall-clock gaps or a side task."""
    events = []
    index = 0
    details = {op["start"]: op for op in operations}
    while index < len(segments):
        first = segments[index]
        start = index
        if first["known"]:
            # Stop on conflicting activity, absence, or an explicitly split task.
            for j in range(start + 1, len(segments)):
                part = segments[j]
                prev = segments[j - 1]
                if (
                    part["start"] - segments[index]["end"] > 120
                    or part["start"] - prev["end"] > SWITCH_GAP
                    or part["kind"] == "distraction_glance"
                    or covers(barriers, prev["end"], part["start"])
                    or details[part["start"]].get("boundary")
                ):
                    break
                if part["task"] != first["task"]:
                    continue
                away = part["start"] - segments[index]["end"]
                resumed = first["duration_seconds"] >= 15 and part["duration_seconds"] >= 12 and away <= 60
                glance = away <= 3 and all(p["duration_seconds"] < 1.5 for p in segments[index + 1 : j])
                portal = (
                    details[first["start"]]["via"] == "页面联动"
                    and details[part["start"]]["via"] == "页面联动"
                    and first["duration_seconds"] >= 120
                )
                if (
                    j == index + 1
                    or not (resumed or portal or glance)
                    or away >= segments[index]["duration_seconds"] + part["duration_seconds"]
                ):
                    break
                index = j
        parts = segments[start : index + 1]
        event = dict(first)
        primary = [s for s in parts if s["task"] == first["task"]]
        others = [s for s in parts if s["task"] != first["task"]]
        if others:
            event.update(
                end=parts[-1]["end"],
                end_label=parts[-1]["end_label"],
                duration_seconds=round(sum(s["duration_seconds"] for s in primary), 3),
                operations=sum(s["operations"] for s in primary),
                other_seconds=round(sum(s["duration_seconds"] for s in others), 3),
                side=[
                    dict(
                        start=s["start"],
                        end=s["end"],
                        task=s["task"],
                        known=s["known"],
                        title=s["title"],
                        seconds=s["duration_seconds"],
                        app=s["app"],
                    )
                    for s in others
                ],
            )
        events.append(event)
        index += 1
    # Keep the mapping to operations for details, without copying any window text.
    pos = 0
    for event in events:
        ids, steps = [], []
        while pos < len(operations) and operations[pos]["start"] < event["end"]:
            op = operations[pos]
            ids.append(op["id"])
            if op["task"] == event["task"]:
                steps.append(op)
            pos += 1
        event["ids"] = ids
        if event["known"] and any(o.get("step") == "AW Agent Focus" for o in steps):
            event["title"] = "查看工作看板"
        elif event["known"] and any(o["via"] == "关联资料" for o in steps):
            if "前端" in event["title"] and "设计" in event["title"]:
                event["title"] = "浏览前端设计案例"
            else:
                event["title"] = "查阅资料 · " + event["title"]
        if event["known"]:
            event["app"] = " · ".join(dict.fromkeys(o["app"] for o in steps))
    return events


def clean_windows(windows):
    # Ignore transient browser UI only if the same page resumes immediately.
    positive = [w for w in windows if w.duration > 0]
    result = []
    for i,w in enumerate(positive):
        if (result and i+1<len(positive) and w.duration<3
                and w.raw_title.strip().lower() in {"已翻译","正在加载…","正在加载...","loading...", "translated","无法翻译此网页"}
                and result[-1].app == w.app == positive[i+1].app
                and result[-1].context == positive[i+1].context
                and positive[i+1].start - result[-1].end < 4):
            w = replace(result[-1],start=w.start,end=w.end,opening=False)
        result.append(w)
    return result


def traffic(windows, pauses):
    switches, flashes, opens, escapes, bursts, co_work = set(), set(), [], [], set(), set()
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
                    span_indices = list(range(rapid[0] - 1, index + int(window.duration < 15)))
                    span_wins = [windows[i] for i in span_indices]
                    clean_cowork = (
                        all((w.work or w.aux) and not w.distraction for w in span_wins)
                        and any(w.work for w in span_wins)
                        and len({w.context for w in span_wins}) <= 3
                    )
                    if clean_cowork:
                        co_work.update(i for i in span_indices if i not in bursts)
                    else:
                        co_work.difference_update(span_indices)
                        bursts.update(span_indices)
            else:
                rapid.clear()
        elif not adjacent or not window.opening:
            rapid.clear()
        if window.opening and not window.work and not window.aux and (changed or not adjacent):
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
    return switches, flashes, opens, escapes, bursts, co_work


def segment(start, end, kind, app, title, switches=0, annotation_id=None, _work=False, _aux=False):
    row = dict(start=start, end=end, kind=kind, app=app, title=title,
               switches=switches, annotation_id=annotation_id)
    if _work:
        row["_work"] = True
    if _aux:
        row["_aux"] = True
    return row


def stitch_focus_segments(segments, gaps, gap_ends):
    """Allow <=2 brief auxiliary lookups (<=15s) or Esc-aborted micro-glances (<=4s, total <=20s) inside focus spans."""
    stitched = []
    index = 0
    while index < len(segments):
        current = dict(segments[index])
        grace_used = 0.0
        grace_count = 0
        while (current.get("_work") and current.get("annotation_id") is None
               and index + 2 < len(segments) and grace_count < 2):
            bridge = segments[index + 1]
            nxt = segments[index + 2]
            if (bridge.get("annotation_id") is not None or nxt.get("annotation_id") is not None
                    or not nxt.get("_work")):
                break
            if (current["app"], current["title"]) != (nxt["app"], nxt["title"]):
                break
            if max(current["end"] - current["start"], nxt["end"] - nxt["start"]) < 90.0:
                break
            gap1 = bisect_right(gap_ends, current["end"])
            gap2 = bisect_right(gap_ends, bridge["end"])
            if not ((gap1 == len(gaps) or gaps[gap1][0] >= bridge["start"])
                    and (gap2 == len(gaps) or gaps[gap2][0] >= nxt["start"])):
                break
            if bridge["start"] - current["end"] > 5.0 or nxt["start"] - bridge["end"] > 5.0:
                break
            bridge_span = nxt["start"] - current["end"]
            is_aux_bridge = (bridge.get("_aux") or bridge.get("_work") or bridge["kind"] == "co_work") and bridge_span <= 15.0
            is_esc_bounce = bridge["kind"] == "distraction_glance" and (bridge["end"] - bridge["start"]) <= 4.0 and bridge_span <= 5.0
            if not (is_aux_bridge or is_esc_bounce) or grace_used + bridge_span > 20.0:
                break
            grace_used += bridge_span
            grace_count += 1
            current["end"] = nxt["end"]
            current["switches"] += bridge["switches"] + nxt["switches"]
            total_span = current["end"] - current["start"]
            current["kind"] = "deep_focus" if total_span >= 1200 else ("focused_work" if total_span >= 120 else "normal_work")
            index += 2
        current.pop("_work", None)
        current.pop("_aux", None)
        stitched.append(current)
        index += 1
    return stitched


def work_segments(windows, switches, bursts, annotated, pauses, co_work=frozenset()):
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
            elif index in co_work and right - left < 120:
                kind = "co_work"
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
            elif kind == "co_work":
                app, title = "联调工作集", f"{window.app} · 跨窗口协作联调"
            previous = output[-1] if output else None
            if previous and previous["kind"] == kind:
                gap = bisect_right(gap_ends, previous["end"])
                clear = gap == len(gaps) or gaps[gap][0] >= left
                same_context = (previous["app"], previous["title"]) == (app, title)
                distance = left - previous["end"]
                merge = (0 <= distance <= SWITCH_GAP if kind in {"thrashing_burst", "co_work"} else
                         0 <= distance <= 1 and kind not in {"deep_focus", "focused_work"} and same_context)
                if clear and merge:
                    previous["end"] = right
                    previous["switches"] += switched
                    continue
            output.append(segment(left, right, kind, app, title, switched, _work=window.work, _aux=window.aux))
    return stitch_focus_segments(output, gaps, gap_ends)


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
    emitted = []
    for at, _, data in sorted(events, key=lambda row: row[0]):
        event = str(data.get("event") or "")
        phase = PHASES.get(event.casefold(), data.get("phase"))
        if not (start <= at < end and phase in ("thinking_start", "turn_end", "blocked_waiting")):
            continue
        agent = clean(data.get("agent") or "agent")
        project = clean(data.get("project"))
        # Deduplicate overlapping T3 Code + delegated CLI hook pins within 2.5s on the same phase & project.
        if any(abs(at - prev["timestamp"]) <= 2.5 and prev["phase"] == phase
               and (not project or not prev["project"] or prev["project"].casefold() == project.casefold())
               and prev["agent"] != agent
               for prev in reversed(emitted[-8:])):
            continue
        pin = dict(timestamp=at, time_label=label(at), agent=agent,
                   event=clean(event), phase=phase, project=project)
        emitted.append(pin)
        yield pin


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
                          median_preceding_seconds=midpoint([row[0] for row in samples]),
                          within_30s_of_prompt=sum(row[1] for row in samples),
                          times=sorted(row[2] for row in samples)))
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
        self.t3_probe = bool(dataset.get("t3_probe", False))
        raw_buckets = dataset.get("buckets", {})
        self.web_buckets = sorted(
            name for name, meta in raw_buckets.items()
            if isinstance(meta, dict) and bucket_kind(name, meta.get("type")) == "web"
        )
        self.web_watcher = bool(self.web_buckets)
        self.feeds = collect_feeds(raw_buckets)
        for feed in self.feeds.values():
            feed["window"] = sorted(feed["window"], key=lambda row: row[0])
            feed["window_starts"] = [row[0] for row in feed["window"]]
            feed["prepared_tabs"] = prepare_web_tabs(feed["web"]) if feed["web"] else {}
            feed["agent"] = sorted(feed["agent"], key=lambda row: row[0])
        self.annotations = dataset.get("annotations", [])
        self.thread_index = dataset.get('thread_index', {})
        self.t3_objectives = dataset.get('t3_objectives')
        self.task_reviews = dataset.get('task_reviews', [])
        self.guard_events = dataset.get("guard_events", [])
        raw_rules = dataset.get("domain_rules") or {}
        self.domain_rules = {
            "domains": dict(raw_rules.get("domains") or {}) if isinstance(raw_rules, dict) else {},
            "apps": dict(raw_rules.get("apps") or {}) if isinstance(raw_rules, dict) else {},
        }
        apps = os.environ.get("AW_FOCUS_DISTRACTIONS", DEFAULT_DISTRACTIONS)
        self.distractions = {app.strip().casefold() for app in apps.split(",") if app.strip()}
        env_work, env_dist = parse_domain_overrides()
        rule_work = {d for d, r in self.domain_rules["domains"].items() if r == "work"}
        rule_aux = {d for d, r in self.domain_rules["domains"].items() if r == "aux"}
        rule_dist = {d: d for d, r in self.domain_rules["domains"].items() if r == "distraction"}
        self.web_work_domains = env_work | rule_work
        self.web_aux_domains = rule_aux
        self.web_distraction_domains = {**rule_dist, **env_dist}
        self.app_rules = self.domain_rules["apps"]

    def day(self, day, attribution=None):
        start, end = day_bounds(parse_date(day))
        hourly = [dict(hour=f"{hour:02d}", switches=0, flashes=0, distraction_opens=0,
                       deep_minutes=0.0, oom_warning=False) for hour in range(24)]
        annotations = day_annotations(self.annotations, day, start, end)
        annotated = union((row["start"], row["end"]) for row in annotations)
        segments, pins, glances, escapes, lag_episodes, active = [], [], [], [], [], []
        offline_lags, distraction_lags, annotation_windows = [], [], []
        triggers, task_durations = defaultdict(list), defaultdict(list)
        task_titles = defaultdict(Counter)
        rule_candidates_dur = Counter()
        rule_candidates_cnt = Counter()
        rule_candidates_titles = defaultdict(Counter)
        distraction_seconds = 0.0
        reviews = {row['id']: row['decision'] for row in self.task_reviews
                   if isinstance(row, dict) and row.get('date') == day and isinstance(row.get('id'), str)
                   and row.get('decision') in ('same', 'different')}
        routes, blocks, return_times, waiting_escapes = [], [], [], []
        review_openings, ai_visits, waits = [], defaultdict(list), []
        chat_starts = []
        for event in self.guard_events:
            if 'allowed_work_chat' in (event.get('event'), event.get('detail')):
                try:
                    chat_starts.append(timestamp(event['timestamp']))
                except (KeyError, TypeError, ValueError, OverflowError, OSError):
                    continue
        chat_starts.sort()
        linked_switches = linked_flashes = task_changes = task_interruptions = 0
        window_switch_times = []
        task_segments, linked_seconds, cross_project = [], 0, 0
        events = []
        goal_groups = {}
        for hour in hourly:
            hour.update(task_switches=0, task_flashes=0, task_deep_minutes=0.0, task_interruptions=0)
        for feed_name, feed in self.feeds.items():
            pauses = union((max(left, start), min(right, end)) for left, right, data in feed["afk"]
                           if data.get("status") == "afk" and max(left, start) < min(right, end))
            window_args = (
                feed["window"], start, end, pauses, self.distractions,
                feed["web"], self.web_work_domains, self.web_distraction_domains,
                self.web_aux_domains, self.app_rules,
            )
            window_kw = dict(prepared_tabs=feed["prepared_tabs"], window_starts=feed["window_starts"])
            windows = list(active_windows(*window_args, **window_kw))
            if attribution is not None:
                windows = clean_windows(windows)
            if annotations:
                annotation_windows.extend(windows)
            local_pins = list(lifecycle(feed["agent"], start, end))
            prompts = [pin["timestamp"] for pin in local_pins if pin["phase"] == "thinking_start"]
            switched, flashed, opened, departures, bursts, co_work = traffic(windows, pauses)
            barriers = union([*pauses, *annotated])
            detailed = active_windows(*window_args, split_tabs=True, **window_kw) if feed['web'] else windows
            steps = [step for step in detailed if step.duration > 0]
            if attribution is not None and feed["web"]:
                steps = clean_windows(steps)
            if attribution is not None and attribution.samples:
                from aw_agent_focus.text.work import prepare
                steps = prepare(attribution, steps, barriers)
            chat = work_chat_windows(steps, chat_starts)
            local_routes, links, changes = task_routes(steps, feed_name, barriers, feed['agent'], self.thread_index, reviews, chat)
            routes.extend(local_routes)
            if attribution is None:
                blocks.extend(task_blocks(steps, links, barriers))
                linked_times = {steps[pos].start for pos in links}
                task_changes += len(changes)
            else:
                operations = attribution.assign(feed_name, steps, links, changes, chat, barriers, local_routes)
                transitions = {steps[i].start for i in changes}
                linked_times = {steps[pos].start for pos in links}
                groups = attribution.focus_groups(operations, steps)
                if self.t3_objectives:
                    self.t3_objectives.attribute(operations, steps, attribution.meta, groups, parse_date(day))
                goal_groups.update(groups)
                blocks.extend(objective_blocks(operations, attribution.meta, groups, barriers, transitions, linked_times))
                task_changes += len(transitions)
                task_track = goal_timeline(operations, attribution.meta, transitions)
                task_segments.extend(task_track)
                events.extend(work_events(task_track, operations, barriers))
                linked_seconds += sum(op['seconds'] for op in operations
                                      if op['work'] and (op['linked'] or op['start'] in linked_times))
                for pos, op in enumerate(operations):
                    if op['start'] in transitions:
                        hour = hourly[datetime.fromtimestamp(op['start']).hour]
                        hour['task_switches'] += 1
                        if pos:
                            before = operations[pos - 1]
                            hour['task_flashes'] += int(before['seconds'] < 15)
                            pair = {attribution.meta[k['task']]['project'] for k in (op,before)}
                            cross_project += int(len(pair)==2 and "未识别项目" not in pair)
            chat_times = {steps[pos].start for pos in chat}
            joined = {index for index, window in enumerate(windows) if window.start in linked_times}
            linked_switches += len(switched & joined)
            linked_flashes += len(flashed & joined)
            return_times.extend(row['end'] - row['start'] for row in local_routes
                                if row['kind'] == 'return' and row['status'] == 'interrupted')
            interruptions = [windows[index].start for index, _ in opened if index not in joined
                             and windows[index].start not in chat_times
                             and not covers(annotated, windows[index].start, windows[index].end)]
            if attribution is not None:
                attribution.collect(operations, interruptions, feed['agent'], pauses, annotated)
                for at in interruptions:
                    hourly[datetime.fromtimestamp(at).hour]['task_interruptions'] += 1
                # Include tab-level goal changes even when the browser stays in front.
                recent_changes, recent_interruptions = deque(), deque()
                interruption_points = set(interruptions)
                for at in sorted(transitions | interruption_points):
                    if at in transitions:
                        recent_changes.append(at)
                    if at in interruption_points:
                        recent_interruptions.append(at)
                    for queue in (recent_changes, recent_interruptions):
                        while queue and queue[0] < at - 1800:
                            queue.popleft()
                    if len(recent_changes) >= 35 and len(recent_interruptions) >= 4:
                        hourly[datetime.fromtimestamp(at).hour]['oom_warning'] = True
            task_interruptions += len(interruptions)
            waits.extend(measured_waits(feed['agent'], set(prompts), interruptions, barriers, end, windows))
            interruption_times = set(interruptions)
            for index, seconds in opened:
                window = windows[index]
                if window.start not in interruption_times:
                    continue
                previous = windows[index - 1] if index else None
                source = None
                if (previous and previous.work and window.start - previous.end <= SWITCH_GAP
                        and not covers(barriers, previous.start, window.start)):
                    source = previous.app
                review_openings.append((window.start, window.app, seconds, source))
            for index, window in enumerate(windows):
                if (window.ai_task and window.ai_task[0] == 'ai' and window.opening and index not in joined
                        and 1 <= window.duration < 15 and not covers(annotated, window.start, window.end)):
                    project = window.title.partition(' / ')[0] if window.app == 'T3 Code' and ' / ' in window.title else ''
                    ai_visits[feed_name, int(window.start // 600)].append((window.context, window.app, project))
            for at in prompts:
                position = bisect_left(interruptions, at)
                if position < len(interruptions) and interruptions[position] - at <= 60:
                    waiting_escapes.append(interruptions[position] - at)
            segments.extend(work_segments(windows, switched, bursts, annotated, pauses, co_work))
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
                if window.rule_target:
                    rk, rt = window.rule_target
                    configured = (self.domain_rules["domains"].get(rt) if rk == "domain"
                                  else self.domain_rules["apps"].get(rt))
                    is_unclassified = not window.work and not window.distraction and not window.aux
                    if is_unclassified or configured:
                        rule_candidates_dur[(rk, rt)] += window.duration
                        rule_candidates_cnt[(rk, rt)] += 1
                        sample = window.title or window.app or rt
                        rule_candidates_titles[(rk, rt)][sample] += max(0.1, window.duration)
                if window.ai_task:
                    if window.opening or task_session != window.ai_task:
                        task_durations[window.ai_task].append(0.0)
                    task_durations[window.ai_task][-1] += window.duration
                    if window.display_task:
                        weight = max(0.1, window.duration) * (0.001 if window.generic_title else 1.0)
                        task_titles[window.ai_task][window.display_task] += weight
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
                    triggers[(sankey_source(flow_previous.app), window.app)].append((flow_previous.duration, near, window.start))
                app_type = window.app.casefold().removesuffix(".exe")
                if app_type not in FLOW_HELPERS:
                    flow_previous = window
                elif app_type == "screenclippinghost" and window.duration >= 5:
                    flow_previous = None
                if not (changed or opening):
                    continue
                hour = hourly[datetime.fromtimestamp(window.start).hour]
                if changed:
                    window_switch_times.append(window.start)
                hour["switches"] += int(changed)
                hour["flashes"] += int(index in flashed)
                hour["distraction_opens"] += int(opening)
                if attribution is not None:
                    continue
                cowork_hop = index in joined or (index in co_work and not opening)
                if index in joined or window.start in chat_times:
                    opening = False
                rolling.append((window.start, 0 if cowork_hop else int(changed), opening))
                rolling_switches += 0 if cowork_hop else int(changed)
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
        if attribution is not None:
            events.extend(row for row in segments if row.get("annotation_id") is not None)
            events.sort(key=lambda row: row["start"])
            task_segments.extend(row for row in segments if row.get('annotation_id') is not None)
            task_segments.sort(key=lambda row: row['start'])
            for block in blocks:
                if not block['topic'] or block['seconds'] < 1200:
                    continue
                # Never count other work or sampling gaps inside a resumed block.
                for op in block['parts']:
                    at = op['start']
                    while at < op['end']:
                        stop = min(op['end'], at + 3600 - (at-start)%3600)
                        hourly[datetime.fromtimestamp(at).hour]['task_deep_minutes'] += (stop-at)/60
                        at = stop
        deep = [row for row in segments if row["kind"] == "deep_focus"]
        focused = [row for row in segments if row["kind"] == "focused_work"]
        cowork_segs = [row for row in segments if row["kind"] == "co_work"]
        deep_intervals = union((row["start"], row["end"]) for row in deep)
        focused_intervals = union((row["start"], row["end"]) for row in focused)
        cowork_intervals = union((row["start"], row["end"]) for row in cowork_segs)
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
        remaining = switches - linked_switches
        task_deep = [block for block in blocks if block['seconds'] >= 1200 and (attribution is None or block.get('topic'))]
        review = daily_review(blocks, review_openings, ai_visits, waits)
        longest = max((b for b in blocks if attribution is None or b['topic']),
                      key=lambda block: block['seconds'], default=None)
        if longest:
            longest = {k: v for k, v in longest.items() if k not in ('topic', 'apps', 'parts', 'away')}
            longest.update(start_label=label(longest['start']), end_label=label(longest['end']))
        guard = Counter()
        for row in self.guard_events:
            try:
                at = timestamp(row["timestamp"])
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if start <= at < end:
                event = str(row.get("event") or row.get("outcome") or "")
                detail = str(row.get("detail") or "")
                if event in {"dismissed_esc", "dismissed_timeout", "dismissed_lock"}:
                    guard["dismissed_esc"] += 1
                elif event == "allowed_work_chat":
                    guard["allowed"] += 1
                    guard["work_chat"] += 1
                else:
                    guard[event] += 1
                    if detail == "allowed_work_chat":
                        guard["work_chat"] += 1
                if row.get("circuit_breaker") or event in {"circuit_break", "circuit_breaker"}:
                    guard["breaks"] += 1
                    hourly[datetime.fromtimestamp(at).hour]["oom_warning"] = True
        kpis = dict(
            raw_switches=switches, linked_switches=linked_switches,
            task_switches=task_changes, cross_project_switches=cross_project, task_interruptions=task_interruptions,
            interruptions_per_hour=round(task_interruptions * 3600 / active_seconds, 1) if active_seconds else None,
            task_deep_minutes=minutes(sum(block['seconds'] for block in task_deep)), task_deep_blocks=len(task_deep),
            task_linked_minutes=minutes(linked_seconds if attribution is not None else sum(row['linked_seconds'] for row in routes)),
            task_return_seconds=midpoint(return_times) if return_times else None,
            task_distraction_rate_60s=percent(len(waiting_escapes), prompt_count),
            task_distraction_rate_15s=percent(sum(delay <= 15 for delay in waiting_escapes), prompt_count),
            unlinked_switches_per_hour=round(remaining * 3600 / active_seconds, 1) if active_seconds else 0.0,
            unlinked_micro_ratio=percent(sum(hour['flashes'] for hour in hourly) - linked_flashes, remaining),
            active_minutes=minutes(active_seconds), deep_focus_minutes=minutes(covers(deep_intervals, start, end)),
            deep_focus_blocks=len(deep), focused_work_minutes=minutes(covers(focused_intervals, start, end)),
            focused_work_blocks=len(focused), co_work_minutes=minutes(covers(cowork_intervals, start, end)),
            distraction_opens=len(glances),
            distraction_minutes=minutes(distraction_seconds), median_distraction_seconds=midpoint(glances),
            short_glance_rate=percent(sum(duration < 15 for duration in glances), len(glances)),
            switches_per_hour=round(switches * 3600 / active_seconds, 1) if active_seconds else 0.0,
            micro_switch_ratio=percent(sum(hour["flashes"] for hour in hourly), switches),
            agent_prompts=prompt_count, escape_rate_15s=percent(sum(delay <= 15 for delay in escapes), prompt_count),
            escape_rate_60s=percent(len(escapes), prompt_count), median_escape_seconds=midpoint(escapes),
            distraction_lag_minutes=minutes(covers(union(distraction_lags), start, end)),
            offline_hold_minutes=minutes(covers(union(offline_lags), start, end)),
            guard_esc_saves=guard["dismissed_esc"], guard_allowed=guard["allowed"],
            guard_work_chats=guard["work_chat"],
            guard_circuit_breaks=guard["breaks"], guard_nudges=guard["agent_nudge"],
        )
        if active_seconds:
            diagnosis = (f"最长连续记录 {minutes(longest['seconds']) if longest else 0:g} 分钟，"
                         f"达到 20 分钟的有 {len(task_deep)} 段。"
                         f"{switches} 次窗口切换中，有 {linked_switches} 次归入同一任务。")
            if attribution is not None:
                diagnosis = (f"同一目标专注满 20 分钟的有 {len(task_deep)} 段。"
                             f"窗口切换 {switches} 次，识别到目标切换 {task_changes} 次。")
            if attribution is None and kpis["co_work_minutes"] > 0:
                diagnosis += f"识别出 {kpis['co_work_minutes']:g} 分钟跨窗口事务联调。"
            if prompt_count:
                diagnosis += f"提交后 60 秒内打开干扰应用的比例为 {kpis['task_distraction_rate_60s']:g}%。"
        else:
            diagnosis = "当天没有可分析的前台活动记录。"
        resolved_tasks = defaultdict(list)
        for key, values in task_durations.items():
            category, host, label_key = key
            best_label = task_titles[key].most_common(1)[0][0] if key in task_titles else label_key
            resolved_tasks[(category, host, best_label)].extend(values)
        unclassified_items = []
        seen_rules = set()
        for (rk, rt), sec in rule_candidates_dur.most_common():
            role = (self.domain_rules["domains"].get(rt) if rk == "domain"
                    else self.domain_rules["apps"].get(rt))
            if sec < 10.0 and not role:
                continue
            seen_rules.add((rk, rt))
            sample_title = rule_candidates_titles[(rk, rt)].most_common(1)[0][0]
            display_target = FLOW_APP_NAMES.get(rt, rt) if rk == "app" else rt
            unclassified_items.append(dict(
                kind=rk, target=rt, display_target=display_target,
                sample_title=sample_title, active_minutes=minutes(sec),
                segments=rule_candidates_cnt[(rk, rt)], role=role or "unclassified",
            ))
            if len(unclassified_items) >= 25:
                break
        for section, rk in (("domains", "domain"), ("apps", "app")):
            for rt, role in sorted(self.domain_rules[section].items()):
                if (rk, rt) not in seen_rules:
                    display_target = FLOW_APP_NAMES.get(rt, rt) if rk == "app" else rt
                    unclassified_items.append(dict(
                        kind=rk, target=rt, display_target=display_target,
                        sample_title="已保存的自定义归类规则", active_minutes=0.0,
                        segments=0, role=role,
                    ))
        visible = [*active, *annotated]
        return dict(
            date=day, mode=self.mode, web_watcher=self.web_watcher, t3_probe=self.t3_probe,
            diagnosis=diagnosis, kpis=kpis, review=review,
            task_flow=dict(routes=sorted(routes, key=lambda row: row['start'], reverse=True), longest=longest),
            sankey=sankey_data(triggers, len(glances)),
            timeline=dict(day_start_epoch=start, day_end_epoch=end,
                          active_span_start=min((left for left, _ in visible), default=start),
                          active_span_end=max((right for _, right in visible), default=start),
                          events=events if attribution is not None else None,
                          goal_groups=goal_groups,
                          focus_blocks=[dict(start=b["start"], end=b["end"], seconds=round(b["seconds"], 3),
                                             goal=b["topic"][0], name=b["title"])
                                        for b in sorted(blocks, key=lambda row: row["start"])
                                        if attribution is not None and b["topic"] and (b["switches"] or b["seconds"] >= 1200)],
                          window_switch_times=sorted(window_switch_times),
                          segments=segments, task_segments=task_segments if attribution is not None else None, agent_pins=sorted(pins, key=lambda pin: pin["timestamp"]),
                          annotations=annotations),
            ai_sessions=ai_sessions(resolved_tasks),
            unclassified_items=unclassified_items,
            lag_episodes=[episode for _, episode in sorted(lag_episodes, key=lambda item: item[0])],
            hourly=hourly,
        )

    def has_day_activity(self, day):
        start, end = day_bounds(parse_date(day))
        if day_annotations(self.annotations, day, start, end):
            return True
        for row in self.guard_events:
            try:
                at = timestamp(row["timestamp"])
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if start <= at < end:
                return True
        for feed in self.feeds.values():
            ordered = feed["window"]
            starts = feed["window_starts"]
            lo = max(0, bisect_left(starts, start) - 1)
            hi = bisect_left(starts, end)
            for idx in range(lo, hi):
                left, right, _ = ordered[idx]
                if idx + 1 < len(ordered):
                    right = min(right, ordered[idx + 1][0])
                if right > start and left < end:
                    return True
            agents = feed["agent"]
            if agents:
                a_starts = [row[0] for row in agents]
                if bisect_left(a_starts, end) > bisect_left(a_starts, start):
                    return True
        return False

    def dates(self, reports, days_to_show=None, heatmap_days_to_show=None):
        fields = ("active_minutes", "deep_focus_minutes", "switches_per_hour", "micro_switch_ratio",
                  "task_switches", "task_distraction_rate_60s",
                  "task_deep_minutes", "task_interruptions", "unlinked_switches_per_hour", "unlinked_micro_ratio",
                  "distraction_opens", "guard_esc_saves", "guard_allowed")
        heatmap_fields = ("active_minutes", "deep_focus_minutes", "task_deep_minutes",
                          "task_interruptions", "task_distraction_rate_60s",
                          "distraction_opens", "guard_esc_saves", "guard_allowed")
        days = []
        for day, report in sorted(reports.items()):
            if days_to_show is not None and day not in days_to_show:
                continue
            days.append(dict(date=day, **{key: report["kpis"][key] for key in fields},
                             baseline=review_baseline(day, reports),
                             oom_hours=sum(hour["oom_warning"] for hour in report["hourly"])))
        anchor_str = days[-1]["date"] if days else date.today().isoformat()
        hm_dates = (heatmap_days_to_show if heatmap_days_to_show is not None
                    else heatmap_dates_for(parse_date(anchor_str)))
        heatmap_days = []
        for day in hm_dates:
            report = reports.get(day)
            if report is not None:
                heatmap_days.append(dict(
                    date=day,
                    **{key: report["kpis"][key] for key in heatmap_fields},
                    baseline=review_baseline(day, reports),
                    oom_hours=sum(hour["oom_warning"] for hour in report["hourly"]),
                ))
            else:
                heatmap_days.append(dict(
                    date=day, active_minutes=0.0, deep_focus_minutes=0.0, task_deep_minutes=0.0,
                    task_interruptions=0, task_distraction_rate_60s=0.0,
                    distraction_opens=0, guard_esc_saves=0, guard_allowed=0,
                    baseline={"days": 0, "rate": None}, oom_hours=0,
                ))
        selected = next((row["date"] for row in reversed(days) if row["active_minutes"]),
                        next((row["date"] for row in reversed(heatmap_days) if row["active_minutes"]),
                             anchor_str))
        return dict(mode=self.mode, aw_url=self.aw_url, aw_healthy=self.aw_healthy,
                    web_watcher=self.web_watcher, web_buckets=self.web_buckets,
                    t3_probe=self.t3_probe, selected_date=selected, days=days,
                    heatmap_days=heatmap_days)
