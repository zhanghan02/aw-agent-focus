"""Serve the local attention dashboard and its JSON API."""

import argparse
from datetime import date, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock, Thread
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from analyzer import (
    Analyzer, DEFAULT_AW_URL, VALID_RULE_ROLES, day_bounds, load_live_dataset,
    normalize_aw_url, normalize_rule_target, parse_date, read_annotations,
    read_domain_rules, state_paths, timestamp,
)
from demo import build_demo_dataset
from minecontext import Companion
from task_book import Book
from text_work import TextAnalysis
from wechat_guard import read_focus_lock, write_focus_lock


WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/tasks.js": ("tasks.js", "text/javascript"),
    "/tasks.css": ("tasks.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_BODY = 16_384


def json_bytes(value, *, indent=None):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent).encode("utf-8")


def compare_seconds(primary, alternate, catalog=None):
    # Work on the interval intersection, not IDs. A document change can
    # divide one otherwise continuous foreground interval into two.
    a = b = 0
    total = first = second = 0
    labels = {}
    x = sorted(primary, key=lambda r: r["start"])
    y = sorted(alternate, key=lambda r: r["start"])
    while a < len(x) and b < len(y):
        p, q = x[a], y[b]
        if p["app"] == q["app"]:
            elapsed = max(0, min(p["end"],q["end"]) - max(p["start"],q["start"]))
            if elapsed and catalog is not None:
                name = catalog.get(q["task"], {}).get("name") if q["known"] and q["work"] else None
                group = labels.setdefault(p["id"], {})
                title = name or ("疑似干扰" if q["kind"] == "distraction" else "待识别")
                group[title] = group.get(title, 0) + elapsed
            total += elapsed
            first += elapsed if p["known"] and p["work"] else 0
            second += elapsed if q["known"] and q["work"] else 0
        a += int(p["end"] <= q["end"])
        b += int(q["end"] <= p["end"])
    return dict(total=round(total, 2), text=round(first, 2), mine=round(second, 2),
                labels={k: sorted(v, key=v.get, reverse=True) for k,v in labels.items()})


