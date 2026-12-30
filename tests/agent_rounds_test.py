"""Replay local agent metadata without using installed clients or foreground records."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_hook import event_from_payload
from aw_agent_focus.analyzer import Analyzer, agent_round_id, day_bounds, fingerprint
from aw_agent_focus.integrations.agent_rounds import Executions
from aw_agent_focus.integrations.desktop_rounds import desktop_rounds
from aw_agent_focus.integrations.t3_objectives import T3Objectives
from aw_agent_focus.tasks.task_book import intervals
from server import Dashboard
from setup_hooks import HOOK_EVENTS, apply_hook_change, build_hook_command, hook_section


class AgentRoundsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, CODEX_HOME=str(self.root), DSH_HOME=str(self.root),
                         CLAUDE_CONFIG_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)

    def database(self, name, sql):
        db = sqlite3.connect(self.root / name)
        self.addCleanup(db.close)
        db.executescript(sql)
        return db

    def test_t3_actual_model_overrides_selection_and_deduplicates_native_events(self):
        db = self.database("t3.sqlite", """
            CREATE TABLE orchestration_v2_projection_runs(
                run_id,requested_at,completed_at,status,provider,payload_json);
            INSERT INTO orchestration_v2_projection_runs VALUES
              ('first',100,160,'completed','private-instance','{"modelSelection":{"model":"gemini-3"}}'),
              ('second',180,220,'failed','private-instance','{"modelSelection":{"model":"gemini-4"}}'),
              ('third',230,NULL,'running','private-instance','{}');
            CREATE TABLE orchestration_v2_projection_run_attempts(
                run_id,provider_thread_id,attempt_id,attempt_ordinal);
            INSERT INTO orchestration_v2_projection_run_attempts VALUES ('first','pt','a',1);
            CREATE TABLE orchestration_v2_projection_provider_threads(provider_thread_id,payload_json);
            INSERT INTO orchestration_v2_projection_provider_threads VALUES
              ('pt','{"nativeThreadRef":{"nativeId":"local-session"}}');
            CREATE TABLE orchestration_v2_projection_provider_turns(run_attempt_id,ordinal,payload_json);
            INSERT INTO orchestration_v2_projection_provider_turns VALUES
              ('a',1,'{"nativeTurnRef":{"nativeId":"native-turn"},"model":"private-instance/claude-opus-5-6"}');
        """)
        index = Executions()
        index.read_t3(db, {r[0] for r in db.execute("SELECT name FROM sqlite_master")}, 0, 300)
        rounds = [{"agent": "T3 Code", "id": agent_round_id(("T3 Code", "t3:" + fingerprint(run)), at),
                   "start": at} for run, at in (("first", 100.0), ("second", 180.0), ("third", 230.0))]
        hooks = []
        for session, at in (("local-session", 111), ("independent", 111), ("local-session", 201)):
            hooks.append((at, at, {"agent": "claude", "session_id": session}))
            rounds.append({"agent": "claude", "start": at, "id": agent_round_id(("claude", session), at)})
        duplicate = ({"id": "copy", "start": 103, "end": 150}, fingerprint("local-session"),
                     fingerprint("native-turn"))
        visible = index.display(rounds, {"host": {"agent": hooks}}, [duplicate])
        self.assertEqual([r["assistant"] for r in visible], ["Claude", "Claude", "Gemini", "Claude", "T3 Code"])
        self.assertEqual(visible[0]["model"], "claude-opus-5-6")
        self.assertEqual(visible[0]["model_source"], "实际模型")
        self.assertEqual(visible[2]["model_source"], "提交模型")
        self.assertEqual(visible[2]["outcome"], "失败")
        self.assertNotIn("private-instance", str(visible))
        self.assertNotIn("native-turn", str(visible))
        self.assertNotIn("assistant", rounds[0])

    def test_codex_desktop_cross_midnight_and_hook_overlap(self):
        self.database("thread_history_1.sqlite", """
            CREATE TABLE thread_turns(thread_id,turn_id,started_at,completed_at,status);
            INSERT INTO thread_turns VALUES ('main','a',90,105,'completed'),
                ('main','b',108,NULL,'inProgress'),('worker','c',113,125,'completed'),
                ('other','d',116,130,'completed');
        """)
        self.database("state_5.sqlite", """
            CREATE TABLE threads(id,originator,source,name,model);
            INSERT INTO threads VALUES ('main','Codex Desktop','vscode','检查报表','private-instance/gpt-6.3'),
                ('worker','Codex Desktop','{"subagent":{}}','worker',NULL),
                ('other','T3','vscode','other',NULL);
        """)
        hook = {"agent": "codex", "session_id": "main"}
        rounds = [{"id": agent_round_id(("codex", "main"), 109), "start": 109}]
        data = Executions().display(rounds, {"local": {"agent": [(109, 109, hook)]}}, desktop_rounds(100, 200))
        self.assertEqual([(r["start"], r["end"]) for r in data], [(100, 105), (108, None)])
        self.assertTrue(data[0]["continued"])
        self.assertEqual(data[0]["source"], "Codex 桌面版")
        self.assertEqual(data[0]["model_source"], "会话模型")
        self.assertEqual(data[0]["model"], "gpt-6.3")
        self.assertEqual(data[1]["title"], "检查报表")

    def test_independent_gemini_events_need_no_t3_thread(self):
        events = []
        for at, name in [(10, "BeforeAgent"), (20, "AfterAgent")]:
            packet = event_from_payload(
                {"hook_event_name": name, "session_id": "local", "model": "private/gemini-4",
                 "prompt": "private question"}, "gemini", None
            )
            self.assertNotIn("private", str(packet))
            events.append((at, at, packet["data"]))
        turns = intervals(events, 0, 30)
        data = Executions().display(turns, {"host": {"agent": events}}, [])
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["assistant"], "Gemini")
        self.assertEqual(data[0]["model"], "gemini-4")
        self.assertEqual(data[0]["end"], 20)

    def test_google_callbacks_pair_once_and_do_not_change_focus(self):
        day = date.today()
        left, _ = day_bounds(day)
        index = T3Objectives()
        events = []

        def emit(at, client, **payload):
            packet = event_from_payload(payload, client, None)
            if packet:
                self.assertNotIn("private", str(packet))
                events.append(dict(packet, timestamp=left + at))

        emit(10, "gemini", hook_event_name="BeforeAgent", session_id="g", prompt="private", cwd="C:/private/project")
        emit(11, "gemini", hook_event_name="BeforeModel", session_id="g",
             llm_request={"model": "private/gemini-4", "messages": ["private"]})
        emit(12, "antigravity", hookEventName="PreInvocation", conversationId="a", invocationNum=0,
             modelName="gemini-3-flash", lastUserInput="private")
        emit(14, "antigravity", hookEventName="PreInvocation", conversationId="a", invocationNum=1)
        emit(20, "gemini", hook_event_name="AfterAgent", session_id="g", prompt_response="private")
        emit(22, "antigravity", hookEventName="Stop", conversationId="a", terminationReason="ERROR")
        emit(30, "antigravity", hookEventName="PreInvocation", conversationId="b", invocationNum=0,
             modelName="claude-opus-5")
        emit(45, "antigravity", hookEventName="Stop", conversationId="b", terminationReason="USER_CANCELED")
        self.assertEqual(len(events), 7)
        a = Analyzer({"buckets": {"aw-watcher-agent_test": {"events": events}}, "t3_objectives": index})
        dash = Dashboard(demo=True)
        self.addCleanup(dash.book.db.close)
        report = dash.report(a, str(day))
        rows = report["task_book"]["rounds"]
        self.assertEqual([(r["assistant"], r["source"], r["end"] - r["start"]) for r in rows],
                         [("Gemini", "Gemini CLI", 10), ("Gemini", "Antigravity", 10),
                          ("Claude", "Antigravity", 15)])
        self.assertEqual(rows[0]["model"], "gemini-4")
        self.assertEqual(rows[0]["workspace"], "project")
        self.assertEqual([r.get("outcome") for r in rows], [None, "失败", "中断"])
        self.assertEqual(report["timeline"]["agent_pins"], [])
        self.assertEqual(dash.book.read(str(day))["rounds"], [])

    @unittest.skipUnless(os.name == "nt", "Gemini CLI uses PowerShell on Windows")
    def test_gemini_windows_command_launches_and_ignores_invalid_session(self):
        command = build_hook_command("gemini", Path(sys.executable), self.root / "test data")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            input=b'{"hook_event_name":"BeforeAgent"}', capture_output=True, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {})

    def test_local_claude_ignores_tool_results_t3_and_nested_workers(self):
        project = self.root / "projects" / "project"
        project.mkdir(parents=True)
        records = [
            dict(type="custom-title", customTitle="整理订单"),
            dict(type="user", timestamp=100, promptId="start", message={"content": "private"}),
            dict(type="assistant", timestamp=105, message={"stop_reason": "tool_use"}),
            dict(type="user", timestamp=110, promptId="start", toolUseResult={"text": "private"}),
            dict(type="user", timestamp=115, isSidechain=True, promptId="worker"),
            dict(type="assistant", timestamp=120, message={"model": "claude-opus-5", "stop_reason": "end_turn"}),
            dict(type="system", timestamp=121, subtype="stop_hook_summary"),
        ]
        for n, entry in enumerate(("claude-desktop-3p", "cli", "t3-code", "sdk-cli")):
            path = project / f"{n}.jsonl"
            path.write_text("".join(json.dumps(dict(item, sessionId=str(n), entrypoint=entry)) + "\n"
                                    for item in records), encoding="utf8")
        hooks = [(101, 101, {"agent": "claude", "session_id": key, "event": "UserPromptSubmit"})
                 for key in ("1", "2")]
        index = Executions()
        extra = desktop_rounds(0, 300, index.claude_origins)
        data = index.display(intervals(hooks, 0, 300), {"local": {"agent": hooks}}, extra)
        self.assertCountEqual([r["source"] for r in data], ["Claude 桌面版", "Claude Code", "Claude Code", "T3 Code"])
        self.assertTrue(all(r["start"] == 100 and r["end"] == 120 and r["title"] == "整理订单"
                            for r in data if r["source"] != "T3 Code"))
        self.assertNotIn("private", str(data))

    def test_google_setup_preserves_existing_callbacks(self):
        for client in ("gemini", "antigravity"):
            existing = {"type": "command", "command": "orca"}
            groups = [existing] if client == "antigravity" else [{"hooks": [existing]}]
            scope = hook_section(client)
            key = HOOK_EVENTS[client][0]
            config = {scope: {key: groups}, "other": True}
            original = json.loads(json.dumps(config))
            apply_hook_change(config[scope], client, None, True)
            once = json.loads(json.dumps(config))
            apply_hook_change(config[scope], client, None, True)
            self.assertEqual(config, once)
            self.assertEqual(len(config[scope][key]), 2)
            apply_hook_change(config[scope], client, None, False)
            self.assertEqual(config, original)

    def test_dsh_turns_exclude_fork_history_and_handle_an_incomplete_tail(self):
        folder = self.root / "sessions" / "project" / "session-1"
        folder.mkdir(parents=True)
        path = folder / "session.v4.jsonl"
        records = [
            dict(type="session", id="session-private", createdAt=105000, isSeeded=True),
            dict(type="turn/start", time=100000, data=dict(turn=1)),
            dict(type="turn/start", time=110000, data=dict(turn=2)),
            dict(type="user/message", data="private-prompt"),
            dict(type="session/title", data=dict(title="检查排期")),
            dict(type="request/header", data=dict(header=dict(config=dict(model="deepseek-flash")))),
            dict(type="turn/end", time=155000, data=dict(turn=2, reason=dict(kind="completed"))),
            dict(type="turn/start", time=160000, data=dict(turn=3)),
        ]
        path.write_text("".join(json.dumps(r) + "\n" for r in records) + '{"type":"turn/end",', encoding="utf8")
        data = [r for r, _, _ in desktop_rounds(100, 200)]
        self.assertEqual([(r["start"], r["end"]) for r in data], [(110, 155), (160, None)])
        self.assertEqual(data[0]["assistant"], "DSH")
        self.assertEqual(data[0]["model"], "deepseek-flash")
        self.assertEqual(data[0]["title"], "检查排期")
        self.assertNotIn("private", str(data))
        with path.open("a", encoding="utf8") as stream:
            stream.write('"time":170000,"data":{"turn":3}}\n')
        self.assertEqual(list(desktop_rounds(100, 200))[-1][0]["end"], 170)
