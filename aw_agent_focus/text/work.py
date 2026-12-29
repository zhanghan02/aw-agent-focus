"""Align text evidence with real foreground windows; never use the comparison ledger."""

import threading
from collections import defaultdict
from datetime import date

from aw_agent_focus.analyzer import covers, task_evidence, SWITCH_GAP, fingerprint
from aw_agent_focus.tasks.task_book import CHAT, SECRET
from aw_agent_focus.tasks.work_events import portal_page
from aw_agent_focus.text.context import (
    capture,
    settings,
    sample_store,
    purge,
    split_topics,
    read_samples,
)
from aw_agent_focus.text.model import TextModel, concepts, LABELS

DEMO = {
    "3d",
    "2d",
    "scada",
    "heatmap",
    "demo",
    "example",
    "interactive",
    "simulation",
    "visualisation",
    "visualization",
    "webgl",
    "交互",
    "三维",
    "可视化",
    "演示",
    "仿真",
    "示例",
}


class TextAnalysis:
    def __init__(self, directory):
        cfg = settings(directory)
        self.apps = cfg.get("apps", [])
        self.comparison = cfg.get("comparison") is True
        self.db = sample_store(directory)
        self.model = TextModel(directory / "text-context.sqlite3", cfg)
        self.directory = directory
        self.last_purge = date.today()

    def start(self):
        if self.apps:
            threading.Thread(
                target=capture, args=(self.directory, self.apps), daemon=True
            ).start()

    def samples(self, day):
        if self.last_purge != date.today():
            purge(self.db)
            self.last_purge = date.today()
        return read_samples(self.db, day)

    def status(self, day):
        count = self.db.execute(
            "SELECT count(*) FROM samples WHERE date(at,'unixepoch','localtime')=?",
            (day,),
        ).fetchone()[0]
        return f"AW 文本 · 前台标题 {count} 个采样点 · 模型{self.model.status}"


def prepare(session, steps, barriers):
    steps, session.labels = split_topics(steps, session.samples, barriers)
    return steps


