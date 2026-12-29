"""Offline regressions for text-only attribution and matched-interval comparisons."""

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aw_agent_focus.analyzer import Analyzer, day_bounds
from aw_agent_focus.tasks.task_book import Book
from aw_agent_focus.text.context import clean_title, sample_store, read_samples, purge
from aw_agent_focus.text.model import classify, concepts, WORDS
from server import compare_seconds


class TextWork(unittest.TestCase):
    def setUp(self):
        self.day = date.today()
        self.start = day_bounds(self.day)[0] + 3600
        self.samples = []
        self.sent = []
        self.book = Book(
            text=SimpleNamespace(
                model=SimpleNamespace(predict=self.predict),
                samples=lambda d: self.samples,
                status=lambda d: "offline",
            )
        )
        self.addCleanup(self.book.db.close)

    def predict(self, words, day):
        self.sent.append(words)
        return 1

    def analyze(self, items, pages=()):
        data = {
            "aw-watcher-window_host": dict(
                events=[
                    dict(
                        timestamp=self.start + t,
                        duration=length,
                        data=dict(app=app, title=title),
                    )
                    for t, length, app, title in items
                ]
            )
        }
        if pages:
            data["aw-watcher-web-chrome_host"] = dict(
                events=[
                    dict(
                        timestamp=self.start + t,
                        duration=length,
                        data=dict(url=url, title=title),
                    )
                    for t, length, url, title in pages
                ]
            )
        se = self.book.session(str(self.day))
        report = Analyzer(
            dict(buckets=data, domain_rules={"domains": {"portal.example": "work"}})
        ).day(str(self.day), se)
        return se.finish(report), report

    def test_same_caption_switches_and_returns(self):
        titles = ["评审界面设计", "恢复工作看板", "评审界面设计"]
        self.samples = [
            (self.start + i * 15 + j, "chatgpt", title)
            for i, title in enumerate(titles)
            for j in range(0, 15, 3)
        ]
        data, report = self.analyze([(0, 45, "ChatGPT.exe", "ChatGPT")])
        a, b, c = data["ops"]
        self.assertEqual(a["task"], c["task"])
        self.assertNotEqual(a["task"], b["task"])
        self.assertEqual(sum(o["seconds"] for o in data["ops"]), 45)
        self.assertEqual(
            [data["catalog"][o["task"]]["name"] for o in data["ops"]], titles
        )
        self.assertEqual(len(report["timeline"]["task_segments"]), 3)
        self.assertFalse(self.sent)

    def test_long_unknown_and_wrong_source(self):
        self.samples = [
            (self.start + t, "chatgpt", "文档内容评估") for t in (30, 33, 36)
        ]
        self.samples.extend(
            (self.start + t, "another", "其他应用文档") for t in (50, 53)
        )
        data, _ = self.analyze([(0, 90, "ChatGPT.exe", "ChatGPT")])
        self.assertEqual([o["known"] for o in data["ops"]], [False, True, False])
        self.assertEqual([o["seconds"] for o in data["ops"]], [30, 9, 51])

    def test_private_and_untrusted(self):
        for name in [
            "微信会议安排",
            "密码管理",
            "abc@example.com",
            "https://site",
            "sk-test",
            "内部路径 / 隐私",
            "a" * 30,
        ]:
            self.assertFalse(clean_title(name))
            self.assertFalse(concepts(name))
        with self.assertRaises(ValueError):
            classify("http://localhost:8000/v1", "demo", "", [["private-note"]])
        with patch("http.client.HTTPConnection") as conn:
            rep = conn.return_value.getresponse.return_value
            rep.status = 200
            for invalid in ("[true]", "[10]", "[-1]", "[1,2]"):
                rep.read.return_value = (
                    '{"choices":[{"message":{"content":"' + invalid + '"}}]}'
                )
                with self.assertRaises(ValueError):
                    classify("http://localhost:8000/v1", "demo", "", [["demo"]])

    def test_no_historical_image_reuse(self):
        self.samples = [
            (self.start + t, "chatgpt", "评审界面设计") for t in range(0, 30, 3)
        ]
        self.analyze([(0, 30, "ChatGPT.exe", "ChatGPT")])
        self.samples = []
        data, _ = self.analyze([(0, 30, "ChatGPT.exe", "ChatGPT")])
        self.assertFalse(data["ops"][0]["known"])

    def test_reference_and_return(self):
        data, _ = self.analyze(
            [
                (0, 20, "chrome.exe", "one"),
                (21, 30, "ChatGPT.exe", "ChatGPT"),
                (52, 20, "chrome.exe", "two"),
            ],
            [
                (0, 20, "https://a.example/?secret=yes", "3D demo customername"),
                (52, 20, "https://b.example/abc", "Interactive visualization demo"),
            ],
        )
        self.assertEqual(len(set(o["task"] for o in data["ops"])), 1)
        self.assertEqual(data["ops"][1]["via"], "文本推断 · 资料往返")
        self.assertTrue(all(t in WORDS for words in self.sent for t in words))

    def test_portal_preserved(self):
        data, _ = self.analyze(
            [(i, 10, "chrome.exe", "page") for i in (0, 10, 20)],
            [
                (i, 10, "http://localhost/" + str(i), title)
                for i, title in [
                    (0, "预算管理-NI"),
                    (10, "流程表单-NI"),
                    (20, "预算管理-NI"),
                ]
            ],
        )
        self.assertFalse(self.sent)
        self.assertEqual(len(set(o["task"] for o in data["ops"])), 1)

    def test_one_round_trip_cannot_transfer_a_portal_page(self):
        for repeat in (False, True):
            items = [
                (0, 18, "ChatGPT.exe", "ChatGPT"),
                (19, 8, "chrome.exe", "portal"),
                (28, 18, "ChatGPT.exe", "ChatGPT"),
            ]
            pages = [(19, 8, "https://portal.example/one", "账号管理 - AppService")]
            if repeat:
                items.extend(
                    [
                        (47, 8, "chrome.exe", "portal"),
                        (56, 18, "ChatGPT.exe", "ChatGPT"),
                    ]
                )
                pages.append(
                    (47, 8, "https://portal.example/one", "账号管理 - AppService")
                )
            self.samples = [
                (self.start + t + j, "chatgpt", "订阅恢复工作")
                for t, d, a, _ in items
                if a == "ChatGPT.exe"
                for j in range(0, d, 3)
            ]
            data, _ = self.analyze(items, pages)
            a, b = data["ops"][:2]
            self.assertEqual(a["task"] == b["task"], repeat)

    def test_partial_intersection(self):
        def op(a, b, k):
            return dict(
                start=a, end=b, app="Editor", id=str(a), work=True, known=k, task="t"
            )

        result = compare_seconds(
            [op(0, 30, True), op(30, 50, False)],
            [op(10, 60, True)],
            {"t": {"name": "test"}},
        )
        self.assertEqual(
            (result["total"], result["text"], result["mine"]), (40, 20, 40)
        )
        self.assertEqual(result["labels"]["30"], ["test"])

    def test_expiry(self):
        with tempfile.TemporaryDirectory() as folder:
            db = sample_store(Path(folder))
            with db:
                for t in [self.start, self.start - 92 * 86400]:
                    db.execute(
                        "INSERT INTO samples VALUES(?,?,?)", (t, "app", "评审界面设计")
                    )
            purge(db)
            self.assertEqual(len(read_samples(db, str(self.day))), 1)
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM samples").fetchone()[0], 1
            )
            db.close()


if __name__ == "__main__":
    unittest.main()
