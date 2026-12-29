"""Serve the local attention dashboard and its JSON API."""

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta
import gzip
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock, Thread
import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from aw_agent_focus.analyzer import (
    Analyzer, DEFAULT_AW_URL, VALID_RULE_ROLES, day_bounds, fingerprint,
    heatmap_dates_for, load_live_dataset, normalize_aw_url,
    normalize_rule_target, parse_date, read_annotations, read_domain_rules,
    state_paths, timestamp,
)
from aw_agent_focus.demo import build_demo_dataset
from aw_agent_focus.integrations.minecontext import Companion
from aw_agent_focus.tasks.task_book import Book
from aw_agent_focus.text.work import TextAnalysis
from wechat_guard import read_focus_lock, write_focus_lock


WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/index.html": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/tasks.css": ("tasks.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
}
MAX_BODY = 16_384
WEEK_CACHE_SCHEMA = 6
TODAY_CACHE_TTL = 30.0
TODAY_SWR_SECONDS = 4.0
MAX_CACHED_DAY_REPORTS = 10


def _file_stat(path):
    try:
        st = path.stat()
        return [st.st_mtime_ns, st.st_size]
    except OSError:
        return None


def _slim_report(report):
    return {
        "kpis": report["kpis"],
        "hourly": [{"oom_warning": bool(h.get("oom_warning"))} for h in report["hourly"]],
    }


_ZERO_SLIM_REPORT = _slim_report(Analyzer({}).day("2026-01-01"))


