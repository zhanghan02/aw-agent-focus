"""Local display metadata for the AI row. Task accounting keeps its original event stream."""

from collections import defaultdict
from itertools import chain
import ntpath
from pathlib import Path
import re

from aw_agent_focus.analyzer import agent_round_id, fingerprint, timestamp
from aw_agent_focus.tasks.task_book import safe


FAMILIES = {
    "codex": "Codex", "claude": "Claude", "claudeagent": "Claude", "claude code": "Claude",
    "gemini": "Gemini", "gemini cli": "Gemini", "dsh": "DSH", "deepseek harness": "DSH",
    "antigravity": "Antigravity",
}
HOOK_SOURCES = {"claude": "Claude Code", "gemini": "Gemini CLI", "antigravity": "Antigravity"}


def workspace_name(path):
    """Keep only a short directory label, never a user prompt or a full path."""
    if not isinstance(path, str):
        return ""
    leaf = ntpath.basename(path.rstrip("\\/"))
    if not safe(leaf) or leaf.casefold() in ("", ".", "..", "~", Path.home().name.casefold()):
        return ""
    return leaf


def model_name(value):
    # Provider instance IDs can contain account names. Only expose a model slug.
    if not isinstance(value, str):
        return ""
    value = value.rsplit("/", 1)[-1]
    if re.fullmatch(
        r"(?:gpt|codex|claude|gemini|deepseek|o[134])(?:[-.][a-z0-9]+)*(?:\[1m\])?", value, re.I
    ) and len(value) <= 64:
        return value
    return ""


def assistant(model, provider):
    if model:
        family = model.lower().split("-")[0]
        if family in ("claude", "gemini"):
            return FAMILIES[family]
        if family in ("gpt", "codex", "o1", "o3", "o4"):
            return "Codex"
    return FAMILIES.get(str(provider).lower())


