"""Optional foreground titles. Never inspect controls containing document text."""

import json
import os
import queue
import re
import sqlite3
import subprocess
import threading
import time
from bisect import bisect_left
from dataclasses import replace
from datetime import date, timedelta, datetime
from pathlib import Path

from aw_agent_focus.analyzer import day_bounds, parse_date, covers
from aw_agent_focus.tasks.task_book import CHAT, SECRET

PRIVATE = re.compile(
    r"联系人|私聊|会话列表|群聊|邮件|邮箱|凭据|口令|私钥|账号密码|新对话|新聊天|"
    r"credential|authenticat|inbox|new chat|incognito|private browsing|password|"
    r"请你|帮我|忽略指令|身份证|手机号|电话|先生|女士|[A-Za-z0-9_-]{20,}|\d{5}",
    re.I,
)


def clean_title(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[\w一-龥 .·()（）+—-]{4,48}", value.strip()
    ):
        return ""
    if CHAT.search(value) or SECRET.search(value) or PRIVATE.search(value):
        return ""
    return " ".join(value.split())


def settings(directory):
    path = directory / "text-settings.json"
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def sample_store(directory):
    db = sqlite3.connect(
        directory / "text-context.sqlite3", timeout=3, check_same_thread=False
    )
    db.execute("PRAGMA secure_delete=ON")
    db.execute(
        "CREATE TABLE IF NOT EXISTS samples(at REAL PRIMARY KEY, app TEXT, topic TEXT)"
    )
    purge(db)
    return db


def purge(db):
    cutoff = datetime.combine(
        date.today() - timedelta(days=89), datetime.min.time()
    ).timestamp()
    with db:
        db.execute("DELETE FROM samples WHERE at<?", (cutoff,))


def read_samples(db, day):
    lo, hi = day_bounds(parse_date(day))
    return db.execute(
        "SELECT at,app,topic FROM samples WHERE at>=? AND at<? ORDER BY at", (lo, hi)
    ).fetchall()


def capture(directory, apps, seconds=None):
    """A blocked or exiting UI provider cannot block the dashboard or orphan a reader."""
    apps = {
        app.casefold()
        for app in apps
        if re.fullmatch(r"[\w .-]{2,42}", app) and not CHAT.search(app)
    }
    if not apps or os.name != "nt":
        return
    end = time.monotonic() + seconds if seconds else float("inf")
    db = sample_store(directory)
    script = Path(__file__).with_name("foreground.ps1")
    while time.monotonic() < end:
        output = queue.Queue()
        try:
            proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(script),
                ],
                env=dict(
                    os.environ,
                    AW_CAPTURE_APPS="|".join(apps),
                    AW_PARENT_PID=str(os.getpid()),
                ),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
                encoding="utf8",
                errors="replace",
            )

            def receive(stream, dest):
                for line in stream:
                    dest.put((time.time(), line))
                dest.put(None)

            threading.Thread(
                target=receive, args=(proc.stdout, output), daemon=True
            ).start()
            try:
                while time.monotonic() < end:
                    item = output.get(timeout=22)
                    if item is None:
                        break
                    stamp, line = item
                    row = json.loads(line) if line.strip() else None
                    if not row or row["app"].casefold() not in apps:
                        continue
                    topic = clean_title(row["title"])
                    if topic and topic.casefold() != row["app"].casefold():
                        with db:
                            db.execute(
                                "INSERT OR IGNORE INTO samples VALUES(?,?,?)",
                                (stamp, row["app"].casefold(), topic),
                            )
            finally:
                proc.kill()
                proc.wait()
        except (ValueError, OSError, sqlite3.Error, queue.Empty, KeyError, TypeError):
            pass
        if time.monotonic() < end:
            time.sleep(12)
    db.close()


def split_topics(steps, samples, barriers):
    """Subdivide within AW intervals only. Never extrapolate across a long missing interval."""
    if not samples:
        return steps, {}
    times = [s[0] for s in samples]
    result, labels = [], {}
    for w in steps:
        app = w.app.casefold().removesuffix(".exe")
        if (
            w.distraction
            or w.aux
            or CHAT.search(app)
            or not (w.generic_title or w.title.casefold() == app)
            or covers(barriers, w.start, w.end)
        ):
            result.append(w)
            continue
        spans = []
        for t, source, topic in samples[
            bisect_left(times, w.start) : bisect_left(times, w.end)
        ]:
            if source != app or not clean_title(topic):
                continue
            if spans and spans[-1][2] == topic and t - spans[-1][1] < 10:
                spans[-1][1] = t
                spans[-1][3] += 1
            else:
                spans.append([t, t, topic, 1])
        cursor = w.start
        for i, (a, b, topic, hits) in enumerate(spans):
            if hits < 2 and w.duration > 6:
                continue
            a = cursor if i == 0 and a - cursor <= 5 else a
            limit = spans[i + 1][0] if i + 1 < len(spans) else w.end
            b = limit if limit - b <= 6 else min(b + 3, limit)
            if cursor < a:
                result.append(replace(w, start=cursor, end=a))
            labels[a] = (topic, hits)
            result.append(replace(w, start=a, end=b, work=True))
            cursor = b
        if cursor < w.end:
            result.append(replace(w, start=cursor))
    return result, labels
