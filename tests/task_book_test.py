"""Isolated tests for the integration. No ActivityWatch or model calls."""

import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aw_agent_focus.analyzer import Analyzer, day_bounds
from aw_agent_focus.tasks.task_book import Book, score
from server import Dashboard

DAY = date(2026, 12, 15)
START = day_bounds(DAY)[0] + 9 * 3600


class TestBook(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.today = DAY
        self.open_book()

    def open_book(self):
        self.book = Book(Path(self.directory.name), today=lambda: self.today)
        self.addCleanup(self.book.db.close)

    def run_day(self, items, day=DAY, events=(), reviews=()):
        windows = [
            dict(timestamp=START + offset, duration=secs, data=dict(app=app, title=title))
            for offset, secs, app, title in items
        ]
        dataset = dict(
            buckets={
                "aw-watcher-window_box": dict(events=windows),
                "aw-watcher-agent_box": dict(events=events),
            },
            task_reviews=reviews,
        )
        session = self.book.session(str(day))
        report = Analyzer(dataset).day(str(day), session)
        return session.finish(report), report

    def change(self, data, action, **kwargs):
        payload = dict(
            date=str(DAY), revision=data["revision"], request=str(uuid4()), action=action, **kwargs
        )
        self.book.change(payload)
        self.book.change(payload)

    def test_no_review_required_for_daily_or_weekly_scores(self):
        dashboard = Dashboard(demo=True)
        self.addCleanup(dashboard.book.db.close)
        # Existing installations may have no active flag and zero human checks.
        dashboard.book.db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT)")
        for _ in range(2):
            dates, _ = dashboard.week()
            summary = dates["days"][-1]
            report = dashboard.day(summary["date"])
            book = report["task_book"]
            self.assertTrue(book["active"])
            self.assertNotIn("checked", book)
            self.assertEqual(book["score"], score(summary))
            for key, value in book["metrics"].items():
                self.assertEqual(report["kpis"][key], value)
                self.assertEqual(summary[key], value)
            self.assertEqual(dashboard.book.db.execute("SELECT count(*) FROM checks").fetchone()[0], 0)
            with self.assertRaises(ValueError):
                dashboard.book.change(
                    dict(
                        date=summary["date"],
                        action="preview",
                        request=str(uuid4()),
                        revision=book["revision"],
                    )
                )

    def test_split_undo_reload_and_retention(self):
        steps = [(0, 40, "Code", "DEV-101"), (42, 5, "Obsidian", "DEV-101")]
        original, r = self.run_day(steps)
        self.assertEqual(original["tasks"][0]["seconds"], 45)
        oid = original["ops"][1]["id"]
        self.change(original, "new", name="验证操作", project="测试", ids=[oid])
        self.book.db.close()
        self.open_book()
        changed, r = self.run_day(steps)
        self.assertEqual([t["seconds"] for t in changed["tasks"]], [40, 5])
        self.assertEqual(changed["revision"], self.run_day(steps)[0]["revision"])
        self.change(changed, "undo", ids=[oid])
        self.assertEqual(len(self.run_day(steps)[0]["tasks"]), 1)
        self.change(self.run_day(steps)[0], "new", name="验证操作", project="测试", ids=[oid])
        changed, r = self.run_day(steps)
        self.today = DAY + timedelta(days=89)
        self.book.prune()
        self.assertEqual(len(self.book.read(str(DAY))["ops"]), 2)
        self.today += timedelta(days=1)
        self.book.prune()
        old = self.book.present(str(DAY))
        self.assertEqual(old["ops"], [])
        self.assertEqual(old["tasks"], changed["tasks"])
        self.assertEqual(self.book.db.execute("SELECT count(*) FROM changes").fetchone()[0], 0)

    def test_unseen_window_with_no_informative_caption(self):
        from types import SimpleNamespace

        evidence = [
            dict(
                at=START + 4,
                kind="intent_context",
                context="intent:1",
                direct=True,
                merged=False,
                projects=["OrbitSuite"],
                goals=["发货批次核验"],
                topics=[],
            )
        ]
        self.book.mc = SimpleNamespace(days={str(DAY): evidence}, status="test", read=lambda day: evidence)
        result, _ = self.run_day([(0, 45, "UnseenWindow.exe", "UnseenWindow")])
        self.assertEqual(result["tasks"][0]["project"], "OrbitSuite")
        self.assertEqual(result["tasks"][0]["name"], "发货批次核验")
        self.assertTrue(result["ops"][0]["evidence"]["direct"])
        # Later, a broad mixed summary must not wipe the original point.
        evidence.clear()
        repeated, _ = self.run_day([(0, 45, "UnseenWindow.exe", "UnseenWindow")])
        self.assertTrue(repeated["ops"][0]["known"])

    def test_multiple_roles_survive_a_generic_window(self):
        from aw_agent_focus.tasks.work_evidence import resolve

        point = dict(at=START + 2, merged=True, frames=10, projects=["NovaTools"])
        a = dict(**point, kind="intent_context", context="one", goals=["验证账单导出"])
        b = dict(**point, kind="semantic_context", context="two", goals=["检查字段映射"])
        self.assertFalse(resolve([a] * 5, START, START + 40, "App"))
        result = resolve([a, b], START, START + 40, "App")
        self.assertEqual(result["project"], "NovaTools")
        self.assertEqual(result["goal"], "验证账单导出")
        self.assertEqual(result["hits"], 1)
        self.assertFalse(resolve([a, b], START + 3, START + 80, "App"))

    def test_conflicting_new_goals_can_use_local_server_without_history(self):
        from aw_agent_focus.tasks.work_evidence import resolve

        class Chooser:
            def choose(self, current, options):
                assert current["resolve"]
                return {"choice": 1, "via": "qwen"}

        base = dict(merged=True, frames=3, projects=["OrchidPortal"], kind="activity_context")
        rows = [
            dict(**base, at=START + n, context=str(i), goals=[g])
            for n in [1, 2]
            for i, g in enumerate(["出库对账", "备件追踪"])
        ]
        result = resolve(rows, START, START + 30, "", Chooser())
        self.assertEqual(result["via"], "qwen")
        self.assertTrue(result["contested"])

    def test_cross_midnight(self):
        inputs = [(15 * 3600 - 300, 600, "Code", "DEV-102")]
        first, _ = self.run_day(inputs)
        self.today += timedelta(days=1)
        second, _ = self.run_day(inputs, self.today)
        self.assertEqual(first["tasks"][0]["id"], second["tasks"][0]["id"])
        self.assertEqual(second["tasks"][0]["total"], 600)
        self.assertEqual(second["tasks"][0]["seconds"], 300)

    def test_shared_objective_keeps_subtasks_and_measures_only_foreground_time(self):
        steps = [
            (3000, 400, "T3 Code", "workbench / 具身智能 Harness 感知与状态分析"),
            (3401, 400, "Obsidian", "具身智能 Agent-Harness 渐进式交互架构"),
            (3802, 3, "WeChat", "private"),
            (3806, 420, "T3 Code", "workbench / 具身智能决策与规划分析"),
        ]
        data, report = self.run_day(steps)
        timeline, k = report["timeline"], report["kpis"]
        self.assertEqual(len(data["tasks"]), 3)
        self.assertEqual(len(timeline["window_switch_times"]), 3)
        self.assertEqual(len(timeline["goal_groups"]), 3)
        self.assertEqual(len(timeline["task_segments"]), 4)
        self.assertEqual(k["task_switches"], 0)
        self.assertEqual(k["task_interruptions"], 1)
        self.assertEqual(k["task_deep_blocks"], 1)
        block, = timeline["focus_blocks"]
        self.assertEqual(block["name"], "具身智能 Harness")
        self.assertEqual(block["seconds"], 1220)
        self.assertEqual(k["task_deep_minutes"], 20.3)
        self.assertAlmostEqual(report["hourly"][9]["task_deep_minutes"] * 60, 599)
        self.assertAlmostEqual(report["hourly"][10]["task_deep_minutes"] * 60, 621)
        self.assertEqual(report["review"]["topics"][0]["seconds"], 1220)

        # A long detour, a gap or a manual split must break an otherwise deep run.
        for middle in ([(3802, 29, "WeChat", "private")], [], [(3802, 30, "T3 Code", "workbench / 账号管理")]):
            _, split = self.run_day(steps[:2] + middle + [(3832, *steps[3][1:])])
            self.assertEqual(split["kpis"]["task_deep_minutes"], 0)
        data, _ = self.run_day(steps)
        self.change(data, "new", name="具身智能 · 另一项工作", project="workbench", ids=[data["ops"][1]["id"]])
        _, edited = self.run_day(steps)
        self.assertEqual(edited["kpis"]["task_deep_blocks"], 0)

    def test_objective_does_not_follow_alternation_or_shared_workspace(self):
        steps = [
            (i * 210, 210, *item)
            for i, item in enumerate([
                ("T3 Code", "workbench / 星河计划 Harness 交互设计"),
                ("Codex", "workbench / 账号管理"),
                ("T3 Code", "workbench / 星河计划 Harness 模块设计"),
                ("Codex", "workbench / 账号管理"),
                ("T3 Code", "workbench / 星河计划 Harness 交互设计"),
                ("Codex", "workbench / 账号管理"),
            ])
        ]
        data, report = self.run_day(steps)
        groups = report["timeline"]["goal_groups"]
        self.assertEqual(len(groups), 2)
        self.assertNotIn(data["ops"][1]["task"], groups)
        self.assertEqual(report["kpis"]["task_deep_blocks"], 0)
        self.assertEqual(report["kpis"]["task_switches"], 5)

    def test_focus_returns_respect_absence_and_total_grace(self):
        from aw_agent_focus.analyzer import objective_blocks

        def run(detours):
            ops, start = [], 0
            for i in range(detours + 1):
                if i:
                    ops.append(dict(start=start, end=start + 12, work=False, linked=False))
                    start += 12
                ops.append(dict(start=start, end=start + 180, seconds=180, task="one", app="Code",
                                known=True, work=True, linked=False))
                start += 180
            return objective_blocks(ops, {"one": dict(name="核对合同")}, {}, [], set(), set())

        self.assertEqual([b["seconds"] for b in run(1)], [360])
        self.assertEqual([b["seconds"] for b in run(6)], [1080, 180])
        # Real AFK time is omitted from the foreground stream, even for a tiny gap.
        ops = [dict(start=t, end=t + 610, seconds=610, task="one", app="Code",
                    known=True, work=True, linked=bool(t)) for t in (0, 612)]
        meta = {"one": dict(name="核对合同")}
        self.assertEqual(objective_blocks(ops, meta, {}, [], set(), set())[0]["seconds"], 1220)
        blocks = objective_blocks(ops, meta, {}, [(610, 612)], set(), set())
        self.assertEqual([b["seconds"] for b in blocks], [610, 610])

    def test_chat_privacy_and_score(self):
        events = [
            dict(
                timestamp=START + 495,
                duration=0,
                data=dict(agent="A", session_id="a", event="UserPromptSubmit"),
            )
        ]
        steps = [
            (0, 500, "Code", "DEV-201"),
            (500, 250, "WeChat.exe", "Li / test-secret-private"),
            (750, 500, "Code", "DEV-201"),
        ]
        a, r = self.run_day(steps, events=events)
        self.assertEqual(r["kpis"]["task_interruptions"], 1)
        self.assertNotIn("test-secret-private", str(a))
        self.change(a, "move", ids=[a["ops"][1]["id"]], target=a["tasks"][0]["id"])
        b, r = self.run_day(steps, events=events)
        self.assertEqual(b["tasks"][0]["seconds"], 1250)
        self.assertEqual(r["kpis"]["raw_switches"], 2)
        self.assertEqual(r["kpis"]["task_deep_blocks"], 1)
        self.assertEqual(r["kpis"]["task_interruptions"], 0)
        self.assertEqual(r["kpis"]["task_distraction_rate_60s"], 0)
        self.assertGreater(b["score"], a["score"])

    def test_goal_replay_and_offline_cache(self):
        from types import SimpleNamespace
        from aw_agent_focus.analyzer import fingerprint

        groups = [
            dict(
                kind=k,
                goals=["交互方案对照调研"],
                projects=["Workshop"],
                context=k,
                times=[START + 1, START + 1190],
                keys=[fingerprint("riverport"), fingerprint("bluegarden")],
            )
            for k in ("activity_context", "state_context")
        ]
        companion = SimpleNamespace(
            days={str(DAY): []}, groups={str(DAY): groups}, status="test", read=lambda d: []
        )
        self.book.mc = companion
        windows, web = [], []
        for offset, seconds, name in [
            (0, 500, "River Port"),
            (500, 70, "StudyClient"),
            (570, 650, "BlueGarden"),
        ]:
            app = "StudyClient" if offset == 500 else "Chrome"
            w = dict(timestamp=START + offset, duration=seconds, data=dict(app=app, title=name))
            windows.append(w)
            if app == "Chrome":
                host = name.lower().replace(" ", "")
                web.append(dict(w, data=dict(url="https://" + host + ".example", title=name)))
        dataset = dict(
            buckets={
                "aw-watcher-window_box": dict(events=windows),
                "aw-watcher-web-chrome_box": dict(events=web),
            }
        )
        for _ in range(2):
            session = self.book.session(str(DAY))
            report = Analyzer(dataset).day(str(DAY), session)
            day = session.finish(report)
            self.assertEqual(len(day["tasks"]), 1)
            self.assertEqual(day["tasks"][0]["seconds"], 1220)
            self.assertEqual(report["kpis"]["task_deep_blocks"], 1)
            self.assertEqual(len(report["timeline"]["task_segments"]), 1)
            self.assertEqual(report["kpis"]["task_switches"], 0)
            self.assertEqual(report["kpis"]["raw_switches"], 2)
            companion.groups.clear()
            companion.days.clear()

    def test_zero_time_and_conflicting_evidence(self):
        from aw_agent_focus.analyzer import Window, clean_windows, fingerprint
        from aw_agent_focus.tasks.goal_windows import goals_for_steps

        w = Window(
            300,
            320,
            "Browser",
            "BlueGarden",
            "BlueGarden",
            False,
            False,
            None,
            rule_target=("domain", "bluegarden.example"),
        )
        zero = Window(320, 320, "App", "Popup", "Popup", False, False, None)
        self.assertEqual(clean_windows([w, zero]), [w])
        groups = [
            dict(
                kind=k,
                goals=["多站点交互调研"],
                projects=[],
                context=k,
                times=[5, 605],
                keys=[fingerprint("bluegarden")],
            )
            for k in ("activity_context", "intent_context")
        ]

        def match(g, breaks=()):
            return goals_for_steps([w], g, breaks, None, [], lambda w: False)

        self.assertTrue(match(groups))
        self.assertFalse(match(groups[:1]))
        self.assertFalse(match(groups, [(30, 50)]))
        self.assertFalse(
            match(groups + [dict(g, goals=["后台故障排查"], context="alt" + g["context"]) for g in groups])
        )
        w.rule_target = ("domain", "127.0.0.1")
        self.assertFalse(match(groups))

    def test_short_goal_needs_evidence_for_product_qualifier(self):
        from aw_agent_focus.tasks.goal_windows import goal_groups

        def context(kind, at, name):
            return dict(kind=kind, times=[at], context=kind + str(at), projects=[], keys=[], goals=[name])

        short = "前端界面交互评估"
        records = [
            context("activity_context", 1, "StudioOne" + short),
            context("state_context", 1, short),
            context("activity_context", 2, short),
            context("state_context", 2, short),
            context("activity_context", 3, short),
            context("state_context", 3, short),
            context("semantic_context", 3, "StudioOne前端交互评估"),
        ]
        self.assertEqual(
            [g["goal"] for g in goal_groups(records)], ["StudioOne" + short, short, "StudioOne" + short]
        )

    def test_agent_turn_crosses_midnight(self):
        boundary = day_bounds(DAY)[1]
        events = [
            dict(timestamp=boundary + sec, duration=0, data=dict(agent="T", session_id="turn", event=e))
            for sec, e in [(-30, "UserPromptSubmit"), (30, "Stop")]
        ]
        items = [(boundary - START - 60, 120, "Code", "PRJ-123")]
        first, _ = self.run_day(items, events=events)
        after, _ = self.run_day(items, day=DAY + timedelta(days=1), events=events)
        self.assertEqual(first["rounds"][0]["activity"]["same"], 30)
        self.assertEqual(after["rounds"][0]["activity"]["same"], 30)
        self.assertEqual(after["rounds"][0]["task"], first["rounds"][0]["task"])

    def test_portal_event_with_a_separately_timed_reference(self):
        windows, web = [], []
        pos = START
        for page, sec in [
            ("登录", 3),
            ("首页", 40),
            ("合同管理", 30),
            ("流程表单", 20),
            ("合同管理", 38),
            ("对照文档", 70),
            ("合同管理", 2),
            ("采购管理", 42),
            ("采购详情", 18),
        ]:
            title = page + "-ERP"
            domain = "reference" if page == "对照文档" else "workshop"
            w = dict(timestamp=pos, duration=sec, data=dict(app="Chrome", title=title))
            windows.append(w)
            web.append(dict(w, data=dict(url=f"https://{domain}.example/{page}", title=title)))
            pos += sec + 1
        dataset = dict(
            buckets={
                "aw-watcher-window_box": dict(events=windows),
                "aw-watcher-web-chrome_box": dict(events=web),
            },
            domain_rules={"domains": {"workshop.example": "work", "reference.example": "work"}},
        )
        session = self.book.session(str(DAY))
        report = Analyzer(dataset).day(str(DAY), session)
        events = report["timeline"]["events"]
        self.assertEqual(events[0]["title"], "查看 ERP 合同")
        self.assertEqual(events[0]["duration_seconds"], 133)
        self.assertEqual(events[0]["other_seconds"], 70)
        self.assertNotEqual(events[1]["task"], events[0]["task"])
        self.assertEqual(len(events[0]["ids"]), 7)
        self.assertEqual(
            sum(e["duration_seconds"] + e.get("other_seconds", 0) for e in events),
            sum(o["seconds"] for o in session.rows),
        )

    def test_event_resume_preserves_score_and_blocks_absence(self):
        from aw_agent_focus.analyzer import goal_timeline, work_events

        rows = []
        for index, (start, end, task) in enumerate([(0, 610, "x"), (611, 631, "y"), (633, 1243, "x")]):
            rows.append(
                dict(
                    start=start,
                    end=end,
                    seconds=end - start,
                    task=task,
                    id=index,
                    linked=False,
                    work=True,
                    known=True,
                    kind="work",
                    app="Browser",
                    via="关联资料",
                )
            )
        track = goal_timeline(rows, {"x": dict(name="前端设计分析"), "y": dict(name="对账")}, {611, 633})
        events = work_events(track, rows, [])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["duration_seconds"], 1220)
        self.assertEqual(events[0]["other_seconds"], 20)
        self.assertFalse(any(s["kind"] == "deep_focus" for s in track))
        self.assertEqual(len(work_events(track, rows, [(631, 633)])), 3)
        rows[1]["boundary"] = True
        self.assertEqual(len(work_events(track, rows, [])), 3)

    def test_technical_reference_and_alias_evidence(self):
        from aw_agent_focus.analyzer import Window, fingerprint
        from aw_agent_focus.tasks.goal_windows import page_keys, align_reference_names

        page = Window(
            0,
            10,
            "Browser",
            "3dplant.test / 3DPLANT",
            "",
            False,
            False,
            None,
            rule_target=("domain", "3dplant.test"),
        )
        self.assertIn(fingerprint("plant"), page_keys(page))
        items = [
            dict(goal="StudioOne界面设计", keys={"a", "b"}, observed=True, project=None),
            dict(goal="诊断 StudioOne 界面设计能力", keys={"a", "b"}, observed=True, project=None),
        ]
        align_reference_names(items)
        self.assertEqual(items[0]["goal"], "StudioOne界面设计能力诊断")
        items[0].update(goal="StudioOne界面设计", keys={"a"})
        align_reference_names(items)
        self.assertEqual(items[0]["goal"], "StudioOne界面设计")

    def test_reference_returns_and_conflicting_activity(self):
        from aw_agent_focus.analyzer import Window
        from aw_agent_focus.tasks.work_events import refine_operations

        for blocked in (False, True):
            windows, rows = [], []
            for i, (name, task, via) in enumerate(
                [
                    ("Browser", "design", "关联资料"),
                    ("Studio", "unknown", "临时归类"),
                    ("Admin", "invoice", "本机规则"),
                    ("Browser", "design", "关联资料"),
                    ("Studio", "design", "目标延续"),
                ]
            ):
                w = Window(i * 10, i * 10 + 9, name, name, name, True, False, None)
                windows.append(w)
                rows.append(
                    dict(
                        start=w.start,
                        end=w.end,
                        seconds=9,
                        app=name,
                        work=True,
                        known=task != "unknown",
                        topics=[],
                        task=task,
                        via=via,
                    )
                )
            refine_operations(
                rows,
                windows,
                [(19, 20)] if blocked else [],
                set(),
                [],
                {},
                None,
                set(),
                set(),
                lambda w: False,
            )
            self.assertEqual(rows[1]["task"], "unknown" if blocked else "design")
            self.assertEqual(rows[2]["task"], "invoice")

    def test_concurrency(self):
        events = [
            dict(timestamp=START + offset, duration=0, data=dict(agent="T3", session_id=k, event=e))
            for offset, k, e in [
                (0, "one", "UserPromptSubmit"),
                (240, "two", "UserPromptSubmit"),
                (480, "one", "Stop"),
                (600, "two", "Stop"),
            ]
        ]
        steps = [(0, 240, "Code", "TASK-101"), (240, 300, "Code", "TASK-102"), (540, 60, "WeChat", "x")]
        data, r = self.run_day(steps, events=events)
        self.assertEqual((data["runtime"], data["coverage"]), (840, 600))
        self.assertEqual(sum(t["seconds"] for t in data["tasks"]), 540)
        self.assertEqual(data["metrics"]["task_distraction_rate_60s"], 0)
        self.assertEqual(sum(t["interruptions"] for t in data["rounds"]), 1)
        self.assertEqual(data["rounds"][0]["activity"]["parallel"], 240)

    def test_manual_different(self):
        steps = [(0, 120, "Code", "DEV-201"), (120, 120, "Obsidian", "DEV-201")]
        data, r = self.run_day(steps)
        route = r["task_flow"]["routes"][0]
        fixed, _ = self.run_day(steps, reviews=[dict(date=str(DAY), id=route["id"], decision="different")])
        self.assertEqual(len(fixed["tasks"]), 2)

    def test_expired_cannot_be_restored_by_late_data(self):
        steps = [(0, 45, "Code", "DEV-100")]
        self.run_day(steps)
        self.today += timedelta(days=90)
        self.book.prune()
        data, _ = self.run_day([(0, 84, "Code", "DEV-100")])
        self.assertTrue(data["expired"])
        self.assertEqual(data["tasks"][0]["seconds"], 45)
        self.assertFalse(data["ops"])

    def test_stale_correction_rejected_and_distinct_goal_kept(self):
        steps = [(0, 100, "Code", "DEV-100"), (100, 101, "Code", "DEV-101")]
        data, _ = self.run_day(steps)
        self.assertEqual(len(data["tasks"]), 2)
        op = data["ops"][0]["id"]
        self.change(data, "new", ids=[op], name="单独核查", project="示例")
        with self.assertRaises(ValueError):
            self.change(data, "undo", ids=[op])
        current, _ = self.run_day(steps)
        self.assertEqual(current["ops"][0]["via"], "人工纠正")

    def test_one_interruption_during_parallel_runs(self):
        events = [
            dict(timestamp=START + t, duration=0, data=dict(agent="A", session_id=s, event=e))
            for t, s, e in [
                (0, "a", "UserPromptSubmit"),
                (12, "b", "UserPromptSubmit"),
                (96, "b", "Stop"),
                (150, "a", "PermissionRequest"),
            ]
        ]
        data, _ = self.run_day(
            [(0, 80, "Code", "DEV-100"), (80, 100, "WeChat.exe", "private")], events=events
        )
        self.assertEqual(data["runtime"], 234)
        self.assertEqual(data["coverage"], 150)
        self.assertEqual(sum(r["interruptions"] for r in data["rounds"]), 2)
        self.assertEqual(data["metrics"]["task_interruptions"], 1)
        self.assertEqual(data["metrics"]["task_distraction_rate_60s"], 0)

    def test_rename_does_not_duplicate_time(self):
        steps = [(0, 50, "Code", "TASK-302")]
        a, _ = self.run_day(steps)
        self.change(
            a, "rename", target=a["tasks"][0]["id"], name="归类", project="甲", related=["甲", "乙", "乙"]
        )
        t = self.run_day(steps)[0]["tasks"][0]
        self.assertEqual((t["project"], t["related"], t["total"]), ("甲", ["乙"], 50))


if __name__ == "__main__":
    unittest.main()
