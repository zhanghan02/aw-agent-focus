"""Optional local companion. Never post raw window titles or chat messages."""

import http.client
import json
import os
import queue
import threading
import time
from pathlib import Path

from aw_agent_focus.analyzer import day_bounds, fingerprint, parse_date


class Companion:
    def __init__(self):
        self.path = Path(os.getenv("APPDATA", Path.home())) / "MineContextDev" / "aw-bridge.json"
        self.days = {}
        self.groups = {}
        self.words = set()
        self.answers = {}
        self.pending = set()
        self.queue = queue.Queue(maxsize=32)
        self.status = "等待本机连接"
        self.stamp = {}
        threading.Thread(target=self._work, daemon=True).start()

    def request(self, route, data=None):
        cfg = json.loads(self.path.read_text(encoding="utf8"))
        if cfg.get("version") != 1 or not 18333 <= cfg["port"] < 18433:
            raise ValueError("Invalid companion")
        conn = http.client.HTTPConnection("127.0.0.1", cfg["port"], timeout=13 if data else 3)
        try:
            conn.request(
                "POST" if data else "GET",
                "/api/aw/" + route,
                json.dumps(data) if data else None,
                {"X-AW-Token": cfg["token"], "Content-Type": "application/json"},
            )
            response = conn.getresponse()
            if response.status != 200:
                raise OSError("Companion unavailable")
            return json.loads(response.read(2_000_000))
        finally:
            conn.close()

    def _submit(self, key, payload):
        if key not in self.pending and not self.queue.full():
            self.pending.add(key)
            self.queue.put_nowait((key, payload))

    def read(self, day):
        now = time.time()
        start, end = day_bounds(parse_date(day))
        if now - self.stamp.get(day, 0) > (45 if now < end or day not in self.days else 3600):
            self._submit(day, None)
        return self.days.get(day, ())

    def choose(self, current, options):
        # The bridge validates every token again. No arbitrary text in requests.
        def item(row):
            return dict(topics=[w for w in row["topics"] if w in self.words][:8], context=row.get("context"))

        payload = dict(
            **item(current), resolve=bool(current.get("resolve")), choices=[item(opt) for opt in options]
        )
        if not payload["topics"] or not all(c["topics"] for c in payload["choices"]):
            return None
        key = fingerprint(json.dumps(payload, sort_keys=True))
        answer = self.answers.get(key)
        if not answer:
            self._submit(key, payload)
        return answer

    def _work(self):
        while True:
            key, payload = self.queue.get()
            try:
                if payload:
                    res = self.request("match", payload)
                    if res.get("via") in ("vector", "qwen", "local") and isinstance(res.get("choice"), int):
                        self.answers[key] = res
                    if len(self.answers) > 2048:
                        self.answers.pop(next(iter(self.answers)))
                else:
                    start, end = day_bounds(parse_date(key))
                    rows, groups, offset = [], [], 0
                    while offset is not None:
                        res = self.request(f"evidence?start={int(start)}&end={int(end)}&offset={offset}")
                        self.words.update(res["vocabulary"])
                        groups.extend(res.get("groups", []))
                        for group in res.get("groups", []):
                            self.words.update(group["goals"] + group["projects"])
                        for row in res["items"]:
                            self.words.update(row.get("projects", []))
                            self.words.update(row.get("goals", []))
                        rows.extend(res["items"])
                        offset = res["next"]
                    self.groups[key] = groups
                    self.days[key] = sorted(rows, key=lambda r: r["at"])
                    self.status = "MineContext 已连接"
                    for day in list(self.days):
                        if time.time() - day_bounds(parse_date(day))[1] > 89 * 86400:
                            self.days.pop(day, None)
                            self.groups.pop(day, None)
                            self.answers.clear()
            except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
                if payload:
                    pass  # Retry transient failures on the next refresh.
                else:
                    self.status = "本机规则 · MineContext 离线"
            finally:
                if not payload:
                    self.stamp[key] = time.time()
                self.pending.discard(key)
                self.queue.task_done()
