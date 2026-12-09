
"use strict";

const $ = id => document.getElementById(id);
const svgNamespace = "http://www.w3.org/2000/svg";
const kinds = {
  deep_focus: "深水区",
  normal_work: "常规工作",
  thrashing_burst: "闪切密集",
  distraction_glance: "干扰闪看",
  offline_meeting: "线下讨论",
};
const state = { dates: null, day: null, request: 0, loading: false, saving: false };
const number = (value, digits = 1) => Number.isFinite(value)
  ? value.toLocaleString("zh-CN", { maximumFractionDigits: digits }) : "—";
const percent = value => Number.isFinite(value) ? number(value) + "%" : "—";
const shortDate = value => value.slice(5);
const cap = (value, low, high) => Math.max(low, Math.min(high, value));
const peak = values => Math.max(1, ...values.filter(Number.isFinite));
const time = epoch => new Date(epoch * 1000).toLocaleTimeString("zh-CN", {
  hour: "2-digit", minute: "2-digit", hour12: false,
});

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content != null) node.textContent = content;
  return node;
}

function graphic(tag, attrs, content) {
  const node = document.createElementNS(svgNamespace, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (content != null) node.textContent = content;
  return node;
}

function svgChart(width, height, description) {
  return graphic("svg", { viewBox: "0 0 " + width + " " + height, role: "group", "aria-label": description });
}

function button(label, className, action) {
  const node = element("button", className, label);
  node.type = "button";
  if (action) node.addEventListener("click", action);
  return node;
}

function empty(container, message) {
  container.replaceChildren(element("p", "empty", message));
}

function hideTooltip() {
  $("tooltip").hidden = true;
}

function tooltipFor(target, lines) {
  const tip = $("tooltip");
  const show = event => {
    tip.textContent = lines;
    tip.hidden = false;
    const anchor = target.getBoundingClientRect();
    const x = event.type.startsWith("pointer") ? event.clientX + 12 : anchor.left;
    const y = event.type.startsWith("pointer") ? event.clientY + 14 : anchor.bottom + 7;
    tip.style.left = cap(x, 8, innerWidth - tip.offsetWidth - 8) + "px";
    tip.style.top = cap(y, 8, innerHeight - tip.offsetHeight - 8) + "px";
  };
  target.setAttribute("aria-label", lines.replace(/\n/g, "，"));
  if (!target.hasAttribute("tabindex") && target.tagName !== "BUTTON") target.setAttribute("tabindex", "0");
  target.addEventListener("pointerenter", show);
  target.addEventListener("pointermove", show);
  target.addEventListener("pointerleave", hideTooltip);
  target.addEventListener("focus", show);
  target.addEventListener("blur", hideTooltip);
  target.addEventListener("click", show);
}

function feedback(message = "", error = false) {
  const notice = $("feedback");
  notice.textContent = message;
  notice.hidden = !message;
  notice.classList.toggle("error", error);
}

async function api(path, payload) {
  const response = await fetch(path, payload === undefined ? { cache: "no-store" } : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  const body = await response.json();
  if (!response.ok || body.ok === false) {
    throw new Error(typeof body.error === "string" ? body.error : "HTTP " + response.status);
  }
  return body;
}

async function load(date, refreshDates = false, restoreDayFocus = false) {
  const request = ++state.request;
  state.loading = true;
  $("refresh").disabled = true;
  feedback();
  try {
    const dates = refreshDates ? await api("/api/dates") : state.dates;
    const selected = dates.days.some(day => day.date === date) ? date : dates.selected_date;
    const day = selected ? await api("/api/day?date=" + encodeURIComponent(selected)) : null;
    if (request !== state.request) return false;
    state.dates = dates;
    state.day = day;
    render();
    if (restoreDayFocus) $("dates").querySelector('[aria-pressed="true"]')?.focus();
    return true;
  } catch (error) {
    if (request === state.request) {
      if (!state.day) $("diagnosis").textContent = "暂时无法读取注意力数据。";
      feedback("加载失败，请检查本地服务后刷新。" + (error.message ? " " + error.message : ""), true);
    }
    return false;
  } finally {
    if (request === state.request) {
      state.loading = false;
      $("refresh").disabled = state.saving;
    }
  }
}

function selectDate(date) {
  if (!state.saving && (state.day?.date !== date || state.loading)) load(date, false, true);
}

function renderDates() {
  const dates = $("dates");
  const { days, mode, aw_healthy, aw_url } = state.dates;
  const badge = $("mode");
  badge.className = "mode " + (mode === "demo" ? "demo" : aw_healthy ? "live" : "offline");
  badge.textContent = mode === "demo" ? "DEMO 演示模式" : "LIVE · ActivityWatch " + (aw_healthy ? "在线" : "离线");
  badge.title = mode === "live" ? aw_url || "" : "";
  const maxFocus = peak(days.map(day => day.deep_focus_minutes));
  const maxOpens = peak(days.map(day => day.distraction_opens));
  dates.replaceChildren(...days.map(day => {
    const choice = button(null, "day", () => selectDate(day.date));
    choice.setAttribute("aria-pressed", String(day.date === state.day?.date));
    const label = element("time", "", shortDate(day.date));
    label.dateTime = day.date;
    const mini = element("span", "mini");
    mini.setAttribute("aria-hidden", "true");
    for (const [value, max, color] of [[day.deep_focus_minutes, maxFocus, "focus"], [day.distraction_opens, maxOpens, "amber"]]) {
      const track = element("span", "mini-track");
      const bar = element("i");
      bar.style.width = (value / max * 100) + "%";
      bar.style.background = "var(--" + color + ")";
      track.append(bar);
      mini.append(track);
    }
    choice.setAttribute("aria-label", day.date + "，深水区 " + number(day.deep_focus_minutes) + " 分钟，干扰打开 " + number(day.distraction_opens) + " 次");
    choice.append(label, mini);
    return choice;
  }));
}

function renderKpis(data) {
  const cards = [
    ["在岗与深水区心流", "focus", number(data.deep_focus_minutes), "分钟",
      number(data.deep_focus_blocks) + " 段 ≥20 分钟 · 总活跃 " + number(data.active_minutes) + " 分钟"],
    ["干扰打开 & 闪看率", "amber", number(data.distraction_opens), "次",
      "中位 " + number(data.median_distraction_seconds) + " 秒 · " + percent(data.short_glance_rate) + " <15 秒"],
    ["Agent 等待期逃避", "purple", percent(data.escape_rate_15s), "/ " + percent(data.escape_rate_60s),
      "15 秒 / 60 秒内 · " + number(data.agent_prompts) + " 次提交"],
    ["上下文闪切强度", "", number(data.switches_per_hour), "/ 小时",
      percent(data.micro_switch_ratio) + " 的切换停留 <15 秒"],
    ["微摩擦防抖战绩", "focus", number(data.guard_esc_saves), "次",
      "Esc 拦截挽回 · " + number(data.guard_allowed) + " 次确认放行"],
  ];
  $("kpis").replaceChildren(...cards.map(([name, color, value, unit, detail]) => {
    const card = element("article", "kpi " + color);
    const metric = element("p", "kpi-value", value + " ");
    metric.append(element("small", "", unit));
    card.append(element("h3", "", name), metric, element("p", "", detail));
    return card;
  }));
}

function renderSankey(data) {
  const root = $("sankey");
  const nodes = new Map(data.nodes.map(node => [node.id, { ...node, flow: 0 }]));
  const links = data.links.filter(link => link.count > 0 && nodes.get(link.source)?.side === "source"
    && nodes.get(link.target)?.side === "target");
  for (const link of links) {
    nodes.get(link.source).flow += link.count;
    nodes.get(link.target).flow += link.count;
  }
  const total = links.reduce((sum, link) => sum + link.count, 0);
  $("flow-total").textContent = total ? number(total) + " 次干扰切出" : "";
  if (!total) {
    empty(root, "当日无干扰切出记录");
    return;
  }

  const width = 590, height = 171, bandHeight = height - 29;
  const left = 134, right = width - left;
  const source = [...nodes.values()].filter(node => node.flow && node.side === "source");
  const target = [...nodes.values()].filter(node => node.flow && node.side === "target");
  const rows = Math.max(source.length, target.length);
  const gap = Math.min(12, bandHeight / (2 * rows));
  const scale = (bandHeight - (rows - 1) * gap) / Math.max(
    ...[source, target].map(side => side.reduce((sum, node) => sum + Math.max(node.value || 0, node.flow), 0)),
  );
  const palette = ["var(--focus)", "var(--work)", "var(--purple)", "var(--amber)", "var(--rose)"];
  for (const side of [source, target]) {
    let y = 23;
    side.forEach((node, index) => {
      node.y = y;
      node.offset = y;
      node.height = Math.max(node.value || 0, node.flow) * scale;
      node.color = palette[index % palette.length];
      y += node.height + gap;
    });
  }
  const svg = svgChart(width, height, "从前序应用到干扰应用的切出流量");
  const heading = { y: 11, class: "chart-label" };
  svg.append(graphic("text", { ...heading, x: left - 9, "text-anchor": "end" }, "前序应用"),
    graphic("text", { ...heading, x: right + 9 }, "干扰应用"));

  for (const link of links) {
    const from = nodes.get(link.source), to = nodes.get(link.target);
    const start = from.offset, end = to.offset, thickness = link.count * scale;
    from.offset += thickness;
    to.offset += thickness;
    const x0 = left, x1 = right, curve0 = (x0 + x1) / 2 - 32, curve1 = (x0 + x1) / 2 + 32;
    const path = [
      "M", x0, start, "C", curve0, start, curve1, end, x1, end, "L", x1, end + thickness,
      "C", curve1, end + thickness, curve0, start + thickness, x0, start + thickness, "Z",
    ].join(" ");
    const ribbon = graphic("path", { d: path, class: "flow", fill: from.color, role: "img" });
    tooltipFor(ribbon, from.label + " → " + to.label + " · " + number(link.count) + " 次 (" + percent(link.share_percent) + ")\n"
      + "切出前中位停留 " + number(link.median_preceding_seconds) + " 秒\n"
      + "提交后≤30 秒触发 " + number(link.within_30s_of_prompt) + " 次");
    svg.append(ribbon);
  }

  for (const node of [...source, ...target]) {
    const onLeft = node.side === "source";
    const x = onLeft ? left - 5 : right;
    const group = graphic("g", { role: "img" });
    const name = String(node.label ?? node.id);
    const label = [...name].length > 14 ? [...name].slice(0, 13).join("") + "…" : name;
    group.append(graphic("rect", { x, y: node.y, width: 5, height: node.height, rx: 1.5, fill: node.color }),
      graphic("text", { x: onLeft ? x - 5 : x + 10, y: node.y + node.height / 2, class: "node-label",
        "dominant-baseline": "central", "text-anchor": onLeft ? "end" : "start" }, label));
    const connected = links.filter(link => link.source === node.id || link.target === node.id);
    tooltipFor(group, name + " · " + number(node.flow) + " 次\n" + connected.map(link =>
      nodes.get(link.source).label + " → " + nodes.get(link.target).label + " · " + number(link.count)
      + " 次 (" + percent(link.share_percent) + ") · 前序中位 " + number(link.median_preceding_seconds)
      + " 秒 · 提交后≤30 秒 " + number(link.within_30s_of_prompt) + " 次").join("\n"));
    svg.append(group);
  }
  root.replaceChildren(svg);
}

function chartLimit(maximum) {
  const unit = 10 ** Math.floor(Math.log10(maximum));
  return Math.ceil(maximum / unit * 2) / 2 * unit;
}

function renderTrend(days, selectedDate) {
  const root = $("trend");
  const selected = days.find(item => item.date === selectedDate);
  $("trend-saves").textContent = selected ? shortDate(selected.date) + " · Esc 挽回 " + number(selected.guard_esc_saves) + " 次" : "";
  if (!days.length) {
    empty(root, "暂无趋势数据");
    return;
  }
  const width = 540, height = 135, left = 33, right = 28, top = 8, bottom = 112;
  const step = (width - left - right) / days.length;
  const maxFocus = chartLimit(peak(days.map(day => day.deep_focus_minutes)));
  const maxOpens = chartLimit(peak(days.map(day => day.distraction_opens)));
  const svg = svgChart(width, height, "七天深水区时长和干扰打开次数");
  for (const fraction of [0, 1 / 3, 2 / 3, 1]) {
    const y = bottom - fraction * (bottom - top);
    svg.append(graphic("line", { x1: left, y1: y, x2: width - right, y2: y, class: "svg-grid" }),
      graphic("text", { x: left - 6, y: y + 3, "text-anchor": "end", class: "chart-label" }, number(fraction * maxFocus)),
      graphic("text", { x: width - right + 5, y: y + 3, class: "chart-label" }, number(fraction * maxOpens)));
  }
  const points = days.map((day, index) => ({
    day,
    x: left + (index + .5) * step,
    bar: day.deep_focus_minutes / maxFocus * (bottom - top),
    y: bottom - day.distraction_opens / maxOpens * (bottom - top),
    selected: day.date === selectedDate,
  }));
  for (const point of points) {
    if (point.selected) svg.append(graphic("rect", { x: point.x - step * .37, y: top, width: step * .74,
      height: bottom - top, rx: 6, fill: "var(--focus)", opacity: .09 }));
    svg.append(graphic("rect", { x: point.x - step * .19, y: bottom - point.bar,
      width: step * .38, height: point.bar, rx: 3, fill: "var(--focus)", opacity: point.selected ? 1 : .55 }));
  }
  svg.append(graphic("polyline", { points: points.map(point => point.x + "," + point.y).join(" "),
    fill: "none", stroke: "var(--amber)", "stroke-width": 2, "stroke-linejoin": "round" }));
  for (const { day, x, y, selected: active } of points) {
    const group = graphic("g", { role: "button", "aria-pressed": active });
    group.append(graphic("rect", { x: x - step / 2, y: 0, width: step, height, fill: "transparent" }),
      graphic("circle", { cx: x, cy: y, r: active ? 4.8 : 3.8, fill: "var(--amber)", stroke: "var(--panel)", "stroke-width": 1.6 }),
      graphic("text", { x, y: 130, "text-anchor": "middle", class: active ? "selected-label" : "chart-label" }, shortDate(day.date)));
    tooltipFor(group, day.date + "\n深水区 " + number(day.deep_focus_minutes) + " 分钟 · 干扰打开 "
      + number(day.distraction_opens) + " 次\nEsc 挽回 " + number(day.guard_esc_saves) + " 次");
    group.addEventListener("click", () => selectDate(day.date));
    group.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectDate(day.date);
      }
    });
    svg.append(group);
  }
  root.replaceChildren(svg);
}