class Dashboard:
    def __init__(self, demo=False, aw_url=None, data_dir=None, extra_state_dir=None, integrate=True):
        self.mode = "demo" if demo else "live"
        self.aw_url = normalize_aw_url(aw_url or os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL)
        self.data_dir = data_dir
        self.extra_state_dir = extra_state_dir
        primary = state_paths(data_dir, extra_state_dir)[0]
        self.primary_dir = primary
        self.annotations_path = primary / "annotations.json"
        self.reviews_path = primary / 'task_reviews.json'
        self.rules_path = primary / "domain_rules.json"
        self.demo = build_demo_dataset() if demo else None
        self.lock = RLock()
        self.book = None
        self.comparison = None
        if integrate and demo:
            self.book = Book()
        elif integrate:
            primary.mkdir(exist_ok=True, parents=True)
            analysis = TextAnalysis(primary)
            self.book = Book(primary, text=analysis)
            if analysis.comparison:
                folder = primary / "comparison"
                initial = not (folder / "tasks.sqlite3").exists()
                self.comparison = Book(folder, Companion())
                if initial:
                    # Seed only a pre-migration ledger that actually contains visual signals.
                    previous = self.book.read(str(date.today()))
                    if previous and any("activity_context" in op.get("evidence", {}).get("roles", [])
                                        for op in previous.get("ops", [])):
                        self.book.db.backup(self.comparison.db)

    def maintain(self):
        # Maintain summaries even when the browser is closed.
        import time
        import logging
        last = None
        while True:
            try:
                today = date.today()
                yesterday = str(today - timedelta(days=1))
                analyzer = self.analyze([yesterday, str(today)])
                self.report(analyzer, str(today), False)
                if last != today:
                    self.report(analyzer, yesterday, False)
                    if not self.book.text.model.pending:
                        last = today
                if self.comparison:
                    other = self.comparison
                    day = str(today)
                    if day not in other.mc.days:
                        other.mc.read(day)
                        other.mc.queue.join()
                    with other.lock:
                        other.prune()
                        if day in other.mc.days:
                            session = other.session(day)
                            session.finish(analyzer.day(day, session))
            except Exception as exc:
                logging.warning('Task refresh unavailable (%s)', type(exc).__name__)
            time.sleep(120)

    def report(self, analyzer, day, detail=True):
        if not self.book:
            return analyzer.day(day)
        with self.lock, self.book.lock:
            self.book.prune()
            if day < self.book.cutoff():
                result = analyzer.day(day)
                result['task_book'] = self.book.present(day)
                return result
            session = self.book.session(day)
            result = analyzer.day(day, session)
            data = session.finish(result)
            if detail:
                if self.comparison:
                    with self.comparison.lock:
                        alt = self.comparison.read(day)
                        if alt and alt.get("ops"):
                            data["comparison"] = compare_seconds(data["ops"], alt["ops"], self.comparison.history())
                result['task_book'] = data
            return result

    def day(self,day):
        d=parse_date(day)
        dates=[str(d-timedelta(days=1)),day,str(d+timedelta(days=1))]
        if self.book and day < self.book.cutoff():
            return self.report(Analyzer({}),day)
        return self.report(self.analyze(dates),day)


    def _atomic_save(self, path, payload):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(json_bytes(payload, indent=2) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def focus_lock_state(self):
        if self.demo is not None:
            with self.lock:
                until = float(self.demo.get("focus_lock_until") or 0.0)
                duration = int(self.demo.get("focus_lock_minutes") or 0)
            import time as _time
            rem = max(0.0, until - _time.time())
            return {
                "active": rem > 0.5,
                "until": until if rem > 0.5 else 0.0,
                "remaining_seconds": round(rem, 1) if rem > 0.5 else 0.0,
                "duration_minutes": duration if rem > 0.5 else 0,
            }
        return read_focus_lock(self.primary_dir)

    def change_focus_lock(self, payload):
        minutes = payload.get("minutes", 0)
        if type(minutes) not in (int, float) or not (-1 <= minutes <= 240):
            raise ValueError("minutes must be between 0 and 240")
        if self.demo is not None:
            import time as _time
            with self.lock:
                if minutes <= 0:
                    self.demo["focus_lock_until"] = 0.0
                    self.demo["focus_lock_minutes"] = 0
                else:
                    clamped = max(1, int(round(minutes)))
                    self.demo["focus_lock_until"] = round(_time.time() + clamped * 60.0, 1)
                    self.demo["focus_lock_minutes"] = clamped
            return {"ok": True, "focus_lock": self.focus_lock_state()}
        with self.lock:
            state = write_focus_lock(minutes, self.primary_dir)
        return {"ok": True, "focus_lock": state}

    def change_rule(self, payload):
        kind = str(payload.get("kind") or "").strip().casefold()
        role = str(payload.get("role") or "").strip().casefold()
        target = normalize_rule_target(kind, payload.get("target"))
        if kind not in {"domain", "app"} or not target or len(target) > 120:
            raise ValueError("valid kind ('domain' or 'app') and target are required")
        if role not in (*VALID_RULE_ROLES, "reset", "unclassified"):
            raise ValueError("role must be 'work', 'aux', 'distraction', or 'reset'")
        section = "domains" if kind == "domain" else "apps"
        with self.lock:
            if self.demo is not None:
                rules = self.demo.setdefault("domain_rules", {"domains": {}, "apps": {}})
                rules = {"domains": dict(rules.get("domains") or {}), "apps": dict(rules.get("apps") or {})}
            else:
                rules = read_domain_rules(self.rules_path)
            if role in {"reset", "unclassified"}:
                rules[section].pop(target, None)
            else:
                rules[section][target] = role
            if self.demo is not None:
                self.demo["domain_rules"] = rules
            else:
                self._atomic_save(self.rules_path, rules)
        return {"ok": True, "rules": rules}

    def review_task(self, payload):
        day, key, decision = payload.get('date'), payload.get('id'), payload.get('decision')
        if not isinstance(day, str) or not isinstance(key, str) or len(key) != 24:
            raise ValueError('A date and route id are required')
        parse_date(day)
        if decision not in ('same', 'different', 'reset'):
            raise ValueError('Invalid task decision')
        with self.lock:
            report = self.analyze([day]).day(day)
            route = next((row for row in report['task_flow']['routes'] if row['id'] == key), None)
            if route is None:
                raise ValueError('该段记录已变化，请刷新后重试')
            step = payload.get('step')
            targets = {page['id'] for page in route['pages']}
            if step is not None:
                if not isinstance(step, str) or step not in targets:
                    raise ValueError('该步骤已变化，请刷新后重试')
                targets = {step}
            rows = (self.demo.get('task_reviews', []) if self.demo is not None
                    else read_annotations(self.reviews_path))
            replaced = targets if step else targets | {key}
            updated = [row for row in rows if row.get('id') not in replaced or row.get('date') != day]
            if decision != 'reset':
                updated.extend(dict(date=day, id=target, decision=decision) for target in sorted(targets))
            if self.demo is not None:
                self.demo['task_reviews'] = updated
            else:
                self._atomic_save(self.reviews_path, updated)
        return {'ok': True}

    def analyze(self, dates):
        if self.demo is not None:
            with self.lock:
                raw_rules = self.demo.get("domain_rules") or {"domains": {}, "apps": {}}
                dataset = dict(
                    self.demo,
                    annotations=list(self.demo["annotations"]),
                    domain_rules={"domains": dict(raw_rules.get("domains") or {}),
                                  "apps": dict(raw_rules.get("apps") or {})},
                )
        else:
            start, _ = day_bounds(parse_date(min(dates)))
            _, end = day_bounds(parse_date(max(dates)))
            dataset = load_live_dataset(start, end, self.aw_url, self.data_dir, self.extra_state_dir)
        return Analyzer(dataset, self.mode, self.aw_url)

    def week(self):
        days = (self.demo["dates"] if self.demo is not None else
                [(date.today() - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)])
        prior = [(parse_date(days[0]) - timedelta(days=offset)).isoformat() for offset in range(1, 8)]
        analyzer = self.analyze([str(parse_date(prior[0])-timedelta(days=1))] + prior + days)
        history = {day: {"kpis": self.report(analyzer, day, False)["kpis"]}
                   for day in prior} if self.demo is None else {}
        reports = {day: self.report(analyzer, day, False) for day in days}
        summary = analyzer.dates({**history, **reports}, days)
        summary["focus_lock"] = self.focus_lock_state()
        return summary, reports

    def change_annotation(self, payload, delete=False):
        if delete:
            identifier = payload.get("id")
            if not isinstance(identifier, str) or not identifier.strip():
                raise ValueError("id is required")
        else:
            day = payload.get("date")
            start, end = payload.get("start"), payload.get("end")
            note = payload.get("note")
            if not isinstance(day, str) or not isinstance(note, str) or not note.strip():
                raise ValueError("date and note are required")
            if type(start) not in (int, float) or type(end) not in (int, float):
                raise ValueError("start and end must be numeric epoch seconds")
            lower, upper = day_bounds(parse_date(day))
            start, end = timestamp(start), timestamp(end)
            if not lower <= start < end <= upper:
                raise ValueError("annotation must fit inside the selected date")
            annotation = dict(id=uuid4().hex, date=day, start=start, end=end, note=note.strip())
        with self.lock:
            rows = list(self.demo["annotations"]) if self.demo is not None else read_annotations(self.annotations_path)
            if delete:
                updated = [row for row in rows if not isinstance(row, dict) or row.get("id") != identifier]
            else:
                updated = [*rows, annotation]
            if self.demo is not None:
                self.demo["annotations"] = updated
            elif updated != rows:
                self._atomic_save(self.annotations_path, updated)
        return {"ok": True} if delete else {"ok": True, "annotation": annotation}


class DashboardServer(ThreadingHTTPServer):
    def __init__(self, address, dashboard):
        super().__init__(address, Handler)
        self.dashboard = dashboard
        self.configured_host = address[0].casefold()


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        pass

    def respond(self, body, media_type, status=HTTPStatus.OK):
        self.send_response(status)
        self.send_header("Content-Type", f"{media_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return

    def json_response(self, value, status=HTTPStatus.OK):
        self.respond(json_bytes(value), "application/json", status)

    def valid_host(self):
        header = self.headers.get("Host", "")
        try:
            host = urlsplit("//" + header)
            port = host.port
        except ValueError:
            return False
        local = self.connection.getsockname()[0]
        allowed = {local.casefold(), self.server.configured_host}
        if local == "127.0.0.1":
            allowed.add("localhost")
        return (host.netloc == header and "@" not in header and host.hostname in allowed
                and port in (None, self.server.server_port))

    def do_GET(self):
        if not self.valid_host():
            self.json_response({"error": "Invalid Host header"}, HTTPStatus.FORBIDDEN)
            return
        try:
            route = urlsplit(self.path)
            if route.path in STATIC_FILES:
                filename, media_type = STATIC_FILES[route.path]
                self.respond((WEB_DIR / filename).read_bytes(), media_type)
            elif route.path == "/api/dates":
                self.json_response(self.server.dashboard.week()[0])
            elif route.path == "/api/day":
                params = parse_qs(route.query)
                day = params.get("date", [""])[0]
                parse_date(day)
                report = self.server.dashboard.day(day)
                report["focus_lock"] = self.server.dashboard.focus_lock_state()
                self.json_response(report)
            elif route.path.startswith('/api/tasks/') and self.server.dashboard.book:
                book = self.server.dashboard.book
                with book.lock:
                    book.prune()
                    key = route.path.rsplit('/', 1)[-1]
                    if len(key) != 24 or not all(c in '0123456789abcdef' for c in key):
                        self.json_response({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                    else:
                        self.json_response(book.task(key))
            elif route.path == "/api/rules":
                with self.server.dashboard.lock:
                    rules = (self.server.dashboard.demo.get("domain_rules") or {"domains": {}, "apps": {}}
                             if self.server.dashboard.demo is not None
                             else read_domain_rules(self.server.dashboard.rules_path))
                self.json_response({"ok": True, "rules": rules})
            elif route.path == "/api/focus-lock":
                self.json_response({"ok": True, "focus_lock": self.server.dashboard.focus_lock_state()})
            else:
                self.json_response({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except FileNotFoundError:
            self.json_response({"error": "Not found"}, HTTPStatus.NOT_FOUND)
        except (ValueError, OverflowError):
            self.json_response({"error": "Invalid date or data"}, HTTPStatus.BAD_REQUEST)
        except OSError:
            self.json_response({"error": "The local data could not be read"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    do_HEAD = do_GET

    def do_POST(self):
        authority = self.headers.get("Host", "").casefold()
        origin = self.headers.get("Origin")
        if not self.valid_host() or (origin and origin.casefold() != f"http://{authority}"):
            self.json_response({"error": "Invalid request origin"}, HTTPStatus.FORBIDDEN)
            return
        if self.path not in ("/api/annotations", "/api/annotations/delete", "/api/rules", "/api/focus-lock", "/api/task-review", "/api/task-assignments"):
            self.json_response({"error": "Not found"}, HTTPStatus.NOT_FOUND)
            return
        if self.headers.get_content_type() != "application/json":
            self.json_response({"error": "Expected application/json"}, HTTPStatus.UNSUPPORTED_MEDIA_TYPE)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_BODY:
                self.json_response({"error": "Request body is too large"}, HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            if length <= 0:
                raise ValueError("A JSON request body is required")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/api/task-assignments" and self.server.dashboard.book:
                try:
                    self.json_response(self.server.dashboard.book.change(payload))
                except (KeyError, AttributeError, TypeError):
                    raise ValueError('无效的任务修改')
            elif self.path == "/api/rules":
                self.json_response(self.server.dashboard.change_rule(payload))
            elif self.path == '/api/task-review':
                self.json_response(self.server.dashboard.review_task(payload))
            elif self.path == "/api/focus-lock":
                self.json_response(self.server.dashboard.change_focus_lock(payload))
            else:
                self.json_response(self.server.dashboard.change_annotation(payload, self.path.endswith("/delete")))
        except (OverflowError, UnicodeError, ValueError) as error:
            message = error.msg if isinstance(error, json.JSONDecodeError) else str(error)
            self.json_response({"error": message}, HTTPStatus.BAD_REQUEST)
        except OSError:
            self.json_response({"error": "The annotation could not be saved"}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", action="store_true", help="Disable task integration")
    parser.add_argument("--demo", action="store_true", help="use fictional telemetry")
    parser.add_argument("--host", default=os.environ.get("AW_FOCUS_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=os.environ.get("AW_FOCUS_PORT") or "8765")
    parser.add_argument("--aw-url", default=os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--extra-state-dir", type=Path)
    parser.add_argument("--export-json", type=Path, help="write the week and exit")
    args = parser.parse_args()
    try:
        dashboard = Dashboard(args.demo, args.aw_url, args.data_dir, args.extra_state_dir, not args.original and not args.export_json and args.host in ("127.0.0.1","localhost"))
    except ValueError as error:
        parser.error(str(error))
    if args.export_json:
        dates, reports = dashboard.week()
        args.export_json.write_bytes(json_bytes(dict(dates=dates, days=reports), indent=2) + b"\n")
        return
    with DashboardServer((args.host, args.port), dashboard) as server:
        if dashboard.book and not args.demo:
            dashboard.book.text.start()
            Thread(target=dashboard.maintain, daemon=True).start()
        print(f"Dashboard ({dashboard.mode}) at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