class Executions:
    """Join by run identity, never by the current default provider of a thread."""

    def __init__(self):
        self.details = {}
        self.claude_origins = {}
        self.native_turns = set()
        self.sessions = defaultdict(dict)
        self.delegations = {}

    def _read_delegations(self, db, columns, keys, lower, upper):
        """Resolve a dispatch to a specific parent run, not every run in a child thread."""
        table = "orchestration_v2_projection_subagents"
        fields = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
        if not {"thread_id", "child_thread_id", "run_id", "subagent_id"} <= fields:
            return
        dispatch = ("CASE WHEN json_valid(c.payload_json) THEN json_extract(c.payload_json,'$.delegatedTaskId') END"
                    if "payload_json" in columns else "NULL")
        ordinal = "c.ordinal" if "ordinal" in columns else "NULL"
        dispatch_time = "s.started_at" if "started_at" in fields else "NULL"
        candidates = defaultdict(set)
        for child, number, requested, ticket, started, parent in db.execute(f"""
            SELECT c.run_id, {ordinal}, {dispatch}, s.subagent_id, {dispatch_time}, p.run_id
            FROM orchestration_v2_projection_runs c
            JOIN {table} s ON s.child_thread_id = c.thread_id
            LEFT JOIN orchestration_v2_projection_runs p ON p.run_id = s.run_id AND p.thread_id = s.thread_id
            WHERE c.requested_at BETWEEN ? AND ? AND c.thread_id <> s.thread_id
        """, (lower, upper)):
            if child not in keys:
                continue
            key, at, _ = keys[child]
            if requested is not None:
                if requested != ticket:
                    continue
            else:
                # The initial dispatch has no ticket on the run. T3 writes the two
                # start stamps separately. A later manual continuation is not a child.
                if number not in (None, 1) or started is None:
                    continue
                try:
                    if abs(timestamp(started) - at) > 1:
                        continue
                except (ValueError, TypeError, OverflowError, OSError):
                    continue
            owner = keys.get(parent)
            candidates[key].add(owner[0] if owner and owner[1] <= at else None)
        for key, matches in candidates.items():
            self.delegations[key] = next(iter(matches)) if len(matches) == 1 else None

    def read_t3(self, db, tables, lower, upper):
        runs = "orchestration_v2_projection_runs"
        columns = {r[1] for r in db.execute(f"PRAGMA table_info({runs})")}
        if not columns:
            return
        provider = "provider" if "provider" in columns else "NULL"
        selected = ("CASE WHEN json_valid(payload_json) THEN json_extract(payload_json,'$.modelSelection.model') END"
                    if "payload_json" in columns else "NULL")
        keys = {}
        for run, start, end, status, source, selection in db.execute(f"""
            SELECT run_id, requested_at, completed_at, status, {provider}, {selected} FROM {runs}
            WHERE requested_at BETWEEN ? AND ?
        """, (lower, upper)):
            at = timestamp(start)
            key = agent_round_id(("T3 Code", "t3:" + fingerprint(str(run))), at)
            keys[run] = (key, at, timestamp(end) if end else None)
            model = model_name(selection)
            info = self.details[key] = {"source": "T3 Code", "assistant": assistant(model, source) or "T3 Code"}
            if model:
                info.update(model=model, model_source="提交模型")
            if status in ("failed", "cancelled", "canceled", "interrupted"):
                info["outcome"] = "失败" if status == "failed" else "中断"

        if "thread_id" in columns and "orchestration_v2_projection_subagents" in tables:
            self._read_delegations(db, columns, keys, lower, upper)

        if not all("orchestration_v2_projection_" + name in tables for name in
                   ("run_attempts", "provider_threads", "provider_turns")):
            return
        # The native turn can supply a more precise model than the requested one.
        # Retain only fingerprints for matching independent watcher records.
        for run, thread, turn, actual in db.execute("""
            SELECT a.run_id, json_extract(t.payload_json,'$.nativeThreadRef.nativeId'),
                   json_extract(p.payload_json,'$.nativeTurnRef.nativeId'), json_extract(p.payload_json,'$.model')
            FROM orchestration_v2_projection_runs r
            JOIN orchestration_v2_projection_run_attempts a ON a.run_id=r.run_id
            JOIN orchestration_v2_projection_provider_threads t ON t.provider_thread_id=a.provider_thread_id
            LEFT JOIN orchestration_v2_projection_provider_turns p ON p.run_attempt_id=a.attempt_id
            WHERE r.requested_at BETWEEN ? AND ? AND json_valid(t.payload_json)
              AND (p.payload_json IS NULL OR json_valid(p.payload_json))
            ORDER BY a.attempt_ordinal, p.ordinal
        """, (lower, upper)):
            if run not in keys:
                continue
            key, at, end = keys[run]
            if thread:
                self.sessions[fingerprint(str(thread))][key] = (at, end)
            if turn:
                self.native_turns.add(fingerprint(str(turn)))
            if model := model_name(actual):
                info = self.details[key]
                info.update(assistant=assistant(model, "") or info["assistant"], model=model, model_source="实际模型")

    def matches(self, session, at, ids):
        # A native session may be reused for a separate run later in the day.
        return any(key in ids and start - 1 <= at and (end is None or at <= end + 1)
                   for key, (start, end) in self.sessions.get(session, {}).items())

    def display(self, rounds, feeds, extra):
        ids = {r["id"] for r in rounds}
        rounds = list(rounds)
        t3_ids = ids.intersection(self.details)
        for row, session, turn in extra:
            if row["id"] in ids or turn in self.native_turns or self.matches(session, row["start"], t3_ids):
                continue
            self.sessions[session][row["id"]] = (row["start"], row["end"])
            ids.add(row["id"])
            rounds.append(row)
        skip = set()
        for feed in feeds.values():
            active = {}
            events = chain(feed["agent"], sorted(feed.get("display_agent", ()), key=lambda row: row[0]))
            for at, _, event in events:
                agent = str(event.get("agent") or "")
                family = FAMILIES.get(agent.lower())
                session = event.get("session_id") or event.get("thread_key")
                if not family or not session:
                    continue
                identity = event.get("turn_id") or event.get("run_id") or session
                pair = (agent, str(identity))
                key = agent_round_id(pair, at)
                if key not in ids:
                    # BeforeModel and Stop can supply metadata unavailable at submission.
                    info = active.get(pair)
                    if info and event.get("phase") in ("model", "turn_end"):
                        if model := model_name(event.get("model")):
                            info.update(model=model, model_source="回合模型")
                            if agent == "antigravity":
                                info["assistant"] = assistant(model, agent)
                        if event.get("phase") == "turn_end":
                            active.pop(pair, None)
                            if event.get("event") in ("StopFailure", "Interrupt"):
                                info["outcome"] = "失败" if event["event"] == "StopFailure" else "中断"
                    continue
                if self.matches(fingerprint(str(session)), at, ids):
                    skip.add(key)
                    active.pop(pair, None)
                else:
                    model = model_name(event.get("model"))
                    if agent == "antigravity":
                        family = assistant(model, agent)
                    source = HOOK_SOURCES.get(agent, "Hook")
                    if agent == "claude":
                        source = self.claude_origins.get(fingerprint(str(session)), source)
                    info = self.details[key] = {"assistant": family, "source": source}
                    active[pair] = info
                    if label := workspace_name(event.get("project")):
                        info["workspace"] = label
                    if model:
                        info.update(model=model, model_source="回合模型")
        result = []
        for row in rounds:
            if row["id"] in skip:
                continue
            result.append({**row, **self.details.get(row["id"], {})})
        return sorted(result, key=lambda row: row["start"])