function closePopover(restoreFocus = false) {
  const selected = $("timeline").querySelector('[aria-expanded="true"]');
  if (selected) {
    selected.setAttribute("aria-expanded", "false");
    if (restoreFocus) selected.focus();
  }
  const popover = $("segment-popover");
  popover.hidden = true;
  popover.replaceChildren();
}

async function updateAnnotation(payload, remove, source) {
  if (state.loading || state.saving) return;
  const date = state.day.date;
  state.saving = true;
  $("refresh").disabled = true;
  source.disabled = true;
  let saved = false;
  try {
    await api("/api/annotations" + (remove ? "/delete" : ""), payload);
    saved = true;
    const loaded = await load(date, true, true);
    if (loaded) feedback(remove ? "已取消线下标记。" : "已标为线下讨论 / 会议。");
    else feedback("线下标记已更新。读取新结果失败，请刷新。", true);
  } catch (error) {
    feedback("更新线下标记失败。" + (error.message ? " " + error.message : ""), true);
  } finally {
    source.disabled = false;
    state.saving = false;
    $("refresh").disabled = state.loading;
    if (!saved) source.focus();
  }
}

function openSegment(segment, selected) {
  const wasOpen = selected.getAttribute("aria-expanded") === "true";
  closePopover();
  hideTooltip();
  if (wasOpen) return;
  selected.setAttribute("aria-expanded", "true");
  const info = element("div", "popover-info");
  info.append(element("strong", "", segment.start_label + " – " + segment.end_label),
    element("p", "", [kinds[segment.kind], segment.app, segment.title, number(segment.duration_seconds) + " 秒"].filter(Boolean).join(" · ")));
  const popover = $("segment-popover");
  popover.append(info);
  const remove = segment.annotation_id != null;
  let note;
  if (!remove) {
    const label = element("label", "", "备注（可选）");
    note = element("input");
    note.type = "text";
    note.maxLength = 200;
    label.append(note);
    popover.append(label);
  }
  const submit = button(remove ? "取消线下标记" : "标为线下讨论/会议", "primary", () => {
    const payload = remove ? { id: segment.annotation_id }
      : { date: state.day.date, start: segment.start, end: segment.end, note: note.value.trim() || "线下讨论 / 会议" };
    updateAnnotation(payload, remove, submit);
  });
  popover.append(submit, button("关闭", "", () => closePopover(true)));
  popover.hidden = false;
  submit.focus();
}