def correlate(session, rows, steps, barriers, protected, links, changes):
    index = {w.start: i for i, w in enumerate(steps)}
    windows = {
        i: steps[index[r["start"]]] for i, r in enumerate(rows) if r["start"] in index
    }
    valid = {
        i
        for i, w in windows.items()
        if rows[i]["via"] != "人工纠正"
        and w.start not in protected
        and not w.aux
        and not w.distraction
        and not CHAT.search(w.app)
        and not CHAT.search(w.title)
        and not covers(barriers, w.start, w.end)
        and not task_evidence(w)["ids"]
    }
    changed = set()

    def assign(i, task, via):
        rows[i].update(
            task=task, via=via, known=True, work=True, kind="work", linked=False
        )
        changed.add(i)

    def adjacent(i, j):
        if i not in valid or j not in valid or j != i + 1:
            return False
        left, right = rows[i]["end"], rows[j]["start"]
        return 0 <= right - left <= 5 and not covers(barriers, left, right)

    # A page class does not identify a task. Keep unrelated visits separate.
    pages = {}
    clusters = {}
    for i in sorted(valid):
        w = windows[i]
        if (
            not w.rule_target
            or w.rule_target[0] != "domain"
            or w.generic_title
            or portal_page(w)
        ):
            continue
        host = w.rule_target[1].casefold()
        if (
            host in ("localhost", "intranet", "::1")
            or host.startswith("127.")
            or w.ai_task
            and w.ai_task[0] == "ai"
        ):
            continue
        title = w.title.partition(" / ")[2]
        words = concepts(title)
        if not words or len(words) == 1 and not DEMO.intersection(words):
            continue
        if rows[i]["known"] and (not DEMO.intersection(words) or SECRET.search(title)):
            continue
        n = session.book.text.model.predict(words, session.day)
        if not n or (n == 1 and not DEMO.intersection(words)):
            continue
        # Broad categories cannot overwrite an existing work item or turn a generic page into work.
        if n != 1 and (rows[i]["known"] or len(words) < 2):
            continue
        key = (n, "" if n == 1 else host)
        prior = clusters.get(key)
        if (
            prior
            and 0 <= w.start - prior[1] <= 900
            and not covers(barriers, prior[1], w.start)
        ):
            task = prior[0]
        else:
            scope = fingerprint(host + ":" + str(w.start))
            task = session.register(
                "reference:" + str(n) + ":" + scope, LABELS[n], "未识别项目"
            )
        clusters[key] = (task, w.end)
        pages[i] = task
        assign(i, task, "文本模型 · 网页")

    # A named goal and a related resource must meet twice. A repeated pairing
    # can disambiguate a single intervening portal page or a demo series.
    edges = defaultdict(list)
    for i in sorted(valid):
        w = windows[i]
        if i not in pages and (
            not portal_page(w) or rows[i]["via"] == "页面联动" or w.duration > 60
        ):
            continue
        tokens = concepts(w.title.partition(" / ")[2])
        if not tokens:
            continue
        resource = pages.get(i, (w.rule_target[1], tokens))
        for j in (i - 1, i + 1):
            if not adjacent(min(i, j), max(i, j)) or not rows[j]["known"]:
                continue
            peer = windows[j]
            if (
                not peer.ai_task
                or peer.ai_task[0] != "ai"
                or rows[j]["via"] not in ("本机规则", "前台文档标题")
            ):
                continue
            tid = rows[j]["task"]
            subject = concepts(session.meta[tid]["name"])
            if subject:
                edges[resource, tid].append((i, j, subject, tokens))
    supported = defaultdict(set)
    for (_, tid), visits in edges.items():
        for i, j, subject, tokens in visits:
            # A → B → A supplies two neighbours but only one visit to B.
            # Require an independent visit before transferring a portal page.
            if i not in pages and not any(
                h != i
                and abs(rows[i]["start"] - rows[h]["start"]) <= 900
                and not covers(
                    barriers,
                    min(rows[i]["start"], rows[h]["start"]),
                    max(rows[i]["end"], rows[h]["end"]),
                )
                for h, _, _, _ in visits
            ):
                continue
            if not any(
                k != j
                and abs(rows[i]["start"] - rows[h]["start"]) <= 180
                and not covers(
                    barriers,
                    min(rows[i]["start"], rows[h]["start"]),
                    max(rows[i]["end"], rows[h]["end"]),
                )
                for h, k, _, _ in visits
            ):
                continue
            if (
                session.book.text.model.predict(subject + ("|",) + tokens, session.day)
                == 1
            ):
                supported[i].add(tid)
    for i, candidates in supported.items():
        if len(candidates) == 1:
            tid = next(iter(candidates))
            if i in pages:
                pages[i] = tid
            assign(i, tid, "文本模型 · 跨应用核对")

    # A repeated AI ↔ reference exchange supports a return. Stop at a different
    # task, a long gap, a real document title or a competing reference.
    pairs = defaultdict(list)
    for i in sorted(valid):
        w = windows[i]
        if not w.ai_task or w.ai_task[0] != "ai":
            continue
        nearby = {
            pages[k]
            for k in (i - 1, i + 1)
            if k in pages and adjacent(min(i, k), max(i, k))
        }
        if len(nearby) != 1:
            continue
        task = nearby.pop()
        pairs[task, w.app].append(i)
    for (task, app), positions in pairs.items():
        for i in positions:
            r = rows[i]
            if r["known"] or r["seconds"] > 120 or not r["work"]:
                continue
            bracket = (
                pages.get(i - 1) == task == pages.get(i + 1)
                and adjacent(i - 1, i)
                and adjacent(i, i + 1)
            )
            repeat = (
                pages.get(i - 1) == task
                and adjacent(i - 1, i)
                and any(
                    j != i
                    and abs(rows[j]["start"] - r["start"]) <= 180
                    and not covers(
                        barriers,
                        min(r["start"], rows[j]["start"]),
                        max(r["end"], rows[j]["end"]),
                    )
                    for j in positions
                )
            )
            returning = (
                r["seconds"] <= 10
                and pages.get(i + 1) == task
                and adjacent(i, i + 1)
                and any(
                    j < i
                    and r["start"] - rows[j]["end"] <= 60
                    and not covers(barriers, rows[j]["end"], r["start"])
                    for j in positions
                )
            )
            if bracket or repeat or returning:
                assign(i, task, "文本推断 · 资料往返")

    for i in sorted(changed | {i + 1 for i in changed}):
        if (
            i == 0
            or i not in windows
            or i - 1 not in windows
            or rows[i]["start"] in protected
        ):
            continue
        n = index[rows[i]["start"]]
        prev, cur = rows[i - 1 : i + 1]
        same = prev["task"] == cur["task"]
        joined = (
            prev["known"]
            and cur["known"]
            and prev["work"]
            and cur["work"]
            and 0 <= cur["start"] - prev["end"] <= (SWITCH_GAP if same else 5)
            and not covers(barriers, prev["end"], cur["start"])
        )
        cur["linked"] = same and joined
        (links.add if cur["linked"] else links.discard)(n)
        (changes.add if joined and not same else changes.discard)(n)
