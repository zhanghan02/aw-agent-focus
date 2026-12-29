"""Regression coverage for day-local T3 evidence. No live database or model calls."""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aw_agent_focus.analyzer import Analyzer, Window, day_bounds, read_t3_lifecycle
from aw_agent_focus.integrations.t3_objectives import T3Objectives
from aw_agent_focus.tasks.task_book import Book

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