function pinType(pin) {
  if (pin.phase === "thinking_start" || /prompt/i.test(pin.event)) return ["▲", "prompt", "提交"];
  if (pin.phase === "blocked_waiting" || /permission|notification/i.test(pin.event)) return ["◆", "permission", "等待"];
  return ["●", "turn", pin.phase === "session_start" ? "会话开始" : "结束"];
}

function renderTimeline(data) {
  closePopover();
  const root = $("timeline");
  const annotations = $("annotations");
  annotations.hidden = !data.annotations.length;
  annotations.replaceChildren(...data.annotations.map(item => {
    const chip = element("span", "annotation");
    const label = item.start_label + " – " + item.end_label + (item.note ? " · " + item.note : "");
    const remove = button("×", "", () => updateAnnotation({ id: item.id }, true, remove));
    remove.setAttribute("aria-label", "取消线下标记 " + label);
    chip.append(element("span", "", label), remove);
    return chip;
  }));
  let start = data.active_span_start, end = data.active_span_end;
  if (!(end > start) && (data.agent_pins.length || data.segments.length)) {
    start = data.day_start_epoch;
    end = data.day_end_epoch;
  }
  $("timeline-range").textContent = end > start ? time(start) + " – " + time(end) : "";
  if (!(end > start)) {
    empty(root, "当天暂无活跃时段");
    return;
  }
  const width = end - start;
  const position = epoch => cap((epoch - start) / width * 100, 0, 100);
  const segments = element("div", "timeline-track segment-track");
  segments.setAttribute("role", "group");
  segments.setAttribute("aria-label", "注意力片段，选择片段可以编辑线下标记");
  for (const segment of data.segments) {
    const left = position(segment.start);
    const right = position(segment.end);
    if (!(right > left)) continue;
    const choice = button(null, "segment " + (kinds[segment.kind] ? segment.kind : "normal_work"));
    choice.style.left = left + "%";
    choice.style.width = (right - left) + "%";
    choice.setAttribute("aria-controls", "segment-popover");
    choice.setAttribute("aria-expanded", "false");
    tooltipFor(choice, segment.start_label + " – " + segment.end_label + " · " + (kinds[segment.kind] || "活动")
      + "\n" + [segment.app, segment.title].filter(Boolean).join(" · ")
      + "\n" + number(segment.duration_seconds) + " 秒 · " + number(segment.switches) + " 次切换");
    choice.addEventListener("click", () => openSegment(segment, choice));
    segments.append(choice);
  }

  const pins = element("div", "timeline-track pin-track");
  pins.setAttribute("role", "group");
  pins.setAttribute("aria-label", "Agent 事件");
  const rowEnds = [-Infinity, -Infinity];
  for (const pin of [...data.agent_pins].sort((a, b) => a.timestamp - b.timestamp)) {
    if (pin.timestamp < start || pin.timestamp > end) continue;
    const [shape, color, label] = pinType(pin);
    const x = position(pin.timestamp);
    const row = rowEnds[0] + 1.8 <= x || rowEnds[0] <= rowEnds[1] ? 0 : 1;
    rowEnds[row] = x;
    const marker = button(shape, "pin " + color);
    marker.style.left = x + "%";
    marker.style.top = (row * 16 + 1) + "px";
    tooltipFor(marker, [pin.time_label, pin.agent, label, pin.event, pin.project].filter(Boolean).join(" · "));
    pins.append(marker);
  }
  const axis = element("div", "axis");
  for (let index = 0; index <= 6; index++) {
    const tick = element("time", "", time(start + width * index / 6));
    tick.style.left = (100 * index / 6) + "%";
    axis.append(tick);
  }
  root.replaceChildren(pins, segments, axis);
}

