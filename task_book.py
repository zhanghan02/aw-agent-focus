"""Local task attribution and retention. No writes to upstream event stores."""

import json
import re
import sqlite3
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from threading import RLock

from analyzer import (
    PHASES,
    covers,
    day_bounds,
    fingerprint,
    parse_date,
    review_topic,
    subtract,
    task_evidence,
    union,
)

PROJECTS = ("AW Agent Focus", "MineContext", "MES", "ERP", "CAD", "知识系统")
CHAT = re.compile(
    r"wechat|weixin|微信|钉钉|飞书|dingtalk|lark|telegram|discord|slack|(^|\b)qq\b|whatsapp", re.I
)
SECRET = re.compile(
    r"https?://|[\\/]|@|\b(?:sk-|bearer|token|password|secret|api[_ -]?key)|密码|密钥|验证码|[a-z0-9_-]{26,}|\d{7,}",
    re.I,
)
GOALS = [
    (
        "整合任务复盘",
        "AW Agent Focus",
        r"任务复盘|任务归类|专注评分|跨午夜|注意力遥测|aw.agent.focus.*minecontext|minecontext.*aw.agent.focus",
    ),
    ("接入内网模型", "MineContext", r"qwen|bge-m3|千问|嵌入模型|向量模型|模型接入|内网模型"),
    ("搭建源码环境", "MineContext", r"源码运行|源码版|启动环境|源码环境"),
]


def safe(text):
    return isinstance(text, str) and 0 < len(text.strip()) <= 80 and not SECRET.search(text)


def caption(text):
    if not safe(text):
        raise ValueError("请使用简短的脱敏名称，不含链接、密钥或路径")
    return " ".join(text.split())


def pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def score(k):
    if not k.get("active_minutes"):
        return None
    return max(
        0,
        min(
            100,
            int(
                80.5
                + min(25, k["task_deep_minutes"] * 0.165)
                - min(28, k["task_interruptions"] * 0.45)
                - k["task_distraction_rate_60s"] * 0.12
                - min(12, k["oom_hours"] * 2)
            ),
        ),
    )


def intervals(events, start, end):
    """Pair only unambiguous starts. Pair across midnight before clipping."""
    pending, result, seen = {}, [], set()

    def add(identity, left, right, status):
        if right <= start or left >= end:
            return
        result.append(
            dict(
                id=fingerprint(str((identity, left))),
                agent=identity[0][:26],
                start=max(start, left),
                end=min(end, right) if status != "missing" else None,
                phase=status,
                continued=left < start,
            )
        )

    for at, _, event in sorted(events, key=lambda e: e[0]):
        phase = PHASES.get(str(event.get("event")).casefold(), event.get("phase"))
        session = (
            event.get("turn_id") or event.get("run_id") or event.get("session_id") or event.get("thread_key")
        )
        if not session:
            continue
        key = (str(event.get("agent") or "Agent"), str(session))
        marker = (key, at, phase)
        if marker in seen:
            continue
        seen.add(marker)
        if phase == "thinking_start":
            if key in pending:
                add(key, pending[key][0], at, "missing")
            pending[key] = (at, event.get("thread_key"))
        elif phase in ("turn_end", "blocked_waiting"):
            if key not in pending and event.get("thread_key"):
                matches = [k for k, v in pending.items() if v[1] == event["thread_key"] and k[0] == key[0]]
                if len(matches) == 1:
                    key = matches[0]
            if key in pending:
                left, _ = pending.pop(key)
                if left < at:
                    add(key, left, at, phase)
    for key, (at, _) in pending.items():
        if start <= at < end:
            add(key, at, end, "missing")
    return result


