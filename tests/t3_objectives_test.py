"""Regression coverage for day-local T3 evidence. No live database or model calls."""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aw_agent_focus.analyzer import Analyzer, Window, agent_round_id, day_bounds, fingerprint, read_t3_lifecycle
from aw_agent_focus.integrations.t3_objectives import T3Objectives
from aw_agent_focus.tasks.task_book import Book
from server import Dashboard

DAY = date(2026, 12, 19)
START, END = day_bounds(DAY)
T = START + 13 * 3600
FOLDER = "D:/private-root/星河计划/"
BOARD = FOLDER + "星河计划交互架构.html"


class T3Test(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "local.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE projection_projects(project_id, title, workspace_root);
            INSERT INTO projection_projects VALUES ('p','vault','D:/private-root');
            CREATE TABLE orchestration_v2_projection_threads(thread_id PRIMARY KEY, project_id, title);
            CREATE TABLE orchestration_events(stream_id, occurred_at, event_type, payload_json);
            CREATE TABLE orchestration_v2_projection_turn_items(thread_id,updated_at,type,status,payload_json);
        """)
        self.book = Book(today=lambda: DAY)
        self.addCleanup(self.book.db.close)

    def thread(self, key, title, start=-5, parent=None):
        self.db.execute(
            "INSERT OR REPLACE INTO orchestration_v2_projection_threads VALUES (?,'p',?)",
            (key, title),
        )
        self.db.execute(
            "INSERT INTO orchestration_events VALUES (?,?,'thread.metadata-updated',?)",
            (
                key,
                T + start,
                json.dumps({"title": title, "forkedFrom": {"threadId": parent}}),
            ),
        )

    def file(self, key, path, status="completed", at=T):
        data = {"changes": [{"path": path, "diff": "private-patch"}]}
        self.db.execute(
            "INSERT INTO orchestration_v2_projection_turn_items VALUES (?,?,'file_change',?,?)",
            (key, at, status, json.dumps(data)),
        )

    def index(self):
        self.db.commit()
        index = T3Objectives()
        read_t3_lifecycle(START, END, self.path, objectives=index)
        return index

    def round_report(self, runs, windows=()):
        def iso(at):
            return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")

        self.db.execute("""CREATE TABLE orchestration_v2_projection_runs(
            run_id,thread_id,status,requested_at,completed_at)""")
        for i, (key, start, end) in enumerate(runs):
            self.db.execute(
                "INSERT INTO orchestration_v2_projection_runs VALUES (?,?,?,?,?)",
                (str(i), key, "completed" if end else "running", iso(start), iso(end) if end else None),
            )
        self.db.commit()
        index = T3Objectives()
        events = read_t3_lifecycle(START - 86400, END, self.path, objectives=index)
        self.assertTrue(all("title" not in e["data"] for e in events))
        source = Analyzer({
            "buckets": {
                "aw-watcher-agent_unknown": {"events": events},
                "aw-watcher-window_test": {"events": windows},
            },
            "t3_objectives": index,
        })
        dashboard = Dashboard(demo=True, integrate=False)
        dashboard.book = self.book
        return dashboard.report(source, str(DAY))["task_book"]

    def test_round_titles_without_sampling_are_local_to_the_response(self):
        self.thread("private-thread", "整理校验规则", start=START - T - 100)
        self.thread("private-thread", "检查发布清单", start=20)
        self.thread("second", "检查运行日志")
        book = self.round_report([
            ("private-thread", START - 30, START + 30),
            ("private-thread", T, T + 60),
            ("second", T, T + 80),
            ("private-thread", T + 90, None),
        ])
        self.assertEqual(book["ops"], [])
        self.assertEqual(book["tasks"], [])
        self.assertEqual(book["catalog"], {})
        rounds = {r["end"]: r for r in book["rounds"]}
        self.assertEqual(rounds[START + 30]["title"], "整理校验规则")
        self.assertEqual(rounds[T + 60]["title"], "整理校验规则")
        self.assertEqual(rounds[T + 60]["activity"], {"gap": 60})
        self.assertIsNone(rounds[T + 60]["task"])
        self.assertEqual(rounds[T + 80]["title"], "检查运行日志")
        self.assertEqual(rounds[None]["title"], "检查发布清单")
        self.assertNotIn("private-thread", str(book))
        self.assertNotIn("整理校验规则", str(self.book.read(str(DAY))))

    def test_delegated_round_follows_submitter_after_project_move_not_foreground(self):
        self.thread("other", "修改发货清单")
        self.thread("parent", "检查仓库库存")
        self.thread("worker", "核对一号库")
        self.db.executescript("""
            INSERT INTO projection_projects VALUES ('new','other-project','D:/other-project');
            UPDATE orchestration_v2_projection_threads SET project_id='new' WHERE thread_id='parent';
            UPDATE orchestration_events SET payload_json=json_set(payload_json,'$.projectId','p')
                WHERE stream_id='parent';
            CREATE TABLE orchestration_v2_projection_subagents(
                subagent_id,thread_id,run_id,child_thread_id,started_at);
        """)
        self.db.executemany("INSERT INTO orchestration_events VALUES ('parent',?,?,?)", [
            (T, 'thread.visit-recorded', '{}'),
            (T + 70, 'thread.metadata-updated', '{"projectId":"new"}'),
        ])
        self.db.execute("INSERT INTO orchestration_v2_projection_subagents VALUES (?,?,?,?,?)",
                        ("private-ticket", "parent", "0", "worker", T + 29.999))
        book = self.round_report([
            ("parent", T + 2, T + 40), ("worker", T + 30, T + 80)
        ], [
            dict(timestamp=T, duration=20, data={"app": "T3 Code", "title": "vault / 检查仓库库存"}),
            dict(timestamp=T + 21, duration=65, data={"app": "T3 Code", "title": "vault / 修改发货清单"}),
        ])
        parent, worker = book["rounds"]
        self.assertTrue(worker["is_subagent"])
        self.assertEqual(worker["parent_round_id"], parent["id"])
        self.assertEqual(worker["goal_source"], "delegation")
        self.assertEqual(worker["goal"], parent["goal"])
        self.assertEqual(worker["task"], book["ops"][0]["task"])
        self.assertNotEqual(worker["task"], book["ops"][-1]["task"])
        self.assertEqual(worker["activity"]["parallel"], 50)
        self.assertEqual(worker["title"], "核对一号库")
        self.assertEqual(sum(o["seconds"] for o in book["ops"]), 85)
        self.assertNotIn("private-ticket", str(book))

    def test_visited_projection_rename_only_recovers_round_ownership(self):
        self.thread("renamed", "整理旧记录")
        self.thread("other", "修改发货清单")
        self.db.execute("UPDATE orchestration_v2_projection_threads SET title='检查仓库库存' WHERE thread_id='renamed'")
        self.db.execute("INSERT INTO orchestration_events VALUES ('renamed',?,'thread.visit-recorded','{}')", (T,))
        book = self.round_report([
            ("renamed", T + 2, T + 15), ("renamed", T + 35, T + 42)
        ], [
            dict(timestamp=T, duration=20, data={"app": "T3 Code", "title": "vault / 检查仓库库存"}),
            dict(timestamp=T + 21, duration=60, data={"app": "T3 Code", "title": "vault / 修改发货清单"}),
        ])
        self.assertNotIn("objective", book["ops"][0])
        self.assertEqual(sum(o["seconds"] for o in book["ops"]), 80)
        for turn in book["rounds"]:
            self.assertEqual(turn["goal_source"], "session")
            self.assertEqual(turn["goal"], book["ops"][0]["task"])
        self.assertEqual(book["rounds"][1]["activity"]["parallel"], 7)

    def test_projection_rename_rejects_ambiguous_or_unobserved_titles(self):
        self.thread("a", "原来的标题")
        self.db.execute("UPDATE orchestration_v2_projection_threads SET title='新标题'")
        self.db.execute("INSERT INTO orchestration_events VALUES ('a',?,'thread.visit-recorded','{}')", (T,))
        key = fingerprint("vault / 新标题")
        index = self.index()
        self.assertEqual(index._visited_rename(key, T + 1), fingerprint("a"))
        self.assertIsNone(index._visited_rename(key, T + 10))
        self.assertIsNone(index._visited_rename(fingerprint("another / 新标题"), T))
        self.thread("b", "另一份记录")
        self.db.execute("UPDATE orchestration_v2_projection_threads SET title='新标题' WHERE thread_id='b'")
        self.assertIsNone(self.index()._visited_rename(key, T))
        self.thread("b", "新标题", -2)
        self.thread("b", "已经改名", 2)
        self.assertIsNone(self.index()._visited_rename(key, T))

    def test_projection_visits_with_conflicting_goals_do_not_assign_a_round(self):
        index = T3Objectives()
        index.round_threads["run"] = ("thread", T)
        index.visited_windows.update({"a": "thread", "b": "thread"})
        ops = [dict(id=k, start=T, end=T + 5, task=k) for k in ("a", "b")]
        turn = {"id": "run"}
        index.attribute_rounds([turn], ops, {})
        self.assertNotIn("goal_source", turn)

    def test_later_project_move_does_not_lose_a_visited_rename(self):
        self.thread("a", "最初的标题")
        self.db.executescript("""
            INSERT INTO projection_projects VALUES ('new','moved','D:/moved');
            UPDATE orchestration_events SET payload_json=json_set(payload_json,'$.projectId','p');
            UPDATE orchestration_v2_projection_threads SET title='核对发货记录';
        """)
        self.db.execute("INSERT INTO orchestration_events VALUES ('a',?,'thread.visit-recorded','{}')", (T,))
        old_scope = fingerprint("vault / 核对发货记录")
        self.assertEqual(self.index()._visited_rename(old_scope, T), fingerprint("a"))
        self.db.execute("UPDATE orchestration_v2_projection_threads SET project_id='new'")
        self.db.execute("INSERT INTO orchestration_events VALUES ('a',?,'thread.metadata-updated',?)",
                        (END + 100, json.dumps({"projectId": "new", "title": "核对发货记录"})))
        index = self.index()
        self.assertEqual(index._visited_rename(old_scope, T), fingerprint("a"))
        self.assertIsNone(index._visited_rename(fingerprint("moved / 核对发货记录"), T))
        self.assertIsNone(index._visited_rename(old_scope, T + 30))
        book = self.round_report([("a", T + 1, T + 20)], [
            dict(timestamp=T, duration=25, data={"app": "T3 Code", "title": "vault / 核对发货记录"}),
        ])
        self.assertNotIn("objective", book["ops"][0])
        self.assertEqual(book["rounds"][0]["goal_source"], "session")
        self.assertEqual(book["rounds"][0]["goal"], book["ops"][0]["task"])

    def test_display_group_joins_a_continuing_fork_without_rewriting_focus(self):
        index = T3Objectives()
        index.parents.update(child="parent", late="parent")
        title = "编写工作台说明"
        catalog = {k: {"name": title} for k in ("a", "b", "c", "d")}
        ops = [
            dict(task=k, start=T + offset, end=T + offset + 20, work=True, known=True, kind="work",
                 objective=dict(id=k, name=title, subtask=thread))
            for k, thread, offset in (("a", "parent", 0), ("b", "child", 21),
                                      ("c", "unrelated", 42), ("d", "late", 300))
        ]
        book = dict(ops=ops, catalog=catalog)
        original = json.dumps(book)
        display = index.display_groups(DAY, book, {})
        self.assertEqual(display["a"]["id"], display["b"]["id"])
        self.assertNotEqual(display["a"]["part"], display["b"]["part"])
        self.assertEqual(display["b"]["type"], "分叉会话")
        self.assertEqual(display["c"]["id"], "c")
        self.assertEqual(display["d"]["id"], "d")
        self.assertEqual(json.dumps(book), original)
        self.assertNotIn("parent", str(display))

    def test_display_groups_need_specific_day_local_evidence_and_exclusive_ownership(self):
        index = T3Objectives()
        title = "设计工作台跨设备接续"
        catalog = {"page": {"name": title}, "doc": {"name": "规划" + title}}

        def record(task, key=None):
            op = dict(task=task, start=T, end=T + 12, work=True, known=True, kind="work")
            if key:
                op["objective"] = dict(id=key, name=catalog[task]["name"], subtask="session-" + key)
            return op

        book = dict(ops=[record("page", "first"), record("doc", "second"), record("page")],
                    catalog=catalog)
        for thread in ("session-first", "session-second"):
            index.files[DAY][thread].add("file-key")
        display = index.display_groups(DAY, book, {})
        self.assertEqual(display["page"]["part"], "first")
        self.assertNotEqual(display["first"]["id"], display["second"]["id"])
        index.specific.add("file-key")
        display = index.display_groups(DAY, book, {})
        self.assertEqual(display["first"]["id"], display["second"]["id"])
        self.assertNotIn("file-key", str(display))
        book["ops"].append(record("page", "another"))
        display = index.display_groups(date(2026, 12, 20), book, {})
        self.assertNotEqual(display["first"]["id"], display["second"]["id"])
        self.assertEqual(display["page"]["id"], "page")

    def test_display_preserves_sessions_already_in_one_focus_group(self):
        index = T3Objectives()
        index.round_threads = {"root": ("a", T), "worker": ("b", T + 1), "next": ("b", T + 2)}
        index.executions.delegations = {"worker": "root"}
        book = dict(
            ops=[dict(task=k, known=True, work=True, kind="work", start=T, end=T + 5,
                      objective=dict(id="shared", name="校对记录", subtask=k)) for k in ("a", "b")],
            rounds=[dict(id=k, goal="shared", goal_source="delegation" if k == "worker" else "session")
                    for k in ("root", "worker", "next")],
            catalog={},
        )
        result = index.display_groups(DAY, book, {})
        self.assertEqual(result["shared"]["round_parts"], {"root": "a", "worker": "a", "next": "b"})

    def test_reused_worker_needs_the_dispatch_for_that_run(self):
        self.db.executescript("""
            CREATE TABLE orchestration_v2_projection_runs(
              run_id,thread_id,ordinal,requested_at,completed_at,status,payload_json);
            INSERT INTO orchestration_v2_projection_runs VALUES
              ('a','first',1,10,80,'done','{}'),('b','second',1,12,90,'done','{}'),
              ('c','worker',1,20,25,'done','{}'),
              ('d','worker',2,30,38,'done','{"delegatedTaskId":"ticket2"}'),
              ('e','worker',3,50,55,'done','{}'),
              ('f','orphan',1,62,68,'done','{}');
            CREATE TABLE orchestration_v2_projection_subagents(
              subagent_id,thread_id,run_id,child_thread_id,started_at);
            INSERT INTO orchestration_v2_projection_subagents VALUES
              ('ticket1','first','a','worker',20),('ticket2','second','b','worker',30),
              ('ticket3','wrong','a','orphan',62);
        """)
        index = T3Objectives()
        index.executions.read_t3(self.db, {r[0] for r in self.db.execute("SELECT name FROM sqlite_master")}, 0, 100)
        keys = [agent_round_id(("T3 Code", "t3:" + fingerprint(run)), float(at))
                for run, at in zip("abcdef", (10, 12, 20, 30, 50, 62))]
        a, b, c, d, e, f = keys
        self.assertEqual(index.executions.delegations, {c: a, d: b, f: None})
        turns = [dict(id=k) for k in keys]
        index.round_threads = {a: ("first", 10), b: ("second", 12)}
        ops = [dict(id=t, start=0, end=100, task=t, objective={"id": t, "subtask": t})
               for t in ("first", "second")]
        index.attribute_rounds(turns, ops, {})
        self.assertEqual([t.get("goal") for t in turns], ["first", "second", "first", "second", None, None])
        self.assertNotIn("is_subagent", turns[4])
        self.assertTrue(turns[5]["is_subagent"])

    def test_delegation_chain_preserves_direct_parent_and_rejects_cycles(self):
        index = T3Objectives()
        index.round_threads["root"] = ("verified", 10)
        index.executions.delegations = {"first": "root", "nested": "first", "x": "y", "y": "x"}
        turns = [dict(id=key) for key in ("nested", "first", "root", "x", "y")]
        ops = [dict(id="op", start=8, end=14, task="work", objective={"id": "goal", "subtask": "verified"})]
        index.attribute_rounds(turns, ops, {})
        self.assertEqual(turns[0]["parent_round_id"], "first")
        self.assertEqual([row["goal"] for row in turns], ["goal", "goal", "goal", None, None])
        self.assertNotIn("parent_round_id", turns[-1])

    def test_round_title_does_not_relabel_foreground_or_expose_paths(self):
        self.thread("other", "其他项目进度")
        self.thread("secret", "D:/private-root/memo")
        self.thread("url", "https://example.org/private-root")
        self.thread("url", "核对页面布局", start=100)
        self.db.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('legacy','p','历史任务')")
        book = self.round_report(
            [("legacy", T + 3, T + 20), ("secret", T + 25, T + 35),
             ("secret", T + 70, T + 80), ("url", T + 90, T + 110)],
            [{"timestamp": T, "duration": 60, "data": {"app": "T3 Code", "title": "vault / 其他项目进度"}}],
        )
        first, second, hidden, renamed = book["rounds"]
        self.assertEqual(first["title"], "历史任务")
        self.assertEqual(first["task"], book["ops"][0]["task"])
        self.assertEqual(book["catalog"][first["task"]]["name"], "其他项目进度")
        self.assertNotIn("title", second)
        self.assertEqual(hidden["title"], "会话标题已隐藏")
        self.assertEqual(renamed["title"], "核对页面布局")
        self.assertNotIn("private-root", str(book))

    def replay(self, records, turns=()):
        windows, web = [], []
        for start, secs, title in records:
            app = "T3 Code"
            if title.endswith(".html"):
                path = title
                app, title = "Chrome", "星河计划交互架构"
                web.append(
                    {
                        "timestamp": T + start,
                        "duration": secs,
                        "data": {
                            "url": "file:///" + quote(path) + "?token=hidden",
                            "title": title,
                        },
                    }
                )
            elif title == "README":
                app, title = "Obsidian", "README - vault - Obsidian 1.15.1"
            else:
                title = "vault / " + title
            windows.append(
                {
                    "timestamp": T + start,
                    "duration": secs,
                    "data": {"app": app, "title": title},
                }
            )
        agents = [
            {
                "timestamp": T + at,
                "duration": 0,
                "data": {"agent": "A", "session_id": "r", "event": ev},
            }
            for at, ev in turns
        ]
        dataset = {
            "buckets": {
                "aw-watcher-window_host": {"events": windows},
                "aw-watcher-agent_host": {"events": agents},
                "aw-watcher-web-chrome_host": {"events": web},
            },
            "t3_objectives": self.index(),
        }
        session = self.book.session(str(DAY))
        report = Analyzer(dataset).day(str(DAY), session)
        data = session.finish(report)
        for private in (
            "private-root",
            "private-patch",
            "private-thread",
            "token=hidden",
        ):
            self.assertNotIn(private, str((data, report)))
        self.rounds = data["rounds"]
        return data["ops"], report

    def test_rename_fork_and_document_preserve_subtasks_and_raw_counts(self):
        self.thread("private-thread", "执行控制")
        self.thread("private-thread", "整理项目文档", 300)
        self.thread("fork", "运行时流程图", 600, "private-thread")
        self.file("private-thread", FOLDER + "README.md")
        self.file("fork", BOARD.replace("/", "\\"))
        ops, report = self.replay(
            [
                (0, 300, "执行控制"),
                (301, 300, "整理项目文档"),
                (602, 300, "运行时流程图"),
                (903, 300, BOARD),
                (1204, 90, "README"),
            ]
        )
        self.assertEqual(ops[0]["objective"]["subtask"], ops[1]["objective"]["subtask"])
        self.assertNotEqual(
            ops[0]["objective"]["subtask"], ops[2]["objective"]["subtask"]
        )
        self.assertEqual({op["objective"]["id"] for op in ops[:3]}, {ops[3]["task"]})
        self.assertNotIn("objective", ops[-1])
        self.assertEqual(report["kpis"]["task_deep_minutes"], 20)
        self.assertEqual(report["kpis"]["raw_switches"], 4)
        self.assertEqual(report["kpis"]["task_switches"], 1)
        self.assertEqual(sum(o["seconds"] for o in ops), 1290)

    def test_fork_or_directory_alone_is_not_evidence(self):
        self.thread("a", "运行时流程图")
        self.thread("b", "审计账号权限", parent="a")
        self.thread("c", "独立报表整理")
        self.file("a", BOARD)
        self.file("b", BOARD, status="failed")
        self.file("b", BOARD, at=START - 1)
        self.file("b", FOLDER + "权限清单.csv")
        self.file("c", FOLDER + "README.md")
        ops, _ = self.replay(
            [
                (0, 120, "运行时流程图"),
                (121, 120, BOARD),
                (242, 120, "审计账号权限"),
                (363, 120, "独立报表整理"),
            ]
        )
        self.assertEqual(ops[0]["objective"]["id"], ops[1]["task"])
        self.assertNotEqual(ops[2]["objective"]["id"], ops[1]["task"])
        self.assertNotEqual(ops[3]["objective"]["id"], ops[1]["task"])

    def test_same_filename_in_other_folder_during_agent_run(self):
        self.thread("a", "编辑架构展示")
        self.file("a", BOARD)
        separate = BOARD.replace("private-root", "unrelated")
        ops, report = self.replay(
            [(0, 120, "编辑架构展示"), (121, 120, BOARD), (242, 120, separate)],
            [(10, "UserPromptSubmit"), (350, "Stop")],
        )
        self.assertEqual(ops[0]["objective"]["id"], ops[1]["objective"]["id"])
        self.assertNotEqual(ops[1]["objective"]["id"], ops[2]["objective"]["id"])
        self.assertEqual(report["kpis"]["task_switches"], 1)
        self.assertEqual(self.rounds[0]["activity"]["same"], 230)
        self.assertEqual(self.rounds[0]["activity"]["parallel"], 108)

    def test_reused_caption_needs_time_or_a_unique_visit(self):
        self.thread("a", "文档整理")
        self.thread("b", "文档整理", 20)
        self.thread("a", "切换新名字", 60)
        self.db.execute(
            "INSERT INTO orchestration_events VALUES ('a',?,'thread.visit-recorded','{}')",
            (T + 39,),
        )
        index = self.index()

        def match(offset):
            return index.resolve(
                Window(
                    T + offset,
                    T + offset + 1,
                    "T3 Code",
                    "vault / 文档整理",
                    "",
                    True,
                    False,
                    None,
                )
            )

        self.assertIsNotNone(match(10))
        self.assertIsNone(match(30))
        self.assertEqual(match(10), match(40))
        self.assertIsNotNone(match(70))
        self.assertNotEqual(match(10), match(70))
