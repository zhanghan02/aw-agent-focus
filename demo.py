"""Generate a week of fictional ActivityWatch and guard events."""

from datetime import date, datetime, time, timedelta, timezone
from random import Random


HOST = "demo-workstation"
THREADS = (
    ("T3 Code", "rag-benchmark / Compare retrieval runs"),
    ("Claude", "order-worker / Review retry settings"),
    ("T3 Code", "shader-lab / Inspect lighting pass"),
    ("T3 Code", "focus-cli / Implement session summary"),
    ("Claude", "rag-benchmark / Review ranking metrics"),
)


def build_demo_dataset(anchor_date: str | None = None):
    anchor = date.fromisoformat(anchor_date) if anchor_date else date.today()
    rng = Random(2468)
    feeds = {kind: [] for kind in ("window", "afk", "agent")}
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
        glance_number = 0
        daily_opens = 10 + (day_index - 3) * 2 if guarded else 48 + day_index
        open_slots = set(rng.sample(range(48), daily_opens)) if guarded else set()
        guard_slots = (set(rng.sample(sorted(set(range(48)) - open_slots), 15 + (day_index - 3) * 3))
                       if guarded else set())

        def window(seconds, app, title):
            nonlocal at
            add("window", at, seconds, app=app, title=title)
            at += seconds

        def agent(when, event_name, thread=0, app="claude"):
            add("agent", when, 0, event=event_name, agent=app, session_id=f"demo-{thread}",
                project=THREADS[thread][1].split(" / ")[0])

        for cycle in range(8):
            if guarded and cycle in ({0, 4, 7} if day_index % 2 == 0 else {0, 4}):
                agent(at + 45, "UserPromptSubmit")
                agent(at + 235, "Stop")
                window(rng.randint(1560, 2700), *THREADS[0])

            dispatch = {9, 26, 43, 60, 77, 94}
            if guarded:
                dispatch = {5, 13, 21, 29, 37, 45}
            elif cycle < day_index:
                dispatch.add(110)
            slot = 0
            steps = (46 if day_index % 2 else 56) if guarded else 116 + 2 * day_index
            for step in range(steps):
                if guarded:
                    app, title = [THREADS[0], ("Code", "rag-benchmark / Edit retrieval fixture"),
                                  ("Terminal", "rag-benchmark / Run benchmarks")][step % 3]
                else:
                    app, title = THREADS[step % len(THREADS)]
                started = at
                window(rng.randint(9, 13) if guarded else 8, app, title)
                if step not in dispatch:
                    continue
                guard_slot = 6 * cycle + slot
                slot += 1
                if guarded:
                    if guard_slot in guard_slots:
                        guards.append(dict(timestamp=stamp(at), event="dismissed_esc", delay_seconds=2.5))
                    if guard_slot not in open_slots:
                        continue
                    guards.append(dict(timestamp=stamp(at), event="allowed", delay_seconds=2.5))
                    if glance_number in (0, 2):
                        agent(started, "beforeSubmitPrompt", app="codex")
                elif glance_number < 17:
                    agent(started - (0 if glance_number % 3 == 0 else 16), "UserPromptSubmit",
                          step % len(THREADS))
                window(0.2, "explorer.exe", "Taskbar")
                glance = rng.randint(3, 12) if glance_number % 9 else rng.randint(21, 65)
                if guarded and glance_number % 3 == 0:
                    glance *= 2
                window(glance, "weixin.exe", "WeChat")
                if glance_number % 4 == 0:
                    agent(at - 2, "PermissionRequest" if glance_number % 8 else "Stop")
                glance_number += 1

            if not guarded and cycle >= 5:
                agent(at + 60, "UserPromptSubmit", cycle % len(THREADS))
                agent(at + 200, "Stop", cycle % len(THREADS))
            if guarded and cycle % 2 == 0:
                agent(at + 45, "beforeSubmitPrompt", app="codex")
            window(rng.randint(700, 840) if guarded else rng.randint(730, 860),
                   "Code", "focus-cli / Work on the summary")
            if guarded and cycle == 3:
                meeting = at
                window(900, "Browser", "Browser - Architecture RFC")
                agent(meeting + 38, "Stop")
                add("afk", meeting + 180, 540, status="afk")
                window(450, *THREADS[0])
                if day == anchor:
                    annotations.append(dict(id="demo-architecture-review", date=day.isoformat(),
                                            start=meeting, end=meeting + 900, note="线下架构讨论"))
            add("afk", at, 180, status="afk")
            at += 180
        add("afk", datetime.combine(day, time(9)).timestamp(),
            at - datetime.combine(day, time(9)).timestamp(), status="not-afk")

    return {
        "buckets": {
            f"aw-watcher-{kind}_{HOST}": {"hostname": HOST, "events": events}
            for kind, events in feeds.items()
        },
        "guard_events": guards,
        "annotations": annotations,
        "dates": dates,
    }