function renderSessions(sessions) {
  const root = $("sessions");
  if (!sessions.length) {
    const cell = element("td", "", "当天暂无 AI 会话记录");
    cell.colSpan = 5;
    const row = element("tr");
    row.append(cell);
    root.replaceChildren(row);
    return;
  }
  root.replaceChildren(...sessions.map(session => {
    const row = element("tr");
    row.append(element("td", "", session.host), element("td", "", session.task));
    const minutes = element("td", "session-minutes", number(session.active_minutes));
    const bar = element("div", "session-bar");
    bar.title = percent(session.share_percent) + " 的会话活跃时长";
    const fill = element("i");
    fill.style.width = cap(session.share_percent || 0, 0, 100) + "%";
    bar.append(fill);
    minutes.append(bar);
    const dwell = element("td", "", number(session.avg_dwell_seconds) + " 秒");
    if (session.over_polling) dwell.append(element("span", "polling", "⚠ 高频轮询"));
    row.append(minutes, element("td", "", number(session.segments)), dwell);
    return row;
  }));
}

function renderHourly(rows) {
  const root = $("hourly");
  const chart = element("div", "heat");
  const maxSwitch = peak(rows.map(row => row.switches));
  const hours = new Map(rows.map(row => [Number(row.hour), row]));
  for (let hour = 0; hour < 24; hour++) {
    const row = hours.get(hour);
    const cell = button(row?.oom_warning ? "◆" : "");
    const label = String(hour).padStart(2, "0") + ":00";
    if (row) {
      if (row.switches > 0) {
        const intensity = Math.round(12 + 61 * row.switches / maxSwitch);
        cell.style.background = "color-mix(in srgb, var(--amber) " + intensity + "%, var(--shade))";
      }
      tooltipFor(cell, label + (row.oom_warning ? " · 过载提醒" : "") + "\n切换 " + number(row.switches)
        + " 次 · 闪切 " + number(row.flashes) + " 次\n干扰打开 " + number(row.distraction_opens)
        + " 次 · 深水区 " + number(row.deep_minutes) + " 分钟");
    } else {
      tooltipFor(cell, label + " · 暂无数据");
    }
    chart.append(cell);
  }
  const axis = element("div", "heat-axis");
  for (const hour of ["00:00", "06:00", "12:00", "18:00", "23:00"]) axis.append(element("span", "", hour));
  root.replaceChildren(chart, axis);
}

