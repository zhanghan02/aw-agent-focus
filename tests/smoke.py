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
                self.assertEqual(len(dates["days"]), 7)

                # Verify static assets serve cleanly without external CDN links
                for asset in ("/", "/style.css", "/app.js"):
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
                self.assertIn("timeline", day)
                self.assertIn("ai_sessions", day)
                self.assertTrue(day["timeline"]["segments"])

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

        policy = wechat_guard.FrictionPolicy(grace_seconds=90, debounce_seconds=2.5)
        self.assertIsNone(policy.observe("Codex.exe", 0))
        first = policy.observe("Weixin.exe", 5)
        self.assertIsNotNone(first)
        self.assertEqual(first.seconds, 2.5)
        policy.resolve("allowed", 8)
        # Active chat for 3 minutes + brief 15s switch to browser -> no overlay
        self.assertIsNone(policy.observe("Weixin.exe", 180))
        self.assertIsNone(policy.observe("chrome.exe", 200))
        self.assertIsNone(policy.observe("Weixin.exe", 215))
        # Leaving WeChat continuously for >= 90s re-arms the 2.5s debounce overlay
        self.assertIsNone(policy.observe("Codex.exe", 230))
        rearmed = policy.observe("Weixin.exe", 325)
        self.assertIsNotNone(rearmed)
        self.assertEqual(rearmed.seconds, 2.5)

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


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(AwAgentFocusSmokeSuite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
