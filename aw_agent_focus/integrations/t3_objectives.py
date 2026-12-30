"""Read-only T3 title history and work-product evidence for foreground attribution.

No message, command or patch text is selected. Round captions stay out of lifecycle events.
"""

import ntpath
import re
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone
from difflib import SequenceMatcher

from aw_agent_focus.analyzer import clean, fingerprint, local_file_key, timestamp
from aw_agent_focus.integrations.agent_rounds import Executions
from aw_agent_focus.tasks.task_book import safe


class T3Objectives:
    def __init__(self):
        self.reset()

    def reset(self):
        self.executions = Executions()
        self.names = defaultdict(list)
        self.current_names = defaultdict(set)
        self.visit_aliases = defaultdict(list)
        self.visited_windows = {}
        self.previous_names = defaultdict(list)
        self.previous_windows = {}
        self.titles = {}
        self.round_titles = {}
        self.round_threads = {}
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
        projects = defaultdict(list)
        if "orchestration_events" in tables:
            for thread, at, kind, title, parent, project, root in db.execute("""
                SELECT stream_id, occurred_at, event_type, json_extract(e.payload_json,'$.title'),
                       json_extract(e.payload_json,'$.forkedFrom.threadId'), p.title, p.workspace_root
                FROM orchestration_events e
                LEFT JOIN projection_projects p ON p.project_id = json_extract(e.payload_json,'$.projectId')
                WHERE event_type IN ('thread.created','thread.metadata-updated','thread.visit-recorded')
                  AND json_valid(e.payload_json) ORDER BY occurred_at
            """):
                key = fingerprint(thread)
                when = timestamp(at)
                if kind == "thread.visit-recorded":
                    self.visits[key].append(when)
                    continue
                if parent:
                    self.parents[key] = fingerprint(parent)
                if project and (not projects[key] or projects[key][-1][1] != project):
                    projects[key].append((when, project, root))
                if title and (not history[key] or history[key][-1][1] != title):
                    history[key].append((when, title))
        for thread, current, project, root in db.execute("""
            SELECT t.thread_id, t.title, p.title, p.workspace_root
            FROM orchestration_v2_projection_threads t
            LEFT JOIN projection_projects p ON p.project_id=t.project_id
        """):
            key = fingerprint(thread)
            aliases = history.get(key) or [(float("-inf"), current)]
            self.titles[key] = (aliases, current)
            scopes = {project, ntpath.basename((root or "").rstrip("\\/"))} - {None, ""}
            # A projection can have a newer caption without a corresponding
            # metadata event. Keep it out of the dated foreground index.
            if current:
                for scope in scopes:
                    self.current_names[fingerprint(clean(f"{scope} / {current}").casefold())].add(key)
            for i, (left, title) in enumerate(aliases):
                right = aliases[i + 1][0] if i + 1 < len(aliases) else float("inf")
                if not title or right <= start or left >= end:
                    continue
                for scope in scopes:
                    lookup = fingerprint(clean(f"{scope} / {title}").casefold())
                    self.names[lookup].append((left, right, key))
                # A moved thread may have been submitted under its previous
                # project. Keep this evidence separate from foreground scoring.
                for (since, former, _), (until, _, _) in zip(projects[key], projects[key][1:]):
                    if former != project and since < right and until > left:
                        lookup = fingerprint(clean(f"{former} / {title}").casefold())
                        self.previous_names[lookup].append((max(since, left), min(until, right), key))

                # A later project move may be the first event carrying an already
                # visible caption. Test only the next caption against the project
                # in effect at the visit. Never extend the foreground title history.
                following = aliases[i + 1][1] if i + 1 < len(aliases) else current
                if following and following != title:
                    scopes_at = projects[key] or [(left, project, root)]
                    for j, (since, label, folder) in enumerate(scopes_at):
                        until = scopes_at[j + 1][0] if j + 1 < len(scopes_at) else right
                        lo, hi = max(left, since), min(right, until)
                        if hi <= lo:
                            continue
                        for scope in {label, ntpath.basename((folder or "").rstrip("\\/"))} - {None, ""}:
                            lookup = fingerprint(clean(f"{scope} / {following}").casefold())
                            self.visit_aliases[lookup].append((lo, hi, key))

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

    def record_round(self, round_id, thread, submitted_at):
        """Use the submitting thread even when a different window was in front."""
        if thread:
            self.round_threads[round_id] = (thread, submitted_at)
        if thread not in self.titles:
            return
        aliases, current = self.titles[thread]
        i = bisect_right(aliases, submitted_at, key=lambda item: item[0])
        title = aliases[i - 1][1] if i else current
        # A new thread may start with a URL and receive its caption shortly afterwards.
        if not safe(title) and safe(current):
            title = current
        if title:
            self.round_titles[round_id] = clean(title) if safe(title) else None

    def _submitting_round(self, key):
        parents = self.executions.delegations
        seen = set()
        while key in parents and parents[key] and key not in seen:
            seen.add(key)
            key = parents[key]
        return None if key in parents else key  # ambiguous or cyclic dispatch

    def attribute_rounds(self, rounds, ops, groups):
        """Use an observed submitting session, following explicit delegations to the root."""
        sessions = defaultdict(list)
        previous = defaultdict(list)
        visited = defaultdict(list)
        for op in ops:
            group = op.get("objective") or groups.get(op["task"]) or {}
            if group.get("subtask"):
                sessions[group["subtask"]].append(op)
            if op["id"] in self.previous_windows:
                left, right, thread = self.previous_windows[op["id"]]
                previous[thread].append((left, right, op))
            if op["id"] in self.visited_windows:
                visited[self.visited_windows[op["id"]]].append(op)

        parents = self.executions.delegations
        for turn in rounds:
            key = turn["id"]
            if key in parents:
                # Never borrow a different task from the window in front of a worker.
                turn.update(is_subagent=True, task=None, goal=None)
                key = self._submitting_round(key)
                if key is None:
                    continue
                turn["parent_round_id"] = parents[turn["id"]]
            if key not in self.round_threads:
                continue
            thread, at = self.round_threads[key]
            rows = ([op for left, right, op in previous[thread] if left <= at < right]
                    or sessions[thread] or visited[thread])
            if not rows:
                continue
            goals = {(op.get("objective") or groups.get(op["task"]) or {}).get("id", op["task"]) for op in rows}
            if len(goals) != 1:
                continue
            op = min(rows, key=lambda row: max(row["start"] - at, at - row["end"], 0))
            turn.update(task=op["task"], goal=next(iter(goals)),
                        goal_source="delegation" if turn.get("is_subagent") else "session")

    def _visited(self, thread, at):
        visits = self.visits.get(thread, ())
        i = bisect_right(visits, at + 0.25)
        return i > 0 and visits[i - 1] >= at - 3

    def _visited_rename(self, lookup, at):
        """Undated current names need both a unique scope and a matching visit."""
        candidates = {key for left, right, key in self.visit_aliases.get(lookup, ()) if left <= at < right}
        if len(candidates) != 1:
            return None
        thread = next(iter(candidates))
        if self.current_names.get(lookup, set()) - candidates or not self._visited(thread, at):
            return None
        for index in (self.names, self.previous_names):
            if any(left <= at < right for left, right, _ in index.get(lookup, ())):
                return None
        return thread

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
            matches = {key for key in matches if self._visited(key, window.start)}
        return next(iter(matches)) if len(matches) == 1 else None

    def attribute(self, ops, steps, meta, groups, day):
        """Attach objective and subtask evidence to occurrences, not globally to a caption."""
        windows = {w.start: w for w in steps}
        sessions = defaultdict(list)
        documents = defaultdict(list)
        protected = {o["task"] for o in ops if o.get("boundary")}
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
                else:
                    lookup = fingerprint(win.title.casefold())
                    matches = [entry for entry in self.previous_names.get(lookup, ())
                               if entry[0] <= win.start < entry[1] and self._visited(entry[2], win.start)]
                    if len(matches) == 1:
                        self.previous_windows[op["id"]] = matches[0]
                    elif not matches:
                        # Round ownership only. This must not create a foreground
                        # objective or join unrelated stretches of focus time.
                        renamed = self._visited_rename(lookup, win.start)
                        if renamed:
                            self.visited_windows[op["id"]] = renamed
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

    def display_groups(self, day, book, groups):
        """Group related sessions in the timeline only, after accounting is complete."""
        titles = {}
        totals = defaultdict(float)
        spans = {}
        threads = defaultdict(set)
        tasks = defaultdict(set)
        protected = set()
        for op in book["ops"]:
            if not op["work"] or not op["known"] or op["kind"] in ("distraction", "distraction_glance"):
                continue
            task = op["task"]
            group = op.get("objective") or groups.get(task) or {}
            key = group.get("id", task)
            title = group.get("name") or book["catalog"][task]["name"]
            titles.setdefault(key, title)
            totals[key] += op["end"] - op["start"]
            left, right = spans.get(key, (op["start"], op["end"]))
            spans[key] = min(left, op["start"]), max(right, op["end"])
            tasks[key].add(task)
            if group.get("subtask"):
                threads[key].add(group["subtask"])
            if (op.get("boundary") or op.get("evidence", {}).get("contested")
                    or title.endswith("· 独立") or group.get("reason") == "独立文件"):
                protected.add(key)

        # A title-based task can also occur in a browser outside the T3 session.
        # Only fold it back if exactly one session owns that task on this day.
        owners = defaultdict(set)
        single = {}
        for key, sessions in threads.items():
            for task in tasks[key]:
                owners[task].add(key)
            if len(sessions) == 1 and key not in protected:
                single[key] = next(iter(sessions))

        edits = self.files.get(day, {})
        subjects = {
            key: re.sub(r"[\s·:：/—_]+", "", titles[key]).casefold().removesuffix("的分叉")
            for key in single
        }

        def connection(key, base):
            a, b = single[key], single[base]
            related = self.parents.get(a) == b or self.parents.get(b) == a
            left, right = subjects[key], subjects[base]
            gap = max(spans[key][0] - spans[base][1], spans[base][0] - spans[key][1], 0)
            if related and left == right and len(left) >= 5 and gap <= 180:
                return "同主题分叉，前台活动相隔不超过 3 分钟"
            shared = edits.get(a, set()) & edits.get(b, set()) & self.specific
            if related and len(shared) >= 2 and len(left) >= 4 and left[:4] == right[:4]:
                return f"同源分叉，共同修改 {len(shared)} 份文件"
            if shared and min(len(left), len(right)) >= 8 and SequenceMatcher(None, left, right).ratio() > .8:
                return "同一产出文件，主题相符"
            return None

        # Compare with the leading session, not with every member of a chain.
        # This prevents a single shared file from bridging unrelated projects.
        result = {}
        leaders = []
        for key in sorted(totals, key=totals.get, reverse=True):
            row = result[key] = dict(id=key, part=key, title=titles[key],
                                     type="会话" if threads.get(key) else "前台记录")
            if key not in single:
                continue
            matches = [(base, reason) for base in leaders if (reason := connection(key, base))]
            if len(matches) != 1:
                leaders.append(key)
                continue
            base, reason = matches[0]
            row.update(id=base, title=titles[base], note=reason)
            if self.parents.get(single[key]) == single[base]:
                row["type"], result[base]["type"] = "分叉会话", "原会话"
            elif self.parents.get(single[base]) == single[key]:
                row["type"], result[base]["type"] = "原会话", "分叉会话"

        for key, task_ids in tasks.items():
            if key in threads or key in protected or task_ids != {key} or len(owners[key]) != 1:
                continue
            owner = next(iter(owners[key]))
            if owner in single:
                result[key] = dict(result[owner], attached=True)

        # Existing focus groups can already contain several sessions. Use the
        # submitting session for each round, including its delegated children.
        shared = {key for key, ids in threads.items() if len(ids) > 1}
        for key in shared:
            result[key]["round_parts"] = {}
        if shared:
            for turn in book["rounds"]:
                key = turn.get("goal")
                if key not in shared or not turn.get("goal_source"):
                    continue
                root = self._submitting_round(turn["id"])
                if root not in self.round_threads:
                    continue
                thread, _ = self.round_threads[root]
                if thread in threads[key]:
                    result[key]["round_parts"][turn["id"]] = thread
        return result