function renderLag(rows) {
  const root = $("lag");
  if (!rows.length) {
    empty(root, "当天暂无 Agent 返回延迟记录");
    return;
  }
  root.replaceChildren(...rows.map(item => {
    const row = element("div", "lag-row");
    const info = element("div");
    info.append(element("strong", "", item.agent), element("p", "", [item.event, item.foreground_app].filter(Boolean).join(" · ")));
    const tag = element("span", "lag-tag" + (/线下|业务|offline/i.test(item.attribution) ? " offline" : ""), item.attribution);
    tag.append(element("small", "", number(item.lag_seconds) + " 秒"));
    row.append(element("time", "", item.time_label), info, tag);
    return row;
  }));
}

function render() {
  hideTooltip();
  renderDates();
  const day = state.day;
  $("diagnosis").textContent = day?.diagnosis || "暂无可用的当日数据。";
  renderKpis(day?.kpis || {});
  renderSankey(day?.sankey || { nodes: [], links: [] });
  renderTrend(state.dates.days, day?.date);
  renderTimeline(day?.timeline || { segments: [], agent_pins: [], annotations: [] });
  renderSessions(day?.ai_sessions || []);
  renderHourly(day?.hourly || []);
  renderLag(day?.lag_episodes || []);
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const next = theme === "dark" ? "浅色" : "深色";
  $("theme-label").textContent = next;
  $("theme").setAttribute("aria-label", "切换到" + next + "主题");
}

$("theme").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(theme);
  try { localStorage.setItem("aw-focus-theme", theme); } catch { /* Theme still applies to this tab. */ }
});
let storedTheme;
try { storedTheme = localStorage.getItem("aw-focus-theme"); } catch { /* Storage can be disabled. */ }
applyTheme(storedTheme === "light" ? "light" : "dark");
$("refresh").addEventListener("click", () => load(state.day?.date, true));
$("spectrum-legend").append(...Object.entries(kinds).map(([kind, label]) => {
  const entry = element("span");
  const dot = element("i", "dot " + kind);
  dot.setAttribute("aria-hidden", "true");
  entry.append(dot, label);
  return entry;
}));
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    if (!$("segment-popover").hidden) closePopover(true);
    hideTooltip();
  }
});
load(null, true);
