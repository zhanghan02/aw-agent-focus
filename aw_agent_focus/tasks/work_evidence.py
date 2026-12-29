"""Rank local MineContext evidence at real foreground times, independently of the UI."""

import math
import re
from collections import Counter, defaultdict

WEIGHT = {
    "intent_context": 4,
    "activity_context": 3,
    "state_context": 2,
    "procedural_context": 1.8,
    "semantic_context": 1.5,
}


def normalize(text):
    return re.sub(r"[\s._-]", "", text.casefold())


def grams(text):
    words = normalize(text)
    return {words[i : i + 2] for i in range(len(words) - 1)}


def related(a, b):
    x, y = grams(a), grams(b)
    return len(x & y) >= 3 and len(x & y) >= 0.6 * min(len(x), len(y))


def candidate(row):
    projects = row.get("projects", [])
    goals = row.get("goals", [])
    return dict(
        topics=list(dict.fromkeys(projects[:2] + goals[:4] + row.get("topics", [])))[:8],
        context=row.get("context"),
        projects=projects,
        goals=goals,
    )


def resolve(points, left, right, title, companion=None):
    """Each context contributes at most one vote per frame, not per duplicate reference."""
    groups = defaultdict(dict)
    for row in points:
        if left <= row["at"] and row["at"] + 1 <= right:
            key = (
                row.get("kind", "activity_context"),
                row.get("context") or row.get("ref"),
                tuple(row.get("goals", ())),
                tuple(row.get("projects", ())),
            )
            groups[key][row["at"]] = row
    if not groups:
        return {}
    ranks = []
    support = Counter()
    scopes = defaultdict(set)
    primary = defaultdict(set)
    for (kind, *_), observations in groups.items():
        row = next(iter(observations.values()))
        project = row.get("projects", [])
        goals = row.get("goals", [])
        if not project and not goals:
            continue
        timed = set(w for r in observations.values() for w in r.get("timed", []))
        words = project + goals
        matches = [w for w in words if len(w) >= 3 and normalize(w) in normalize(title)]
        count = len(observations)
        n = row.get("frames", 1)
        weight = WEIGHT.get(kind, 1) * (1 + math.log2(count) * 0.35)
        if row.get("direct") or not row["merged"]:
            weight *= 3
        elif n > 8:
            weight *= 0.72
        if matches:
            weight *= 1.9
        if timed:
            weight *= 1.4
        for i, w in enumerate(project):
            support[w] += weight / (i + 1) ** 1.6
            scopes[w].add(kind)
            if i == 0:
                primary[w].add(kind)
        ranks.append((weight, kind, row, count, matches or timed))
    if not ranks:
        return {}
    # Prefer independent sources converging on a subject. A long mixed
    # summary alone can neither identify a task nor overrule the foreground.
    project_order = sorted(support, key=lambda p: (-len(primary[p]), -support[p], p))
    chosen_project = project_order[0] if project_order else None
    eligible = []
    for weight, kind, row, count, anchor in ranks:
        goals = row.get("goals", [])
        subjects = row.get("projects", [])
        if not goals:
            continue
        agree = chosen_project in subjects and len(scopes[chosen_project]) >= 2
        other = any(
            k != kind and any(related(x, y) for x in goals[:3] for y in r.get("goals", [])[:3])
            for _, k, r, _, _ in ranks
        )
        if row["merged"] and not (anchor or agree or other or (count >= 2 and row["frames"] <= 5)):
            continue
        if agree:
            weight *= 1.65 if subjects[0] == chosen_project else 1.1
            if len(primary[chosen_project]) >= 2 and subjects[0] == chosen_project:
                weight *= 1.6
            if any(normalize(subject) in normalize(g) for subject in subjects for g in goals):
                weight *= 1.25
        if other:
            weight *= 1.3
        eligible.append((weight, row, count, bool(anchor)))
    if not eligible:
        return {}
    eligible.sort(key=lambda a: (-a[0], a[1].get("goals", [])))
    best = eligible[0]
    via = "逐图识别" if not best[1]["merged"] else "上下文推断"
    # A novel goal is eligible even without a historical task or matching
    # window title. Ask the companion to resolve genuinely competing hypotheses.
    if len(eligible) > 1 and best[1]["merged"] and eligible[1][0] > 0.72 * best[0] and companion:
        options = [candidate(t[1]) for t in eligible[:4]]
        extra = list(
            dict.fromkeys(w for _, _, r, _, _ in ranks for w in r.get("timed", []) + r.get("topics", [])[:2])
        )
        clues = list(dict.fromkeys([*project_order[:2], *extra]))[:8]
        if clues:
            reply = companion.choose({"topics": clues, "resolve": True}, options)
            if reply and 0 <= reply["choice"] < len(options):
                best = eligible[reply["choice"]]
                via = reply["via"]
    _, row, hits, anchor = best
    result = candidate(row)
    subjects = row.get("projects", [])
    if subjects and (chosen_project not in subjects or len(scopes[chosen_project]) < 2):
        chosen_project = subjects[0]
    if not subjects:
        # Do not weld the goal from one visible task to a different product
        # mentioned elsewhere on a mixed screen.
        chosen_project = next(
            (p for p in project_order if any(normalize(p) in normalize(g) for g in row["goals"])), None
        )
    goals = row["goals"]

    # Prefer an object-specific label shared with another type over a generic action.
    def rank_goal(item):
        i, g = item
        agreement = sum(
            1
            for _, kind, r, _, _ in ranks
            if kind != row["kind"] and any(related(g, t) for t in r.get("goals", [])[:4])
        )
        return (
            min(2, agreement)
            + int(g in row.get("timed", []))
            + int(any(normalize(p) in normalize(g) for p in subjects))
            + int(normalize(g) in normalize(title))
            - 0.2 * i
        )

    goal = max(enumerate(goals), key=rank_goal)[1]
    result.update(
        goal=goal,
        project=chosen_project,
        merged=row["merged"],
        via=via,
        hits=hits,
        roles=sorted({r[1] for r in ranks}),
        anchor=anchor,
        contested=len(eligible) > 1 and eligible[1][0] > 0.72 * eligible[0][0],
    )
    return result
