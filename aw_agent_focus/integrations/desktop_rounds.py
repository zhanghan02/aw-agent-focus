"""Read local turn boundaries for the timeline, independently of foreground sampling."""

from contextlib import closing, contextmanager
from functools import lru_cache, partial
import io
import json
import os
from pathlib import Path
import re
import sqlite3

from aw_agent_focus.analyzer import clean, fingerprint, timestamp
from aw_agent_focus.integrations.agent_rounds import model_name, workspace_name
from aw_agent_focus.tasks.task_book import safe


def _round(agent, source, session, turn, start, end, title, model, status, workspace=None):
    item = dict(id=fingerprint(str((source, session, turn, start))), agent=agent, assistant=agent,
                source=source, start=start, end=end, continued=False,
                phase="turn_end" if end is not None else "missing")
    if title:
        item["title"] = clean(title) if safe(title) else "会话标题已隐藏"
    elif workspace:
        item["workspace"] = workspace
    if name := model_name(model):
        item.update(model=name, model_source="会话模型" if agent == "Codex" else "回合模型")
    if status in ("failed", "error", "aborted", "interrupted", "cancelled"):
        item["outcome"] = "失败" if status in ("failed", "error") else "中断"
    return item, fingerprint(str(session)), fingerprint(str(turn))


def _codex(folder, left, right):
    # Codex Desktop also hosts T3 turns. Match the native IDs before displaying them.
    history, state = folder / "thread_history_1.sqlite", folder / "state_5.sqlite"
    if not history.is_file() or not state.is_file():
        return
    with closing(sqlite3.connect(history.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as turns, \
         closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as threads:
        names = {}
        for session, turn, start, end, status in turns.execute("""
            SELECT thread_id,turn_id,started_at,completed_at,status FROM thread_turns
            WHERE started_at < ? AND (started_at >= ? OR completed_at > ?)
        """, (right, left, left)):
            if not session or not turn or start is None:
                continue
            if session not in names:
                names[session] = threads.execute("""
                    SELECT name, model FROM threads
                    WHERE id=? AND originator='Codex Desktop' AND source IN ('vscode','desktop')
                """, (session,)).fetchone()
            if names[session]:
                title, model = names[session]
                yield _round("Codex", "Codex 桌面版", session, turn, start, end, title, model, status)


_CLAUDE_SOURCES = {"cli": "Claude Code", "sdk-cli": "Claude Code", "claude-desktop": "Claude 桌面版",
                   "claude-desktop-3p": "Claude 桌面版"}
_CLAUDE_TITLE = re.compile(rb'^\s*\{\s*"type"\s*:\s*"(?:custom-title|ai-title)"')


@lru_cache(maxsize=128)
def _claude_session(path, mtime, size):
    """Pair human turns in top-level local Code sessions. Never use message text for labels."""
    turns = []
    pending = None
    title = None
    with path.open("rb") as stream:
        for line in stream:
            if b'"entrypoint"' not in line and not _CLAUDE_TITLE.match(line):
                continue
            if b'"toolUseResult"' in line:
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or row.get("isSidechain") or row.get("sessionId") != path.stem:
                    continue
                kind = row.get("type")
                if kind in ("custom-title", "ai-title"):
                    title = row.get("customTitle") or row.get("aiTitle")
                    continue
                if row.get("entrypoint") == "t3-code" and not pending and not turns:
                    # Some T3 child sessions have a hook but no top-level run.
                    return "T3 Code", ()
                source = _CLAUDE_SOURCES.get(row.get("entrypoint"))
                if not source:  # Skip unknown clients and delegated runs.
                    continue
                at = timestamp(row["timestamp"])
            except (ValueError, KeyError, TypeError, OverflowError):
                continue
            if kind == "user":
                if (not row.get("promptId") or row.get("isMeta") or row.get("isCompactSummary")
                        or row.get("isVisibleInTranscriptOnly") or "toolUseResult" in row
                        or row.get("sourceToolAssistantUUID") or row.get("promptSource") == "system"
                        or row.get("turnOrigin") not in (None, "human", "sdk")):
                    continue
                if pending:
                    turns.append(_round("Claude", *pending, end, title, model, status, workspace))
                pending = (source, path.stem, row["promptId"], at)
                workspace = workspace_name(row.get("cwd"))
                end = model = status = None
            elif pending and kind == "assistant":
                message = row.get("message") or {}
                model = model_name(message.get("model")) or model_name(row.get("requestedModel")) or model
                # Several assistant blocks may belong to one human submission.
                if row.get("isApiErrorMessage"):
                    end, status = at, "error"
                elif message.get("stop_reason") in ("end_turn", "stop_sequence", "max_tokens"):
                    end = at
                elif message.get("stop_reason") == "tool_use":
                    end = None
            elif pending and kind == "system" and row.get("subtype") in ("turn_duration", "stop_hook_summary"):
                turns.append(_round("Claude", *pending, end or at, title, model, status, workspace))
                pending = None
    if pending:
        turns.append(_round("Claude", *pending, end, title, model, status, workspace))
    return (turns[0][0]["source"] if turns else None), tuple(turns)


def _claude(folder, left, right, origins=None):
    for path in (folder / "projects").glob("*/*.jsonl"):
        try:
            stat = path.stat()
            if stat.st_mtime >= left:
                source, turns = _claude_session(path, stat.st_mtime_ns, stat.st_size)
                if origins is not None and source:
                    origins[fingerprint(path.stem)] = source
                yield from turns
        except (OSError, TypeError, AttributeError):
            continue


@contextmanager
def _stream(path):
    if path.suffix != ".zstd":
        with path.open("rb") as stream:
            yield stream
        return
    try:
        from compression import zstd
    except ImportError:
        import zstandard as zstd
    try:
        with io.BufferedReader(zstd.open(path, "rb")) as stream:
            yield stream
    except zstd.ZstdError as exc:
        raise OSError("Unreadable DSH session") from exc


# Skip messages, prompts, tool calls and results before decoding JSON.
_DSH_RECORDS = re.compile(rb'^\s*\{\s*"type"\s*:\s*"(session|turn/start|turn/end|session/title|request/header)"')


@lru_cache(maxsize=256)
def _dsh_session(path, mtime, size):
    turns = []
    session = title = model = None
    pending = None
    with _stream(path) as stream:
        for line in stream:
            if not _DSH_RECORDS.match(line):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue  # The last record may still be in flight.
            kind = row["type"]
            if kind == "session":
                if row.get("delegationDepth", 0):
                    return ()
                session = row["id"]
                # A fork replays its parent's events before its own creation.
                cutoff = row["createdAt"] if row.get("isSeeded") else 0
                continue
            if not session:
                continue
            data = row.get("data") or {}
            if kind == "session/title":
                title = data.get("title")
            elif kind == "request/header":
                model = data.get("header", {}).get("config", {}).get("model")
            elif kind == "turn/start" and row["time"] >= cutoff:
                if pending:
                    turns.append(_round("DSH", "DeepSeek Harness", session, *pending, None, title, model, None))
                pending = (data["turn"], row["time"] / 1000)
            elif kind == "turn/end" and pending and data["turn"] == pending[0]:
                turns.append(_round("DSH", "DeepSeek Harness", session, *pending, row["time"] / 1000,
                                    title, model, (data.get("reason") or {}).get("kind")))
                pending = None
    if pending:
        turns.append(_round("DSH", "DeepSeek Harness", session, *pending, None, title, model, None))
    return tuple(turns)


def _dsh(folder, left, right):
    for path in (folder / "sessions").glob("*/*/session*.jsonl*"):
        if path.suffix not in (".zstd", ".jsonl"):
            continue
        try:
            stat = path.stat()
            if stat.st_mtime >= left:
                yield from _dsh_session(path, stat.st_mtime_ns, stat.st_size)
        except (OSError, EOFError, ValueError, TypeError, KeyError, AttributeError):
            continue


def desktop_rounds(left, right, claude_origins=None):
    for variable, default, reader in (
        ("CODEX_HOME", ".codex", _codex),
        ("CLAUDE_CONFIG_DIR", ".claude", partial(_claude, origins=claude_origins)),
        ("DSH_HOME", ".dsh", _dsh)
    ):
        folder = Path(os.environ.get(variable) or Path.home() / default).expanduser()
        try:
            for row, session, turn in reader(folder, left, right):
                start, end = row["start"], row["end"]
                if start >= right or (end if end is not None else start) < left:
                    continue
                if end is not None and (end < start or end <= left):
                    continue
                yield dict(row, start=max(left, start), end=min(right, end) if end is not None else None,
                           continued=start < left), session, turn
        except (OSError, sqlite3.Error, ImportError, ValueError, TypeError):
            continue
