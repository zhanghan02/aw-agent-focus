"""Connect MineContext goals to foreground activity without client integrations."""

import re
from bisect import bisect_left
from collections import defaultdict

from aw_agent_focus.analyzer import covers, fingerprint, task_evidence
from aw_agent_focus.tasks.work_evidence import related


def page_keys(window):
    """Match the bridge's local equality keys using host labels and visible names."""
    if not window.rule_target or window.rule_target[0] != "domain":
        return set()
    host = window.rule_target[1].lower()
    # A local dashboard may be visible throughout an unrelated task.
    if host in {"localhost", "::1", "[::1]"} or host.startswith("127."):
        return set()
    keys = {p.lower() for p in window.rule_target[1].split(".") if len(p) >= 6}
    # Match an acronym in a technical title with a dimensional prefix
    # (2D/3D) only as a whole token, never an arbitrary substring.
    for match in re.finditer(
        r"(?<![a-z0-9])(?:2d|3d)[ -]?([a-z]{5,20})(?![a-z0-9])", window.title[:180], re.I
    ):
        keys.add(match[1].lower())
    for phrase in re.findall(r"[一-龥]{4,}", window.title[:180]):
        for i in range(len(phrase) - 3):
            keys.update(phrase[i : i + n] for n in range(4, min(16, len(phrase) - i) + 1))
    for phrase in re.findall(r"[a-z0-9]+(?: [a-z0-9]+)*", window.title.lower()):
        words = phrase.split()
        for i in range(len(words)):
            for n in range(1, min(4, len(words) - i) + 1):
                key = "".join(words[i : i + n])
                if 6 <= len(key) <= 48:
                    keys.add(key)
    return {fingerprint(k) for k in keys}


def goal_groups(groups):
    # A shared timestamp alone is insufficient on a multi-window desktop.
    support = defaultdict(list)
    for g in groups:
        if g["kind"] in ("state_context", "intent_context", "semantic_context"):
            for at in g["times"]:
                support[at].append(g)
    # Learn abbreviated goals only from paired records on this day.
    # A product qualifier also needs evidence on the target observation.
    aliases = defaultdict(set)
    for g in groups:
        if g["kind"] != "activity_context" or not g["goals"]:
            continue
        full = g["goals"][0]
        for at in g["times"]:
            for peer in support[at]:
                for name in peer["goals"][:2]:
                    if (
                        len(name) >= 6
                        and full.endswith(name)
                        and re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{2,22}", full[: -len(name)])
                    ):
                        aliases[name].add(full)
    for g in groups:
        if g["kind"] not in ("activity_context", "intent_context") or not g["goals"]:
            continue
        goal = g["goals"][0]
        if len(goal) < 5:
            continue
        peers = {
            p["context"]: p
            for at in g["times"]
            for p in support[at]
            if p["kind"] != g["kind"]
            and any(goal == other or related(goal, other) for other in p["goals"][:3])
        }
        if not peers:
            continue
        if len(aliases[goal]) == 1:
            full = next(iter(aliases[goal]))
            qualifier = full[: -len(goal)]
            if any(
                word.startswith(qualifier) and related(full, word)
                for at in g["times"]
                for p in support[at]
                for word in p["goals"][:2]
            ):
                goal = full
        keys = set(g["keys"]).intersection(k for p in peers.values() for k in p["keys"])
        # A reference list may live in the accompanying intent and semantic
        # records, while the activity describes only the current example.
        if keys and g["kind"] == "activity_context":
            for at in g["times"]:
                related_lists = [
                    set(p["keys"])
                    for p in support[at]
                    if p["context"] in peers and keys.intersection(p["keys"])
                ]
                for p in support[at]:
                    if p["kind"] == "semantic_context" and keys.intersection(p["keys"]):
                        for refs in related_lists:
                            if refs != set(p["keys"]):
                                keys.update(refs.intersection(p["keys"]))
        common = [p for p in g["projects"] if any(p in r["projects"] for r in peers.values())]
        yield dict(
            goal=goal,
            observed=g["kind"] == "activity_context",
            project=common[0] if len(common) == 1 else None,
            keys=keys,
            context=g["context"],
            times=sorted(g["times"]),
            topics=list(dict.fromkeys([goal, *common, *g["goals"]]))[:8],
            roles=sorted({g["kind"], *(p["kind"] for p in peers.values())}),
        )


