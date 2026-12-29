"""Use repeated activity and page sequences to refine a foreground task.
No raw URLs, chat contents or arbitrary window captions go into the ledger.
"""

import re
from collections import Counter, defaultdict

from aw_agent_focus.analyzer import SWITCH_GAP, covers, task_evidence, fingerprint

NAVIGATION = {
    "首页",
    "主页",
    "工作台",
    "登录",
    "统一登录",
    "系统登录",
    "流程表单",
    "详情",
    "表单详情",
    "流程详情",
    "审批详情",
    "单据详情",
    "明细",
    "列表",
    "表单",
    "工作首页",
    "详情页",
}
MODULE = re.compile(r"([一-龥]{2,10})(管理|查询|列表|台账|中心)$")
PRODUCT = re.compile(r"([一-龥]{2,12})\s*[-|·—]\s*([a-zA-Z][a-zA-Z0-9_-]{1,22})$")
SENSITIVE = re.compile(r"密码|密钥|验证码|联系人|私聊|收件人|聊天|机密|token|secret|password", re.I)


def portal_page(w):
    if not w.rule_target or w.rule_target[0] != "domain" or not w.work or w.generic_title:
        return None
    text = w.title.partition(" / ")[2]
    match = PRODUCT.fullmatch(text)
    if not match or SENSITIVE.search(text) or task_evidence(w)["ids"]:
        return None
    label, product = match.groups()
    module = MODULE.fullmatch(label)
    if not module and label not in NAVIGATION:
        return None
    return w.rule_target[1], product, label, module[1] if module else ""


