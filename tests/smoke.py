#!/usr/bin/env python3
"""Offline and local HTTP smoke suite for aw-agent-focus."""
from __future__ import annotations

from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def http_json(url: str, payload: dict | None = None) -> dict:
    if payload is None:
        req = Request(url)
    else:
        raw = json.dumps(payload).encode("utf-8")
        req = Request(url, data=raw, headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(req, timeout=5) as resp:
        assert resp.status == 200, f"Unexpected HTTP status {resp.status} for {url}"
        return json.loads(resp.read().decode("utf-8"))


class AwAgentFocusSmokeSuite(unittest.TestCase):
    def test_demo_server_end_to_end_and_annotations(self):
        with tempfile.TemporaryDirectory() as tmp:
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            sock.close()

            proc = subprocess.Popen(
                [sys.executable, "-B", str(ROOT / "server.py"), "--demo", "--host", "127.0.0.1",
                 "--port", str(port), "--data-dir", tmp],
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                base = f"http://127.0.0.1:{port}"
                dates = None
                for _ in range(40):
                    try:
                        dates = http_json(f"{base}/api/dates")
                        break
                    except OSError:
                        time.sleep(0.1)
                self.assertIsNotNone(dates, "Demo HTTP server did not become ready in time")
                self.assertEqual(dates["mode"], "demo")
                self.assertTrue(dates["web_watcher"])
                self.assertIn("aw-watcher-web-chrome_demo-workstation", dates["web_buckets"])
                self.assertEqual(len(dates["days"]), 7)

                # Verify static assets serve cleanly without external CDN links
                for asset in ("/", "/style.css", "/tasks.css", "/app.js"):
                    with urlopen(f"{base}{asset}", timeout=5) as resp:
                        text = resp.read().decode("utf-8")
                        self.assertEqual(resp.status, 200)
                        self.assertTrue(len(text) > 100)
                        self.assertNotIn("https://cdn.", text)
                        self.assertNotIn("https://unpkg.", text)

                # Before vs After trend in 7-day demo story
                first_day = dates["days"][0]
                last_day = dates["days"][-1]
                self.assertGreater(first_day["distraction_opens"], last_day["distraction_opens"])
                self.assertGreater(last_day["guard_esc_saves"], 0)
                self.assertGreater(last_day["deep_focus_minutes"], first_day["deep_focus_minutes"])

                day = http_json(f"{base}/api/day?date={last_day['date']}")
                self.assertEqual(day["date"], last_day["date"])
                self.assertIn("kpis", day)
                self.assertIn("sankey", day)
                for link in day["sankey"]["links"]:
                    self.assertEqual(len(link["times"]), link["count"])
                    self.assertEqual(link["times"], sorted(link["times"]))
                self.assertIn("timeline", day)
                self.assertIn("ai_sessions", day)
                self.assertTrue(day["timeline"]["segments"])
                switches = day["timeline"]["window_switch_times"]
                self.assertEqual(len(switches), day["kpis"]["raw_switches"])
                self.assertEqual(switches, sorted(switches))
                self.assertEqual(first_day['baseline'], {'days': 0, 'rate': None})
                self.assertEqual(last_day['baseline']['days'], 6)
                self.assertTrue(day['review']['topics'])
                self.assertLessEqual(len(day['review']['topics']), 4)
                route = next(row for row in day['task_flow']['routes'] if row['status'] == 'same' and len(row['pages']) >= 2)
                review = dict(date=day['date'], id=route['id'])
                step = route['pages'][0]['id']
                for decision in ('different', 'same', 'reset'):
                    http_json(f'{base}/api/task-review', dict(review, step=step, decision=decision))
                    updated = http_json(f"{base}/api/day?date={day['date']}")
                    result = next(row for row in updated['task_flow']['routes'] if row['id'] == route['id'])
                    self.assertEqual(result['status'], 'mixed' if decision == 'different' else 'same')
                    self.assertEqual(result['pages'][0]['manual'], decision != 'reset')
                    self.assertEqual(result['pages'][1]['status'], 'same')
                    self.assertEqual(result['pages'][1]['manual'], False)
                    self.assertEqual(updated['kpis']['task_switches'], day['kpis']['task_switches'] + int(decision == 'different'))
                for decision in ('different', 'same', 'reset'):
                    http_json(f'{base}/api/task-review', dict(review, decision=decision))
                    updated = http_json(f"{base}/api/day?date={day['date']}")
                    result = next(row for row in updated['task_flow']['routes'] if row['id'] == route['id'])
                    self.assertEqual(result['manual'], decision != 'reset')
                    self.assertEqual(result['status'], 'different' if decision == 'different' else 'same')
                    self.assertEqual(updated['timeline']['segments'], day['timeline']['segments'])
                    self.assertEqual(updated['kpis']['raw_switches'], day['kpis']['raw_switches'])
                    self.assertEqual(updated['kpis']['linked_switches'] < day['kpis']['linked_switches'], decision == 'different')

                # Test interactive offline annotation creation and deletion
                seg = day["timeline"]["segments"][0]
                created = http_json(f"{base}/api/annotations", {
                    "date": last_day["date"],
                    "start": seg["start"],
                    "end": seg["end"],
                    "note": "Offline team review",
                })
                self.assertTrue(created.get("ok"))
                ann_id = created["annotation"]["id"]

                updated_day = http_json(f"{base}/api/day?date={last_day['date']}")
                ann_ids = {a["id"] for a in updated_day["timeline"]["annotations"]}
                self.assertIn(ann_id, ann_ids)

                deleted = http_json(f"{base}/api/annotations/delete", {"id": ann_id})
                self.assertTrue(deleted.get("ok"))

                # Test interactive domain/app classification rules and focus lock endpoints
                rule_res = http_json(f"{base}/api/rules", {
                    "kind": "domain",
                    "target": "otp-portal.example.org",
                    "role": "aux",
                })
                self.assertTrue(rule_res.get("ok"))
                self.assertEqual(rule_res["rules"]["domains"].get("otp-portal.example.org"), "aux")

                lock_on = http_json(f"{base}/api/focus-lock", {"minutes": 25})
                self.assertTrue(lock_on.get("ok"))
                self.assertTrue(lock_on["focus_lock"]["active"])
                self.assertEqual(lock_on["focus_lock"]["duration_minutes"], 25)

                lock_off = http_json(f"{base}/api/focus-lock", {"minutes": 0})
                self.assertFalse(lock_off["focus_lock"]["active"])
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    def test_hook_privacy_and_offline_spool(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "AW_FOCUS_DATA_DIR": tmp}
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
            payload = {
                "hook_event_name": "UserPromptSubmit",
                "session_id": "s-1",
                "workspace_roots": [str(Path(tmp) / "rag-benchmark")],
                "prompt": "TOP_SECRET_PROMPT_NEVER_STORE_12345",
            }
            res = subprocess.run(
                [sys.executable, "-B", str(ROOT / "agent_hook.py"), "--agent", "claude",
                 "--aw-url", f"http://127.0.0.1:{closed_port}"],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                env=env,
                timeout=8,
            )
            sock.close()
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout, "")
            spool = Path(tmp) / "spool.jsonl"
            self.assertTrue(spool.is_file())
            raw_spool = spool.read_text(encoding="utf-8")
            self.assertNotIn("TOP_SECRET_PROMPT_NEVER_STORE_12345", raw_spool)
            record = json.loads(raw_spool.splitlines()[0])
            event_data = record["event"]["data"]
            self.assertEqual(event_data["phase"], "thinking_start")
            self.assertEqual(event_data["project"], "rag-benchmark")
            self.assertEqual(event_data["prompt_chars"], len(payload["prompt"]))

    def test_sliding_grace_policy(self):
        import wechat_guard

        # Default policy: fixed 4.0s cooldown (no staircase inflation), 90s regular grace, 15m work-chat pass
        policy = wechat_guard.FrictionPolicy()
        self.assertIsNone(policy.observe("Codex.exe", 0))
        first = policy.observe("Weixin.exe", 5)
        self.assertIsNotNone(first)
        self.assertEqual(first.seconds, 4.0)
        policy.resolve("allowed", 9)
        # Active chat for 3 minutes + brief 15s switch to browser -> no overlay
        self.assertIsNone(policy.observe("Weixin.exe", 180))
        self.assertIsNone(policy.observe("chrome.exe", 200))
        self.assertIsNone(policy.observe("Weixin.exe", 215))
        # Leaving WeChat continuously for >= 90s re-arms fixed 4.0s cooldown (never inflates to 8s)
        self.assertIsNone(policy.observe("Codex.exe", 230))
        rearmed = policy.observe("Weixin.exe", 325)
        self.assertIsNotNone(rearmed)
        self.assertEqual(rearmed.seconds, 4.0)

        # Choosing "allowed_work_chat" grants 15m cross-window browsing pass (e.g. 2.5m web lookup -> no overlay)
        policy.resolve("allowed_work_chat", 330)
        self.assertIsNone(policy.observe("chrome.exe", 340))
        self.assertIsNone(policy.observe("Weixin.exe", 490))  # 150s web verification > 90s, still no overlay!
        self.assertIsNone(policy.observe("Obsidian.exe", 510))
        self.assertIsNone(policy.observe("Weixin.exe", 690))  # another 180s doc verification, still no overlay!
        # Leaving WeChat continuously for >= 5m (300s) auto-closes the work-chat pass early
        self.assertIsNone(policy.observe("T3 Code.exe", 700))
        after_work_done = policy.observe("Weixin.exe", 1005)
        self.assertIsNotNone(after_work_done)
        self.assertEqual(after_work_done.seconds, 4.0)

    def test_obsidian_reading_session_and_focused_work_tier(self):
        import analyzer

        dataset = {
            "buckets": {
                "aw-watcher-window_test": {
                    "hostname": "test",
                    "events": [
                        {
                            "timestamp": "2026-12-09T07:48:33+00:00",
                            "duration": 337.0,
                            "data": {
                                "app": "Obsidian.exe",
                                "title": "Building effective AI agents - knowledge-vault - Obsidian 1.15.1",
                            },
                        },
                        {
                            "timestamp": "2026-12-09T07:54:26+00:00",
                            "duration": 175.0,
                            "data": {
                                "app": "Obsidian.exe",
                                "title": "Building effective AI agents - knowledge-vault - Obsidian 1.15.1",
                            },
                        },
                    ],
                },
                "aw-watcher-afk_test": {
                    "hostname": "test",
                    "events": [
                        {
                            "timestamp": "2026-12-09T07:45:00+00:00",
                            "duration": 900.0,
                            "data": {"status": "not-afk"},
                        }
                    ],
                },
            }
        }
        report = analyzer.Analyzer(dataset).day("2026-12-09")
        self.assertGreater(report["kpis"]["focused_work_minutes"], 8.0)
        self.assertEqual(report["kpis"]["focused_work_blocks"], 2)
        kinds = [seg["kind"] for seg in report["timeline"]["segments"]]
        self.assertEqual(kinds, ["focused_work", "focused_work"])
        sessions = report["ai_sessions"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0]["category"], "work")
        self.assertEqual(sessions[0]["host"], "Obsidian")
        self.assertEqual(sessions[0]["task"], "knowledge-vault / Building effective AI agents")

    def test_web_watcher_domain_fusion_privacy_and_navigation_merge(self):
        import analyzer

        private_ip = ".".join(("192", "168", "10", "42"))
        secret_query = "oa_code=NEVER_STORE_QUERY_8848"
        dataset = {
            "buckets": {
                "aw-watcher-window_workbox": {
                    "hostname": "workbox",
                    "type": "currentwindow",
                    "events": [
                        # 1) Coding agent prompt -> switch to localhost & intranet dev pages (no escape!)
                        {"timestamp": "2026-12-09T09:00:00+00:00", "duration": 25.0,
                         "data": {"app": "T3 Code.exe", "title": "gateway / Refactor auth"}},
                        {"timestamp": "2026-12-09T09:00:25+00:00", "duration": 45.0,
                         "data": {"app": "chrome.exe", "title": "Local Preview - Google Chrome"}},
                        {"timestamp": "2026-12-09T09:01:10+00:00", "duration": 50.0,
                         "data": {"app": "msedge.exe", "title": "Gateway Console - Microsoft Edge"}},
                        # 2) Same-domain multi-page doc reading + transient newtab + MV3 0s pulse -> 1 focused block
                        {"timestamp": "2026-12-09T09:02:00+00:00", "duration": 18.0,
                         "data": {"app": "chrome.exe", "title": "Built-in Types - Google Chrome"}},
                        {"timestamp": "2026-12-09T09:02:18+00:00", "duration": 2.0,
                         "data": {"app": "chrome.exe", "title": "新标签页 - Google Chrome"}},
                        {"timestamp": "2026-12-09T09:02:20+00:00", "duration": 160.0,
                         "data": {"app": "chrome.exe", "title": "asyncio — Asynchronous I/O - Google Chrome"}},
                        # 3) Web AI conversation title upgrade on same URL -> merged into specific title
                        {"timestamp": "2026-12-09T09:05:00+00:00", "duration": 70.0,
                         "data": {"app": "chrome.exe", "title": "Google Gemini - Google Chrome"}},
                        {"timestamp": "2026-12-09T09:06:10+00:00", "duration": 55.0,
                         "data": {"app": "chrome.exe", "title": "State Machine Review - Google Gemini - Google Chrome"}},
                        # 4) Transient Ctrl+T -> Bilibili distraction (2 videos clicked) -> 1 distraction open from Web AI
                        {"timestamp": "2026-12-09T09:07:05+00:00", "duration": 1.5,
                         "data": {"app": "chrome.exe", "title": "New Tab - Google Chrome"}},
                        {"timestamp": "2026-12-09T09:07:06.500000+00:00", "duration": 22.0,
                         "data": {"app": "chrome.exe", "title": "Game Trailer 1 - 哔哩哔哩 - Google Chrome"}},
                        {"timestamp": "2026-12-09T09:07:28.500000+00:00", "duration": 18.0,
                         "data": {"app": "chrome.exe", "title": "Game Trailer 2 - 哔哩哔哩 - Google Chrome"}},
                    ],
                },
                # Uses `_unknown` hostname quirk common in aw-watcher-web to verify orphan host fusion
                "aw-watcher-web-chrome_unknown": {
                    "hostname": "unknown",
                    "type": "web.tab.current",
                    "client": "aw-watcher-web",
                    "events": [
                        {"timestamp": "2026-12-09T09:00:25+00:00", "duration": 45.0,
                         "data": {"url": f"http://127.0.0.1:5173/preview?{secret_query}#frag", "title": "Local Preview"}},
                        {"timestamp": "2026-12-09T09:01:10+00:00", "duration": 50.0,
                         "data": {"url": f"http://{private_ip}:8080/console?{secret_query}", "title": "Gateway Console"}},
                        {"timestamp": "2026-12-09T09:02:00+00:00", "duration": 18.0,
                         "data": {"url": "https://docs.python.org/3/library/stdtypes.html", "title": "Built-in Types"}},
                        {"timestamp": "2026-12-09T09:02:18+00:00", "duration": 2.0,
                         "data": {"url": "chrome://newtab/", "title": "新标签页"}},
                        # MV3 fresh tab activation with duration=0 extended across matching foreground window
                        {"timestamp": "2026-12-09T09:02:20+00:00", "duration": 0.0,
                         "data": {"url": "https://docs.python.org/3/library/asyncio.html",
                                  "title": "asyncio — Asynchronous I/O"}},
                        {"timestamp": "2026-12-09T09:05:00+00:00", "duration": 70.0,
                         "data": {"url": "https://gemini.google.com/app/99887766", "title": "Google Gemini"}},
                        {"timestamp": "2026-12-09T09:06:10+00:00", "duration": 55.0,
                         "data": {"url": "https://gemini.google.com/app/99887766",
                                  "title": "State Machine Review - Google Gemini"}},
                        {"timestamp": "2026-12-09T09:07:05+00:00", "duration": 1.5,
                         "data": {"url": "chrome://newtab/", "title": "New Tab"}},
                        {"timestamp": "2026-12-09T09:07:06.500000+00:00", "duration": 22.0,
                         "data": {"url": "https://www.bilibili.com/video/BV1first", "title": "Game Trailer 1"}},
                        {"timestamp": "2026-12-09T09:07:28.500000+00:00", "duration": 18.0,
                         "data": {"url": "https://www.bilibili.com/video/BV1second", "title": "Game Trailer 2"}},
                    ],
                },
                "aw-watcher-agent_workbox": {
                    "hostname": "workbox",
                    "events": [
                        {"timestamp": "2026-12-09T09:00:20+00:00", "duration": 0.0,
                         "data": {"agent": "T3 Code", "event": "UserPromptSubmit", "session_id": "s1", "project": "gateway"}},
                    ],
                },
                "aw-watcher-afk_workbox": {
                    "hostname": "workbox",
                    "events": [
                        {"timestamp": "2026-12-09T09:00:00+00:00", "duration": 600.0, "data": {"status": "not-afk"}},
                    ],
                },
            }
        }
        engine = analyzer.Analyzer(dataset)
        self.assertTrue(engine.web_watcher)
        report = engine.day("2026-12-09")
        serialized = json.dumps(report, ensure_ascii=False)

        # Zero leakage of URL query tokens, fragments or raw RFC1918 private IPs
        self.assertNotIn("NEVER_STORE_QUERY_8848", serialized)
        self.assertNotIn("#frag", serialized)
        self.assertNotIn(private_ip, serialized)

        # Localhost & intranet debugging after Agent prompt is NOT flagged as an escape
        self.assertEqual(report["kpis"]["escape_rate_60s"], 0.0)

        # Two docs.python.org pages (09:02:00..09:05:00 across a 2s Ctrl+T) + Gemini (125s) form focused_work
        focused = [seg for seg in report["timeline"]["segments"] if seg["kind"] == "focused_work"]
        self.assertEqual(len(focused), 2)
        self.assertEqual(focused[0]["title"], "docs.python.org / asyncio — Asynchronous I/O")
        self.assertAlmostEqual(focused[0]["duration_seconds"], 180.0, places=1)
        self.assertEqual(focused[1]["title"], "Gemini / State Machine Review")
        self.assertAlmostEqual(focused[1]["duration_seconds"], 125.0, places=1)

        # Intra-Bilibili video clicks merge into 1 distraction glance attributed to Chrome (Web AI) -> Bilibili
        self.assertEqual(report["kpis"]["distraction_opens"], 1)
        self.assertEqual(report["sankey"]["links"][0]["target"], "dst:Bilibili")
        self.assertEqual(report["sankey"]["links"][0]["source"], "src:Chrome (Web AI)")

        sessions = {(s["host"], s["task"]): s for s in report["ai_sessions"]}
        self.assertIn(("Chrome", "docs.python.org / asyncio — Asynchronous I/O"), sessions)
        self.assertIn(("Chrome", "localhost:5173 / Local Preview"), sessions)
        self.assertIn(("Edge", "intranet:8080 / Gateway Console"), sessions)
        self.assertIn(("Chrome (Web AI)", "Gemini / State Machine Review"), sessions)

    def test_task_flow_cross_page_return_and_boundaries(self):
        import analyzer

        day = '2026-12-09'
        start = analyzer.day_bounds(analyzer.parse_date(day))[0] + 3600
        task = 'gateway-core / Check report'

        def analyze(steps, *, pause=False, meeting=False, reviews=(), duplicate=False):
            windows = []
            at = start
            for app, title, seconds in steps:
                windows.append(dict(timestamp=at, duration=seconds, data=dict(app=app, title=title)))
                at += seconds
            events = [dict(timestamp=start + 495, duration=0, data=dict(agent='T3 Code', event='UserPromptSubmit')),
                      dict(timestamp=start + 499, duration=0, data=dict(agent='T3 Code', event='Stop', thread_key='main'))]
            buckets = {'aw-watcher-window_box': {'events': windows}, 'aw-watcher-agent_box': {'events': events}}
            if pause:
                buckets['aw-watcher-afk_box'] = {'events': [dict(timestamp=start + 520, duration=2, data={'status': 'afk'})]}
            annotations = [dict(id='meeting', date=day, note='meeting', start=start+520, end=start+522)] if meeting else []
            keys = {'main', 'other'} if duplicate else {'main'}
            return analyzer.Analyzer(dict(buckets=buckets, annotations=annotations, task_reviews=reviews,
                                          thread_index={analyzer.fingerprint(steps[0][1].casefold()): keys})).day(day)

        anchor = ('T3 Code', task, 500)
        browser = ('chrome.exe', 'gateway-core Actions - Google Chrome', 120)
        editor = ('Code', 'gateway-core / Checks', 90)
        steps = [anchor, browser, editor, anchor, browser, anchor]
        report = analyze(steps)
        self.assertEqual(report['kpis']['task_deep_blocks'], 1)
        self.assertEqual(report['kpis']['linked_switches'], 5)
        self.assertEqual(report['task_flow']['longest']['seconds'], 1830)
        self.assertEqual(report['kpis']['task_linked_minutes'], 5.5)
        self.assertEqual(report['kpis']['unlinked_switches_per_hour'], 0)
        self.assertEqual(report['kpis']['deep_focus_blocks'], 0)
        for options in ({'pause': True}, {'meeting': True}):
            separated = analyze(steps[:4], **options)['task_flow']
            self.assertFalse(any(row['start'] < start + 521 < row['end'] for row in separated['routes']))
            self.assertLess(separated['longest']['seconds'], 1200)
        self.assertEqual(analyze(steps, duplicate=True)['kpis']['linked_switches'], 0)
        for trip in ([anchor, browser, ('T3 Code', 'other / test', 45)], [anchor, ('Chrome', task, 901), anchor]):
            self.assertFalse(any(row['kind'] == 'return' for row in analyze(trip)['task_flow']['routes']))
        chinese = 'gateway-core / 核对生产数据报表'
        same = analyze([('T3 Code', chinese, 500), ('Chrome', '生产数据报表 - Google Chrome', 240),
                        ('T3 Code', chinese, 500)])
        self.assertEqual(same['kpis']['task_deep_blocks'], 1)
        for app, title, expected in [('Chrome', 'ChatGPT', 'possible'), ('Chrome', 'News', 'possible'),
                                     ('Code', 'different / Topic', 'different'), ('WeChat', 'chat', 'interrupted')]:
            trip = [anchor, (app, title, 250), anchor]
            original = analyze(trip)
            route = original['task_flow']['routes'][0]
            self.assertEqual(route['status'], expected)
            self.assertEqual(original['kpis']['task_deep_blocks'], 0)
            self.assertEqual(original['kpis']['task_distraction_rate_60s'], 100 if app == 'WeChat' else 0)
            fixed = analyze(trip, reviews=[dict(id=route['id'], date=day, decision='same')])
            self.assertEqual(fixed['kpis']['task_deep_blocks'], 1)
            self.assertEqual(fixed['kpis']['task_distraction_rate_60s'], 0)
            self.assertEqual(fixed['kpis']['raw_switches'], 2)

    def test_review_groups_work_and_separates_missing_titles(self):
        import analyzer

        date = '2026-12-09'
        start = analyzer.day_bounds(analyzer.parse_date(date))[0] + 3600
        sequence = [('Code', 'demo-repo / NI-21071 复核', 80), ('Viewer', 'NI-21071 明细', 30),
                    ('Code', 'demo-repo / NI-21071 复核', 50), ('WeChat', '微信', 8),
                    ('ChatGPT', 'ChatGPT', 180), ('WeChat', '微信', 10),
                    ('Code', 'demo-repo / NI-21071 复核', 60), ('WeChat', '微信', 25)]
        events = []
        at = start
        for app, title, seconds in sequence:
            events.append(dict(timestamp=at, duration=seconds, data=dict(app=app, title=title)))
            at += seconds
        dataset = dict(buckets={'aw-watcher-window_box': {'events': events}})
        report = analyzer.Analyzer(dataset).day(date)
        review = report['review']
        self.assertEqual(len(review['topics']), 1)
        self.assertEqual(review['topics'][0]['seconds'], 220)
        self.assertEqual(review['topics'][0]['longest'], 160)
        self.assertEqual(review['unnamed_seconds'], 180)
        self.assertEqual(review['frequent']['hits'], 3)
        self.assertEqual(review['frequent']['brief'], 2)
        self.assertEqual(review['frequent']['topic'], review['topics'][0]['name'])
        dataset['guard_events'] = [dict(timestamp=start + 164, event='allowed', detail='allowed_work_chat')]
        self.assertIsNone(analyzer.Analyzer(dataset).day(date)['review']['frequent'])
        dataset['annotations'] = [dict(id='offline', date=date, start=start, end=start+160, note='meeting')]
        self.assertEqual(analyzer.Analyzer(dataset).day(date)['review']['named_seconds'], 60)
        blank = analyzer.Analyzer({}).day(date)
        self.assertIsNone(blank['kpis']['interruptions_per_hour'])
        self.assertEqual(blank['review']['topics'], [])

    def test_review_pairs_waits_and_compares_only_earlier_active_days(self):
        import analyzer

        def agent(at, event, session):
            return (at, at, dict(agent='T3 Code', thread_key='thread', event=event, session_id=session))

        events = [agent(10, 'UserPromptSubmit', 'a'), agent(15, 'Stop', 'a'),
                  agent(30, 'UserPromptSubmit', 'b'), agent(40, 'PermissionRequest', 'request'),
                  agent(70, 'Stop', 'b'), agent(100, 'UserPromptSubmit', 'c'), agent(190, 'Stop', 'c'),
                  agent(200, 'UserPromptSubmit', 'd'), agent(220, 'Stop', 'd'),
                  agent(230, 'UserPromptSubmit', 'e')]
        windows = [analyzer.Window(0, 300, 'Code', 'test', 'test', True, False, None)]
        waits = analyzer.measured_waits(events, {10, 30, 100, 200, 230}, [16, 45, 170, 204, 235], [], 300, windows)
        self.assertEqual(waits, [False, False, False, True])
        windows[0].start = 180
        self.assertEqual(analyzer.measured_waits(events, {10, 30, 100, 200}, [204], [], 300, windows), [True])
        self.assertEqual(analyzer.measured_waits(events, {200}, [204], [(210, 215)], 300, windows), [])
        history = {f'2026-12-{day:02}': dict(kpis=dict(active_minutes=minutes, interruptions_per_hour=rate))
                   for day, minutes, rate in [(1, 60, 500), (2, 40, 8), (3, 10, 500), (4, 60, 2),
                                              (8, 100, 4), (9, 60, 100), (10, 200, 200)]}
        self.assertEqual(analyzer.review_baseline('2026-12-09', history), {'days': 3, 'rate': 4})
        self.assertIsNone(analyzer.review_baseline('2026-12-04', history)['rate'])

    def test_overnight_idle_event_clipped_at_query_boundary(self):
        import analyzer
        from io import BytesIO
        from unittest.mock import patch
        from urllib.parse import parse_qs, urlsplit

        day = '2026-12-14'
        start, end = analyzer.day_bounds(analyzer.parse_date(day))
        idle_start = start - 97000

        def response(url, timeout):
            query = parse_qs(urlsplit(url).query)
            if not query:
                data = {'aw-watcher-afk_box': {}, 'aw-watcher-window_box': {}}
            elif 'window' in url:
                data = [dict(timestamp=start, duration=28860, data=dict(app='Code', title='Review'))]
            elif 'limit' in query:
                data = [dict(timestamp=idle_start, duration=start-idle_start, data=dict(status='afk'))]
            else:
                self.assertLess(analyzer.timestamp(query['start'][0]), idle_start)
                data = [dict(timestamp=idle_start, duration=start-idle_start+28800, data=dict(status='afk'))]
            return BytesIO(json.dumps(data).encode())

        with patch('analyzer.urlopen', response):
            buckets = analyzer.read_api('http://127.0.0.1:5600', start, end)
        report = analyzer.Analyzer(dict(buckets=buckets)).day(day)
        self.assertEqual(report['kpis']['active_minutes'], 1)
        self.assertEqual(report['task_flow']['longest']['seconds'], 60)

    def test_generic_task_paths_tabs_work_chat_and_conflicts(self):
        import analyzer

        day = '2026-12-09'
        start = analyzer.day_bounds(analyzer.parse_date(day))[0] + 3600

        def analyze(steps, *, guard=False, web=()):
            events = [dict(timestamp=start + index * 320, duration=320, data=dict(app=app, title=title))
                      for index, (app, title) in enumerate(steps)]
            tabs = [dict(timestamp=start + index * 320, duration=320,
                         data=dict(url=f'https://inbox.example.org/{path}?private=secret', title=steps[index][1]))
                    for index, path in enumerate(web)]
            buckets = {'aw-watcher-window_box': {'events': events}, 'aw-watcher-web-chrome_box': {'events': tabs}}
            guards = [dict(timestamp=start + 4, event='allowed', detail='allowed_work_chat')] if guard else []
            return analyzer.Analyzer(dict(buckets=buckets, guard_events=guards)).day(day)

        steps = [('NewApp.exe', '工单 NI-20266'), ('UnlistedViewer', 'NI-20266 复核'),
                 ('UnknownEditor', 'NI-20266 修订'), ('AnotherApp', 'NI-20266 提交')]
        report = analyze(steps)
        chain = report['task_flow']['routes'][0]
        self.assertEqual((chain['kind'], chain['status']), ('chain', 'same'))
        self.assertEqual(report['task_flow']['longest']['seconds'], 1280)
        self.assertEqual(report['kpis']['task_deep_blocks'], 1)
        self.assertEqual(report['kpis']['linked_switches'], 3)
        self.assertEqual(analyze(steps[:2] + [steps[0]])['task_flow']['routes'][0]['status'], 'same')
        for middle, expected in [(('NewApp.exe', 'NI-20267'), 'different'), (('Other', '帮助'), 'unknown'),
                                 (('WeChat', 'NI-20266'), 'interrupted')]:
            row = analyze([steps[0], middle, steps[0]])['task_flow']['routes'][0]
            self.assertEqual((row['kind'], row['status']), ('return', expected))
        same_file = analyze([('Excel', '库存核对表.xlsx - Excel'), ('Other', '预览 库存核对表.xlsx')])
        self.assertEqual(same_file['kpis']['linked_switches'], 1)
        browser = [('Chrome', 'NI-20266 详情'), ('Chrome', 'NI-20266 进度'), ('Chrome', 'NI-20266 详情')]
        report = analyze(browser, web=('detail', 'flow', 'detail'))
        self.assertEqual(report['kpis']['raw_switches'], 0)
        self.assertEqual(report['task_flow']['routes'][0]['kind'], 'return')
        self.assertEqual(report['task_flow']['routes'][0]['status'], 'same')
        self.assertNotIn('secret', json.dumps(report))
        same_title = [('Chrome', 'Order status information portal')] * 3
        uncertain = analyze(same_title, web=('first', 'second', 'first'))
        self.assertEqual(uncertain['task_flow']['routes'][0]['status'], 'possible')
        conflict = analyze(same_title, web=('orders/12345', 'orders/12346', 'orders/12345'))
        self.assertEqual(conflict['task_flow']['routes'][0]['status'], 'different')
        self.assertNotIn('orders/12345', json.dumps(conflict))
        nested = analyze([('Extra', 'Other'), *steps[:2], steps[0], ('Extra', 'Other')])
        self.assertEqual(nested['kpis']['linked_switches'], 2)
        self.assertEqual(sum(len(row['pages']) for row in nested['task_flow']['routes']), 4)
        chat = [('WeChat', 'NI-20266'), steps[1], ('WeChat', 'NI-20266')]
        self.assertEqual(analyze(chat, guard=True)['kpis']['task_interruptions'], 1)
        self.assertEqual(analyze(chat, guard=True)['task_flow']['routes'][0]['status'], 'interrupted')
        self.assertEqual(analyze(chat[:2], guard=True)['kpis']['linked_switches'], 1)
        self.assertEqual(analyze(chat[:2])['kpis']['linked_switches'], 0)

    def test_t3_probe_cowork_cluster_soft_grace_and_idle_nudge(self):
        from contextlib import closing
        import sqlite3
        import analyzer
        import wechat_guard

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "statev2.sqlite"
            with closing(sqlite3.connect(db_path)) as conn, conn:
                conn.executescript("""
                    CREATE TABLE projection_projects (
                        project_id TEXT, title TEXT, workspace_root TEXT
                    );
                    CREATE TABLE orchestration_v2_projection_threads (
                        thread_id TEXT, project_id TEXT, title TEXT
                    );
                    CREATE TABLE orchestration_v2_projection_runs (
                        run_id TEXT, thread_id TEXT, provider TEXT, status TEXT,
                        requested_at TEXT, completed_at TEXT
                    );
                    CREATE TABLE orchestration_v2_projection_runtime_requests (
                        runtime_request_id TEXT, thread_id TEXT, kind TEXT, status TEXT,
                        created_at TEXT, resolved_at TEXT
                    );
                """)
                conn.execute(
                    "INSERT INTO projection_projects VALUES ('p1', 'Gateway', '/secret/user/path/gateway-core')"
                )
                conn.execute(
                    "INSERT INTO orchestration_v2_projection_threads VALUES ('t1', 'p1', 'Private Thread Title')"
                )
                conn.execute(
                    "INSERT INTO orchestration_v2_projection_runs VALUES "
                    "('r1', 't1', 'antigravity_private_account_123', 'completed', "
                    "'2026-12-09T10:00:05Z', '2026-12-09T10:02:00Z')"
                )
                conn.execute(
                    "INSERT INTO orchestration_v2_projection_runtime_requests VALUES "
                    "('req1', 't1', 'user_input', 'pending', '2026-12-09T10:03:00Z', NULL)"
                )

            day_start, day_end = analyzer.day_bounds(analyzer.parse_date("2026-12-09"))
            thread_index = {}
            t3_events = analyzer.read_t3_lifecycle(day_start, day_end, db_path=db_path, thread_index=thread_index)
            title_key = analyzer.fingerprint('gateway-core / private thread title')
            self.assertEqual(thread_index[title_key], {t3_events[0]['data']['thread_key']})
            self.assertEqual(t3_events[0]['data']['thread_key'], t3_events[1]['data']['thread_key'])
            raw_t3 = json.dumps(t3_events, ensure_ascii=False)
            self.assertNotIn("private_account_123", raw_t3)
            self.assertNotIn("/secret/user/path", raw_t3)
            self.assertNotIn("Private Thread Title", raw_t3)
            self.assertEqual(len(t3_events), 3)

            # Verify AgentIdleMonitor detects completed/blocked T3 runs while lingering in WeChat
            monitor = wechat_guard.AgentIdleMonitor(t3_db_path=db_path)
            done_epoch = analyzer.timestamp("2026-12-09T10:02:00+00:00")
            nudge = monitor.poll_ready_event(distraction_entered_epoch=done_epoch - 5, now_epoch=done_epoch + 20)
            self.assertIsNotNone(nudge)
            self.assertEqual(nudge["project"], "gateway-core")
            self.assertEqual(nudge["host"], "T3 Code")

            # Verify Focus Lock forces hard_locked Friction decision
            lock_state = wechat_guard.write_focus_lock(25, data_dir=tmp_path, now_epoch=1000.0)
            self.assertTrue(lock_state["active"])
            policy = wechat_guard.FrictionPolicy()
            policy.observe("T3 Code.exe", 0)
            locked_decision = policy.observe("Weixin.exe", 5, lock_remaining=lock_state["remaining_seconds"])
            self.assertTrue(locked_decision.hard_locked)

            # Verify Soft-Grace Deep Focus (11m reading + 6s translate + 3s Esc WeChat + 10m reading -> >=20m deep_focus)
            # AND Transactional Co-work Cluster (8 rapid hops between T3 Code & auxiliary OTP portal -> co_work, not thrashing)
            win_events = [
                {"timestamp": "2026-12-09T10:00:00+00:00", "duration": 660.0,
                 "data": {"app": "Obsidian.exe", "title": "Agent Design - vault - Obsidian 1.15.1"}},
                {"timestamp": "2026-12-09T10:11:00+00:00", "duration": 6.0,
                 "data": {"app": "FleurDict.exe", "title": "FleurDict Lookup"}},
                {"timestamp": "2026-12-09T10:11:06+00:00", "duration": 600.0,
                 "data": {"app": "Obsidian.exe", "title": "Agent Design - vault - Obsidian 1.15.1"}},
                {"timestamp": "2026-12-09T10:21:06+00:00", "duration": 3.0,
                 "data": {"app": "Weixin.exe", "title": "微信"}},
                {"timestamp": "2026-12-09T10:21:09+00:00", "duration": 180.0,
                 "data": {"app": "Obsidian.exe", "title": "Agent Design - vault - Obsidian 1.15.1"}},
            ]
            cursor_ts = analyzer.timestamp("2026-12-09T10:25:00+00:00")
            for hop in range(8):
                is_t3 = hop % 2 == 0
                win_events.append({
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(cursor_ts)),
                    "duration": 8.0,
                    "data": {
                        "app": "T3 Code.exe" if is_t3 else "Clash-Verge.exe",
                        "title": "gateway-core / Setup proxy" if is_t3 else "Clash Verge",
                    },
                })
                cursor_ts += 8.0
            win_events.append({
                "timestamp": "2026-12-09T10:27:00+00:00", "duration": 45.0,
                "data": {"app": "CustomTool.exe", "title": "Unclassified Utility"},
            })

            dataset = {
                "buckets": {
                    "aw-watcher-window_box": {"hostname": "box", "events": win_events},
                    "aw-watcher-agent_box": {"hostname": "box", "events": t3_events},
                    "aw-watcher-afk_box": {
                        "hostname": "box",
                        "events": [{"timestamp": "2026-12-09T10:00:00+00:00", "duration": 2400.0,
                                    "data": {"status": "not-afk"}}],
                    },
                },
                "t3_probe": True,
            }
            report = analyzer.Analyzer(dataset).day("2026-12-09")
            self.assertEqual(report["kpis"]["deep_focus_blocks"], 1)
            self.assertGreaterEqual(report["kpis"]["deep_focus_minutes"], 24.0)
            self.assertGreater(report["kpis"]["co_work_minutes"], 0.8)
            seg_kinds = {seg["kind"] for seg in report["timeline"]["segments"]}
            self.assertIn("deep_focus", seg_kinds)
            self.assertIn("co_work", seg_kinds)
            self.assertNotIn("thrashing_burst", seg_kinds)
            unclassified_targets = {item["target"] for item in report["unclassified_items"]}
            self.assertIn("customtool", unclassified_targets)

    def test_bundled_overview_gzip_and_live_cache_invalidation(self):
        from datetime import date, timedelta
        import gzip
        from unittest.mock import patch
        import analyzer
        import server

        # 1) Verify /api/dates?include_day=1 and gzip response compression on DashboardServer
        demo_dash = server.Dashboard(demo=True)
        self.addCleanup(demo_dash.book.db.close)
        httpd = server.DashboardServer(("127.0.0.1", 0), demo_dash)
        thread = Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            port = httpd.server_port
            req = Request(
                f"http://127.0.0.1:{port}/api/dates?include_day=1",
                headers={"Accept-Encoding": "gzip, deflate"},
            )
            with urlopen(req, timeout=5) as resp:
                self.assertEqual(resp.headers.get("Content-Encoding"), "gzip")
                payload = json.loads(gzip.decompress(resp.read()).decode("utf-8"))
            self.assertIn("day_report", payload)
            self.assertEqual(payload["day_report"]["date"], payload["selected_date"])
            self.assertEqual(len(payload["days"]), 7)
            self.assertGreaterEqual(len(payload["heatmap_days"]), 365)
            self.assertEqual(analyzer.parse_date(payload["heatmap_days"][0]["date"]).weekday(), 0)
            self.assertEqual(payload["heatmap_days"][-1]["date"], payload["days"][-1]["date"])

            html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("metrics-drawer", html)
            self.assertNotIn("查看评分和详细指标", html)
            self.assertIn('class="card heatmap-card"', html)
            self.assertIn('class="card spectrum-card"', html)
            self.assertIn('class="card task-flow"', html)
        finally:
            httpd.shutdown()
            httpd.server_close()

        # 2) Verify live Dashboard caches historical days across refreshes and invalidates on mutations
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            today_dt = date.today()
            today_iso = today_dt.isoformat()
            yesterday_iso = (today_dt - timedelta(days=1)).isoformat()
            t_start = analyzer.day_bounds(today_dt)[0] + 3600
            y_start = analyzer.day_bounds(today_dt - timedelta(days=1))[0] + 3600
            calls = []

            def fake_load(start, end, aw_url=None, data_dir=None, extra_state_dir=None):
                calls.append((start, end))
                win_events = []
                if start <= y_start < end:
                    win_events.append({
                        "timestamp": y_start,
                        "duration": 1500.0,
                        "data": {"app": "Code.exe", "title": "repo / Yesterday deep focus"},
                    })
                if start <= t_start < end:
                    win_events.append({
                        "timestamp": t_start,
                        "duration": 600.0,
                        "data": {"app": "CustomApp.exe", "title": "Today custom utility"},
                    })
                return {
                    "buckets": {"aw-watcher-window_box": {"hostname": "box", "events": win_events}},
                    "guard_events": [],
                    "thread_index": {},
                    "task_reviews": analyzer.read_annotations(tmp_dir / "task_reviews.json"),
                    "annotations": analyzer.read_annotations(tmp_dir / "annotations.json"),
                    "domain_rules": analyzer.read_domain_rules(tmp_dir / "domain_rules.json"),
                    "t3_probe": True,
                    "aw_url": "http://127.0.0.1:5600",
                    "aw_healthy": True,
                }

            with patch("server.load_live_dataset", fake_load):
                live_dash = server.Dashboard(demo=False, data_dir=tmp_dir, integrate=True)
                try:
                    # Cold boot computes all 14 days once and persists historical week_cache.json
                    first = live_dash.overview(include_day=True)
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(first["day_report"]["date"], today_iso)
                    self.assertTrue((tmp_dir / "week_cache.json").is_file())

                    # Warm page refresh hits in-memory cache with zero ActivityWatch queries
                    second = live_dash.overview(include_day=True)
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(second["day_report"]["kpis"], first["day_report"]["kpis"])

                    # Manual fresh=1 refresh queries ONLY today's narrow window, reusing cached historical days!
                    refreshed = live_dash.overview(include_day=True, fresh=True)
                    self.assertEqual(len(calls), 2)
                    narrow_span_days = (calls[-1][1] - calls[-1][0]) / 86400.0
                    self.assertLessEqual(narrow_span_days, 3.5)
                    self.assertEqual(refreshed["days"][-2]["date"], yesterday_iso)
                    self.assertGreaterEqual(refreshed["days"][-2]["deep_focus_minutes"], 24.0)

                    # Adding an annotation on today invalidates today immediately without re-querying 15 days
                    live_dash.change_annotation({
                        "date": today_iso,
                        "start": t_start,
                        "end": t_start + 300.0,
                        "note": "Standup sync",
                    })
                    after_ann = live_dash.overview(include_day=True)
                    self.assertEqual(len(calls), 3)
                    self.assertEqual(len(after_ann["day_report"]["timeline"]["annotations"]), 1)

                    # Restarting Dashboard reuses persisted week_cache.json so cold restart only fetches <=3 days!
                finally:
                    if live_dash.book.text:
                        live_dash.book.text.db.close()
                    live_dash.book.db.close()

                calls.clear()
                restarted = server.Dashboard(demo=False, data_dir=tmp_dir, integrate=True)
                try:
                    warm_boot = restarted.overview(include_day=True)
                    self.assertEqual(len(calls), 1)
                    restart_span_days = (calls[0][1] - calls[0][0]) / 86400.0
                    self.assertLessEqual(restart_span_days, 3.5)
                    self.assertEqual(len(warm_boot["day_report"]["timeline"]["annotations"]), 1)
                finally:
                    if restarted.book.text:
                        restarted.book.text.db.close()
                    restarted.book.db.close()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AwAgentFocusSmokeSuite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
