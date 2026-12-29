"""Local task attribution and retention. No writes to upstream event stores."""

import json
import re
import sqlite3
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from threading import RLock

from aw_agent_focus.analyzer import (
    PHASES,
    SWITCH_GAP,
    covers,
    day_bounds,
    fingerprint,
    parse_date,
    review_topic,
    subtract,
    task_evidence,
    union,
)
from aw_agent_focus.tasks.goal_windows import goals_for_steps
from aw_agent_focus.tasks.work_events import refine_operations
from aw_agent_focus.tasks.work_evidence import normalize, related, resolve

CHAT = re.compile(
    r"wechat|weixin|微信|钉钉|飞书|dingtalk|lark|telegram|discord|slack|(^|\b)qq\b|whatsapp",
    re.I,
)
SECRET = re.compile(
    r"https?://|[\\/]|@|\b(?:sk-|bearer|token|password|secret|api[_ -]?key)|密码|密钥|验证码|[a-z0-9_-]{26,}|\d{7,}",
    re.I,
)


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


def focus_groups(ops, meta, steps):
    """Find named objectives without merging task IDs, edits or window records."""
    # Require a subject boundary in at least one title. A workspace, a shared
    # application or repeated round trips alone say nothing about the objective.
    excluded = {o["task"] for o in ops if o.get("boundary") or o["via"] == "人工纠正"
                or o["evidence"].get("contested")}
    names = {}
    for o in ops:
        tid = o["task"]
        if not o["known"] or not o["work"] or tid in excluded or tid in names:
            continue
        name = meta[tid]["name"]
        if name.endswith("· 独立") or not safe(name):
            continue
        names[tid] = re.sub(r"\s*(?:[（(]\d+[）)]|·\s*的分叉)$", "", name).strip()

    subjects = set()
    for name in names.values():
        match = re.match(r"([\u4e00-\u9fff]{4,16}|[A-Za-z][A-Za-z_-]{4,23})\s*·\s*\S", name)
        if not match:
            continue
        noun = match[1]
        if noun.casefold() in {"账号管理", "任务管理", "管理系统", "系统管理", "理解项目目标",
                               "查阅资料", "工作平台", "个人中心", "dashboard", "settings", "project"}:
            continue
        if not noun.startswith(("按照", "查看", "分析", "如何", "帮我", "继续", "重新", "请你")):
            subjects.add(noun)

    # Prefer the most specific prefix and never chain A≈B, B≈C into A≈C.
    candidates = defaultdict(list)
    for tid, name in names.items():
        subject = next((name[:i] for i in range(min(len(name), 24), 3, -1)
                        if name[:i] in subjects and (i == len(name) or not name[i].isascii()
                                                    or not name[i].isalnum())), None)
        # Preserve copies and branches of a specific task even if the title
        # has no separate project prefix. Do not group generic short labels.
        if subject or len(name) >= 8:
            candidates[subject or name].append(tid)

    # For mixed-language titles the short catalog label may have dropped
    # the product name. Only keep a word confirmed by distinct task titles.
    titles = {w.start: w.title.rsplit(" / ", 1)[-1] for w in steps}
    by_task = defaultdict(set)
    for op in ops:
        title = titles.get(op["start"])
        if title and safe(title):
            by_task[op["task"]].add(title)
    groups = {}
    for subject, members in candidates.items():
        projects = {meta[k]["project"] for k in members} - {"", "未识别项目", "local-file"}
        if len(members) < 2 or len(projects) > 1:
            continue
        qualifiers = defaultdict(set)
        for tid in members:
            for title in by_task[tid]:
                if not title.startswith(subject):
                    continue
                word = re.match(r"\s*(?:Agent[- ]+)?([A-Z][a-zA-Z]{3,20})(?![a-zA-Z0-9])", title[len(subject):])
                if word and safe(word[1]):
                    qualifiers[word[1]].add(tid)
        confirmed = [word for word, tasks in qualifiers.items() if len(tasks) >= 2]
        label = subject + " " + confirmed[0] if len(confirmed) == 1 else subject
        group = dict(id=fingerprint("focus:" + subject), name=label)
        groups.update(dict.fromkeys(members, group))
    return groups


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
    def __init__(self, directory=None, companion=None, today=date.today, text=None):
        self.lock = RLock()
        self.today = today
        self.mc = companion
        self.text = text
        self.revision_seq = 0
        self._last_pruned_cutoff = None
        self._day_priors = {}
        self._day_totals = {}
        if directory:
            directory.mkdir(exist_ok=True, parents=True)
        self.db = sqlite3.connect(
            directory / "tasks.sqlite3" if directory else ":memory:",
            check_same_thread=False,
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          PRAGMA secure_delete=ON;
          CREATE TABLE IF NOT EXISTS days(day TEXT PRIMARY KEY, summary TEXT, detail TEXT, version TEXT);
          CREATE TABLE IF NOT EXISTS catalog(id TEXT PRIMARY KEY,name TEXT,project TEXT,related TEXT);
          CREATE TABLE IF NOT EXISTS changes(seq INTEGER PRIMARY KEY,day TEXT,op TEXT,task TEXT);
          CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY,day TEXT);
          CREATE TABLE IF NOT EXISTS checks(day TEXT,id TEXT,body TEXT,PRIMARY KEY(day,id));
        """)
        self.prune()

    def cutoff(self):
        return str(self.today() - timedelta(days=89))

    def prune(self):
        with self.lock, self.db:
            cutoff = self.cutoff()
            self.db.execute(
                "UPDATE days SET detail=NULL WHERE day<? AND detail IS NOT NULL",
                (cutoff,),
            )
            for table in ("requests", "changes", "checks"):
                self.db.execute(f"DELETE FROM {table} WHERE day<?", (cutoff,))
            for cache in (self._day_priors, self._day_totals):
                for stale in [k for k in cache if k < cutoff]:
                    cache.pop(stale, None)
            self._last_pruned_cutoff = cutoff

    def prune_if_needed(self):
        if self.cutoff() != self._last_pruned_cutoff:
            self.prune()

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
        active_days = set()
        for r_day, r_ver in self.db.execute("SELECT day, version FROM days").fetchall():
            active_days.add(r_day)
            cached = self._day_totals.get(r_day)
            if not cached or cached[0] != r_ver:
                s_row = self.db.execute("SELECT summary FROM days WHERE day=?", (r_day,)).fetchone()
                pairs = tuple((item["id"], item["seconds"]) for item in json.loads(s_row[0])["tasks"]) if s_row else ()
                cached = (r_ver, pairs)
                self._day_totals[r_day] = cached
            for tid, secs in cached[1]:
                totals[tid] += secs
        if len(self._day_totals) > len(active_days):
            for stale in set(self._day_totals) - active_days:
                self._day_totals.pop(stale, None)
        for task in data["tasks"]:
            task.update(meta[task["id"]], total=round(totals[task["id"]], 2))
        if data.get("expired"):
            data["rounds"] = []
        data["note"] = " · ".join(t["name"] for t in data["tasks"][:3])
        data.update(
            active=True,
            connection=self.text.status(day) if self.text else self.mc.status if self.mc else "本机规则",
            catalog=meta,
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
            if not report or day < self.cutoff() or p.get("revision") != report["revision"]:
                raise ValueError("数据已更新或过期，请刷新")
            action = p["action"]
            if action not in ("move", "new", "rename", "undo"):
                raise ValueError("不支持的操作")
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
            else:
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
                        self.db.execute(
                            "INSERT INTO changes(day,op,task) VALUES(?,?,?)",
                            (day, oid, tid),
                        )
            self.db.execute("INSERT INTO requests VALUES(?,?)", (req, day))
            self.db.execute("UPDATE days SET version=lower(hex(randomblob(12))) WHERE day=?", (day,))
            self.revision_seq += 1
            return {"ok": True}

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
        self.samples = book.text.samples(day) if book.text else []
        self.labels = {}
        self.evidence = self.mc.read(day) if self.mc else []
        self.previous = {}
        previous = book.read(day)
        if previous and not book.text:
            self.previous = {r["id"]: r for r in previous["ops"] if r.get("topics")}
        self.groups = getattr(self.mc, "groups", {}).get(day, [])
        self.times = [r["at"] for r in self.evidence]
        self.start, self.end = day_bounds(parse_date(day))
        self.prior = {}
        self.lookup = defaultdict(set)
        for key, meta in self.meta.items():
            if "待识别" not in meta["name"] and meta["name"] != "沟通片段":
                self.lookup[meta["name"].casefold()].add(key)
        for r_day, r_ver in book.db.execute(
            "SELECT day, version FROM days WHERE day<? AND detail IS NOT NULL ORDER BY day DESC LIMIT 14",
            (day,),
        ).fetchall():
            cached = book._day_priors.get(r_day)
            if not cached or cached[0] != r_ver:
                d_row = book.db.execute("SELECT detail FROM days WHERE day=?", (r_day,)).fetchone()
                day_items = {}
                if d_row and d_row[0]:
                    for item in reversed(json.loads(d_row[0])["ops"]):
                        if item.get("evidence") and item.get("topics") and item["task"] not in day_items:
                            day_items[item["task"]] = item
                cached = (r_ver, tuple(day_items.items()))
                book._day_priors[r_day] = cached
            for tid, item in cached[1]:
                if tid not in self.prior:
                    self.prior[tid] = item
        self.historical = dict(self.prior)

    def register(self, key, name, project, related=()):
        tid = fingerprint(key)
        if tid not in self.meta:
            self.meta[tid] = dict(name=name, project=project, related=list(related))
        return tid

    def point(self, left, right, title=""):
        points = self.evidence[bisect_left(self.times, left) : bisect_left(self.times, right)]
        return resolve(points, left, right, title, self.mc)

    def identify(self, w, point, oid):
        facts = task_evidence(w)
        comm = bool(CHAT.search(w.app) or CHAT.search(w.title))
        normalized = w.title.replace(" / ", " · ")
        title = "" if comm or w.generic_title or SECRET.search(normalized) else normalized
        action = review_topic(w) if title else None
        scope = facts["project"]
        project = scope if title and safe(scope) and re.fullmatch(r"[\w.-]{3,36}", scope) else ""
        # A dashboard's own product suffix can be more specific than the browser host.
        suffix = re.search(r"\s[-|·—]\s([A-Za-z][A-Za-z0-9_-]{2,24})\s*$", title)
        # An arbitrary last word is often just the browser or hosting console.
        # Require a distinctive product identifier or independent corroboration.
        if suffix and (
            re.search(r"[a-z][A-Z]|[a-z]\d|\d[A-Z]", suffix[1]) or suffix[1] in point.get("projects", ())
        ):
            project = suffix[1]
        obj = re.search(r"(?:^| / )([A-Za-z][A-Za-z0-9_-]{2,24})\s*[·|]", w.title) if title else None
        if obj and re.search(r"[a-z][A-Z]|[a-z]\d|\d[A-Z]", obj[1]):
            project = obj[1]
        hint = point.get("topics", [])
        signal = point.get("goal")
        subject = point.get("project")
        # Prefer the product actually named in the focused window when a
        # composite screen suggests two projects.
        mentioned = [p for p in point.get("projects", []) if normalize(p) in normalize(title)]
        if title and subject and normalize(subject) in normalize(title):
            project = subject
        if len(mentioned) == 1:
            subject = mentioned[0]
        via = "本机规则"
        if not comm and len(facts["ids"]) == 1:
            code = next(iter(facts["ids"]))
            name = code if safe(code) else "业务单据 " + fingerprint(code)[:6]
            point.clear()
            return (
                self.register("issue:" + code, name, project or "未识别项目"),
                via,
                True,
            )
        # Caption evidence can support a hypothesis, never a requirement for a
        # generic window. Do not assign a screen-wide subject to a messenger.
        use_signal = (
            signal
            and safe(signal)
            and (not action or point.get("anchor") or (subject and normalize(subject) in normalize(title)))
        )
        # Keep the more specific named thread when a frame only repeats
        # the tail of that same objective under an abbreviated label.
        if (
            use_signal
            and w.ai_task
            and w.ai_task[0] == "ai"
            and " / " in w.title
            and len(signal) >= 4
            and w.title.endswith(signal)
            and action
            and w.title.rsplit(" / ", 1)[-1] != signal
        ):
            use_signal = False
        if comm and (point.get("merged") or not any(re.search("沟通|联调|对接|会议", word) for word in hint)):
            use_signal = False
            point.clear()
        if use_signal:
            project = subject if safe(subject) else project
            goal = signal
            via = point["via"]
        else:
            if point:
                point.clear()
            goal = None
            if action and title:
                terms = sorted(facts["files"] or facts["terms"])
                fragments = re.findall(r"[\u4e00-\u9fff]{2,12}", action[1])
                if fragments and "".join(fragments) != title.strip():
                    goal = " · ".join(fragments[:2])
                elif terms:
                    goal = " · ".join(terms[:3])
                if goal and (not safe(goal) or goal.casefold() in (w.app.casefold(), project.casefold())):
                    goal = None
        project = project or "未识别项目"
        if not goal:
            name = "沟通片段" if comm else w.app[:32] + " · 待识别"
            return (
                self.register("temporary:" + self.day + ":" + w.app + ":" + project, name, project),
                "临时归类",
                False,
            )
        key = "goal:" + goal.casefold() + ":" + project.casefold()
        tid = fingerprint(key)
        matches = self.lookup[goal.casefold()]
        if not self.book.text and project == "未识别项目" and len(matches) == 1 and len(goal) >= 6 and tid not in self.meta:
            return next(iter(matches)), "历史目标", True
        if use_signal and self.mc and tid not in self.prior:
            choices = []
            for t, r in self.prior.items():
                if t == tid or t not in self.meta or not r.get("topics") or not r.get("known"):
                    continue
                prior = self.meta[t]
                if project != "未识别项目" and prior["project"] != project:
                    continue
                # Never reuse a background label that disagreed with the
                # foreground title at the time the candidate was recorded.
                if prior["name"] not in r["topics"] or r.get("evidence", {}).get("contested"):
                    continue
                if (
                    related(prior["name"], goal)
                    or (len(set(hint) & set(r["topics"])) >= 2 and project != "未识别项目")
                    or (
                        not point.get("merged")
                        and point.get("context")
                        and r.get("context") == point["context"]
                    )
                ):
                    choices.append(r)
            if choices:
                answer = self.mc.choose(point, choices[:4])
                if answer and 0 <= answer["choice"] < min(len(choices), 4):
                    return choices[answer["choice"]]["task"], answer["via"], True
        related_projects = [p for p in point.get("projects", []) if use_signal and safe(p) and p != project]
        return self.register(key, goal, project, related_projects), via, True

    def assign(self, feed, steps, links, changes, chat, barriers, routes):
        bounds = [b for _, b in barriers]
        local = []
        previous = None
        # Preserve an existing round trip when the only difference is the
        # generated name of the intermediate operation (e.g. IDE → terminal).
        returns = {
            step["id"]
            for route in routes
            if route["kind"] == "return"
            for step in route["pages"]
            if step["status"] == "same"
        }
        manual = {
            p["id"]: p["status"]
            for route in routes
            if route["manual"]
            for p in route["pages"]
            if p["manual"] or route["status"] in ("same", "different")
        }
        suggestions = goals_for_steps(
            steps,
            self.groups,
            barriers,
            self.mc,
            self.evidence,
            lambda w: (
                CHAT.search(w.app)
                or CHAT.search(w.title)
                or (not (w.rule_target and w.rule_target[0] == "domain") and SECRET.search(w.title))
            ),
        )
        reviewed_starts = set()
        for i, w in enumerate(steps):
            title = "" if CHAT.search(w.app) or CHAT.search(w.title) or w.generic_title else w.title
            point = self.point(w.start, w.end, title) if not w.distraction or CHAT.search(w.app) else {}
            pieces = list(subtract(w.start, w.end, barriers, bounds))
            if not pieces:
                previous = None
                continue
            left = pieces[0][0]
            oid = fingerprint(f"{feed}:{self.day}:{w.app}:{left:.6f}:{w.context}")
            suggestion = suggestions.get(i)
            if oid in self.fix:
                tid, via, known = self.fix[oid], "人工纠正", True
            elif w.start in self.labels:
                topic, hits = self.labels[w.start]
                tid = self.register("document:" + w.app.casefold() + ":" + normalize(topic),
                                    topic, "未识别项目")
                via, known = "前台文档标题", True
                point = dict(merged=False, roles=["document"], hits=hits, topics=[topic])
            elif suggestion and safe(suggestion["goal"]):
                point = dict(
                    goal=suggestion["goal"],
                    project=suggestion["project"],
                    topics=suggestion["topics"],
                    context=suggestion["context"],
                    via=suggestion["via"],
                    roles=suggestion["roles"],
                    merged=True,
                    anchor=True,
                    hits=suggestion["hits"],
                )
                # A reference is not the task's owning project.
                project = point["project"] if safe(point["project"]) else "未识别项目"
                goal = point["goal"]
                key = "goal:" + goal.casefold() + ":" + project.casefold()
                tid = self.register(key, goal, project)
                # Reuse unambiguous project-specific goals across days.
                candidates = [
                    r
                    for k, r in self.historical.items()
                    if k != tid
                    and r.get("known")
                    and not r.get("evidence", {}).get("contested")
                    and self.meta[k]["project"] == project
                    and related(self.meta[k]["name"], goal)
                    and self.meta[k]["name"] in r.get("topics", [])
                ]
                if tid not in self.historical and candidates and self.mc:
                    answer = self.mc.choose(point, candidates[:4])
                    if answer and 0 <= answer["choice"] < min(len(candidates), 4):
                        tid = candidates[answer["choice"]]["task"]
                via, known = point["via"], True
            else:
                cached = self.previous.get(oid)
                if (
                    (
                        not point
                        or (point.get("merged") and cached and cached.get("evidence", {}).get("direct"))
                    )
                    and cached
                    and cached["via"] != "人工纠正"
                    and cached.get("evidence")
                    and (cached["evidence"].get("direct") or (self.mc and self.day not in self.mc.days))
                ):
                    point = dict(
                        topics=cached["topics"],
                        context=cached.get("context"),
                        merged=not cached["evidence"].get("direct"),
                        cached=cached["evidence"],
                        cached_work=cached["work"],
                    )
                    tid, via, known = cached["task"], cached["via"], cached["known"]
                else:
                    tid, via, known = self.identify(w, point, oid)
            edge = fingerprint(f"{feed}:step:{steps[i - 1].start:.6f}:{w.start:.6f}") if i else ""
            if edge in manual:
                reviewed_starts.add(left)
            contiguous = (
                previous
                and 0 <= w.start - previous["end"] <= (SWITCH_GAP if known and tid == previous["task"] else 5)
                and not covers(barriers, previous["start"], w.end)
            )
            work = bool(
                w.work
                or (point.get("cached_work") and not w.distraction and not w.aux)
                or i in chat
                or i in links
                or i + 1 in links
                or oid in self.fix
            )
            if (
                not work
                and not w.distraction
                and not w.aux
                and known
                and point.get("goal")
                and not point.get("contested")
                and not CHAT.search(w.app)
                and (
                    point.get("anchor")
                    or (not point.get("merged") and point.get("project"))
                    or (point.get("hits", 0) >= 2 and len(point.get("roles", [])) >= 2)
                )
            ):
                work = True
            if CHAT.search(w.app) and point and not point.get("merged") and known:
                work = True
                chat.add(i)
            if contiguous and work and previous["work"]:
                force = manual.get(edge)
                if force == "different" or (i in changes and not force and tid != previous["task"]):
                    links.discard(i)
                    if tid == previous["task"] and oid not in self.fix:
                        tid = self.register(
                            "split:" + oid,
                            self.meta[tid]["name"] + " · 独立",
                            self.meta[tid]["project"],
                        )
                elif (
                    i in links
                    and oid not in self.fix
                    and (
                        force == "same"
                        or not known
                        or not previous["known"]
                        or tid == previous["task"]
                        or (
                            edge in returns
                            and not point
                            and not previous["topics"]
                            and previous["id"] not in self.fix
                        )
                    )
                ):
                    if known and not previous["known"] and previous["id"] not in self.fix:
                        previous.update(task=tid, known=True, via="相邻操作")
                    else:
                        tid, known, via = (
                            previous["task"],
                            previous["known"],
                            "连续操作",
                        )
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
                    kind="work" if work or op in self.fix else "distraction" if w.distraction else "other",
                    linked=bool(i in links and not index),
                    evidence=point.get("cached")
                    or (
                        dict(
                            roles=point.get("roles", []),
                            hits=point.get("hits", 0),
                            direct=not point.get("merged", True),
                            contested=point.get("contested", False),
                        )
                        if point
                        else {}
                    ),
                    topics=point.get("topics", []),
                    context=point.get("context"),
                )
                if a in reviewed_starts or op in self.fix:
                    row["boundary"] = True
                local.append(row)
                previous = row
                if point and known and work and via != "人工纠正" and not point.get("contested"):
                    self.prior[current] = row
        refine_operations(
            local,
            steps,
            barriers,
            reviewed_starts,
            self.groups,
            self.meta,
            self.register,
            links,
            changes,
            lambda w: CHAT.search(w.app) or CHAT.search(w.title),
        )
        if self.book.text:
            from aw_agent_focus.text.work import correlate
            correlate(self, local, steps, barriers, reviewed_starts, links, changes)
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
                and not row["topics"]
                and row["seconds"] <= 15
                and not (prev["via"] == "关联资料" and row["app"] == prev["app"])
                and not covers(barriers, prev["end"], nxt["start"])
                and row["start"] not in reviewed_starts
                and nxt["start"] not in reviewed_starts
                and max(row["start"] - prev["end"], nxt["start"] - row["end"]) <= 5
            ):
                row.update(task=prev["task"], via="前后同一任务", known=True, linked=True)
                for n, step in enumerate(steps):
                    if step.start in (row["start"], nxt["start"]):
                        links.add(n)
                        changes.discard(n)
                nxt["linked"] = True
        # Route heuristics predate goal assignment. Discard obsolete
        # boundaries and keep explicit historical decisions.
        by_start = {row["start"]: row for row in local}
        for i in tuple(changes):
            current = by_start.get(steps[i].start)
            prev = by_start.get(steps[i - 1].start) if i else None
            if steps[i].start not in reviewed_starts and (
                not prev
                or not current
                or not all(x["known"] and x["work"] for x in (prev, current))
                or prev["task"] == current["task"]
                or covers(barriers, prev["start"], current["end"])
            ):
                changes.discard(i)
        # Collapse a brief run of transient foreground changes into the
        # transition between the two stable tasks. Keep every recorded second.
        indices = {w.start: i for i, w in enumerate(steps)}
        stable = None
        for i, row in enumerate(local):
            if row.get("boundary") or not row["work"] or not row["known"]:
                stable = None
                continue
            if row["seconds"] < 1.5:
                continue
            if stable is not None and stable < i - 1:
                prior = local[stable]
                if row["start"] - prior["end"] <= SWITCH_GAP and not covers(
                    barriers, prior["end"], row["start"]
                ):
                    chain = local[stable + 1 : i + 1]
                    edges = {indices[r["start"]] for r in chain if r["start"] in indices}
                    if changes.intersection(edges):
                        changes.difference_update(edges)
                        if prior["task"] != row["task"]:
                            entry = i
                            while entry > stable + 1 and local[entry - 1]["task"] == row["task"]:
                                entry -= 1
                            if local[entry]["start"] in indices:
                                changes.add(indices[local[entry]["start"]])
            stable = i
        return local

    def focus_groups(self, ops, steps):
        return focus_groups(ops, self.meta, steps)

    def collect(self, local, interruptions, events, pauses, offline):
        self.rounds.extend(intervals(events, self.start, self.end))
        self.interruptions.update(interruptions)
        for a, b in pauses + offline:
            self.used.append((a, b))
        self.rows.extend(local)

    def finish(self, report, *, include_present=True):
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
                        and op["start"] - prev["end"] <= SWITCH_GAP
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

        def goal_id(op):
            group = op.get("objective") or report["timeline"]["goal_groups"].get(op["task"])
            return group["id"] if group else op["task"]

        spans = []
        carry = {}
        if any(t["continued"] for t in self.rounds):
            yesterday = str(date.fromisoformat(day) - timedelta(days=1))
            history = db.execute("SELECT detail FROM days WHERE day=?", (yesterday,)).fetchone()
            if history and history[0]:
                carry = {t["id"]: (t.get("task"), t.get("goal", t.get("task")))
                         for t in json.loads(history[0])["rounds"]}
        for turn in self.rounds:
            a, b = turn["start"], turn["end"]
            if b is None:
                continue
            spans.append((a, b))
            idx = bisect_left(ends, a + 0.00001)
            origin = ops[idx] if idx < len(ops) and ops[idx]["start"] <= a and ops[idx]["work"] else None
            target = origin["task"] if origin and origin["known"] and not turn["continued"] else None
            objective = goal_id(origin) if target else None
            if turn["continued"]:
                target, objective = carry.get(turn["id"], (None, None))
            elif target is None and idx and (not origin or not origin["known"]):
                prior_op = ops[idx - 1]
                if (
                    prior_op["known"]
                    and prior_op["work"]
                    and 0 <= a - prior_op["end"] <= 3
                    and not covers(self.used, prior_op["end"], a)
                ):
                    target = prior_op["task"]
                    objective = goal_id(prior_op)
            turn["task"] = target
            turn["goal"] = objective
            stats = defaultdict(float)
            for op in ops[idx:]:
                if op["start"] >= b:
                    break
                seconds = min(b, op["end"]) - max(a, op["start"])
                category = "unknown" if not op["known"] and op["kind"] != "distraction" else op["kind"]
                if target and op["known"] and op["work"]:
                    category = "same" if objective == goal_id(op) else "parallel"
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
                for name in (
                    "task_interruptions",
                    "task_deep_minutes",
                    "task_distraction_rate_60s",
                )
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
                db.execute(
                    "INSERT OR REPLACE INTO days VALUES(?,?,?,?)",
                    (day, raw, body, version),
                )
                if self.book._last_pruned_cutoff and day < self.book._last_pruned_cutoff:
                    self.book._last_pruned_cutoff = None
            day_items = {}
            for item in reversed(ops):
                if item.get("evidence") and item.get("topics") and item["task"] not in day_items:
                    day_items[item["task"]] = item
            self.book._day_priors[day] = (version, tuple(day_items.items()))
            self.book._day_totals[day] = (version, tuple((item["id"], item["seconds"]) for item in tasks))
        if not include_present:
            return None
        return self.book.present(day)
