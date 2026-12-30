"""Forward agent lifecycle metadata to ActivityWatch without blocking the agent on errors."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from itertools import islice
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit


DEFAULT_AW_URL = "http://127.0.0.1:5600"
DATA_DIR = Path(os.environ.get("AW_FOCUS_DATA_DIR") or (Path.home() / ".aw-agent-focus"))
CLIENT = "aw-watcher-agent"
AGENTS = ("claude", "codex", "gemini", "antigravity", "dsh")
PHASES = {
    "UserPromptSubmit": "thinking_start",
    "beforeSubmitPrompt": "thinking_start",
    "BeforeAgent": "thinking_start",
    "BeforeModel": "model",
    "AfterAgent": "turn_end",
    "PreInvocation": "thinking_start",
    "Stop": "turn_end",
    "stop": "turn_end",
    "StopFailure": "turn_end",
    "Interrupt": "turn_end",
    "PermissionRequest": "blocked_waiting",
    "Notification": "blocked_waiting",
    "SessionStart": "session_start",
    "sessionStart": "session_start",
}


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)
        finally:
            stream.close()
            temporary.unlink(missing_ok=True)


@contextmanager
def lock_file(path, wait=0.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + wait
    with path.open("a+b") as stream:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if monotonic() >= deadline:
                    yield False
                    return
                sleep(0.01)
        yield True


def loopback_url(url):
    parts = urlsplit(url)
    if parts.hostname == "localhost":
        address = "127.0.0.1" if parts.port is None else f"127.0.0.1:{parts.port}"
        parts = parts._replace(netloc=address)
    return parts.geturl().rstrip("/")


def aw_request(base_url, path, timeout, body=None):
    url = urlsplit(base_url)
    if url.scheme not in {"http", "https"} or not url.hostname:
        raise OSError("Invalid ActivityWatch URL")
    connection_class = HTTPSConnection if url.scheme == "https" else HTTPConnection
    connection = connection_class(url.hostname, url.port, timeout=timeout)
    try:
        endpoint = url.path + "/api/0/" + path
        if body is None:
            connection.request("GET", endpoint)
        else:
            connection.request("POST", endpoint, json.dumps(body).encode("utf-8"),
                               {"Content-Type": "application/json"})
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                raise HTTPError(base_url + endpoint, response.status, response.reason, response.headers, None)
            if body is None:
                return json.load(response)
    except HTTPException as error:
        raise OSError("ActivityWatch HTTP request failed") from error
    finally:
        connection.close()


def bucket_path(bucket_id):
    return "buckets/" + quote(bucket_id, safe="")


def send_events(url, bucket_id, events, data_dir=None):
    marker = (data_dir or DATA_DIR) / f"bucket_ready_{bucket_id}.flag"
    endpoint = bucket_path(bucket_id)

    def create_bucket():
        metadata = {"client": CLIENT, "type": "agent.lifecycle", "hostname": bucket_id.split("_", 1)[1]}
        try:
            aw_request(url, endpoint, 0.5, metadata)
        except HTTPError as error:
            if error.code != 304:
                raise
        try:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.touch()
        except OSError:
            pass

    cached = marker.is_file()
    try:
        if not cached:
            create_bucket()
        try:
            aw_request(url, endpoint + "/events", 0.6, events)
        except HTTPError as error:
            if not cached or error.code != 404:
                raise
            create_bucket()
            aw_request(url, endpoint + "/events", 0.6, events)
    except OSError:
        return False
    return True


def append_event(spool, bucket_id, event):
    line = json.dumps({"bucket_id": bucket_id, "event": event}, ensure_ascii=False)
    with lock_file(spool.with_suffix(spool.suffix + ".lock"), wait=0.2) as locked:
        if not locked:
            raise OSError("spool is busy")
        with spool.open("ab") as stream:
            stream.write((line + "\n").encode("utf-8"))


def replay_spool(url, spool):
    if not spool.is_file() or not spool.stat().st_size:
        return
    write_lock = spool.with_suffix(spool.suffix + ".lock")
    with lock_file(spool.with_suffix(spool.suffix + ".replay.lock")) as replaying:
        if not replaying:
            return
        with lock_file(write_lock, wait=0.2) as locked:
            if not locked or not spool.is_file():
                return
            with spool.open("rb") as stream:
                lines = list(islice(stream, 50))

        batches = {}
        invalid = set()
        for index, line in enumerate(lines):
            try:
                item = json.loads(line)
                bucket_id = item["bucket_id"]
                event = item["event"]
                if (isinstance(bucket_id, str) and bucket_id.startswith(CLIENT + "_")
                        and all(character.isalnum() or character in "-_." for character in bucket_id)
                        and isinstance(event.get("data"), dict) and isinstance(event.get("duration"), (int, float))
                        and datetime.fromisoformat(event["timestamp"]).tzinfo is not None):
                    batches.setdefault(bucket_id, []).append((index, event))
                    continue
            except (AttributeError, TypeError, KeyError, ValueError):
                pass
            invalid.add(index)

        sent = invalid
        deadline = monotonic() + 0.6
        for bucket_id, batch in batches.items():
            if monotonic() >= deadline:
                break
            if send_events(url, bucket_id, [event for _, event in batch], spool.parent):
                sent.update(index for index, _ in batch)
        if not sent:
            return

        # Only appenders can run while the snapshot is in flight. Keep their new lines.
        with lock_file(write_lock, wait=0.2) as locked:
            if not locked:
                return
            with spool.open("rb") as stream:
                stream.seek(sum(map(len, lines)))
                remaining = b"".join(line for index, line in enumerate(lines) if index not in sent)
                remaining += stream.read()
            if remaining:
                atomic_write(spool, remaining)
            else:
                spool.unlink()


def event_from_payload(payload, agent, override):
    event = str(override or payload.get("hook_event_name") or payload.get("event") or payload.get("hookEventName") or "unknown")
    session = payload.get("session_id") or payload.get("thread_id")
    model_id = payload.get("model")
    google = agent in ("gemini", "antigravity")
    if agent == "antigravity":
        session = payload.get("conversationId")
        model_id = payload.get("modelName")
        if event == "PreInvocation" and payload.get("invocationNum") != 0:
            return None  # One agent turn may call the model many times.
        if event == "Stop":
            event = {"ERROR": "StopFailure", "USER_CANCELED": "Interrupt"}.get(
                payload.get("terminationReason"), event
            )
    elif agent == "gemini" and event == "BeforeModel":
        model_id = (payload.get("llm_request") or {}).get("model")
    if google and not session:
        return None
    raw_cwd = payload.get("cwd")
    if not raw_cwd and isinstance(payload.get("workspace_roots"), list) and payload["workspace_roots"]:
        raw_cwd = payload["workspace_roots"][0]
    if event not in PHASES:
        return None
    cwd = os.path.normpath(raw_cwd) if isinstance(raw_cwd, str) and raw_cwd else ""
    project = ""
    if cwd and google and PHASES[event] == "thinking_start":
        from aw_agent_focus.integrations.agent_rounds import workspace_name
        project = workspace_name(cwd)
    elif cwd and not google:
        path = Path(cwd)
        project = path.name
        if path.is_dir():
            for candidate in (path, *path.parents):
                if (candidate / ".git").exists():
                    project = candidate.name
                    break
    prompt = payload.get("prompt")
    model = ""
    if model_id:
        from aw_agent_focus.integrations.agent_rounds import model_name
        model = model_name(model_id)
    if event == "BeforeModel" and not model:
        return None
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "duration": 0.0,
        "data": {
            "agent": agent,
            **({"timeline_only": True} if google else {}),
            **({"model": model} if model else {}),
            "event": event,
            "phase": PHASES[event],
            "session_id": str(session or ""),
            "project": project,
            "prompt_chars": len(prompt) if isinstance(prompt, str) else 0,
        },
    }


def main():
    class SilentParser(argparse.ArgumentParser):
        def error(self, message):
            raise ValueError(message)

    parser = SilentParser(description=__doc__, add_help=False)
    parser.add_argument("--agent", choices=AGENTS)
    parser.add_argument("--event")
    parser.add_argument("--aw-url", default=os.environ.get("AW_BASE_URL", DEFAULT_AW_URL))
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--spool-path", type=Path)
    parser.add_argument("--replay-only", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    agent = None
    try:
        args, unknown = parser.parse_known_args()
        agent = args.agent
        if args.verbose and unknown == ["--help"]:
            sys.stdout.reconfigure(encoding="utf-8")
            parser.print_help()
        if unknown:
            return
        url = loopback_url(args.aw_url)
        data_dir = args.data_dir.expanduser() if args.data_dir else DATA_DIR
        spool = args.spool_path or data_dir / "spool.jsonl"
        if args.replay_only:
            replay_spool(url, spool)
            return

        payload = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        if not isinstance(payload, dict):
            return
        agent = agent or payload.get("agent")
        if agent not in AGENTS:
            agent = "codex" if payload.get("thread_id") else None
        if agent is None:
            return
        hostname = "".join(char if char.isalnum() or char in "-_." else "-" for char in socket.gethostname())
        bucket_id = f"{CLIENT}_{hostname}"
        event = event_from_payload(payload, agent, args.event)
        if event is None:
            return
        if send_events(url, bucket_id, [event], data_dir):
            replay_spool(url, spool)
        else:
            append_event(spool, bucket_id, event)
    except (Exception, SystemExit, KeyboardInterrupt) as error:
        if "--verbose" in sys.argv:
            print(f"ActivityWatch hook skipped operation ({type(error).__name__}).", file=sys.stderr)
    finally:
        # Both Google clients expect a JSON response. Never block or alter the turn.
        if agent in ("gemini", "antigravity"):
            print("{}")


if __name__ == "__main__":
    main()