def accepts_gzip(header):
    for item in str(header or "").split(","):
        coding, _, params = item.strip().partition(";")
        if coding.strip().casefold() == "gzip":
            if any(
                p.strip().casefold().startswith("q=")
                and p.strip()[2:].strip() in {"0", "0.0", "0.00", "0.000"}
                for p in params.split(";")
                if p.strip()
            ):
                return False
            return True
    return False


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
        primary, state_dirs = state_paths(data_dir, extra_state_dir)
        self.primary_dir = primary
        self._state_dirs = state_dirs
        self.annotations_path = primary / "annotations.json"
        self.reviews_path = primary / 'task_reviews.json'
        self.rules_path = primary / "domain_rules.json"
        self.week_cache_path = primary / "week_cache.json"
        self.demo = build_demo_dataset() if demo else None
        self.lock = RLock()
        self._cache_lock = RLock()
        self._fetch_lock = RLock()
        self._mutation_seq = 0
        self._slim_cache = {}
        self._day_cache = {}
        self._live_meta = None
        self._ann_index_cache = (None, {})
        self._rev_index_cache = (None, {})
        self._spool_index_cache = {}
        self._guard_index_cache = {}
        self._book_sig_cache = (-1, "", frozenset())
        self._bg_refreshing = False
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
        if self.demo is None:
            self._load_week_cache()

    def _load_week_cache(self):
        try:
            raw = json.loads(self.week_cache_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get("schema") != WEEK_CACHE_SCHEMA:
            return
        entries = raw.get("days")
        if not isinstance(entries, dict):
            return
        with self._cache_lock:
            for d, item in entries.items():
                if not (isinstance(d, str) and isinstance(item, dict) and isinstance(item.get("sig"), str)):
                    continue
                is_zero = bool(item.get("zero"))
                rep = _ZERO_SLIM_REPORT if is_zero else item.get("report")
                if isinstance(rep, dict) and "kpis" in rep and "hourly" in rep:
                    self._slim_cache[d] = {
                        "sig": item["sig"],
                        "mem_sig": None,
                        "at": 0.0,
                        "aw_healthy": bool(item.get("aw_healthy", True)),
                        "finalized_on": str(item.get("finalized_on") or ""),
                        "zero": is_zero,
                        "report": rep,
                    }

    def _save_week_cache(self, keep_days):
        if self.demo is not None or not self.primary_dir.is_dir():
            return
        today_iso = date.today().isoformat()
        with self._cache_lock:
            days_payload = {}
            for d, entry in self._slim_cache.items():
                if d not in keep_days or d >= today_iso or not entry.get("aw_healthy"):
                    continue
                row = {
                    "sig": entry["sig"],
                    "aw_healthy": entry["aw_healthy"],
                    "finalized_on": entry["finalized_on"],
                }
                if entry.get("zero"):
                    row["zero"] = True
                else:
                    row["report"] = entry["report"]
                days_payload[d] = row
            payload = {"schema": WEEK_CACHE_SCHEMA, "days": days_payload}
        try:
            self._atomic_save(self.week_cache_path, payload)
        except OSError:
            pass

    def _day_file_index(self, path, attr):
        st = _file_stat(path)
        if st is None:
            return {}
        cached_st, cached_map = getattr(self, attr)
        if st == cached_st:
            return cached_map
        grouped = defaultdict(list)
        try:
            rows = read_annotations(path)
        except (OSError, ValueError):
            rows = []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("date"), str):
                grouped[row["date"]].append(row)
        by_day = {
            d: fingerprint(json.dumps(items, sort_keys=True, ensure_ascii=False))
            for d, items in grouped.items()
        }
        setattr(self, attr, (st, by_day))
        return by_day

    def _day_jsonl_index(self, filename, cache_dict, is_spool=False):
        merged = defaultdict(list)
        for directory in self._state_dirs:
            path = directory / filename
            st = _file_stat(path)
            if st is None:
                cache_dict.pop(str(path), None)
                continue
            cached = cache_dict.get(str(path))
            if cached and cached[0] == st:
                by_day = cached[1]
            else:
                grouped = defaultdict(list)
                try:
                    with path.open(encoding="utf-8-sig", errors="replace") as stream:
                        for line in stream:
                            try:
                                row = json.loads(line)
                            except ValueError:
                                continue
                            if not isinstance(row, dict):
                                continue
                            ev = row.get("event") if is_spool and isinstance(row.get("event"), dict) else row
                            raw_ts = ev.get("timestamp") if isinstance(ev, dict) else None
                            if raw_ts is None:
                                continue
                            try:
                                d_iso = datetime.fromtimestamp(timestamp(raw_ts)).date().isoformat()
                            except (TypeError, ValueError, OverflowError, OSError):
                                continue
                            grouped[d_iso].append(line.strip())
                except OSError:
                    grouped = {}
                by_day = {
                    d: fingerprint("\n".join(lines))
                    for d, lines in grouped.items()
                }
                cache_dict[str(path)] = (st, by_day)
            for d, h in by_day.items():
                merged[d].append(h)
        return {d: ":".join(hashes) for d, hashes in merged.items()}

    def _cache_context(self):
        ann_map = self._day_file_index(self.annotations_path, "_ann_index_cache")
        rev_map = self._day_file_index(self.reviews_path, "_rev_index_cache")
        spool_map = self._day_jsonl_index("spool.jsonl", self._spool_index_cache, is_spool=True)
        guard_map = self._day_jsonl_index("guard_events.jsonl", self._guard_index_cache, is_spool=False)
        rules_stat = _file_stat(self.rules_path)
        env_sig = [
            os.environ.get("AW_FOCUS_DISTRACTIONS", ""),
            os.environ.get("AW_FOCUS_WEB_WORK", ""),
            os.environ.get("AW_FOCUS_WEB_DISTRACTIONS", ""),
        ]
        book_rev = self.book.revision_seq if self.book else 0
        db_hash = ""
        book_days = frozenset()
        if self.book:
            cached_rev, db_hash, book_days = self._book_sig_cache
            if cached_rev != book_rev:
                with self.book.lock:
                    book_days = frozenset(r[0] for r in self.book.db.execute("SELECT day FROM days"))
                    changes = [tuple(r) for r in self.book.db.execute("SELECT seq, day, op, task FROM changes ORDER BY seq")]
                    requests = [tuple(r) for r in self.book.db.execute("SELECT id, day FROM requests ORDER BY id")]
                db_hash = fingerprint(json.dumps([changes, requests], ensure_ascii=False))
                self._book_sig_cache = (book_rev, db_hash, book_days)
        text_gen = self.book.text.model.generation if (self.book and self.book.text) else 0
        yesterday_iso = (date.today() - timedelta(days=1)).isoformat()
        mc = self.comparison.mc if self.comparison else (self.book.mc if self.book else None)
        mc_gen = (len(mc.answers), tuple(sorted(mc.stamp.items()))) if mc else ()
        base_sig = fingerprint(
            json.dumps(
                [WEEK_CACHE_SCHEMA, self.aw_url, rules_stat, env_sig, db_hash],
                ensure_ascii=False,
            )
        )

        def sigs_for(day):
            t_part = text_gen if day >= yesterday_iso else 0
            p_sig = fingerprint(
                f"{base_sig}:{t_part}:{ann_map.get(day, '')}:{rev_map.get(day, '')}:"
                f"{spool_map.get(day, '')}:{guard_map.get(day, '')}"
            )
            m_sig = (p_sig, self._mutation_seq, book_rev, mc_gen if day >= yesterday_iso else ())
            return p_sig, m_sig

        return sigs_for, book_days, mc_gen

    def _record_cache(self, day, report, analyzer, sigs_for, has_detail, *, zero_fast=False):
        today_iso = date.today().isoformat()
        now_mono = time.monotonic()
        p_sig, m_sig = sigs_for(day)
        aw_ok = bool(analyzer.aw_healthy)
        finalized = today_iso if day < today_iso else ""
        with self._cache_lock:
            self._slim_cache[day] = {
                "sig": p_sig,
                "mem_sig": m_sig,
                "at": now_mono,
                "aw_healthy": aw_ok,
                "finalized_on": finalized,
                "zero": bool(zero_fast),
                "report": _ZERO_SLIM_REPORT if zero_fast else _slim_report(report),
            }
            if has_detail and not zero_fast:
                clean_report = {k: v for k, v in report.items() if k != "focus_lock"}
                self._day_cache.pop(day, None)
                self._day_cache[day] = {
                    "mem_sig": m_sig,
                    "at": now_mono,
                    "aw_healthy": aw_ok,
                    "finalized_on": finalized,
                    "report": clean_report,
                }
                while len(self._day_cache) > MAX_CACHED_DAY_REPORTS:
                    self._day_cache.pop(next(iter(self._day_cache)))
            self._live_meta = {
                "aw_healthy": aw_ok,
                "web_watcher": analyzer.web_watcher,
                "web_buckets": list(analyzer.web_buckets),
                "t3_probe": analyzer.t3_probe,
            }
            if self.book and not zero_fast:
                c_rev, c_hash, c_days = self._book_sig_cache
                if c_rev >= 0 and day not in c_days:
                    self._book_sig_cache = (c_rev, c_hash, c_days | {day})

    def _trigger_background_refresh(self):
        if self.demo is not None:
            return
        with self._cache_lock:
            if self._bg_refreshing:
                return
            self._bg_refreshing = True

        def _worker():
            try:
                self.overview(include_day=True, fresh=True)
            except Exception:
                pass
            finally:
                with self._cache_lock:
                    self._bg_refreshing = False

        Thread(target=_worker, daemon=True).start()

    def maintain(self):
        # Maintain summaries even when the browser is closed.
        import logging
        last = None
        while True:
            try:
                today = date.today()
                yesterday = str(today - timedelta(days=1))
                self.overview(include_day=True, fresh=True)
                if last != today:
                    self.day(yesterday, fresh=True)
                    if not self.book or not self.book.text or not self.book.text.model.pending:
                        last = today
                if self.comparison:
                    other = self.comparison
                    day = str(today)
                    if day not in other.mc.days:
                        other.mc.read(day)
                        other.mc.queue.join()
                    analyzer = self.analyze([yesterday, day])
                    with other.lock:
                        other.prune_if_needed()
                        if day in other.mc.days:
                            session = other.session(day)
                            session.finish(analyzer.day(day, session), include_present=False)
                            with self._cache_lock:
                                self._mutation_seq += 1
            except Exception as exc:
                logging.warning('Task refresh unavailable (%s)', type(exc).__name__)
            time.sleep(25)

    def report(self, analyzer, day, detail=True):
        if not self.book:
            return analyzer.day(day)
        with self.lock, self.book.lock:
            self.book.prune_if_needed()
            if day < self.book.cutoff():
                result = analyzer.day(day)
                result['task_book'] = self.book.present(day)
                return result
            session = self.book.session(day)
            result = analyzer.day(day, session)
            data = session.finish(result, include_present=detail)
            if detail:
                if self.comparison:
                    with self.comparison.lock:
                        alt = self.comparison.read(day)
                        if alt and alt.get("ops"):
                            data["comparison"] = compare_seconds(data["ops"], alt["ops"], self.comparison.history())
                result['task_book'] = data
            return result

    def day(self, day, fresh=False):
        d = parse_date(day)
        if self.demo is not None:
            dates = [str(d - timedelta(days=1)), day, str(d + timedelta(days=1))]
            if self.book and day < self.book.cutoff():
                return self.report(Analyzer({}), day)
            return self.report(self.analyze(dates), day)
        today_iso = date.today().isoformat()
        yesterday_iso = (date.today() - timedelta(days=1)).isoformat()

        def _lookup_day_cache():
            now_mono = time.monotonic()
            with self._cache_lock:
                sigs_for, _, _ = self._cache_context()
                _, m_sig = sigs_for(day)
                entry = self._day_cache.get(day)
                if entry and not fresh and entry["mem_sig"] == m_sig:
                    age = now_mono - entry["at"]
                    healthy_ok = entry["aw_healthy"] or age <= 10.0
                    if healthy_ok and (
                        day < yesterday_iso
                        or (day == yesterday_iso and entry["finalized_on"] == today_iso)
                        or (day >= today_iso and age <= TODAY_CACHE_TTL)
                    ):
                        if day == today_iso and age >= TODAY_SWR_SECONDS:
                            self._trigger_background_refresh()
                        return dict(entry["report"])
            return None

        cached = _lookup_day_cache()
        if cached is not None:
            return cached
        with self._fetch_lock:
            cached = _lookup_day_cache()
            if cached is not None:
                return cached
            dates = [str(d - timedelta(days=1)), day, str(d + timedelta(days=1))]
            if self.book and day < self.book.cutoff():
                analyzer = Analyzer({}, self.mode, self.aw_url)
                analyzer.aw_healthy = True
            else:
                analyzer = self.analyze(dates)
            result = self.report(analyzer, day, detail=True)
            with self._cache_lock:
                sigs_for_after, _, _ = self._cache_context()
                self._record_cache(day, result, analyzer, sigs_for_after, has_detail=True)
            return dict(result)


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
            with self._cache_lock:
                self._mutation_seq += 1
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
            with self._cache_lock:
                self._mutation_seq += 1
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

    def overview(self, include_day=False, requested_date="", fresh=False):
        if self.demo is not None:
            summary, _ = self.week()
            if not include_day:
                return summary
            selected = requested_date or summary["selected_date"]
            rep = self.day(selected)
            rep["focus_lock"] = summary["focus_lock"]
            return dict(summary, day_report=rep)

        today_dt = date.today()
        today_iso = today_dt.isoformat()
        yesterday_iso = (today_dt - timedelta(days=1)).isoformat()
        days = [(today_dt - timedelta(days=offset)).isoformat() for offset in range(6, -1, -1)]
        prior = [(parse_date(days[0]) - timedelta(days=offset)).isoformat() for offset in range(1, 8)]
        recent_14 = set(prior + days)
        hm_days = heatmap_dates_for(today_dt)
        hm_prior = [(parse_date(hm_days[0]) - timedelta(days=offset)).isoformat() for offset in range(1, 8)]
        all_days = sorted({*hm_prior, *hm_days, *recent_14})
        cutoff = self.book.cutoff() if self.book else ""

        def _collect_slim_state():
            now_mono = time.monotonic()
            miss = []
            slims = {}
            t_age = 0.0
            with self._cache_lock:
                sigs_for, book_days, mc_gen = self._cache_context()
                for d in all_days:
                    p_sig, m_sig = sigs_for(d)
                    entry = self._slim_cache.get(d)
                    force_day = fresh and d in {requested_date or today_iso, today_iso}
                    valid = False
                    if entry and not force_day:
                        book_ok = not self.book or d < cutoff or d in book_days or bool(entry.get("zero"))
                        mem_ok = entry.get("mem_sig") in (None, m_sig)
                        if book_ok and entry["sig"] == p_sig and mem_ok:
                            if d < yesterday_iso and entry["aw_healthy"]:
                                valid = True
                            elif d == yesterday_iso and entry["aw_healthy"] and entry["finalized_on"] == today_iso:
                                valid = True
                            elif d >= today_iso and entry.get("mem_sig") == m_sig:
                                age = now_mono - entry.get("at", 0.0)
                                if age <= TODAY_CACHE_TTL and (entry["aw_healthy"] or age <= 10.0):
                                    valid = True
                                    t_age = age
                    if valid:
                        entry["mem_sig"] = m_sig
                        slims[d] = entry["report"]
                    else:
                        miss.append(d)
                if self._live_meta is None and today_iso not in miss:
                    miss.append(today_iso)
            return miss, slims, t_age, book_days

        missing, slim_reports, today_age, cur_book_days = _collect_slim_state()
        meta_analyzer = None
        if missing:
            with self._fetch_lock:
                missing, slim_reports, today_age, cur_book_days = _collect_slim_state()
                if missing:
                    bounds = [
                        str(parse_date(min(missing)) - timedelta(days=1)),
                        str(parse_date(max(missing)) + timedelta(days=1)),
                    ]
                    analyzer = self.analyze(bounds)
                    persisted_changed = False
                    for d in sorted(set(missing)):
                        want_detail = (d == today_iso) or (include_day and d == requested_date)
                        if (
                            not want_detail
                            and d not in recent_14
                            and (not self.book or d not in cur_book_days)
                            and not analyzer.has_day_activity(d)
                        ):
                            with self._cache_lock:
                                sigs_after, _, _ = self._cache_context()
                                self._record_cache(d, None, analyzer, sigs_after, has_detail=False, zero_fast=True)
                                slim_reports[d] = self._slim_cache[d]["report"]
                        else:
                            rep = self.report(analyzer, d, detail=want_detail)
                            with self._cache_lock:
                                sigs_after, _, _ = self._cache_context()
                                self._record_cache(d, rep, analyzer, sigs_after, has_detail=want_detail)
                                slim_reports[d] = self._slim_cache[d]["report"]
                        if d < today_iso and analyzer.aw_healthy:
                            persisted_changed = True
                    if persisted_changed:
                        self._save_week_cache(set(all_days))
                    meta_analyzer = analyzer
                    today_age = 0.0
        if meta_analyzer is None:
            meta_analyzer = Analyzer({}, self.mode, self.aw_url)
            with self._cache_lock:
                meta = dict(self._live_meta or {})
            meta_analyzer.aw_healthy = bool(meta.get("aw_healthy", False))
            meta_analyzer.web_watcher = bool(meta.get("web_watcher", False))
            meta_analyzer.web_buckets = list(meta.get("web_buckets") or [])
            meta_analyzer.t3_probe = bool(meta.get("t3_probe", False))

        summary = meta_analyzer.dates(slim_reports, days, heatmap_days_to_show=hm_days)
        lock_state = self.focus_lock_state()
        summary["focus_lock"] = lock_state
        if not fresh and today_age >= TODAY_SWR_SECONDS:
            self._trigger_background_refresh()
        if not include_day:
            return summary
        selected = requested_date or summary["selected_date"]
        day_fresh = fresh and selected not in missing
        day_rep = self.day(selected, fresh=day_fresh)
        day_rep["focus_lock"] = lock_state
        return dict(summary, day_report=day_rep)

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
            with self._cache_lock:
                self._mutation_seq += 1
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
        compressed = False
        if len(body) >= 1024 and accepts_gzip(self.headers.get("Accept-Encoding")):
            body = gzip.compress(body, compresslevel=1)
            compressed = True
        self.send_response(status)
        self.send_header("Content-Type", f"{media_type}; charset=utf-8")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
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
                params = parse_qs(route.query)
                include_day = params.get("include_day", [""])[0] == "1"
                fresh = params.get("fresh", [""])[0] == "1"
                requested = params.get("date", [""])[0]
                if requested:
                    parse_date(requested)
                self.json_response(
                    self.server.dashboard.overview(
                        include_day=include_day, requested_date=requested, fresh=fresh
                    )
                )
            elif route.path == "/api/day":
                params = parse_qs(route.query)
                day = params.get("date", [""])[0]
                fresh = params.get("fresh", [""])[0] == "1"
                parse_date(day)
                report = self.server.dashboard.day(day, fresh=fresh)
                report["focus_lock"] = self.server.dashboard.focus_lock_state()
                self.json_response(report)
            elif route.path.startswith('/api/tasks/') and self.server.dashboard.book:
                book = self.server.dashboard.book
                with book.lock:
                    book.prune_if_needed()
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