class Book:
    def __init__(self, directory=None, companion=None, today=date.today):
        self.lock = RLock()
        self.today = today
        self.mc = companion
        if directory:
            directory.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(
            directory / "tasks.sqlite3" if directory else ":memory:", check_same_thread=False
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          PRAGMA secure_delete=ON;
          CREATE TABLE IF NOT EXISTS days(day TEXT PRIMARY KEY, summary TEXT, detail TEXT, version TEXT);
          CREATE TABLE IF NOT EXISTS catalog(id TEXT PRIMARY KEY,name TEXT,project TEXT,related TEXT);
          CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY,day TEXT,op TEXT,task TEXT);
          CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,day TEXT);
          CREATE TABLE IF NOT EXISTS checks(day TEXT,id TEXT,body TEXT,PRIMARY KEY(day,id));
          CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        """)
        self.prune()

    def cutoff(self):
        return str(self.today() - timedelta(days=89))

    def prune(self):
        with self.lock, self.db:
            cutoff = self.cutoff()
            self.db.execute("UPDATE days SET detail=NULL WHERE day<? AND detail IS NOT NULL", (cutoff,))
            for table in ("requests", "changes", "checks"):
                self.db.execute(f"DELETE FROM {table} WHERE day<?", (cutoff,))

    def active(self):
        return self.db.execute("SELECT 1 FROM settings WHERE key='active'").fetchone() is not None

    def history(self):
        return {
            r["id"]: dict(name=r["name"], project=r["project"], related=json.loads(r["related"]))
            for r in self.db.execute("SELECT * FROM catalog")
        }

    def read(self, day):
        row = self.db.execute("SELECT * FROM days WHERE day=?", (day,)).fetchone()
        if not row:
            return None
        data = json.loads(row["summary"])
        data.update(
            json.loads(row["detail"])
            if row["detail"] and day >= self.cutoff()
            else dict(expired=True, ops=[], rounds=[])
        )
        return dict(data, revision=row["version"])

    def present(self, day):
        data = self.read(day)
        if data is None:
            return None
        meta = self.history()
        totals = defaultdict(float)
        for r in self.db.execute("SELECT summary FROM days"):
            for item in json.loads(r[0])["tasks"]:
                totals[item["id"]] += item["seconds"]
        for task in data["tasks"]:
            task.update(meta[task["id"]], total=round(totals[task["id"]], 2))
        if data.get("expired"):
            data["rounds"] = []
        data["note"] = " · ".join(t["name"] for t in data["tasks"][:3])
        data.update(
            active=self.active(),
            connection=self.mc.status if self.mc else "本机规则",
            catalog=meta,
            checked=self.db.execute("SELECT count(*) FROM checks").fetchone()[0],
        )
        return data

    def task(self, tid):
        meta = self.history().get(tid)
        if not meta:
            raise ValueError("任务不存在")
        history = []
        for row in self.db.execute("SELECT * FROM days ORDER BY day DESC"):
            task = next((t for t in json.loads(row["summary"])["tasks"] if t["id"] == tid), None)
            if task:
                ops = [op for op in self.read(row["day"])["ops"] if op["task"] == tid]
                history.append(dict(**task, day=row["day"], ops=ops, expired=not row["detail"]))
        return dict(**meta, days=history)

    def change(self, p):
        with self.lock, self.db:
            self.prune()
            day = parse_date(p["date"]).isoformat()
            req = p.get("request", "")
            if not isinstance(req, str) or not re.fullmatch(r"[0-9a-f-]{16,48}", req):
                raise ValueError("无效请求编号")
            if self.db.execute("SELECT 1 FROM requests WHERE id=?", (req,)).fetchone():
                return {"ok": True}
            report = self.read(day)
            if (
                not report
                or day < self.cutoff()
                or (p["action"] != "audit" and p.get("revision") != report["revision"])
            ):
                raise ValueError("数据已更新或过期，请刷新")
            action = p["action"]
            if action in ("activate", "preview"):
                if action == "activate":
                    if (
                        sum(
                            any(x["answer"] != "unsure" for x in items)
                            for items in self.audit()["days"].values()
                        )
                        < 2
                    ):
                        raise ValueError("请先完成两个工作日的抽查")
                    self.db.execute("INSERT OR REPLACE INTO settings VALUES('active','1')")
                else:
                    self.db.execute("DELETE FROM settings WHERE key='active'")
            elif action == "audit":
                if not 1 <= len(p["results"]) <= 10 or not any(
                    r.get("answer") != "unsure" for r in p["results"]
                ):
                    raise ValueError("需要至少一段可核对的记录，若全部记不清，请换一天抽查")
                for row in p["results"]:
                    if row["answer"] not in ("correct", "task", "project", "break", "unsure"):
                        raise ValueError("无效抽查")
                    op = next((x for x in report["ops"] if x["id"] == row["id"]), None)
                    if (
                        not op
                        or row["predicted"] != op["task"]
                        or row["interrupted"] != op.get("interrupted", False)
                        or row["name"] != self.history()[op["task"]]["name"]
                        or row["project"] != self.history()[op["task"]]["project"]
                    ):
                        raise ValueError("样本预测已变化，请刷新后重新抽查")
                    answer = row["answer"]
                    if answer == "correct" and op["work"] and not op["known"]:
                        answer = "task"
                    if (
                        not isinstance(row["seconds"], (float, int))
                        or not 0 <= row["seconds"] <= op["seconds"] + 0.01
                    ):
                        raise ValueError("时长已变化，请刷新后重新抽查")
                    self.db.execute(
                        "INSERT OR IGNORE INTO checks VALUES(?,?,?)",
                        (
                            day,
                            op["id"],
                            pack(
                                dict(
                                    answer=answer,
                                    predicted=op["task"],
                                    seconds=row["seconds"],
                                    original=op.get("baseline", False),
                                    known=op["known"],
                                    project_known=row["project"] != "未识别项目",
                                    work=op["work"],
                                    interrupt_error=bool(row.get("interrupt_error")),
                                )
                            ),
                        ),
                    )
            else:
                tid = p.get("target")
                if action == "new":
                    tid = fingerprint("user:" + req)
                    self.db.execute(
                        "INSERT INTO catalog VALUES(?,?,?,?)",
                        (tid, caption(p["name"]), caption(p["project"]), "[]"),
                    )
                if action != "undo" and tid not in self.history():
                    raise ValueError("目标任务不存在")
                if action == "rename":
                    project = caption(p["project"])
                    related = list(
                        dict.fromkeys(caption(n) for n in p["related"] if n.strip() and n.strip() != project)
                    )
                    self.db.execute(
                        "UPDATE catalog SET name=?,project=?,related=? WHERE id=?",
                        (caption(p["name"]), project, pack(related), tid),
                    )
                    self.db.execute("UPDATE days SET version=lower(hex(randomblob(12)))")
                elif action in ("new", "move", "undo"):
                    valid = {op["id"] for op in report["ops"]}
                    if not p["ids"] or not set(p["ids"]) <= valid:
                        raise ValueError("操作记录已改变")
                    for oid in set(p["ids"]):
                        if action == "undo":
                            self.db.execute(
                                "DELETE FROM changes WHERE seq=(SELECT max(seq) FROM changes WHERE day=? AND op=?)",
                                (day, oid),
                            )
                        else:
                            self.db.execute("INSERT INTO changes(day,op,task) VALUES(?,?,?)", (day, oid, tid))
                else:
                    raise ValueError("不支持的操作")
            self.db.execute("INSERT INTO requests VALUES(?,?)", (req, day))
            self.db.execute("UPDATE days SET version=lower(hex(randomblob(12))) WHERE day=?", (day,))
            return {"ok": True}

    def audit(self):
        results = defaultdict(list)
        for r in self.db.execute("SELECT * FROM checks ORDER BY day"):
            results[r["day"]].append(json.loads(r["body"]))
        return dict(days=results)

    def session(self, day):
        return Attribution(self, day)


class Attribution:
    def __init__(self, book, day):
        self.book, self.day = book, day
        self.fix = dict(book.db.execute("SELECT op,task FROM changes WHERE day=? ORDER BY seq", (day,)))
        self.meta = book.history()
        self.rows = []
        self.rounds = []
        self.orphans = set(self.fix)
        self.interruptions = set()
        self.used = []
        self.mc = book.mc
        self.evidence = self.mc.read(day) if self.mc else []
        self.previous = {}
        previous = book.read(day)
        if previous:
            self.previous = {r["id"]: r for r in previous["ops"] if r.get("topics")}
        self.times = [r["at"] for r in self.evidence]
        self.start, self.end = day_bounds(parse_date(day))
        self.prior = {}
        self.lookup = defaultdict(set)
        for key, meta in self.meta.items():
            if "待识别" not in meta["name"] and meta["name"] != "沟通片段":
                self.lookup[meta["name"].casefold()].add(key)
        for row in book.db.execute(
            "SELECT detail FROM days WHERE day<? AND detail IS NOT NULL ORDER BY day DESC LIMIT 14", (day,)
        ):
            for item in reversed(json.loads(row[0])["ops"]):
                if item.get("context") and item["task"] not in self.prior:
                    self.prior[item["task"]] = item

    def register(self, key, name, project, related=()):
        tid = fingerprint(key)
        if tid not in self.meta:
            self.meta[tid] = dict(name=name, project=project, related=list(related))
        return tid

    def point(self, left, right):
        # A screen may contain multiple different tasks. Require a unique
        # observation, fully inside this foreground step, not a summary span.
        points = self.evidence[bisect_left(self.times, left) : bisect_left(self.times, right)]
        valid = [p for p in points if p["at"] + 1 <= right]
        if not valid:
            return {}
        exact = [p for p in valid if not p["merged"]]
        if len({p["context"] for p in exact}) == 1:
            return dict(exact[0])
        if len({p["context"] for p in valid}) == 1:
            return dict(valid[0])
        # A merged summary is never sufficient on its own. Keep only its
        # intersection with other candidates and require independent support.
        common = set.intersection(*(set(p["topics"]) for p in valid))
        return dict(topics=sorted(common), merged=True) if len(common) >= 2 else {}

    def identify(self, w, point, oid):
        hint = point.get("topics", [])
        facts = task_evidence(w)
        comm = bool(CHAT.search(w.app) or CHAT.search(w.title))
        normalized = w.title.replace(" / ", " · ")
        title = "" if comm or w.generic_title or SECRET.search(normalized) else normalized
        if point.get("merged") and not any(tag.casefold() in title.casefold() for tag in hint):
            hint = []
            point.clear()
        text = (title + " " + " ".join(hint)).casefold()
        projects = [
            p for p in PROJECTS if (re.search(r"(?<![a-z])" + re.escape(p.casefold()) + r"(?![a-z])", text))
        ]
        if re.search(r"aw-agent-focus|activitywatch", text) and "AW Agent Focus" not in projects:
            projects.insert(0, "AW Agent Focus")
        project = projects[0] if projects else "未识别项目"
        if (
            project == "未识别项目"
            and not comm
            and safe(facts["project"])
            and re.fullmatch(r"[\w.-]{3,36}", facts["project"])
        ):
            project = facts["project"]
        action = review_topic(w) if not comm else None
        via = "本机规则"
        known = True
        if facts["ids"] and not comm and len(facts["ids"]) == 1:
            code = next(iter(facts["ids"]))
            goal = code if safe(code) else "业务单据 " + fingerprint(code)[:6]
            key = "issue:" + code
        elif hint or title:
            goal = None
            for label_, scope, pattern in GOALS:
                if re.search(pattern, text) and (
                    scope in projects or (scope == "AW Agent Focus" and not projects)
                ):
                    project, goal = scope, label_
                    break
            if not goal and hint and any(tag not in PROJECTS for tag in hint):
                goal = " · ".join(hint[:3])
            if not goal and action and title:
                # Keep identifiers, not the original window caption.
                terms = sorted(facts["files"] or facts["terms"])
                goal = " · ".join(terms[:3])
                if not goal:
                    fragments = re.findall(r"[\u4e00-\u9fff]{2,12}", action[1])
                    goal = (
                        " · ".join(fragments[:2])
                        if fragments and "".join(fragments) != title.strip()
                        else None
                    )
                if goal and (goal.casefold() == w.app.casefold() or goal.casefold() == project.casefold()):
                    goal = None
            if not goal or not safe(goal):
                goal = None
            key = "goal:" + str(goal).casefold() + ":" + project.casefold()
            if hint:
                via = "重复采集推断" if point.get("inferred") else "本机主题"
        else:
            goal = None
        if not goal:
            goal = "沟通片段" if comm else w.app[:32] + " · 待识别"
            key = "temporary:" + self.day + ":" + w.app
            known = False
            via = "临时归类"
        tid = fingerprint(key)
        matches = self.lookup[goal.casefold()]
        if (
            known
            and project == "未识别项目"
            and len(matches) == 1
            and len(goal) >= 6
            and tid not in self.meta
        ):
            return next(iter(matches)), "历史目标", True
        if (
            hint
            and self.mc
            and tid not in self.prior
            and not facts["ids"]
            and not any(goal == g[0] for g in GOALS)
        ):
            choices = [
                r
                for t, r in self.prior.items()
                if t != tid
                and r.get("topics")
                and set(hint) & set(r["topics"])
                and t in self.meta
                and (project == "未识别项目" or self.meta[t]["project"] == project)
            ]
            if choices:
                answer = self.mc.choose(point, choices[:4])
                if answer and 0 <= answer["choice"] < min(len(choices), 4):
                    return choices[answer["choice"]]["task"], answer["via"], True
        return self.register(key, goal, project, [p for p in projects if p != project]), via, known

    def assign(self, feed, steps, links, changes, chat, barriers, routes):
        bounds = [b for _, b in barriers]
        local = []
        previous = None
        manual = {
            p["id"]: p["status"]
            for route in routes
            if route["manual"]
            for p in route["pages"]
            if p["manual"] or route["status"] in ("same", "different")
        }
        for i, w in enumerate(steps):
            point = self.point(w.start, w.end)
            # Repeated aligned observations of a single subject can support a
            # generic AI window. Never transfer this inference to a messenger.
            if (
                point.get("merged")
                and point.get("context")
                and w.ai_task
                and w.ai_task[0] == "ai"
                and not CHAT.search(w.app)
                and not review_topic(w)
                and any(t in PROJECTS for t in point["topics"])
            ):
                matches = {
                    r["at"]
                    for r in self.evidence[bisect_left(self.times, w.start) : bisect_left(self.times, w.end)]
                    if r["context"] == point["context"] and r["at"] + 1 <= w.end
                }
                if len(matches) >= 2:
                    point["merged"] = False
                    point["inferred"] = True
            pieces = list(subtract(w.start, w.end, barriers, bounds))
            if not pieces:
                previous = None
                continue
            left = pieces[0][0]
            oid = fingerprint(f"{feed}:{self.day}:{w.app}:{left:.6f}:{w.context}")
            if oid in self.fix:
                tid, via, known = self.fix[oid], "人工纠正", True
            else:
                cached = self.previous.get(oid)
                if (
                    not point
                    and cached
                    and cached["via"] != "人工纠正"
                    and (
                        not self.mc or self.mc.status != "MineContext 已连接" or self.day not in self.mc.days
                    )
                ):
                    point = dict(topics=cached["topics"], context=cached.get("context"))
                    tid, via, known = cached["task"], cached["via"], cached["known"]
                else:
                    tid, via, known = self.identify(w, point, oid)
            edge = fingerprint(f"{feed}:step:{steps[i - 1].start:.6f}:{w.start:.6f}") if i else ""
            contiguous = (
                previous
                and 0 <= w.start - previous["end"] <= 5
                and not covers(barriers, previous["start"], w.end)
            )
            work = bool(w.work or i in chat or i in links or i + 1 in links or oid in self.fix)
            if (
                CHAT.search(w.app)
                and point
                and not point.get("merged")
                and (
                    "工作沟通" in point["topics"]
                    or any(p in point["topics"] for p in PROJECTS)
                    and len(point["topics"]) > 1
                )
            ):
                work = True
                chat.add(i)
            if contiguous and work and previous["work"]:
                force = manual.get(edge)
                if force == "different" or (i in changes and not force and tid != previous["task"]):
                    links.discard(i)
                    if tid == previous["task"] and oid not in self.fix:
                        tid = self.register(
                            "split:" + oid, self.meta[tid]["name"] + " · 独立", self.meta[tid]["project"]
                        )
                elif (
                    i in links
                    and oid not in self.fix
                    and (force == "same" or not known or not previous["known"] or tid == previous["task"])
                ):
                    if known and not previous["known"] and previous["id"] not in self.fix:
                        previous.update(task=tid, known=True, via="相邻操作")
                    else:
                        tid, known, via = previous["task"], previous["known"], "连续操作"
                if (
                    tid == previous["task"]
                    and force != "different"
                    and (known or i in links or w.context == steps[i - 1].context)
                ):
                    links.add(i)
                    changes.discard(i)
                else:
                    links.discard(i)
                    if known and previous["known"]:
                        changes.add(i)
            elif i in links:
                links.discard(i)
            if work and w.distraction:
                chat.add(i)
            for index, (a, b) in enumerate(pieces):
                op = oid if not index else fingerprint(oid + str(a))
                current = self.fix.get(op, tid)
                row = dict(
                    id=op,
                    start=a,
                    end=b,
                    seconds=round(b - a, 3),
                    app=w.app[:45],
                    task=current,
                    work=work or op in self.fix,
                    known=known or op in self.fix,
                    via="人工纠正" if op in self.fix else via,
                    baseline=bool(review_topic(w)) if not CHAT.search(w.app) else False,
                    kind="work" if work or op in self.fix else "distraction" if w.distraction else "other",
                    linked=bool(i in links and not index),
                    topics=point.get("topics", []),
                    context=point.get("context"),
                )
                local.append(row)
                previous = row
                if point and known and work and via != "人工纠正" and not point.get("merged"):
                    self.prior[current] = row
        # A generic AI/terminal step bracketed by the same identified task is a
        # useful local fallback. Do not bridge breaks or manual boundaries.
        for j in range(1, len(local) - 1):
            prev, row, nxt = local[j - 1 : j + 2]
            if (
                not row["known"]
                and row["work"]
                and prev["known"]
                and prev["work"]
                and nxt["work"]
                and prev["task"] == nxt["task"]
                and row["seconds"] <= 300
                and not covers(barriers, prev["end"], nxt["start"])
                and not manual
                and max(row["start"] - prev["end"], nxt["start"] - row["end"]) <= 5
            ):
                row.update(task=prev["task"], via="前后同一任务", known=True, linked=True)
                for n, step in enumerate(steps):
                    if step.start in (row["start"], nxt["start"]):
                        links.add(n)
                        changes.discard(n)
                nxt["linked"] = True
        return local

    def collect(self, local, interruptions, events, pauses, offline):
        self.rounds.extend(intervals(events, self.start, self.end))
        self.interruptions.update(interruptions)
        for a, b in pauses + offline:
            self.used.append((a, b))
        self.rows.extend(local)

    def finish(self, report):
        # A single person can have only one foreground operation per instant.
        ops = []
        last = self.start
        for row in sorted(self.rows, key=lambda r: (r["start"], r["end"])):
            if row["end"] <= last:
                continue
            row["start"] = max(last, row["start"])
            row["seconds"] = round(row["end"] - row["start"], 3)
            last = row["end"]
            ops.append(row)
        day = self.day
        db = self.book.db
        self.orphans.difference_update(op["id"] for op in ops)
        if day < self.book.cutoff():
            return self.book.present(day)
        old = self.book.read(day)
        if not ops and old and old["ops"] and not any(report["timeline"]["annotations"]):
            result = self.book.present(day)
            result["stale"] = True
            return result
        totals = {}
        run = 0
        prev = None
        for op in ops:
            if op["work"]:
                t = totals.setdefault(
                    op["task"],
                    dict(
                        id=op["task"],
                        seconds=0,
                        interruptions=0,
                        segments=0,
                        longest=0,
                        unknown=0,
                        apps=[],
                        manual=0,
                    ),
                )
                t["seconds"] += op["seconds"]
                t["segments"] += 1
                if op["via"] == "人工纠正":
                    t["manual"] += 1
                if not op["known"]:
                    t["unknown"] += op["seconds"]
                if op["app"] not in t["apps"]:
                    t["apps"].append(op["app"])
                run = (
                    run + op["seconds"]
                    if (
                        prev
                        and prev["work"]
                        and prev["task"] == op["task"]
                        and op["linked"]
                        and op["start"] - prev["end"] <= 5
                    )
                    else op["seconds"]
                )
                t["longest"] = max(t["longest"], run)
            prev = op
        unattributed = 0
        ends = [o["end"] for o in ops]
        for at in self.interruptions:
            j = bisect_left(ends, at + 0.001) - 1
            if j >= 0 and ops[j]["work"] and at - ends[j] <= 5 and not covers(self.used, ends[j], at):
                totals[ops[j]["task"]]["interruptions"] += 1
                ops[j]["interrupted"] = True
            else:
                unattributed += 1
        spans = []
        for turn in self.rounds:
            a, b = turn["start"], turn["end"]
            if b is None:
                continue
            spans.append((a, b))
            idx = bisect_left(ends, a + 0.00001)
            origin = ops[idx] if idx < len(ops) and ops[idx]["start"] <= a and ops[idx]["work"] else None
            target = origin["task"] if origin and origin["known"] and not turn["continued"] else None
            turn["task"] = target
            stats = defaultdict(float)
            for op in ops[idx:]:
                if op["start"] >= b:
                    break
                seconds = min(b, op["end"]) - max(a, op["start"])
                category = op["kind"]
                if target and op["known"] and op["work"]:
                    category = "same" if target == op["task"] else "parallel"
                stats[category] += seconds
            stats["away"] = covers(union(self.used), a, b)
            stats["gap"] = max(0, b - a - sum(stats.values()))
            turn["activity"] = {k: round(v, 2) for k, v in stats.items() if v > 0}
            turn["interruptions"] = sum(a <= at < b for at in self.interruptions)
        runtime = sum(b - a for a, b in spans)
        coverage = sum(b - a for a, b in union(spans))
        tasks = sorted(totals.values(), key=lambda t: -t["seconds"])
        for t in tasks:
            for k in ("seconds", "unknown", "longest"):
                t[k] = round(t[k], 2)
        k = report["kpis"]
        summary = dict(
            tasks=tasks,
            conflicts=len(self.orphans),
            unattributed=unattributed,
            runtime=round(runtime, 2),
            coverage=round(coverage, 2),
            score=score(dict(k, oom_hours=sum(h["oom_warning"] for h in report["hourly"]))),
            metrics={
                name: k[name]
                for name in ("task_interruptions", "task_deep_minutes", "task_distraction_rate_60s")
            },
            task_count=len(tasks),
        )
        detail = dict(ops=ops, rounds=self.rounds, expired=False)
        with db:
            for tid in {op["task"] for op in ops}:
                item = self.meta[tid]
                db.execute(
                    "INSERT OR IGNORE INTO catalog VALUES(?,?,?,?)",
                    (tid, item["name"], item["project"], pack(item["related"])),
                )
            raw = pack(summary)
            body = pack(detail)
            version = fingerprint(raw + body + pack(self.fix) + pack([self.meta[t["id"]] for t in tasks]))
            if not old or old["revision"] != version:
                db.execute("INSERT OR REPLACE INTO days VALUES(?,?,?,?)", (day, raw, body, version))
        return self.book.present(day)
