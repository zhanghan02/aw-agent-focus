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
  function select(items, label) {
    const el = element("select");
    el.setAttribute("aria-label", label);
    for (const [value, title] of items) el.append(new Option(title, value));
    return el;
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
  async function save(action, details = {}) {
    if (state.saving) return;
    state.saving = true;
    try {
      await api("/api/task-assignments", {
        date: day,
        action,
        revision: data.revision,
        request: crypto.randomUUID(),
        ...details,
      });
      dialog.close();
      state.reports.clear();
      await load(day, true);
    } catch (e) {
      error(e);
    } finally {
      state.saving = false;
    }
  }
  function correct(ops) {
    if (!ops.length) return;
    modal("调整操作归属");
    const ids = ops.map((o) => o.id);
    const targets = Object.entries(data.catalog)
      .filter(([, m]) => !m.name.includes("待识别") && m.name !== "沟通片段")
      .map(([id, m]) => [id, m.project + "  /  " + m.name])
      .sort((a, b) => a[1].localeCompare(b[1]));
    const target = select([["", "拆成新任务"], ...targets], "已有任务");
    const project = field("主项目", data.catalog[ops[0].task]?.project || "");
    const name = field("新任务名称");
    const fields = row(project, name);
    target.onchange = () => (fields.hidden = !!target.value);
    dialog.append(
      dim("已选 " + ops.length + " 条 · " + fmt(ops.reduce((s, o) => s + o.seconds, 0)) + "，原始窗口记录保留。"),
      target,
      fields,
      row(
        btn(
          "保存并重算",
          () =>
            save(target.value ? "move" : "new", {
              target: target.value,
              ids,
              project: project.value,
              name: name.value,
            }),
          "wb-btn wb-primary",
        ),
        btn("撤销上一次纠正", () => save("undo", { ids })),
      ),
    );
  }
  function rename(t) {
    modal("修改任务和项目");
    const name = field("任务名称", t.name),
      project = field("主项目", t.project),
      links = field("关联项目，以逗号分隔", t.related.join("，"));
    dialog.append(dim("影响所有日期 · " + t.project + " · 共 " + fmt(t.total) + "。关联项目不重复计时。"));
    for (const f of [name, project, links]) dialog.append(dim(f.placeholder), f);
    dialog.append(
      btn(
        "保存并重算",
        () =>
          save("rename", {
            target: t.id,
            name: name.value,
            project: project.value,
            related: links.value.split(/[,，]/),
          }),
        "wb-btn wb-primary",
      ),
    );
  }
  function operations(ops, editable = true) {
    const block = element("div", "wb-ops"),
      chosen = new Set();
    const edit = btn("选中后改归属", () => correct([...chosen]));
    edit.disabled = true;
    if (editable) block.append(row(edit, dim("可多选、拆分或合并到已有任务")));
    for (const o of ops) {
      const r = element("label", "wb-op");
      if (editable) {
        const box = element("input");
        box.type = "checkbox";
        box.onchange = () => {
          if (box.checked) chosen.add(o);
          else chosen.delete(o);
          edit.disabled = !chosen.size;
          edit.textContent = chosen.size ? "调整 " + chosen.size + " 条" : "选中后改归属";
        };
        r.append(box);
      }
      const task = data.catalog[o.task]?.name || "";
      r.append(
        dim(clock(o.start)),
        txt(appName(o.app)),
        txt(o.topics.join(" · ") || task),
        dim((hints[o.via] || o.via) + (o.interrupted ? " · 中断" : "")),
        txt(fmt(o.seconds)),
      );
      block.append(r);
    }
    return block;
  }
  async function detail(t) {
    modal(t.name);
    const current = day;
    dialog.append(
      row(
        txt(t.project, "wb-tag"),
        dim("累计 " + fmt(t.total)),
        btn("改名与项目", () => rename(t)),
      ),
    );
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
          if (d.day !== day)
            fold.append(
              btn("切换到当天纠正", () => {
                dialog.close();
                load(d.day, true);
              }),
            );
          fold.append(operations(d.ops, d.day === day));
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
    title.append(txt(t.name), dim(t.apps.slice(0, 4).map(appName).join(" · ") + (t.manual ? " · 已纠正" : "")));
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
        work: "工作",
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

  function sample() {
    modal("独立抽查 · " + day);
    const pool = data.ops.filter(
      (o) => o.seconds >= 3 && o.via !== "人工纠正" && (o.work || o.kind === "distraction"),
    );
    const pick = [];
    for (const f of [
      (o) => !o.known,
      (o) => o.topics.length,
      (o) => o.linked,
      (o) => o.interrupted,
      (o) => o.kind === "distraction",
      (o) => data.tasks.find((t) => t.id === o.task && t.total > t.seconds),
    ]) {
      const op = pool.find((o) => !pick.includes(o) && f(o));
      if (op) pick.push(op);
    }
    const rest = pool.filter((o) => !pick.includes(o));
    const count = Math.min(rest.length, 10 - pick.length);
    for (let i = 0; i < count; i++) pick.push(rest[Math.floor(((i + 0.5) * rest.length) / count)]);
    if (!pick.length) {
      dialog.append(dim("当前日期没有足够的片段，请选择有记录的工作日。"));
      return;
    }
    dialog.append(dim("先根据时间和应用回忆主项目、任务与中断情况。答案仅在当前窗口对照，勿填聊天原文或隐私。"));
    const items = pick.map((o) => {
      const input = field("项目和任务，记不清可留空");
      const interrupted = select(
        [
          ["?", "不确定"],
          ["yes", "有中断"],
          ["no", "无中断"],
        ],
        "是否中断",
      );
      const group = element("div", "wb-period");
      group.append(row(txt(clock(o.start)), txt(appName(o.app)), dim(fmt(o.seconds))), row(input, interrupted));
      dialog.append(group);
      return { o, input, interrupted, group };
    });
    dialog.append(
      btn(
        "显示预测并核对",
        (e) => {
          e.currentTarget.remove();
          for (const item of items) {
            const { o, group } = item,
              t = data.catalog[o.task];
            item.input.disabled = item.interrupted.disabled = true;
            item.decision = select(
              [
                ["unsure", "记不清"],
                ["correct", "归类和中断正确"],
                ["project", "主项目有误"],
                ["task", "任务有误或未识别"],
                ["break", "中断有误"],
              ],
              "核对结论",
            );
            group.append(
              row(
                txt(t.project + " / " + t.name + " · " + (o.interrupted ? "发生中断" : "无后续中断")),
                item.decision,
              ),
            );
          }
          dialog.append(
            btn(
              "保存本次抽查",
              () =>
                save("audit", {
                  results: items.map((i) => ({
                    id: i.o.id,
                    answer: i.decision.value,
                    predicted: i.o.task,
                    seconds: i.o.seconds,
                    interrupted: !!i.o.interrupted,
                    interrupt_error:
                      i.interrupted.value !== "?" && (i.interrupted.value === "yes") !== !!i.o.interrupted,
                    name: data.catalog[i.o.task].name,
                    project: data.catalog[i.o.task].project,
                  })),
                }),
              "wb-btn wb-primary",
            ),
          );
        },
        "wb-btn wb-primary",
      ),
    );
  }
  async function audit() {
    modal("真实片段抽查");
    try {
      const a = await api("/api/tasks/audit");
      dialog.append(dim("两个工作日各约 10 段。记不清的样本单列，不用纠正后的数据代替原始预测。"));
      for (const [d, items] of Object.entries(a.days)) {
        const valid = items.filter((i) => i.answer !== "unsure"),
          correct = valid.filter((i) => i.answer === "correct");
        const count = (key) => valid.filter((i) => i.answer === key).length;
        const wrong = valid
          .filter((i) => ["task", "project"].includes(i.answer))
          .reduce((s, i) => s + i.seconds, 0);
        dialog.append(
          row(
            txt(d),
            dim(
              "可核对 " + valid.length + " · 一致 " + correct.length + " · 不确定 " + (items.length - valid.length),
            ),
          ),
          dim(
            "主项目有误 " +
              count("project") +
              " · 任务有误 " +
              count("task") +
              " · 中断有误 " +
              count("break") +
              " · 错归时长 " +
              fmt(wrong),
          ),
          dim(
            "样本有主题线索 · 原规则 " +
              items.filter((i) => i.original).length +
              " 段 / 新归类 " +
              items.filter((i) => i.known).length +
              " 段",
          ),
        );
      }
      const work = Object.values(a.days)
        .flat()
        .filter((i) => i.work && i.answer !== "unsure");
      if (work.length)
        dialog.append(
          dim(
            "工作样本 " +
              work.length +
              " 段 · 主项目正确 " +
              work.filter((i) => i.project_known && i.answer !== "project").length +
              " · 任务正确 " +
              work.filter((i) => i.known && ["correct", "break"].includes(i.answer)).length +
              " · 中断误判 " +
              work.filter((i) => i.interrupt_error || i.answer === "break").length +
              "。仅代表本次抽样。",
          ),
        );
      if (!a.days[day]) dialog.append(btn("抽查 " + day, sample, "wb-btn wb-primary"));
      else dialog.append(dim("当天已保存。可切换到另一个工作日抽查。"));
      if (
        data.active ||
        Object.values(a.days).filter((items) => items.some((i) => i.answer !== "unsure")).length >= 2
      )
        dialog.append(
          btn(data.active ? "恢复原评分" : "启用归类后的评分", () => save(data.active ? "preview" : "activate")),
        );
    } catch (e) {
      error(e);
    }
  }

  function render(report) {
    panel = $("task-book");
    dialog = $("work-dialog");
    data = report?.task_book;
    panel.hidden = !data;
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
    const bar = row(element("h2", null, "任务复盘"), txt(data.connection, "wb-online"), btn("抽查与评分", audit));
    bar.classList.add("wb-head");
    const picker = field("选择复盘日期", day);
    picker.type = "date";
    picker.max = state.dates.days.at(-1).date;
    picker.onchange = () => {
      if (picker.value && picker.value <= picker.max) load(picker.value, true);
    };
    bar.insertBefore(picker, bar.lastChild);
    if (data.expired) bar.lastChild.hidden = true;
    const stats = row(
      txt(fmt(total) + " 投入"),
      dim(
        "待识别 " +
          fmt(unknown) +
          (total ? " · 主题覆盖 " + Math.round(((total - unknown) * 100) / total) + "%" : ""),
      ),
      dim("后台执行覆盖 " + fmt(data.coverage)),
      txt((data.active ? "当前评分 " : "试算评分 ") + (data.score ?? "—"), "wb-tag"),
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
    panel.replaceChildren(bar, stats, nav, list);
    if (data.unattributed)
      panel.append(element("p", "wb-foot", data.unattributed + " 次中断缺少直接前序任务，单独保留。"));
    draw();
    if (data.stale) panel.append(element("p", "wb-foot", "当前未读到有效记录，保留上次复盘。"));
    if (data.expired) panel.append(element("p", "wb-foot", "已超过 90 天，当前日期仅保留汇总。"));
    if (data.conflicts)
      panel.append(
        element("p", "wb-foot", "有 " + data.conflicts + " 条历史纠正无法匹配变化后的片段，已保留原决定，请核对。"),
      );
    if (!data.active && !data.expired)
      panel.append(element("p", "wb-foot", "试算中 · 任务纠正会更新试算分，抽查前保留原评分。"));
  }
  return { render };
})();
