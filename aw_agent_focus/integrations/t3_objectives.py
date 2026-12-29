"""Read-only T3 title history and work-product evidence for foreground attribution.

No message, command or patch text is selected. Only opaque keys leave the index.
"""

import ntpath
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone

from aw_agent_focus.analyzer import clean, fingerprint, local_file_key, timestamp


class T3Objectives:
    def __init__(self):
        self.reset()

    def reset(self):
        self.names = defaultdict(list)
        self.visits = defaultdict(list)
        self.parents = {}
        self.files = defaultdict(lambda: defaultdict(set))
        self.products = {}
        self.notes = {}
        self.specific = set()

    def read(self, db, tables, start, end):
        """Resolve captions in force at the time of each sample, including reused names."""
        threads = "orchestration_v2_projection_threads"
        if threads not in tables or "projection_projects" not in tables:
            return
        history = defaultdict(list)
        if "orchestration_events" in tables:
            for thread, at, kind, title, parent in db.execute("""
                SELECT stream_id, occurred_at, event_type, json_extract(payload_json,'$.title'),
                       json_extract(payload_json,'$.forkedFrom.threadId')
                FROM orchestration_events
                WHERE event_type IN ('thread.created','thread.metadata-updated','thread.visit-recorded')
                  AND json_valid(payload_json) ORDER BY occurred_at
            """):
                key = fingerprint(thread)
                when = timestamp(at)
                if kind == "thread.visit-recorded":
                    self.visits[key].append(when)
                    continue
                if parent:
                    self.parents[key] = fingerprint(parent)
                if title:
                    history[key].append((when, title))
        for thread, current, project, root in db.execute("""
            SELECT t.thread_id, t.title, p.title, p.workspace_root
            FROM orchestration_v2_projection_threads t
            JOIN projection_projects p ON p.project_id=t.project_id
        """):
            key = fingerprint(thread)
            aliases = history.get(key) or [(float("-inf"), current)]
            for i, (left, title) in enumerate(aliases):
                right = aliases[i + 1][0] if i + 1 < len(aliases) else float("inf")
                if not title or right <= start or left >= end:
                    continue
                for scope in {project, ntpath.basename((root or "").rstrip("\\/"))}:
                    if scope:
                        lookup = fingerprint(clean(f"{scope} / {title}").casefold())
                        self.names[lookup].append((left, right, key))

        if "orchestration_v2_projection_turn_items" not in tables:
            return
        # Do not load changes[].diff or match a filename mentioned in a patch.
        for thread, at, path in db.execute("""
            SELECT i.thread_id, i.updated_at, json_extract(change.value, '$.path')
            FROM orchestration_v2_projection_turn_items i,
                 json_each(i.payload_json,'$.changes') change
            WHERE i.type='file_change' AND i.status='completed' AND json_valid(i.payload_json)
              AND change.type='object'
        """):
            when = timestamp(at)
            if not path or not start <= when < end or not ntpath.isabs(path):
                continue
            file_id = local_file_key(path)
            directory, filename = ntpath.split(ntpath.normpath(path))
            day = datetime.fromtimestamp(when, timezone.utc).astimezone().date()
            self.files[day][fingerprint(thread)].add(file_id)
            stem = ntpath.splitext(filename)[0].casefold()
            folder = ntpath.basename(directory).casefold()
            if filename.casefold() in {"readme.md", "readme.rst", "readme.txt"}:
                self.notes[file_id] = local_file_key(directory)
            elif len(folder) >= 4 and stem.startswith(folder):
                self.products[file_id] = local_file_key(directory)
            if len(stem) >= 5 and stem not in {
                "readme",
                "index",
                "package",
                "config",
                "settings",
                "changelog",
            }:
                self.specific.add(file_id)

    def resolve(self, window):
        matches = {
            key
            for left, right, key in self.names.get(
                fingerprint(window.title.casefold()), ()
            )
            if left <= window.start < right
        }
        if len(matches) > 1:
            # Two branches can temporarily have the very same caption.
            # Use a contemporaneous visit only if it disambiguates the title.
            recent = set()
            for key in matches:
                visits = self.visits.get(key, ())
                i = bisect_right(visits, window.start + 0.25)
                if i and visits[i - 1] >= window.start - 3:
                    recent.add(key)
            matches = recent
        return next(iter(matches)) if len(matches) == 1 else None

    def attribute(self, ops, steps, meta, groups, day):
        """Attach objective and subtask evidence to occurrences, not globally to a caption."""
        windows = {w.start: w for w in steps}
        sessions = defaultdict(list)
        documents = defaultdict(list)
        protected = {
            o["task"] for o in ops if o.get("boundary") or o["via"] == "人工纠正"
        }
        for op in ops:
            win = windows.get(op["start"])
            if (
                not win
                or not op["known"]
                or not op["work"]
                or op["task"] in protected
                or op["evidence"].get("contested")
                or meta[op["task"]]["name"].endswith("· 独立")
            ):
                continue
            if win.app == "T3 Code":
                key = self.resolve(win)
                if key:
                    sessions[key].append(op)
            elif win.local_file:
                documents[win.local_file].append(op)

        def label(op):
            tid = op["task"]
            return groups.get(tid) or {"id": tid, "name": meta[tid]["name"]}

        edits = self.files.get(day, {})
        targets = {}
        # The original catalog is title-based. Separate identically named
        # documents if we have evidence that their actual paths differ.
        paths_by_task = defaultdict(set)
        for file_id, rows in documents.items():
            for op in rows:
                paths_by_task[op["task"]].add(file_id)
        for file_id, rows in documents.items():
            for op in rows:
                if len(paths_by_task[op["task"]]) > 1:
                    op["objective"] = {
                        "id": fingerprint("file:" + file_id),
                        "name": meta[op["task"]]["name"],
                        "reason": "独立文件",
                    }
        identities = defaultdict(set)
        for thread, rows in sessions.items():
            for op in rows:
                identities[op["task"]].add(thread)
        owners = defaultdict(set)
        for thread in sessions:
            for file_id in edits.get(thread, ()):
                owners[file_id].add(thread)

        # Prefer an exact path shared with an observed local document. For
        # editor-only sessions require the same specific file, not a workspace.
        for file_id, writers in owners.items():
            if file_id in documents:
                doc = documents[file_id][0]
                targets[file_id] = doc.get("objective") or label(doc)
                for op in documents[file_id]:
                    op["objective"] = dict(targets[file_id], reason="前台文件")
            elif len(writers) > 1 and file_id in self.specific:
                first = min(
                    (sessions[k][0] for k in writers), key=lambda op: op["start"]
                )
                targets[file_id] = {
                    "id": fingerprint("file:" + file_id),
                    "name": label(first)["name"],
                }

        direct = {}
        for thread in sessions:
            docs = [targets[f] for f in edits.get(thread, ()) if f in targets]
            if docs and len({g["id"] for g in docs}) == 1:
                direct[thread] = docs[0]
        # Treat a README as a companion only for a named deliverable in its
        # exact directory, and only among immediate relatives. The basename
        # alone, siblings alone and the common repository are all insufficient.
        anchored = defaultdict(dict)
        for thread, group in direct.items():
            for file_id in edits[thread]:
                if file_id in targets and file_id in self.products:
                    anchored[self.products[file_id]][thread] = group
        for thread, rows in sessions.items():
            group = direct.get(thread)
            reason = "共同文件"
            if not group:
                parent = self.parents.get(thread)
                related = []
                for file_id in edits.get(thread, ()):
                    for other, target in anchored.get(
                        self.notes.get(file_id), {}
                    ).items():
                        owner = self.parents.get(other)
                        if (
                            other == parent
                            or owner == thread
                            or (parent and owner == parent)
                        ):
                            related.append(target)
                if related and len({g["id"] for g in related}) == 1:
                    group = related[0]
                    reason = "同源分支与配套文档"
            if not group:
                existing = [groups[o["task"]] for o in rows if o["task"] in groups]
                if len({g["id"] for g in existing}) > 1:
                    continue
                group = existing[0] if existing else label(rows[-1])
                if not existing and (
                    len({o["task"] for o in rows}) > 1
                    or len(identities[rows[-1]["task"]]) > 1
                ):
                    group = {
                        "id": fingerprint("session:" + thread),
                        "name": group["name"],
                    }
                reason = "同一会话" if not existing else "会话与主题"
            for op in rows:
                op["objective"] = dict(group, reason=reason, subtask=thread)
