"""Generate a week of fictional ActivityWatch and guard events."""

from datetime import date, datetime, time, timedelta, timezone
from random import Random


HOST = "demo-workstation"
THREADS = (
    ("T3 Code", "rag-benchmark / Compare retrieval runs"),
    ("Claude", "order-worker / Verify idempotency retry"),
    ("Cursor", "focus-cli / Render timeline exporter"),
    ("T3 Code", "shader-lab / Debug frame pacing"),
    ("Claude", "rag-benchmark / Review ranking metrics"),
)
WORK = (
    ("Code", "focus-cli / Build the export fixture", None),
    ("chrome.exe", "asyncio — Asynchronous I/O - Google Chrome", "https://docs.python.org/3/library/asyncio.html"),
    ("Terminal", "rag-benchmark / Run benchmarks", None),
    ("chrome.exe", "Trace Inspector - Google Chrome", "http://localhost:5173/inspector"),
    ("Code", "shader-lab / Profile the render loop", None),
    ("Terminal", "order-worker / Replay test jobs", None),
)
DISTRACTIONS = (
    ("weixin.exe", "WeChat", None),
    ("chrome.exe", "Home / X - Google Chrome", "https://x.com/home"),
    ("chrome.exe", "GPU Kernel Deep Dive - YouTube - Google Chrome", "https://www.youtube.com/watch?v=demo"),
    ("discord.exe", "Discord Dev", None),
)
FOCUS_MINUTES = ((40, 38, 37), (58, 64), (43, 45, 45), (46, 49, 50))


