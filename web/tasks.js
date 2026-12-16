"use strict";
const TaskBook = (() => {
  let data,
    day,
    panel,
    dialog,
    list,
    mode = "任务",
    expanded = false,
    filter = "";
  const fmt = (s) =>
    s >= 3600
      ? Math.floor(s / 3600) + " 小时 " + Math.floor((s % 3600) / 60) + " 分"
      : s >= 60
        ? Math.floor(s / 60) + " 分 " + Math.floor(s % 60) + " 秒"
        : Math.round(s * 10) / 10 + " 秒";
  const clock = (t) => new Date(t * 1000).toTimeString().slice(0, 8);
  const hints = { qwen: "内网判断", vector: "向量匹配" };
  const row = (...children) => {
    const r = element("div", "wb-line");
    r.append(...children);
    return r;
  };
  const txt = (s, cls = "") => element("span", cls, s);
  const dim = (s) => txt(s, "wb-dim");
  const btn = (s, act, cls = "wb-btn") => button(s, cls, act);
  function field(name, value = "") {
    const input = element("input");
    input.placeholder = name;
    input.value = value;
    input.maxLength = 80;
    input.setAttribute("aria-label", name);
    return input;
  }
  function modal(title) {
    const head = row(
      element("h2", null, title),
      btn("关闭", () => dialog.close()),
    );
    head.classList.add("wb-head");
    dialog.replaceChildren(head, element("div", "wb-error"));
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
  }
  function error(e) {
    dialog.querySelector(".wb-error").textContent = e.message;
  }
  function operations(ops) {
    const block = element("div", "wb-ops");
    for (const o of ops) {
      const r = element("div", "wb-op");
      const task = data.catalog[o.task]?.name || "";
      r.append(
        dim(clock(o.start)),
        txt(appName(o.app)),
        txt([task, o.step, ...o.topics.filter((word) => !task.includes(word)).slice(0, 2)].filter(Boolean).join(" · ")),
        dim((hints[o.via] || o.via) + (o.evidence?.hits ? " · " + o.evidence.hits + " 个采集点" : "")
          + (o.evidence?.contested ? " · 存在分歧" : "") + (o.interrupted ? " · 中断" : "")),
        txt(fmt(o.seconds)),
      );
      block.append(r);
    }
    return block;
  }
  async function detail(t) {
    modal(t.name);
    const current = day;
    dialog.append(row(txt(t.project, "wb-tag"), dim("累计 " + fmt(t.total))));
    try {
      const record = await api("/api/tasks/" + t.id);
      if (current !== day || !dialog.open) return;
      if (record.related.length) dialog.append(dim("关联项目 · " + record.related.join("、")));
      for (const d of record.days) {
        const fold = element("details");
        fold.open = d.day === day;
        fold.append(element("summary", null, d.day + "　" + fmt(d.seconds) + "　" + d.interruptions + " 次中断"));
        if (d.expired) fold.append(dim("仅保留汇总"));
        else {
          fold.append(operations(d.ops));
        }
        dialog.append(fold);
      }
    } catch (e) {
      error(e);
    }
  }
  function taskRow(t, peak) {
    const b = btn("", () => detail(t), "wb-task");
    const title = element("div", "wb-name");
    title.append(txt(t.name), dim(t.apps.slice(0, 4).map(appName).join(" · ")));
    const bar = element("div", "wb-meter");
    const fill = element("div");
    fill.style.width = Math.max(1, (100 * t.seconds) / peak) + "%";
    bar.append(fill);
    b.append(
      title,
      txt(t.project, "wb-project"),
      bar,
      txt(fmt(t.seconds), "wb-number"),
      dim(t.interruptions + " 次中断"),
      txt("›", "wb-next"),
    );
    if (t.unknown) b.classList.add("wb-uncertain");
    return b;
  }
  function draw() {
    list.replaceChildren();
    let rows = data.tasks.filter((t) =>
      [t.name, t.project, ...t.related, ...t.apps].join(" ").toLowerCase().includes(filter.toLowerCase()),
    );
    if (mode === "项目") {
      const projects = new Set(rows.flatMap((t) => [t.project, ...t.related]));
      for (const name of projects) {
        const group = element("details");
        const own = rows.filter((t) => t.project === name),
          linked = rows.filter((t) => t.related.includes(name));
        group.append(
          element(
            "summary",
            null,
            name + "　" + fmt(own.reduce((s, t) => s + t.seconds, 0)) + " · " + own.length + " 项任务",
          ),
        );
        for (const t of own) group.append(taskRow(t, own[0].seconds));
        if (linked.length) group.append(dim("仅关联 · 不计入本项目"));
        for (const t of linked) group.append(btn(t.name + " ↗", () => detail(t)));
        list.append(group);
      }
    } else if (mode === "操作记录") {
      const ops = data.ops.filter(
        (o) =>
          !filter ||
          [o.app, data.catalog[o.task]?.name, ...o.topics].join(" ").toLowerCase().includes(filter.toLowerCase()),
      );
      if (ops.length) list.append(operations(ops));
    } else if (mode === "Agent 回合") {
      const labels = {
        same: "同任务",
        parallel: "其他任务",
        work: "工作目标未确定",
        unknown: "待识别",
        distraction: "疑似干扰",
        away: "离席或线下",
        gap: "缺记录",
        other: "其他",
      };
      list.append(
        dim(
          "累计执行 " +
            fmt(data.runtime) +
            " · 实际覆盖 " +
            fmt(data.coverage) +
            " · 并发重叠已去重，执行时间不计入人的投入。",
        ),
      );
      for (const r of [...data.rounds].reverse()) {
        const line = row(
          txt(r.agent, "wb-tag"),
          dim(clock(r.start) + " – " + (r.end ? clock(r.end) : "未配对")),
          txt(r.end ? fmt(r.end - r.start) : "耗时未知"),
          dim(r.phase === "blocked_waiting" ? "请求确认" : r.end ? "回合结束" : "缺少结束事件"),
        );
        const part = element("div", "wb-period");
        if (r.task && data.catalog[r.task]) line.append(txt(data.catalog[r.task].name));
        if (r.interruptions) line.append(dim(r.interruptions + " 次中断"));
        part.append(
          line,
          dim(
            Object.entries(r.activity || {})
              .map(([k, s]) => labels[k] + " " + fmt(s))
              .join("　"),
          ),
        );
        list.append(part);
      }
      if (!data.rounds.length) list.append(element("p", "wb-dim", "本日没有可识别的 Agent 回合。"));
    } else {
      for (const t of rows.slice(0, expanded ? rows.length : 5)) list.append(taskRow(t, rows[0].seconds));
      if (rows.length > 5)
        list.append(
          btn(expanded ? "收起任务" : "查看全部 " + rows.length + " 项任务", () => {
            expanded = !expanded;
            draw();
          }),
        );
    }
    if (!list.children.length) list.append(dim(data.expired ? "仅保留汇总" : "没有匹配的记录"));
  }

  function render(report) {
    panel = $("task-book");
    dialog = $("work-dialog");
    data = report?.task_book;
    $("task-breakdown").hidden = !data;
    $("task-details").hidden = !!data;
    if (!data) return;
    if (dialog.open) dialog.close();
    if (day !== report.date) {
      expanded = false;
      filter = "";
      mode = "任务";
    }
    day = report.date;
    const total = data.tasks.reduce((s, t) => s + t.seconds, 0);
    const unknown = data.tasks.reduce((s, t) => s + t.unknown, 0);
    const bar = row(element("h2", null, "任务与 Agent 回合"), txt(data.connection, "wb-online"));
    bar.classList.add("wb-head");
    const picker = field("选择复盘日期", day);
    picker.type = "date";
    picker.max = state.dates.days.at(-1).date;
    picker.onchange = () => {
      if (picker.value && picker.value <= picker.max) load(picker.value, true);
    };
    bar.append(picker);
    const stats = row(
      txt(fmt(total) + " 投入"),
      dim(
        "待识别 " +
          fmt(unknown) +
          (total ? " · 主题覆盖 " + Math.round(((total - unknown) * 100) / total) + "%" : ""),
      ),
      dim("后台执行覆盖 " + fmt(data.coverage)),
      txt("当前评分 " + (data.score ?? "—"), "wb-tag"),
    );
    stats.classList.add("wb-stats");
    const nav = row();
    nav.classList.add("wb-nav");
    list = element("div", "wb-list");
    const search = field("筛选项目、任务或应用", filter);
    search.oninput = () => {
      filter = search.value;
      draw();
    };
    for (const name of ["任务", "项目", "操作记录", "Agent 回合"]) {
      const control = btn(
        name,
        () => {
          mode = name;
          render(report);
        },
        "wb-tab",
      );
      control.setAttribute("aria-pressed", String(mode === name));
      nav.append(control);
    }
    if (mode !== "Agent 回合") nav.append(search);
    const compare = data.comparison;
    const summary = [];
    if (compare?.total) {
      const pct = (n) => (100 * n / compare.total).toFixed(1) + "%";
      summary.push(row(dim(
        "共同前台时间 " + fmt(compare.total) +
        " · 有工作主题的时间占比　文本 " + pct(compare.text) +
        "　MineContext " + pct(compare.mine) + "　仅作对照，不代表准确率"
      )));
    }
    panel.replaceChildren(bar, stats, ...summary, nav, list);
    if (data.unattributed)
      panel.append(element("p", "wb-foot", data.unattributed + " 次中断缺少直接前序任务，单独保留。"));
    draw();
    if (data.stale) panel.append(element("p", "wb-foot", "当前未读到有效记录，保留上次复盘。"));
    if (data.expired) panel.append(element("p", "wb-foot", "已超过 90 天，当前日期仅保留汇总。"));
  }
  return { render };
})();