def refine_operations(rows, steps, barriers, protected, groups, meta, register, links, changes, excluded):
    """Only repair boundaries touching a reassigned operation."""
    if not rows:
        return
    indexed = {w.start: i for i, w in enumerate(steps)}
    windows = [steps[indexed[r["start"]]] if r["start"] in indexed else None for r in rows]
    changed = set()

    def available(i):
        w = windows[i]
        return (
            w
            and rows[i]["start"] not in protected
            and rows[i]["via"] != "人工纠正"
            and not w.distraction
            and not w.aux
            and not excluded(w)
            and not covers(barriers, w.start, w.end)
            and not task_evidence(w)["ids"]
        )

    def adjacent(i, j, gap=5):
        a, b = rows[i], rows[j]
        return (
            0 <= b["start"] - a["end"] <= gap
            and b["start"] not in protected
            and not covers(barriers, a["end"], b["start"])
        )

    def assign(i, task, via, step):
        rows[i].update(task=task, known=True, work=True, kind="work", via=via, step=step)
        changed.add(i)

    valid = {i for i in range(len(rows)) if available(i)}
    pages = [portal_page(w) if i in valid else None for i, w in enumerate(windows)]
    # A portal's login and detail forms are steps of its one recurring module.
    # Different business modules or issue identifiers must not be combined.
    modules = {}
    i = 0
    while i < len(rows):
        page = pages[i]
        if not page:
            i += 1
            continue
        j = i + 1
        names = Counter([page[3]] if page[3] else [])
        while j < len(rows) and pages[j] and pages[j][:2] == page[:2] and adjacent(j - 1, j):
            name = pages[j][3]
            if name and names and name not in names:
                break
            if name:
                names[name] += 1
            j += 1
        if names:
            subject, count = names.most_common(1)[0]
            key = (*page[:2], subject)
            previous = modules.get(key)
            returning = (
                previous is not None
                and rows[i]["start"] - previous <= 180
                and not covers(barriers, previous, rows[i]["start"])
            )
            forms = any(p[2].endswith(("详情", "表单", "明细")) for p in pages[i:j])
            if (count >= 2 or forms or returning) and not any(
                r["topics"] and subject not in meta[r["task"]]["name"] for r in rows[i:j]
            ):
                product = page[1]
                task = register("browse:" + ":".join(key), f"查看 {product} {subject}", product)
                for pos in range(i, j):
                    assign(pos, task, "页面联动", pages[pos][2])
                modules[key] = rows[j - 1]["end"]
        i = j

    # The browser product must be independently visible in the same
    # MineContext record as the active, explicitly named work window.
    products = defaultdict(set)
    resource_keys = {g["context"]: set(g["keys"]) for g in groups}
    for g in groups:
        if g["kind"] in ("activity_context", "state_context"):
            for t in g["times"]:
                products[t].update(p.casefold() for p in g["projects"] if len(p) >= 4)
    bridges = defaultdict(list)
    references = defaultdict(list)
    for i, r in enumerate(rows):
        if not r["known"] or i not in valid:
            continue
        w = windows[i]
        if (
            w.rule_target
            and w.rule_target[0] == "domain"
            and w.rule_target[1] in {"127.0.0.1", "localhost", "::1"}
            and "AW Agent Focus" in w.title
        ):
            r["step"] = "AW Agent Focus"
        if r["via"] == "目标延续":
            references[w.context].append(i)
        if r["via"] == "关联资料":
            host = w.rule_target[1] if w.rule_target else ""
            # Only public product names, with no host subdomains, query or path.
            name = host.split(".")[-2] if "." in host else ""
            keys = resource_keys.get(r.get("context"), set())
            for token in re.findall(r"[a-zA-Z0-9-]+", w.title.partition(" / ")[2]) + [name]:
                if not re.fullmatch(r"[a-zA-Z0-9-]{4,22}", token) or re.search(r"\d{5}|^\d+$", token):
                    continue
                if fingerprint(token.lower()) in keys or token.lower() == name.lower():
                    r["step"] = token
                    break
        if w.ai_task and w.ai_task[0] == "ai" and not w.generic_title and " / " in w.title:
            for t, subjects in products.items():
                if w.start <= t < w.end:
                    for product in subjects:
                        bridges[product].append(i)
    for i, r in enumerate(rows):
        if i not in valid or i in changed:
            continue
        w = windows[i]
        page = pages[i]
        if page and r["seconds"] <= 60 and not r["topics"] and page[1].casefold() in bridges:
            matches = set()
            for j in bridges[page[1].casefold()]:
                a, b = sorted([j, i])
                if b - a > 3 or rows[b]["start"] - rows[a]["end"] > 20:
                    continue
                if all(k in valid and adjacent(k, k + 1) for k in range(a, b)) and all(
                    rows[k]["task"] in (r["task"], rows[j]["task"])
                    or (not rows[k]["known"] and rows[k]["seconds"] <= 3)
                    for k in range(a + 1, b)
                ):
                    matches.add(rows[j]["task"])
            if len(matches) == 1:
                assign(i, matches.pop(), "跨应用核对", page[1] + " · " + page[2])
        if r["known"] or r["topics"] or r["seconds"] > 60:
            continue
        # Extend a one-sided return only when this same generic window has
        # already been paired with the same references in the local sequence.
        if w.context not in references:
            continue
        choices = set()
        for j in (i - 1, i + 1):
            if not 0 <= j < len(rows) or rows[j]["via"] != "关联资料" or not adjacent(min(i, j), max(i, j)):
                continue
            for k in references[w.context]:
                if (
                    rows[j]["task"] == rows[k]["task"]
                    and abs(rows[k]["start"] - w.start) <= 180
                    and not covers(barriers, min(w.start, rows[k]["start"]), max(w.end, rows[k]["end"]))
                ):
                    choices.add(rows[j]["task"])
        if len(choices) == 1:
            assign(i, choices.pop(), "返回关联窗口", "查看与回复")

    for i in range(1, len(rows)):
        prev, cur = rows[i - 1], rows[i]
        if not {i - 1, i}.intersection(changed) or cur["start"] in protected or cur["start"] not in indexed:
            continue
        n = indexed[cur["start"]]
        same = prev["task"] == cur["task"]
        linked = all(x["work"] and x["known"] for x in (prev, cur)) and adjacent(
            i - 1, i, SWITCH_GAP if same else 5
        )
        cur["linked"] = same and linked
        (links.add if cur["linked"] else links.discard)(n)
        (changes.add if linked and not same else changes.discard)(n)