def build_demo_dataset(anchor_date: str | None = None):
    anchor = date.fromisoformat(anchor_date) if anchor_date else date.today()
    rng = Random(2468)
    feeds = {kind: [] for kind in ("window", "afk", "agent", "web-chrome")}
    guards, annotations, dates = [], [], []

    def stamp(at):
        return datetime.fromtimestamp(at, timezone.utc).isoformat()

    def add(kind, at, seconds, **data):
        feeds[kind].append(dict(timestamp=stamp(at), duration=seconds, data=data))

    for day_index in range(7):
        day = anchor - timedelta(days=6 - day_index)
        dates.append(day.isoformat())
        guarded = day_index >= 3
        at = datetime.combine(day, time(9, 5 + day_index)).timestamp()
        start = at
        daily_opens = (18, 17, 16, 15)[day_index - 3] if guarded else (51, 48, 54)[day_index]
        wechat = round(daily_opens * .54)
        twitter = round(daily_opens * .20)
        youtube = round(daily_opens * .14)
        targets = [0] * wechat + [1] * twitter + [2] * youtube + [3] * (daily_opens - wechat - twitter - youtube)
        rng.shuffle(targets)
        glances = 0
        work_index = 0

        def window(seconds, app, title, url=None):
            nonlocal at
            add("window", at, seconds, app=app, title=title)
            if url:
                tab_title = title.removesuffix(" - Google Chrome")
                add("web-chrome", at, seconds, url=url, title=tab_title, audible=False, incognito=False)
            at += seconds

        def work(seconds):
            nonlocal work_index
            app, title, url = WORK[work_index % len(WORK)]
            work_index += 1
            if url and "docs.python.org" in url and seconds >= 24:
                first = round(seconds * .35, 1)
                window(first, app, "Coroutines and Tasks - Google Chrome",
                       "https://docs.python.org/3/library/asyncio-task.html")
                window(seconds - first, app, title, url)
            else:
                window(seconds, app, title, url)

        def pause(seconds):
            nonlocal at
            add("afk", at, seconds, status="afk")
            at += seconds

        def finish_hour(hour):
            edge = datetime.combine(day, time(hour)).timestamp()
            while edge - at > 180:
                work(min(rng.randint(720, 1050), edge - at - 180))
            if edge > at:
                pause(edge - at)

        def agent(when, event_name, thread=0):
            host, task = THREADS[thread]
            add("agent", when, 0, event=event_name, agent=host, session_id=f"demo-{thread}",
                project=task.split(" / ")[0])

        def glance():
            nonlocal glances
            sources = ((*THREADS[0], None), WORK[0], (*THREADS[1], None), WORK[1], (*THREADS[2], None))
            durations = (32, 38, 54, 35, 42) if guarded else (8,) * len(sources)
            source = (0, 0, 2, 0, 1, 2, 0, 4, 3, 0, 2, 1, 0, 4, 2)[glances % 15]
            before = at
            window(durations[source], *sources[source])
            if (guarded and glances in (0, 4, 11)) or (not guarded and glances % 3 != 2):
                thread = (0, 0, 1, 3, 2)[source]
                agent(max(before, at - (9 if glances % 3 == 0 else 23)), "UserPromptSubmit", thread)
            target = targets[glances]
            if guarded and target == 0:
                guards.append(dict(timestamp=stamp(at), event="allowed", delay_seconds=2.5))
            window(.2, "explorer.exe", "Taskbar")
            seconds = rng.randint(5, 13) if glances % 5 else rng.randint(35, 80)
            if glances % 4 == 0:
                agent(at + 1, "PermissionRequest" if glances % 8 else "Stop", (0, 1, 2)[glances % 3])
            window(seconds, *DISTRACTIONS[target])
            glances += 1

        def focus(block_minutes, permission=False):
            agent(at + 85, "UserPromptSubmit")
            if permission:
                agent(at + 210, "PermissionRequest")
            agent(at + block_minutes * 60 - 160, "Stop")
            half = round(block_minutes * 30, 1)
            window(half, *THREADS[0])
            # Brief 6s translation lookup mid-reading stitches cleanly via soft-grace deep focus
            window(6, "chrome.exe", "Google 翻译 - Google Chrome", "https://translate.google.com/?sl=en&tl=zh-CN")
            window(block_minutes * 60 - half, *THREADS[0])

        def session_wave(pairs, escapes):
            for visit in range(pairs):
                thread = 1 if visit % 2 == 0 else 2
                if visit == 0:
                    agent(at + 6, "UserPromptSubmit", thread)
                window(54, *THREADS[1])
                window(42, *THREADS[2])
                if visit == 2:
                    agent(at - 10, "Stop", thread=1)
                if visit < escapes:
                    glance()
                if visit == 5:
                    work(520)

        if guarded:
            blocks = FOCUS_MINUTES[day_index - 3]
            for visit in range(38):
                if visit % 12 == 0:
                    agent(at + 1, "UserPromptSubmit", 3)
                window(rng.randint(10, 13), *THREADS[3])
                work(rng.randint(8, 13))
                if visit % 12 == 6 or visit == 37:
                    agent(at - 1, "Stop", 3)
            session_wave(6, 1)
            finish_hour(10)
            focus(blocks[0], permission=True)
            glance()
            finish_hour(11)
            session_wave(14, 3)
            finish_hour(12)
            meeting = at
            agent(at - 15, "UserPromptSubmit", 1)
            window(900, "chrome.exe", "Architecture RFC - Google Chrome",
                   "https://docs.example.com/rfc/agent-gateway")
            agent(meeting + 38, "Stop", 1)
            add("afk", meeting + 180, 540, status="afk")
            work(300)
            if day == anchor:
                annotations.append(dict(id="demo-architecture-review", date=day.isoformat(),
                                        start=meeting, end=meeting + 900, note="线下架构讨论"))
            pause(1200)
            finish_hour(13)
            focus(blocks[1])
            finish_hour(14)
            session_wave(14, 4)
            finish_hour(15)
            if len(blocks) == 3:
                focus(blocks[2])
            for _ in range(2):
                glance()
                work(150)
            window(35, "chrome.exe", "OTP Sandbox Portal - Google Chrome", "https://otp-portal.example.org/verify")
            window(95, *THREADS[0])
            window(85, 'chrome.exe', 'Retrieval checks - Google Chrome',
                   'https://github.com/example/rag-benchmark/actions')
            window(65, 'Code', 'rag-benchmark / Verify scores')
            window(35, *THREADS[0])
            window(52, 'chrome.exe', 'Evaluation guide - Google Chrome', 'https://docs.example.org/eval')
            window(60, *THREADS[0])
            pause(10)
            window(64, 'SheetTool', '复核订单 SO-64218.xlsx')
            window(75, 'chrome.exe', 'SO-64218 订单进度 - Google Chrome', 'https://work.example.org/orders/SO-64218')
            window(48, 'DispatchDesk', 'SO-64218 确认交付')
            finish_hour(16)
            for visit in range(10):
                window(54, *THREADS[1])
                if glances < daily_opens:
                    glance()
                work(150 + visit * 9)
            for attempt in range((18, 21, 24, 26)[day_index - 3]):
                guards.append(dict(timestamp=stamp(start + 720 + attempt * 890 + rng.randint(0, 90)),
                                   event="dismissed_esc", delay_seconds=2.5))
            finish_hour(17)
        else:
            burst_hours = (9, 10, 13) if day_index == 1 else (9, 10, 13, 15)
            batch, remainder = divmod(daily_opens, len(burst_hours))
            for hour in range(9, 17):
                if hour in burst_hours:
                    for _ in range(batch + (burst_hours.index(hour) < remainder)):
                        for host in THREADS:
                            window(rng.randint(7, 10), *host)
                        glance()
                        work(rng.randint(6, 11))
                finish_hour(hour + 1)
        assert glances == daily_opens
        add("afk", start, at - start, status="not-afk")

    return {
        "buckets": {
            f"aw-watcher-{kind}_{HOST}": {
                "hostname": HOST,
                "type": "web.tab.current" if kind.startswith("web-") else kind,
                "events": events,
            }
            for kind, events in feeds.items()
        },
        "guard_events": guards,
        "annotations": annotations,
        "dates": dates,
    }