def align_reference_names(candidates):
    """Expand an abbreviated goal only when two distinct references agree."""
    for item in candidates:
        label = re.sub(r"\s+", "", item["goal"])
        m = re.fullmatch(r"(诊断|评估|分析|调研|核对|排查)([A-Za-z][A-Za-z0-9_-]{2,}[一-龥]{4,})", label)
        if m:
            item["goal"] = m[2] + m[1]
    for item in candidates:
        name = item["goal"]
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{2,}[一-龥]{4,}", name):
            continue
        expansions = {
            other["goal"]
            for other in candidates
            if other["observed"]
            and other["project"] == item["project"]
            and other["goal"].startswith(name)
            and re.fullmatch(r"(?:能力)?(?:诊断|评估|分析|调研|核对|排查)", other["goal"][len(name) :])
            and len(item["keys"] & other["keys"]) >= 2
        }
        if len(expansions) == 1:
            item["goal"] = expansions.pop()


def goals_for_steps(steps, groups, barriers, companion, evidence, excluded):
    if not groups:
        return {}
    starts = [w.start for w in steps]
    eligible = {
        i
        for i, w in enumerate(steps)
        if not (
            w.distraction
            or w.aux
            or excluded(w)
            or covers(barriers, w.start, w.end)
            or task_evidence(w)["ids"]
        )
    }
    pages = {i: page_keys(steps[i]) for i in eligible}
    proposals = defaultdict(dict)
    candidates = list(goal_groups(groups))
    align_reference_names(candidates)
    for goal in candidates:
        # A cluster can span a long session, but only actual observations
        # renew it. Never paint the interval between the first and last frame.
        times = goal["times"]
        anchors, nearby = set(), {}
        for t in times:
            j = max(0, bisect_left(starts, t - 180) - 1)
            for i in range(j, bisect_left(starts, t + 180)):
                w = steps[i]
                if i not in eligible or w.end < t - 180 or covers(barriers, min(w.start, t), max(w.end, t)):
                    continue
                nearby.setdefault(i, set()).add(t)
                if pages[i] & goal["keys"]:
                    anchors.add(i)
        # A longer gap needs evidence on both sides and a matching page.
        for before, after in zip(times, times[1:]):
            if not 180 < after - before <= 1800 or covers(barriers, before, after):
                continue
            for i in range(bisect_left(starts, before), bisect_left(starts, after)):
                if i in eligible:
                    if pages[i] & goal["keys"]:
                        anchors.add(i)
                    nearby.setdefault(i, set()).update((before, after))
        for i, observations in nearby.items():
            w = steps[i]
            direct = any(w.start <= t < w.end for t in observations)
            if i in anchors:
                reason = "关联资料"
            elif (w.ai_task and w.ai_task[0] == "ai") or (
                not pages[i]
                and not (w.rule_target and w.rule_target[0] == "domain")
                and (w.generic_title or w.title.casefold() == w.app.casefold())
            ):
                # Corroborate a generic work surface by adjacent matched
                # pages or observations. Do not override an explicit title.
                if not (w.generic_title or w.title.casefold() == w.app.casefold() or goal["goal"] in w.title):
                    continue
                bracketed = (
                    i - 1 in anchors
                    and i + 1 in anchors
                    and w.duration <= 120
                    and w.start - steps[i - 1].end <= 5
                    and steps[i + 1].start - w.end <= 5
                    and not covers(barriers, steps[i - 1].end, steps[i + 1].start)
                )
                corroborated = any(
                    w.start <= p["at"] < w.end
                    and any(related(goal["goal"], term) for term in p.get("goals", [])[:2])
                    for p in evidence
                )
                near_page = any(abs(i - j) <= 2 and abs(w.start - steps[j].start) < 180 for j in anchors)
                if not bracketed and not (direct and corroborated and near_page):
                    continue
                reason = "目标延续"
            else:
                continue
            distance = min(max(0, w.start - t, t - w.end) for t in observations)
            score = (
                int(direct),
                int(goal["observed"]),
                min(3, len(observations)),
                len(goal["roles"]),
                -int(distance // 30),
            )
            key = (goal["goal"], goal["project"])
            if key not in proposals[i] or score > proposals[i][key][0]:
                proposals[i][key] = (
                    score,
                    dict(goal, via=reason, hits=len(observations)),
                )
    result = {}
    for i, choices in proposals.items():
        ranked = sorted(choices.values(), key=lambda c: c[0], reverse=True)
        if len(ranked) == 1 or ranked[0][0] > ranked[1][0]:
            result[i] = ranked[0][1]
        else:
            options = [v for k, v in ranked[:4] if k == ranked[0][0]]
            # Request a decision only with independent cues from this window.
            cues = [p for p in evidence if steps[i].start <= p["at"] < steps[i].end and p.get("topics")]
            if cues:
                reply = companion.choose(cues[0], options)
                if reply and 0 <= reply["choice"] < len(options):
                    result[i] = options[reply["choice"]]
    return result
