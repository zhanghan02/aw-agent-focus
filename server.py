"""Serve the local attention dashboard and its JSON API."""

import argparse
from datetime import date, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from analyzer import (
    Analyzer, DEFAULT_AW_URL, day_bounds, load_live_dataset, normalize_aw_url,
    parse_date, read_annotations, state_paths, timestamp,
)
from demo import build_demo_dataset


WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_BODY = 16_384


def json_bytes(value, *, indent=None):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=indent).encode("utf-8")


class Dashboard:
    def __init__(self, demo=False, aw_url=None, data_dir=None, extra_state_dir=None):
        self.mode = "demo" if demo else "live"
        self.aw_url = normalize_aw_url(aw_url or os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL)
        self.data_dir = data_dir
        self.extra_state_dir = extra_state_dir
        self.annotations_path = state_paths(data_dir, extra_state_dir)[0] / "annotations.json"
        self.demo = build_demo_dataset() if demo else None
        self.lock = RLock()

    def analyze(self, dates):
        if self.demo is not None:
            with self.lock:
                dataset = dict(self.demo, annotations=list(self.demo["annotations"]))
        else:
            start, _ = day_bounds(parse_date(min(dates)))
            _, end = day_bounds(parse_date(max(dates)))
            dataset = load_live_dataset(start, end, self.aw_url, self.data_dir, self.extra_state_dir)
        return Analyzer(dataset, self.mode, self.aw_url)

    def week(self):
        days = (self.demo["dates"] if self.demo is not None else
                [(date.today() - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)])
        analyzer = self.analyze(days)
        reports = {day: analyzer.day(day) for day in days}
        return analyzer.dates(reports), reports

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
                self.annotations_path.parent.mkdir(parents=True, exist_ok=True)
                temporary = None
                try:
                    with NamedTemporaryFile(dir=self.annotations_path.parent, delete=False) as stream:
                        temporary = Path(stream.name)
                        stream.write(json_bytes(updated, indent=2) + b"\n")
                        stream.flush()
                        os.fsync(stream.fileno())
                    temporary.replace(self.annotations_path)
                finally:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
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
            self.wfile.write(body)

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
                self.json_response(self.server.dashboard.analyze([day]).day(day))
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
        if self.path not in ("/api/annotations", "/api/annotations/delete"):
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
            self.json_response(self.server.dashboard.change_annotation(payload, self.path.endswith("/delete")))
        except (OverflowError, UnicodeError, ValueError) as error:
            message = error.msg if isinstance(error, json.JSONDecodeError) else str(error)
            self.json_response({"error": message}, HTTPStatus.BAD_REQUEST)
        except OSError:
            self.json_response({"error": "The annotation could not be saved"}, HTTPStatus.INTERNAL_SERVER_ERROR)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", action="store_true", help="use fictional telemetry")
    parser.add_argument("--host", default=os.environ.get("AW_FOCUS_HOST") or "127.0.0.1")
    parser.add_argument("--port", type=int, default=os.environ.get("AW_FOCUS_PORT") or "8765")
    parser.add_argument("--aw-url", default=os.environ.get("AW_BASE_URL") or DEFAULT_AW_URL)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--extra-state-dir", type=Path)
    parser.add_argument("--export-json", type=Path, help="write the week and exit")
    args = parser.parse_args()
    try:
        dashboard = Dashboard(args.demo, args.aw_url, args.data_dir, args.extra_state_dir)
    except ValueError as error:
        parser.error(str(error))
    if args.export_json:
        dates, reports = dashboard.week()
        args.export_json.write_bytes(json_bytes(dict(dates=dates, days=reports), indent=2) + b"\n")
        return
    with DashboardServer((args.host, args.port), dashboard) as server:
        print(f"Dashboard ({dashboard.mode}) at http://{args.host}:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
