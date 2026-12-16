"use strict";

const $ = id => document.getElementById(id);
const kinds = {
  deep_focus: "深水区 ≥20m",
  focused_work: "沉浸段 2–20m",
  co_work: "事务联调",
  normal_work: "常规推进",
  unclassified: "待识别",
  thrashing_burst: "高频闪切簇",
  distraction_glance: "干扰闪看",
  offline_meeting: "线下讨论",
};
const appColors = {
  "T3 Code": "var(--cyan)", Claude: "var(--purple)", Code: "var(--blue)", "VS Code": "var(--blue)",
  Cursor: "var(--indigo)", Terminal: "var(--slate)", WeChat: "var(--rose)",
  X: "var(--amber)", Discord: "var(--fuchsia)", Telegram: "var(--blue)",
  Bilibili: "var(--rose)", YouTube: "var(--rose)", Zhihu: "var(--amber)",
  "小红书": "var(--rose)", Weibo: "var(--amber)", Reddit: "var(--amber)",
  "抖音": "var(--fuchsia)", TikTok: "var(--fuchsia)",
  Chrome: "var(--cyan)", "Chrome (Web AI)": "var(--cyan)",
  Edge: "var(--blue)", "Edge (Web AI)": "var(--blue)",
  Firefox: "var(--indigo)", "Firefox (Web AI)": "var(--indigo)",
  Brave: "var(--cyan)", "Brave (Web AI)": "var(--cyan)",
  Safari: "var(--blue)", "Safari (Web AI)": "var(--blue)",
  Browser: "var(--cyan)", "Browser (Web AI)": "var(--cyan)",
  Obsidian: "var(--purple)", "WPS Office": "var(--indigo)",
};
const icons = {
  focus: "M2 12h4l2-5 4 10 3-8 2 3h5",
  rose: "M2 12s4-6 10-6 10 6 10 6-4 6-10 6S2 12 2 12Zm13 0a3 3 0 1 0-6 0 3 3 0 0 0 6 0Z",
  purple: "M12 3v4m0 10v4M3 12h4m10 0h4m-9-5 5 5-5 5-5-5Z",
  amber: "M3 7h6l2 4 3-6 2 2h5m-18 10h5l3-4 3 6 2-2h5",
  shield: "M12 3 4 6v5c0 5 3 8 8 10 5-2 8-5 8-10V6l-8-3Zm-4 9 3 3 5-5",
};
const metricKeys = ["task_deep_minutes", "task_interruptions", "task_distraction_rate_60s", "task_switches", "guard_esc_saves"];
const state = {
  dates: null, day: null, reports: new Map(),
  request: 0, loading: false, saving: false, refreshing: false,
  sessionFilter: "top", loadedAt: 0, focusLockUntil: 0,
};
const query = new URLSearchParams(location.search);
const instantMotion = query.get("instant") === "1";
if (instantMotion) document.documentElement.dataset.instant = "1";
const motion = matchMedia("(prefers-reduced-motion: reduce)");
const animations = new WeakMap();
const number = (value, digits = 1) => Number.isFinite(value)
  ? value.toLocaleString("zh-CN", { maximumFractionDigits: digits }) : "—";
const percent = value => Number.isFinite(value) ? number(value) + "%" : "—";
const signed = (value, digits) => (value > 0 ? "+" : value < 0 ? "−" : "") + number(Math.abs(value), digits);
const shortDate = value => value.slice(5).replace("-", ".");
const cap = (value, low, high) => Math.max(low, Math.min(high, value));
const peak = values => Math.max(1, ...values.filter(Number.isFinite));
const clock = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
const weekdays = new Intl.DateTimeFormat("zh-CN", { weekday: "short" });
const time = epoch => clock.format(epoch * 1000);

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content != null) node.textContent = content;
  return node;
}

function graphic(tag, attrs, content) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (content != null) node.textContent = content;
  return node;
}

function svgChart(width, height, description) {
  return graphic("svg", { viewBox: "0 0 " + width + " " + height, role: "group", "aria-label": description });
}

function icon(name) {
  const svg = graphic("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor",
    "stroke-width": 1.65, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" });
  svg.append(graphic("path", { d: icons[name] }));
  return svg;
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

function svgGradient(defs, id, colors, vertical = false) {
  const gradient = graphic("linearGradient", { id, x2: vertical ? "0%" : "100%", y2: vertical ? "100%" : "0%" });
  colors.forEach(([color, opacity = 1], index) => {
    gradient.append(graphic("stop", { offset: index / (colors.length - 1), "stop-color": color, "stop-opacity": opacity }));
  });
  defs.append(gradient);
  return "url(#" + id + ")";
}

function spline(points) {
  return points.map(({ x, y }, index) => {
    if (!index) return "M " + x + " " + y;
    const previous = points[index - 1];
    const mid = (previous.x + x) / 2;
    return "C " + [mid, previous.y, mid, y, x, y].join(" ");
  }).join(" ");
}

function area(points, baseline) {
  if (!points.length) return "";
  return spline(points) + " L " + points.at(-1).x + " " + baseline + " H " + points[0].x + " Z";
}

function animateValue(node, target, duration, draw) {
  const previous = animations.get(node);
  if (previous && previous.target === target && (!motion.matches || !previous.frame)) return;
  if (previous?.frame) cancelAnimationFrame(previous.frame);
  const from = previous?.value ?? 0;
  const animation = { target, value: from, frame: 0 };
  animations.set(node, animation);
  if (instantMotion || motion.matches || !Number.isFinite(target) || from === target) {
    draw(animation.value = target);
    return;
  }
  const start = performance.now();
  const tick = now => {
    const progress = cap((now - start) / duration, 0, 1);
    draw(animation.value = progress === 1 ? target : from + (target - from) * (1 - (1 - progress) ** 5));
    animation.frame = progress < 1 ? requestAnimationFrame(tick) : 0;
  };
  draw(from);
  animation.frame = requestAnimationFrame(tick);
}

function hideTooltip() {
  $("tooltip").setAttribute("aria-hidden", "true");
}

function showTooltip(lines, x, y) {
  const tip = $("tooltip");
  if (tip.textContent !== lines) tip.textContent = lines;
  tip.setAttribute("aria-hidden", "false");
  tip.style.left = cap(x, 8, innerWidth - tip.offsetWidth - 8) + "px";
  tip.style.top = cap(y, 8, innerHeight - tip.offsetHeight - 8) + "px";
}

function tooltipFor(target, lines, highlight) {
  const show = event => {
    const anchor = target.getBoundingClientRect();
    const pointer = event.type.startsWith("pointer");
    showTooltip(target.dataset.tooltip || lines,
      pointer ? event.clientX + 14 : anchor.left, pointer ? event.clientY + 16 : anchor.bottom + 8);
    highlight?.(true);
  };
  const hide = () => {
    hideTooltip();
    highlight?.(false);
  };
  target.setAttribute("aria-label", lines.replace(/\n/g, "，"));
  if (target.tagName !== "BUTTON") target.setAttribute("tabindex", "0");
  target.addEventListener("pointerenter", show);
  target.addEventListener("pointermove", show);
  target.addEventListener("pointerleave", hide);
  target.addEventListener("focus", show);
  target.addEventListener("blur", hide);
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

async function getReport(date, reports) {
  if (!reports.has(date)) {
    reports.set(date, api("/api/day?date=" + encodeURIComponent(date)).catch(error => {
      reports.delete(date);
      throw error;
    }));
  }
  return reports.get(date);
}

async function load(date, refreshDates = false, restoreDayFocus = false) {
  const request = ++state.request;
  state.loading = true;
  state.refreshing = refreshDates;
  $("refresh").disabled = true;
  feedback();
  try {
    const dates = refreshDates ? await api("/api/dates") : state.dates;
    const selected = /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : dates.selected_date;
    const reports = refreshDates ? new Map() : state.reports;
    const day = selected ? await getReport(selected, reports) : null;
    if (request !== state.request) return false;
    state.dates = dates;
    const lockInfo = day?.focus_lock || dates?.focus_lock;
    state.focusLockUntil = lockInfo?.active ? Number(lockInfo.until) || 0 : 0;
    renderFocusLockButton();
    if (state.day?.date !== day?.date && state.sessionFilter !== "rules") state.sessionFilter = "top";
    state.day = day;
    state.reports = reports;
    state.loadedAt = Date.now();
    render();
    if (restoreDayFocus) $("dates").querySelector('[aria-pressed="true"]')?.focus();
    return true;
  } catch (error) {
    if (request === state.request) {
      if (!state.day) $("review-lead").textContent = "暂时无法读取注意力数据。";
      feedback("加载失败，请检查本地服务后刷新。" + (error.message ? " " + error.message : ""), true);
    }
    return false;
  } finally {
    if (request === state.request) {
      state.loading = false;
      state.refreshing = false;
      $("refresh").disabled = state.saving;
    }
  }
}

function selectDate(date, focusDay = false) {
  if (date && !state.saving && !state.refreshing && (state.day?.date !== date || state.loading)) {
    load(date, false, focusDay);
  }
}

function focusScore(day) {
  if (!day?.active_minutes) return null;
  // This display heuristic uses fields available in both the day report and the weekly summary.
  return cap(Math.round(80 + Math.min(25, day.task_deep_minutes * .165)
    - Math.min(28, day.task_interruptions * .45) - day.task_distraction_rate_60s * .12
    - Math.min(12, day.oom_hours * 2)), 0, 100);
}

function scoreTone(score) {
  if (score == null) return "neutral";
  return score >= 75 ? "focus" : score >= 45 ? "amber" : "rose";
}

function renderFocusLockButton() {
  const btn = $("focus-lock");
  if (!btn) return;
  const remaining = Math.max(0, Math.round(state.focusLockUntil - Date.now() / 1000));
  if (remaining > 0) {
    const mins = String(Math.floor(remaining / 60)).padStart(2, "0");
    const secs = String(remaining % 60).padStart(2, "0");
    btn.classList.add("locked");
    btn.textContent = "🔒 深水区锁 " + mins + ":" + secs + " · 解除";
    btn.title = "深水区硬锁生效中：打开微信将自动拦截退回。点击立即解除锁定";
  } else {
    btn.classList.remove("locked");
    btn.textContent = "🔒 25m 深水区锁";
    btn.title = "开启 25 分钟深水区硬锁：锁定期间打开微信自动拦截退回";
  }
}

async function toggleFocusLock() {
  if (state.saving) return;
  const active = state.focusLockUntil - Date.now() / 1000 > 0.5;
  const btn = $("focus-lock");
  state.saving = true;
  btn.disabled = true;
  try {
    const res = await api("/api/focus-lock", { minutes: active ? 0 : 25 });
    state.focusLockUntil = res.focus_lock?.active ? Number(res.focus_lock.until) || 0 : 0;
    renderFocusLockButton();
    feedback(active ? "已解除深水区硬锁。" : "已开启 25 分钟深水区硬锁，期间切向微信将自动退回专注窗口。");
  } catch (error) {
    feedback("切换深水区锁失败。" + (error.message ? " " + error.message : ""), true);
  } finally {
    btn.disabled = false;
    state.saving = false;
  }
}

function renderDates() {
  const { days, mode, aw_healthy, aw_url, web_watcher, web_buckets, t3_probe } = state.dates;
  const badge = $("mode");
  badge.className = "mode " + (mode === "demo" ? "demo" : aw_healthy ? "live" : "offline");
  const probeSuffix = (web_watcher ? " · Web 域名" : " · 仅窗口标题") + (t3_probe ? " · T3 探针" : "");
  badge.textContent = mode === "demo"
    ? "Demo 演示" + (web_watcher ? " · Web 域名" : "")
    : aw_healthy
      ? "Live 在线" + probeSuffix
      : "Live 离线";
  badge.title = mode === "live"
    ? [aw_url,
       web_watcher ? "已接入域名桶: " + (web_buckets || []).join(", ")
         : "未检测到 aw-watcher-web 浏览器扩展，当前使用窗口标题回退分类",
       t3_probe ? "已接入 T3 Code 本地只读生命周期探针" : ""].filter(Boolean).join(" · ")
    : "使用虚构工作日数据（含 aw-watcher-web 域名级融合演示）";
  const maxFocus = peak(days.map(day => day.task_deep_minutes));
  const maxOpens = peak(days.map(day => day.task_interruptions));
  const milestone = days.findIndex(day => day.guard_esc_saves > 0);
  const before = days.slice(0, Math.max(0, milestone)).filter(day => day.active_minutes > 0)
    .sort((a, b) => focusScore(a) - focusScore(b) || b.task_interruptions - a.task_interruptions)[0];
  const after = days.slice(Math.max(0, milestone)).findLast(day => day.guard_esc_saves > 0);
  const compare = $("compare");
  compare.hidden = !(before && after);
  const afterSelected = state.day?.date === after?.date;
  const next = afterSelected ? before : after;
  compare.onclick = () => selectDate(next?.date);
  if (next) compare.title = "切到 " + next.date + (afterSelected ? "（防抖前最低分）" : "（防抖后最新）");
  $("dates").replaceChildren(...days.map((day, index) => {
    const score = focusScore(day);
    const choice = button(null, "day" + (index === milestone ? " milestone-day" : ""), () => selectDate(day.date, true));
    choice.setAttribute("aria-pressed", String(day.date === state.day?.date));
    const label = element("time", "", shortDate(day.date));
    label.dateTime = day.date;
    const dayName = weekdays.format(new Date(day.date + "T12:00:00"));
    const top = element("span", "day-top");
    top.append(label, element("span", "weekday", dayName), element("span", "badge day-score " + scoreTone(score), number(score, 0)));
    const mini = element("span", "mini");
    const streams = element("span", "mini-streams");
    for (const [value, max, color] of [[day.task_deep_minutes, maxFocus, "focus"], [day.task_interruptions, maxOpens, "rose"]]) {
      const track = element("span", "mini-track");
      const bar = element("i");
      bar.style.width = (value / max * 100) + "%";
      bar.style.background = "var(--" + color + ")";
      track.append(bar);
      streams.append(track);
    }
    const dayShield = element("span", "day-shield");
    if (day.guard_esc_saves) dayShield.append(icon("shield"));
    mini.append(streams, dayShield);
    mini.setAttribute("aria-hidden", "true");
    choice.setAttribute("aria-label", day.date + " " + dayName + "，稳态 " + number(score, 0)
      + "，深水区 " + number(day.task_deep_minutes) + " 分钟，疑似干扰 " + number(day.task_interruptions)
      + " 次，Esc 挽回 " + number(day.guard_esc_saves) + " 次");
    choice.append(top, mini);
    return choice;
  }));
}

function renderHero(day, dailySummary, baseline) {
  const score = focusScore(dailySummary);
  const tone = scoreTone(score);
  document.documentElement.dataset.aura = tone;
  const date = $("hero-date");
  date.textContent = day?.date || "";
  date.dateTime = day?.date || "";
  const status = $("score-status");
  status.className = "score-status " + tone;
  status.textContent = { focus: "深水区心流态", amber: "轻度碎片态", rose: "高频过载 OOM", neutral: "暂无活跃记录" }[tone];
  $("diagnosis").textContent = day?.diagnosis || "暂无可用的当日数据。";

  const scores = state.dates.days.map(focusScore).filter(value => value != null);
  const delta = $("score-delta");
  delta.hidden = score == null || !scores.length;
  if (!delta.hidden) {
    const scoreDelta = score - Math.round(scores.reduce((sum, value) => sum + value, 0) / scores.length);
    const initial = baseline?.task_interruptions;
    const openChange = initial ? Math.round((dailySummary.task_interruptions / initial - 1) * 100) : 0;
    delta.className = "badge " + (scoreDelta >= 0 ? "focus" : "rose");
    delta.textContent = (scoreDelta < 0 ? "▼ " : "▲ ") + signed(scoreDelta, 0) + " 分"
      + (openChange ? " · 干扰" + (openChange < 0 ? "下降 " : "增加 ") + Math.abs(openChange) + "%" : "");
    delta.title = "分数对比 7 日活跃均值，疑似干扰对比首个活跃日";
  }
  const recovery = $("recovery");
  const saves = day?.kpis.guard_esc_saves || 0;
  recovery.hidden = !saves;
  recovery.replaceChildren(icon("shield"), element("span", "", "估算挽回"),
    element("strong", "", number(saves * 4, 0) + " 分钟"), element("small", "", "Esc × 4 分钟/次"));

  const svg = $("gauge").firstElementChild || buildGauge();
  svg.setAttribute("aria-label", "注意力稳态指数 " + number(score, 0) + " / 100");
  svg.setAttribute("class", tone);
  const arc = svg.querySelector(".gauge-fill"), head = svg.querySelector(".gauge-head");
  const value = svg.querySelector(".gauge-number"), ticks = svg.querySelectorAll("line");
  animateValue(svg, score, 550, current => {
    const progress = current ?? 0;
    const [cx, cy] = gaugePoint(70, 135 + 2.7 * progress);
    arc.setAttribute("stroke-dasharray", progress + " 100");
    head.setAttribute("cx", cx);
    head.setAttribute("cy", cy);
    arc.style.visibility = head.style.visibility = progress > 0 ? "visible" : "hidden";
    value.textContent = number(current, 0);
    ticks.forEach((tick, index) => tick.classList.toggle("gauge-lit", current != null && index <= current / 2.5));
  });
}

function gaugePoint(radius, angle) {
  return [90 + radius * Math.cos(angle * Math.PI / 180), 83 + radius * Math.sin(angle * Math.PI / 180)];
}

function buildGauge() {
  const svg = svgChart(180, 155, "注意力稳态指数");
  const defs = graphic("defs", {});
  const fill = svgGradient(defs, "score-ink", [["var(--tone)"], ["var(--tone-end)"]]);
  svg.append(defs);
  for (let index = 0; index <= 40; index++) {
    const inner = gaugePoint(index % 5 === 0 ? 77 : 79, 135 + index * 6.75);
    const outer = gaugePoint(82, 135 + index * 6.75);
    svg.append(graphic("line", { x1: inner[0], y1: inner[1], x2: outer[0], y2: outer[1],
      opacity: index % 5 === 0 ? .85 : .44 }));
  }
  for (const radius of [70, 56]) {
    const [startX, startY] = gaugePoint(radius, 135);
    const [endX, endY] = gaugePoint(radius, 405);
    const path = "M " + startX + " " + startY + " A " + radius + " " + radius + " 0 1 1 " + endX + " " + endY;
    svg.append(graphic("path", { d: path, class: radius === 70 ? "gauge-rail" : "gauge-inner" }));
    if (radius === 70) {
      svg.append(graphic("path", { d: path, class: "gauge-fill", stroke: fill, pathLength: 100 }),
        graphic("circle", { r: 3.1, class: "gauge-head" }));
    }
  }
  svg.append(graphic("text", { x: 90, y: 95, class: "gauge-number", "text-anchor": "middle" }),
    graphic("text", { x: 90, y: 113, class: "gauge-scale", "text-anchor": "middle" }, "/ 100"));
  svg.append(graphic("title", {}, "参考任务专注时长、疑似干扰次数、提交后打开干扰应用的比例与过载小时，不直接按窗口切换扣分"));
  $("gauge").replaceChildren(svg);
  return svg;
}

function renderKpis(data) {
  const focusDetail = number(data.task_deep_blocks, 0) + " 段 ≥20m · 原光谱 " + number(data.deep_focus_minutes) + "m";
  const switchDetail = `跨项目 ${data.cross_project_switches || 0} 次 · 窗口 ${data.raw_switches} 次`;
  const shieldDetail = "Esc/超时挽回 · " + number(data.guard_allowed, 0) + " 次放行"
    + (data.guard_work_chats ? "（含工作沟通 " + number(data.guard_work_chats, 0) + " 次）" : "")
    + (data.guard_nudges ? " · 召回 " + number(data.guard_nudges, 0) + " 次" : "");
  const cards = [
    ["任务连续专注", "focus", "分钟", focusDetail, "分钟", 1],
    ["疑似干扰", "rose", "次", "原始打开 " + number(data.distraction_opens, 0) + " 次 · 不含已确认协作", "次", 0],
    ["提交后打开干扰应用", "purple", "%", "60 秒内 · " + number(data.agent_prompts, 0) + " 次提交", "百分点", 1],
    ["任务切换", "amber", "次", switchDetail, "次", 0],
    ["微摩擦护盾战绩", "shield", "次", shieldDetail, "次", 0],
  ];
  const days = state.dates.days;
  const selected = days.findIndex(day => day.date === state.day?.date);
  const firstActive = days.findIndex(day => day.active_minutes > 0);
  const root = $("kpis");
  const existing = [...root.querySelectorAll(".kpi-number")];
  root.classList.toggle("initial-kpis", !existing.length);
  root.replaceChildren(...cards.map(([name, color, unit, detail, deltaUnit, digits], index) => {
    const key = metricKeys[index];
    const value = data[key];
    const series = days.map(day => day.active_minutes ? day[key] : null);
    const diff = Number.isFinite(value) && Number.isFinite(series[firstActive]) ? value - series[firstActive] : null;
    const card = element("article", "card kpi " + color);
    const heading = element("header", "kpi-head");
    const mark = element("span", "kpi-icon");
    mark.append(icon(color));
    heading.append(mark, element("h3", "", name));
    const metric = element("div", "kpi-value");
    const digit = existing[index] || element("span", "kpi-number");
    animateValue(digit, value, 450, current => { digit.textContent = number(current, digits); });
    metric.append(digit, element("small", "", unit));
    const baseline = diff == null ? "暂无首日对比" : diff === 0 ? "较首日持平" : signed(diff, digits) + " " + deltaUnit;
    const favorable = (index === 0 || index === 4) ? diff > 0 : diff < 0;
    const change = element("span", "badge kpi-delta " + (diff ? favorable ? "focus" : "rose" : "neutral"), baseline);
    change.title = "对比首个活跃日" + (firstActive >= 0 ? " " + days[firstActive].date : "");
    if (index === 2) heading.title = "提交后 15 秒内打开干扰应用的比例 " + percent(data.task_distraction_rate_15s);
    card.append(heading, metric, element("p", "kpi-detail", detail), change, sparkline(series, selected, unit, name, index));
    return card;
  }));
}

function sparkline(values, selected, unit, name, index) {
  const description = values.map((value, day) => shortDate(state.dates.days[day].date) + " " + number(value)).join("，");
  const svg = svgChart(140, 36, name + "七日趋势（" + unit + "） " + description);
  svg.classList.add("sparkline");
  const defs = graphic("defs", {});
  const color = "var(--tone)";
  const fill = svgGradient(defs, "spark-" + index, [[color, .25], [color, 0]], true);
  svg.append(defs, graphic("path", { d: "M 5 30 H 135 M 5 17 H 135", class: "spark-grid" }));
  const max = peak(values);
  const points = values.map((value, day) => Number.isFinite(value)
    ? { x: 6 + 128 * day / Math.max(1, values.length - 1), y: 29 - value / max * 23 } : null);
  const runs = [[]];
  for (const point of points) {
    if (point) runs.at(-1).push(point);
    else if (runs.at(-1).length) runs.push([]);
  }
  for (const run of runs.filter(item => item.length)) {
    svg.append(graphic("path", { d: area(run, 31), fill }),
      graphic("path", { d: spline(run), class: "spark-line" }));
    if (run.length === 1) {
      svg.append(graphic("circle", { cx: run[0].x, cy: run[0].y, r: 1.5, fill: color }));
    }
  }
  const point = points[selected];
  if (point) {
    svg.append(graphic("path", { d: "M " + point.x + " 2 V 32", class: "spark-tick" }),
      graphic("circle", { cx: point.x, cy: point.y, r: 3.2, fill: color, class: "spark-point" }));
  }
  return svg;
}

function displayApp(app) {
  return app === "X" ? "X / Twitter" : app;
}

function renderSankey(data, distractionOpens) {
  const root = $("sankey");
  const nodes = new Map(data.nodes.map(node => [node.id, { ...node, flow: 0 }]));
  const links = data.links.filter(link => link.count > 0 && nodes.get(link.source)?.side === "source"
    && nodes.get(link.target)?.side === "target");
  let total = 0;
  for (const link of links) {
    nodes.get(link.source).flow += link.count;
    nodes.get(link.target).flow += link.count;
    total += link.count;
  }
  $("flow-total").textContent = total ? number(total) + " 次切出" : "";
  if (!total) {
    empty(root, "当日无干扰切出记录");
    return;
  }

  const width = 680, left = 173, right = width - left, top = 27;
  const sides = ["source", "target"].map(side => [...nodes.values()].filter(node => node.flow && node.side === side)
    .sort((a, b) => Number(a.id === "src:__other__") - Number(b.id === "src:__other__")
      || b.flow - a.flow || a.label.localeCompare(b.label)));
  const rows = Math.max(...sides.map(side => side.length));
  const band = Math.max(216, rows * 34);
  const scale = 21 / Math.max(...sides.flat().map(node => node.flow));
  for (const side of sides) {
    const rowHeight = band / side.length;
    side.forEach((node, index) => {
      node.center = top + (index + .5) * rowHeight;
      node.y = node.center - node.flow * scale / 2;
      node.offset = node.y;
      node.color = appColors[node.label] || "var(--slate)";
    });
  }
  const svg = svgChart(width, top + band + 6, "从前序应用流向干扰应用的切出次数");
  const defs = graphic("defs", {});
  svg.append(defs, graphic("text", { x: 4, y: 15, class: "chart-label" }, "前序工作应用"),
    graphic("text", { x: width - 4, y: 15, class: "chart-label", "text-anchor": "end" }, "干扰去向"));

  const ribbonGroups = [];
  const nodeGroups = new Map();
  const highlight = (indices, active) => {
    svg.classList.toggle("flow-active", active);
    const connected = new Set();
    ribbonGroups.forEach((group, index) => {
      const selected = active && indices.includes(index);
      group.classList.toggle("linked", selected);
      if (selected) {
        connected.add(links[index].source);
        connected.add(links[index].target);
      }
    });
    for (const [id, group] of nodeGroups) group.classList.toggle("linked", connected.has(id));
  };
  const linkStats = link => "前序停留中位数 " + number(link.median_preceding_seconds)
    + " 秒 · 占总逃避比例 " + percent(link.share_percent)
    + "\nPrompt 提交后 ≤30s 触发 " + number(link.within_30s_of_prompt) + " 次";
  links.forEach((link, index) => {
    const from = nodes.get(link.source), to = nodes.get(link.target);
    const start = from.offset, end = to.offset, thickness = link.count * scale;
    from.offset += thickness;
    to.offset += thickness;
    const x0 = left, x1 = right, curve0 = (x0 + x1) / 2 - 42, curve1 = (x0 + x1) / 2 + 42;
    const path = [
      "M", x0, start, "C", curve0, start, curve1, end, x1, end, "L", x1, end + thickness,
      "C", curve1, end + thickness, curve0, start + thickness, x0, start + thickness, "Z",
    ].join(" ");
    const fill = svgGradient(defs, "flow-" + index, [[from.color], ["var(--ribbon-mid)"], [to.color]]);
    const group = graphic("g", { class: "flow", role: "img" });
    const y0 = start + thickness * .26, y1 = end + thickness * .26;
    group.append(graphic("path", { d: path, fill, stroke: fill, "stroke-width": .55 }),
      graphic("path", { d: "M " + [x0, y0, "C", curve0, y0, curve1, y1, x1, y1].join(" "), class: "flow-glint" }));
    tooltipFor(group, displayApp(from.label) + " → " + displayApp(to.label) + " · " + number(link.count)
      + " 次\n" + linkStats(link), active => highlight([index], active));
    ribbonGroups.push(group);
    svg.append(group);
  });

  for (const node of sides.flat()) {
    const onLeft = node.side === "source";
    const x = onLeft ? 4 : right + 6;
    const center = node.center;
    const group = graphic("g", { class: "flow-node", role: "img", style: "--node:" + node.color });
    const name = displayApp(node.label);
    const label = [...name].length > 14 ? [...name].slice(0, 13).join("") + "…" : name;
    const mark = node.label === "T3 Code" ? "T3" : [...name][0];
    const share = node.flow / (distractionOpens || total) * 100;
    group.append(graphic("rect", { x, y: center - 14, width: 163, height: 28, rx: 6, class: "node-card" }),
      graphic("rect", { x: onLeft ? left - 4 : right, y: node.y, width: 4,
        height: node.flow * scale, rx: 2, fill: node.color }),
      graphic("rect", { x: x + 6, y: center - 9, width: 19, height: 18, rx: 4, class: "node-icon" }),
      graphic("text", { x: x + 15.5, y: center + 3.4, "text-anchor": "middle", class: "node-mark" }, mark),
      graphic("text", { x: x + 30, y: center + 3.7, class: "node-label" }, label),
      graphic("rect", { x: x + 108, y: center - 8, width: 29, height: 16, rx: 4, class: "node-count" }),
      graphic("text", { x: x + 122.5, y: center + 3.1, "text-anchor": "middle", class: "node-number" }, number(node.flow, 0)),
      graphic("text", { x: x + 159, y: center + 3.1, "text-anchor": "end", class: "node-share" }, number(share, 0) + "%"));
    const indices = links.map((link, index) => link.source === node.id || link.target === node.id ? index : -1)
      .filter(index => index >= 0);
    tooltipFor(group, name + " · " + node.flow + " 次（" + percent(share) + "）\n" + indices.map(index => {
      const link = links[index];
      return displayApp(nodes.get(onLeft ? link.target : link.source).label) + " · " + link.count + " 次\n" + linkStats(link);
    }).join("\n"), active => highlight(indices, active));
    nodeGroups.set(node.id, group);
    svg.append(group);
  }
  root.replaceChildren(svg);
}

function chartLimit(maximum) {
  const rawStep = Math.max(1, maximum / 3);
  const unit = 10 ** Math.floor(Math.log10(rawStep));
  return [1, 2, 2.5, 5, 10].find(step => step * unit >= rawStep) * unit * 3;
}

function renderTrend(days, selectedDate) {
  const root = $("trend");
  const summary = $("trend-summary");
  const activeDays = days.filter(day => day.active_minutes > 0);
  const focusMinutes = days.reduce((sum, day) => sum + day.task_deep_minutes, 0);
  const saves = days.reduce((sum, day) => sum + day.guard_esc_saves, 0);
  summary.hidden = !days.length;
  summary.replaceChildren(...[
    ["活跃采样天数", activeDays.length + " / " + days.length + " 天"],
    ["7 日累计深水区", number(focusMinutes) + " 分钟"],
    ["护盾累计拦截 / 估算保护时长", number(saves, 0) + " 次 / " + number(saves * 4, 0) + " 分钟"],
  ].map(([label, value], index) => {
    const metric = element("div", "trend-stat");
    if (index === 2) metric.title = "按每次 Esc 拦截估算保护 4 分钟";
    metric.append(element("dt", "", label), element("dd", "", value));
    return metric;
  }));
  const selected = days.find(day => day.date === selectedDate);
  $("trend-saves").textContent = selected?.guard_esc_saves ? "🛡 " + number(selected.guard_esc_saves) + " 次挽回" : "";
  if (!days.length) {
    empty(root, "暂无趋势数据");
    return;
  }
  const width = 560, height = 200, left = 32, right = 531, top = 27, bottom = 144;
  const step = (right - left) / days.length;
  const focusPeak = Math.max(0, ...activeDays.map(day => day.task_deep_minutes));
  const maxFocus = focusPeak > 0 ? chartLimit(focusPeak) : 60;
  const maxOpens = chartLimit(peak(days.map(day => day.task_interruptions)));
  const maxGuard = peak(days.map(day => day.guard_esc_saves));
  const firstGuard = days.findIndex(day => day.guard_esc_saves > 0);
  const milestone = left + step * firstGuard;
  const svg = svgChart(width, height, "7 日干预趋势，选择数据点可切换日期");
  const defs = graphic("defs", {});
  const fill = svgGradient(defs, "trend-focus", [["var(--focus)", .39], ["var(--focus)", .025]], true);
  const guardFill = svgGradient(defs, "trend-shield", [["var(--cyan)", .85], ["var(--focus)", .34]], true);
  svg.append(defs);
  const points = days.map((day, index) => {
    const x = left + (index + .5) * step;
    return {
      day, x,
      focus: { x, y: bottom - day.task_deep_minutes / maxFocus * (bottom - top) },
      opens: { x, y: bottom - day.task_interruptions / maxOpens * (bottom - top) },
    };
  });
  const selectedPoint = points.find(point => point.day.date === selectedDate);
  if (selectedPoint) svg.append(graphic("rect", { x: selectedPoint.x - step * .40, y: top - 3,
    width: step * .8, height: height - top, rx: 7, class: "trend-selected" }));
  for (const fraction of [0, 1 / 3, 2 / 3, 1]) {
    const y = bottom - fraction * (bottom - top);
    svg.append(graphic("line", { x1: left, y1: y, x2: right, y2: y, class: "svg-grid" }),
      graphic("text", { x: left - 7, y: y + 3, "text-anchor": "end", class: "axis-focus" }, number(fraction * maxFocus, 0)),
      graphic("text", { x: right + 7, y: y + 3, class: "axis-rose" }, number(fraction * maxOpens, 0)));
  }
  const runs = [];
  points.forEach((point, index) => {
    if (point.day.active_minutes <= 0) return;
    if (!points[index - 1]?.day.active_minutes) runs.push([]);
    runs.at(-1).push(point);
  });
  for (const run of runs) {
    const focus = run.map(point => point.focus), opens = run.map(point => point.opens);
    svg.append(graphic("path", { d: area(focus, bottom), fill }),
      graphic("path", { d: spline(focus), class: "trend-line focus-line" }),
      graphic("path", { d: spline(opens), class: "trend-line rose-line" }));
  }
  if (firstGuard >= 0) {
    const labelX = cap(milestone - 9, left, width - 154);
    svg.append(graphic("line", { x1: milestone, x2: milestone, y1: 18, y2: 183, class: "trend-milestone" }),
      graphic("rect", { x: labelX, y: 0, width: 144, height: 18, rx: 5, class: "milestone-label" }),
      graphic("text", { x: labelX + 72, y: 12.3, "text-anchor": "middle", class: "milestone-text" },
        state.dates.mode === "demo" ? "🛡 启用 2.5s 微摩擦网关" : "🛡 首次记录 Esc 挽回"));
  }

  for (const point of points) {
    const { day, x } = point;
    const active = day.date === selectedDate;
    const sampled = day.active_minutes > 0;
    const group = graphic("g", { class: "trend-point", role: "button", "aria-pressed": active });
    group.append(graphic("rect", { x: x - step / 2, y: 20, width: step, height: height - 20, fill: "transparent" }),
      graphic("line", { x1: x, x2: x, y1: top, y2: 181, class: "trend-crosshair" }),
      graphic("text", { x, y: 195, "text-anchor": "middle", class: active ? "selected-label" : "chart-label" }, shortDate(day.date)));
    if (sampled) {
      group.append(graphic("circle", { cx: x, cy: point.focus.y, r: active ? 4.4 : 3.2, class: "trend-focus-dot" }),
        graphic("circle", { cx: x, cy: point.opens.y, r: active ? 4.4 : 3.2, class: "trend-open-dot" }));
    } else {
      group.append(graphic("line", { x1: x - step * .42, x2: x + step * .42, y1: bottom, y2: bottom, class: "trend-missing-line" }),
        graphic("rect", { x: x - 20, y: bottom + 13, width: 40, height: 18, rx: 5, class: "trend-missing-pill" }),
        graphic("text", { x, y: bottom + 25.5, "text-anchor": "middle", class: "trend-missing-label" }, "未采集"));
    }
    if (day.guard_esc_saves) {
      const barHeight = 21 * day.guard_esc_saves / maxGuard;
      group.append(graphic("rect", { x: x - 8, y: 181 - barHeight, width: 16, height: barHeight, rx: 3, fill: guardFill }),
        graphic("text", { x: x + 12, y: 179, class: "guard-count" }, number(day.guard_esc_saves, 0)));
    }
    tooltipFor(group, day.date + (sampled ? "\n深水区 " + number(day.task_deep_minutes) + " 分钟 · 疑似干扰 "
      + number(day.task_interruptions) + " 次\nEsc 挽回 " + number(day.guard_esc_saves) + " 次" : "\n未采集前台活动"));
    const select = () => selectDate(day.date, true);
    group.addEventListener("click", select);
    group.addEventListener("keydown", event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select();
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
  const timeline = $("timeline");
  const start = timeline.querySelector('[aria-expanded="true"]')?.dataset.start;
  state.saving = true;
  $("refresh").disabled = true;
  source.disabled = true;
  let saved = false;
  try {
    await api("/api/annotations" + (remove ? "/delete" : ""), payload);
    saved = true;
    const loaded = await load(date, true);
    if (loaded) {
      feedback(remove ? "已移除线下标记。" : "已标为线下讨论 / 会议。");
      const segment = start && timeline.querySelector('[data-start="' + start + '"]');
      (segment || timeline).focus({ preventScroll: true });
    } else feedback("线下标记已更新。读取新结果失败，请刷新。", true);
  } catch (error) {
    feedback("更新线下标记失败。" + (error.message ? " " + error.message : ""), true);
  } finally {
    source.disabled = false;
    state.saving = false;
    $("refresh").disabled = state.loading;
    if (!saved) source.focus();
  }
}

function duration(seconds) {
  return seconds < 60 ? number(seconds) + " 秒" : number(seconds / 60) + " 分钟";
}

function appName(name) {
  return name === "WeChat" ? "微信" : name.replace(/\.exe$/i, "").replace(" (Web AI)", " 网页 AI");
}

function reviewComparison(metrics, baseline) {
  if (metrics.active_minutes < 30) return "当日活跃不足 30 分钟，暂不比较频率。";
  const rate = metrics.interruptions_per_hour;
  const current = "每活跃小时打开疑似干扰应用 " + number(rate) + " 次";
  if (baseline?.rate == null) return current + "。此前 7 天可比较的记录不足 3 天。";
  const diff = rate - baseline.rate;
  const change = Math.abs(diff) < .05 ? "持平" : (diff > 0 ? "多 " : "少 ") + number(Math.abs(diff)) + " 次";
  return current + "，比此前 7 天的中位数（" + number(baseline.rate) + " 次）" + change
    + "。参考了 " + baseline.days + " 个活跃满 30 分钟的日期。";
}

function renderReview(day, baseline) {
  const review = day?.review;
  const metrics = day?.kpis;
  const available = Boolean(metrics?.active_minutes && review);
  $("review-heading").textContent = day ? shortDate(day.date) + " 工作复盘" : "当日复盘";
  $("review-columns").hidden = !available;
  $("review-advice").hidden = true;
  $("review-coverage").textContent = available ? "前台活跃 " + number(metrics.active_minutes) + " 分钟" : "";
  $("review-baseline").textContent = available ? reviewComparison(metrics, baseline) : "";
  if (!available) {
    $("review-lead").textContent = "这一天没有可分析的前台记录。";
    $("review-topics").replaceChildren();
    $("review-patterns").replaceChildren();
    $("review-actions").replaceChildren();
    $("review-unknown").textContent = "";
    return;
  }
  const frequent = review.frequent;
  const peak = review.ai_peak;
  const target = frequent && appName(frequent.app);
  const advice = [];
  const patterns = $("review-patterns");
  patterns.replaceChildren();
  function pattern(title, detail) {
    patterns.append(element("dt", "", title), element("dd", "", detail));
  }
  const top = review.topics[0];
  let lead = top ? "在能识别的主题里，「" + top.name + "」用时最多，累计 " + duration(top.seconds) + "。"
    : "现有标题不足以归纳主要工作。";
  if (frequent && frequent.hits >= 4) {
    lead = frequent.start + "–" + frequent.end + "，" + target + " 进入前台 " + frequent.hits + " 次。";
    if (frequent.topic) lead += "这段时间也在看「" + frequent.topic + "」。";
  } else if (peak) {
    lead = peak.start + "–" + peak.end + "，你在多个 AI 窗口之间短暂回看了 " + peak.returns + " 次。";
  }
  $("review-lead").textContent = lead;
  const topics = $("review-topics");
  topics.replaceChildren();
  for (const item of review.topics) {
    const line = element("li");
    const meter = element("span", "topic-meter");
    meter.style.setProperty("--share", 100 * item.seconds / review.topics[0].seconds + "%");
    const tools = item.apps.slice(0, 3).map(appName).join("、");
    line.append(element("strong", "", item.name), element("span", "topic-time", duration(item.seconds)),
      meter, element("small", "", tools + " · " + item.peak + " 这一小时最多 · 最长一段 " + duration(item.longest)));
    topics.append(line);
  }
  if (!review.topics.length) topics.append(element("li", "no-topic", "暂时没有可辨认且累计满一分钟的主题。"));
  const missed = review.unnamed_apps.map(appName).join("、");
  $("review-unknown").textContent = (day.task_book?.active?"按任务归类后，能辨认主题的工作共 ":"按标题、文件和业务编号归纳，能辨认主题的工作共 ") + duration(review.named_seconds) + "。"
    + (review.unnamed_seconds ? "另有 " + duration(review.unnamed_seconds) + " 看不出具体主题，主要来自 " + missed + "。" : "");
  if (frequent) {
    const from = frequent.source ? "其中 " + frequent.source[1] + " 次从 " + appName(frequent.source[0]) + " 切来。" : "";
    pattern(target + " 进入前台 " + frequent.count + " 次，" + frequent.brief + " 次不到 15 秒",
      from + "已扣除工作沟通通行证和同一任务内的记录，其他短看也可能是工作。");
    if (frequent.hits >= 4 && frequent.brief >= 3 && frequent.brief * 2 >= frequent.count) {
      advice.push(frequent.app === "WeChat"
        ? "需要往返查资料时，在微信遮罩上按 F10。只想看一眼时，等手头这一步做完再看。"
        : "下次连续点开" + target + "时，先完成手头这一步，再集中查看一次。");
    }
  }
  if (peak) {
    const scope = peak.projects >= 2 ? "涉及 " + peak.projects + " 个可识别项目。" : "仅凭切换无法确定是否换了任务。";
    pattern("有 " + review.ai_periods + " 个十分钟时段反复查看 AI",
      peak.start + "–" + peak.end + " 最密集，" + peak.apps.slice(0, 3).map(appName).join("、")
      + " 中有 " + peak.returns + " 次短暂回看。" + scope);
  }
  if (review.waits) {
    pattern("记录到 " + review.waits + " 次 AI 等待，其中 " + review.waits_interrupted + " 次切到疑似干扰应用",
      "只看有前台记录且能配对的回合，最多统计前 60 秒，回复或请求确认时截止。");
  }
  if (review.waits >= 3 && review.waits_interrupted * 3 >= review.waits) {
    advice.push("发出请求后，先在当前任务里写下一条验收条件，收到回复再核对。");
  } else if (peak) {
    advice.push("多个 AI 同时运行时，给后台任务开完成通知，等通知到了再切回去。");
  }
  if (!advice.length && metrics.active_minutes >= 30 && review.topics.length) {
    const topic = review.topics[0];
    advice.push(topic.longest >= 1200
      ? "下次需要连续工作时，可以沿用 " + topic.peak + " 左右的时段，先留出 20 分钟。"
      : "延续「" + topic.name + "」时，先给一个能独立完成的小步骤留出 10 分钟。");
  }
  if (!patterns.childElementCount) pattern("没有发现明显的重复切换", "可观测行为有限，暂不判断分心程度。");
  $("review-actions").replaceChildren(...advice.slice(0, 2).map(text => element("li", "", text)));
  $("review-advice").hidden = !advice.length;
  if (review.longest_seconds) $("review-coverage").textContent += " · 最长连续记录 " + duration(review.longest_seconds);
}

async function reviewRoute(route, decision, source, step) {
  if (state.saving || state.loading) return;
  const date = state.day.date;
  state.saving = true;
  source.disabled = true;
  const message = $("task-message");
  message.textContent = "正在重算…";
  try {
    await api("/api/task-review", { date, id: route.id, decision, step });
    const loaded = await load(date, true);
    message.textContent = loaded ? (decision === "reset" ? "已恢复自动判定。" : "已按你的选择重算。") : "已保存，请刷新查看新结果。";
    const updated = $("task-" + route.id);
    const controls = step ? updated?.querySelector(`[data-step="${step}"]`) : updated?.querySelector(":scope > .rule-actions");
    (controls?.querySelector("button:not(:disabled)") || $("task-routes")).focus({ preventScroll: true });
  } catch (error) {
    message.textContent = "保存失败：" + error.message;
  } finally {
    state.saving = false;
    source.disabled = false;
  }
}

let taskLimit = 40;

function renderTaskFlow(day) {
  if (!$("task-details").open) return;
  const rows = day?.task_flow?.routes || [];
  const longest = day?.task_flow?.longest;
  const metrics = day?.kpis || {};
  const pending = row => ["possible", "unknown"].includes(row.status);
  const labels = { same: "同一任务", possible: "疑似关联", unknown: "未知", different: "不同任务", interrupted: "疑似干扰", mixed: "部分调整" };
  const routeTypes = { return: "往返", chain: "连续操作", pair: "相邻两步" };
  $("task-summary").textContent = `跨窗口协作 ${number(metrics.task_linked_minutes)} 分钟 · 识别到任务切换 ${metrics.task_switches || 0} 次`
    + (metrics.task_return_seconds == null ? "" : ` · 干扰后返回中位 ${duration(metrics.task_return_seconds)}`);
  $("task-summary").title = "任务切换只计明确不同的步骤；返回用时从离开到切回，不代表思路已恢复。";
  $("task-longest").textContent = longest
    ? `最长 ${duration(longest.seconds)}　${longest.start_label} – ${longest.end_label}　${activityLabel(longest)}（合并 ${longest.switches} 次切换）`
    : "暂无可识别的连续工作片段";
  const root = $("task-routes");
  const filter = $("task-filter").value;
  const visible = rows.filter(row => filter === "all" || row.status === filter || row.kind === filter
    || (filter === "paths" && row.kind !== "pair") || (filter === "manual" && row.manual) || (filter === "review" && pending(row)));
  $("task-more").hidden = visible.length <= taskLimit;
  $("task-more").textContent = `再显示 ${Math.min(40, visible.length - taskLimit)} 条（共 ${visible.length} 条）`;
  if (!visible.length) return empty(root, filter === "paths" && rows.length ? "目前只有相邻步骤，可切换到「相邻两步」查看。" : "没有符合条件的记录。");
  const open = new Set([...root.querySelectorAll("details[open]")].map(node => node.closest(".task-route").id));
  root.replaceChildren(...visible.slice(0, taskLimit).map(row => {
    const item = element("article", "task-route");
    item.id = "task-" + row.id;
    const meta = element("div", "route-meta");
    meta.append(element("strong", "route-" + row.status, (row.manual ? "手动 · " : "") + labels[row.status]),
      element("span", "", `${row.start_label} – ${row.end_label}`));
    const path = element("details", "route-path");
    path.open = open.has(item.id);
    const apps = [row.app, ...row.pages.map(page => page.app)];
    const trail = apps.length > 5 ? `${apps.slice(0, 3).join(" → ")} → … → ${apps.at(-1)}` : apps.join(" → ");
    path.append(element("summary", "", `${routeTypes[row.kind]} · ${trail} · ${row.kind === "return" ? "离开 " : ""}${duration(row.seconds)}`),
      element("p", "", `起点：${activityLabel(row) || "无标题"} · ${duration(row.origin_seconds)}`));
    for (const page of row.pages) {
      const line = element("div", "route-step");
      line.dataset.step = page.id;
      line.append(element("span", "", `${page.time}　${activityLabel(page) || "无标题"} · ${duration(page.seconds)}`));
      const controls = element("div", "rule-actions");
      for (const [value, caption] of [["same", "与上一步合并"], ["different", "从这里拆开"], ["reset", "撤销这步"]]) {
        if (value === "reset" && !page.manual) continue;
        const control = button(caption, "rule-btn", () => reviewRoute(row, value, control, page.id));
        control.disabled = page.status === value;
        control.setAttribute("aria-label", page.time + " " + caption);
        controls.append(control);
      }
      if ($("task-edit").checked) line.append(controls);
      path.append(line);
    }
    const description = element("div", "route-description");
    const context = element("div", "route-context", row.title + " → " + (row.pages[0].title || row.pages[0].app));
    context.title = context.textContent;
    description.append(context, path, element("span", "", (row.manual ? "自动依据：" : "") + row.reasons.join("；")));
    const actions = element("div", "rule-actions");
    for (const [decision, text] of [["same", "同一任务"], ["different", "不同任务"], ["reset", "撤销"]]) {
      if (decision === "reset" && !row.manual) continue;
      const choice = button(text, "rule-btn", () => reviewRoute(row, decision, choice));
      choice.disabled = row.manual && row.status === decision;
      choice.setAttribute("aria-label", row.start_label + " " + text);
      actions.append(choice);
    }
    item.append(meta, description);
    if ($("task-edit").checked) item.append(actions);
    return item;
  }));
}

$("task-details").addEventListener("toggle", () => {
  if ($("task-details").open) renderTaskFlow(state.day);
  else {
    $("task-edit").checked = false;
    $("task-routes").replaceChildren();
  }
});
$("task-edit").addEventListener("change", () => renderTaskFlow(state.day));
$("task-filter").addEventListener("change", () => {
  taskLimit = 40;
  $("task-routes").scrollTop = 0;
  renderTaskFlow(state.day);
});
$("task-more").addEventListener("click", () => {
  taskLimit += 40;
  renderTaskFlow(state.day);
});

function activityLabel(segment, topics = []) {
  const key = text => text.trim().replace(/\.exe$/i, "").replace(/\s+/g, " ").toLowerCase();
  const seen = new Set();
  const apps = [];
  for (const app of (segment.app || "").split(" · ")) {
    const name = displayApp(appName(app.trim()));
    if (!name || seen.has(key(name))) continue;
    apps.push(name);
    seen.add(key(name));
    seen.add(key(app));
  }
  const withoutApp = text => (text || "").split(" · ").filter(part => !seen.has(key(part))).join(" · ");
  const work = [];
  for (const topic of topics) {
    const name = withoutApp(topic);
    if (name && !seen.has(key(name))) {
      work.push(name);
      seen.add(key(name));
    }
  }
  const title = withoutApp(segment.title);
  if (work.length) {
    const summary = work.slice(0, 3).join(" → ") + (work.length > 3 ? " …" : "");
    return [...apps, summary].join(" · ") + (title && !seen.has(key(title)) ? "\n窗口 · " + title : "");
  }
  const fallback = segment.known === false ? (segment.kind === "distraction_glance" ? "疑似干扰" : "待识别") : "";
  return [...apps, title || fallback].filter(Boolean).join(" · ");
}

// Match actual foreground operations, not a merged event's surrounding time span.
function windowTopics(book) {
  const ops = book?.ops || [];
  let first = 0;
  return segment => {
    if (segment.annotation_id != null) return [];
    while (first < ops.length && ops[first].end <= segment.start) first++;
    const names = new Set();
    for (let i = first; i < ops.length && ops[i].start < segment.end; i++) {
      const op = ops[i];
      if (op.end <= segment.start || !op.known || !op.work) continue;
      if (op.app !== segment.app && !["co_work", "thrashing_burst"].includes(segment.kind)) continue;
      const name = book.catalog[op.task]?.name;
      if (name) names.add(name);
    }
    return [...names];
  };
}

function openSegment(segment, selected, description) {
  const wasOpen = selected.getAttribute("aria-expanded") === "true";
  closePopover();
  hideTooltip();
  if (wasOpen) return;
  selected.setAttribute("aria-expanded", "true");
  const info = element("div", "popover-info");
  info.append(element("strong", "", segment.start_label + " – " + segment.end_label),
    element("p", "", [kinds[segment.kind], description, duration(segment.duration_seconds)].filter(Boolean).join(" · ")));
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
  const submit = button(remove ? "移除线下标记" : "标为线下讨论 / 会议", "primary", () => {
    const payload = remove ? { id: segment.annotation_id }
      : { date: state.day.date, start: segment.start, end: segment.end, note: note.value.trim() || "线下讨论 / 会议" };
    updateAnnotation(payload, remove, submit);
  });
  popover.append(submit, button("关闭", "", () => closePopover(true)));
  popover.hidden = false;
  submit.focus({ preventScroll: true });
}

function pinType(pin) {
  if (pin.phase === "thinking_start") return ["▲", "prompt", "提交思考"];
  if (pin.phase === "blocked_waiting") return ["◆", "permission", "权限阻塞"];
  return ["●", "turn", "回合完成"];
}

function waveSamples(segments, hourly, start, end) {
  const count = cap(Math.ceil((end - start) / 240), 12, 120);
  const step = (end - start) / count;
  const byHour = new Map(hourly.map(row => [Number(row.hour), row]));
  const samples = Array.from({ length: count }, (_, index) => {
    const mid = start + (index + .5) * step;
    return { x: (index + .5) / count * 1000, rate: 0,
      warning: byHour.get(new Date(mid * 1000).getHours())?.oom_warning, burst: false };
  });
  for (const segment of segments) {
    const first = Math.max(start, segment.start);
    const last = Math.min(end, segment.end);
    if (last <= first || !segment.switches) continue;
    const firstBin = Math.floor((first - start) / step);
    if (segment.switches === 1) {
      samples[firstBin].rate += 240 / step;
      continue;
    }
    const lastBin = Math.min(count - 1, Math.ceil((last - start) / step) - 1);
    for (let index = firstBin; index <= lastBin; index++) {
      const overlap = Math.min(last, start + (index + 1) * step) - Math.max(first, start + index * step);
      if (overlap <= 0) continue;
      samples[index].rate += segment.switches * overlap / (segment.end - segment.start) * 240 / step;
      if (segment.kind === "thrashing_burst") samples[index].burst = true;
    }
  }
  return samples;
}

function timelineWave(samples) {
  const svg = svgChart(1000, 58, "活跃跨度内每 4 分钟的切换密度");
  svg.setAttribute("preserveAspectRatio", "none");
  const defs = graphic("defs", {});
  const fill = svgGradient(defs, "wave-fill", [["var(--cyan)", .5], ["var(--cyan)", .01]], true);
  const warm = svgGradient(defs, "wave-hot", [["var(--rose)", .64], ["var(--amber)", .04]], true);
  const clip = graphic("clipPath", { id: "wave-warm-regions" });
  const bin = 1000 / samples.length;
  const max = peak(samples.map(sample => sample.rate));
  const points = samples.map(sample => ({ x: sample.x, y: 53 - sample.rate / max * 44 }));
  points.unshift({ x: 0, y: points[0].y });
  points.push({ x: 1000, y: points.at(-1).y });
  samples.forEach((sample, index) => {
    if (sample.warning || sample.burst && sample.rate >= 4) {
      clip.append(graphic("rect", { x: index * bin, y: 0, width: bin + .1, height: 58 }));
    }
  });
  defs.append(clip);
  const path = area(points, 58), line = spline(points);
  svg.append(defs,
    graphic("path", { d: "M 0 15 H 1000 M 0 35 H 1000 M 0 54 H 1000", class: "wave-grid" }),
    graphic("path", { d: path, fill }), graphic("path", { d: line, class: "wave-line" }),
    graphic("path", { d: path, fill: warm, "clip-path": "url(#wave-warm-regions)" }),
    graphic("path", { d: line, class: "wave-line warm-line", "clip-path": "url(#wave-warm-regions)" }));
  return svg;
}

let windowMode = false;
$("timeline-mode").addEventListener("click", () => {
  windowMode = !windowMode;
  renderTimeline(state.day.timeline, state.day.hourly);
});

function taskColor(id) {
  const hue = 150 + (parseInt(id.slice(0, 6), 16) % 135);
  return "hsl(" + hue + " 67% 60%)";
}

function elapsed(seconds) {
  const n = Math.round(seconds);
  if (seconds < 1) return (seconds < .1 ? "<0.1" : seconds.toFixed(1)) + " 秒";
  return n < 60 ? n + " 秒" : Math.floor(n / 60) + " 分 " + String(n % 60).padStart(2, "0") + " 秒";
}

function renderEvents(events) {
  const root = $("event-list");
  const folds = new Map();
  $("event-panel").hidden = !events?.length;
  if (!events?.length) return folds;
  const opened = new Set([...root.querySelectorAll("details[open]")].map(d => d.dataset.start));
  const oldScroll = root.dataset.day === state.day?.date ? root.scrollTop : 0;
  root.dataset.day = state.day?.date || "";
  const rows = new Map((state.day?.task_book?.ops || []).map(o => [o.id, o]));
  const catalog = state.day?.task_book?.catalog || {};
  const compact = !$("brief-events").checked;
  const list = document.createDocumentFragment();
  for (const e of [...events].reverse()) {
    if (!e.ids) continue;
    const ops = e.ids.map(id => rows.get(id)).filter(Boolean);
    const panel = element("details", "event-row");
    const heading = element("summary");
    panel.dataset.start = String(e.start);
    panel.hidden = compact && e.duration_seconds < 10 && !opened.has(panel.dataset.start);
    const hue = e.known ? taskColor(e.task) : e.kind === "distraction_glance" ? "var(--rose)" : "var(--quiet)";
    panel.style.setProperty("--event", hue);
    const title = e.known ? e.title : appName(e.app) + " · " + (e.kind === "distraction_glance" ? "疑似干扰" : "待识别");
    const path = [...new Set(ops.filter(o => o.task === e.task).map(o => o.step || appName(o.app)))];
    const steps = element("span", "event-path", path.slice(0,4).join(" → ") + (path.length > 4 ? " …" : ""));
    heading.append(element("time", "", e.start_label + " – " + e.end_label), element("strong", "", title),
      steps, element("span", "event-elapsed", elapsed(e.duration_seconds)));
    if (e.other_seconds) steps.append(element("small", "", " 另计 " + elapsed(e.other_seconds)));
    panel.append(heading);
    const body = element("div", "event-body");
    const alternative = state.day?.task_book?.comparison?.labels;
    if (alternative) {
      const matched = ops.filter(o => o.task === e.task).flatMap(o => alternative[o.id] || []);
      const names = [...new Set(matched)];
      if (names.length) body.append(element("div", "event-compare", "MineContext 对照　" + names.join(" · ")));
    }
    if (e.other_seconds) {
      const side = e.side.map(s => (s.known ? s.title : appName(s.app || s.title) + " 待识别") + " " + elapsed(s.seconds));
      body.append(element("p", "", "期间另计 " + side.join("、") + "，未计入本事件。"));
    }
    for (const op of ops) {
      const other = op.task !== e.task;
      const item = element("div", other ? "event-action side" : "event-action");
      const label = op.step || (other && op.known ? catalog[op.task]?.name : "") || (op.known ? catalog[op.task]?.name : "待识别");
      item.append(element("span", "", time(op.start) + ":" + String(new Date(op.start * 1000).getSeconds()).padStart(2,"0")),
        element("span", "", appName(op.app)), element("span", "", label),
        element("span", "", other ? "另计" : op.via), element("span", "", elapsed(op.seconds)));
      body.append(item);
    }
    panel.append(body);
    panel.open = opened.has(panel.dataset.start);
    list.append(panel);
    folds.set(e.start, panel);
  }
  root.replaceChildren(list);
  root.scrollTop = oldScroll;
  return folds;
}

$("brief-events").addEventListener("change", () => renderTimeline(state.day.timeline, state.day.hourly));

function renderTimeline(data, hourly) {
  const goals = !windowMode && Array.isArray(data.task_segments);
  const track = goals ? (data.events || data.task_segments) : data.segments;
  const folds = renderEvents(goals ? data.events : null);
  const toggle = $("timeline-mode");
  toggle.hidden = !Array.isArray(data.task_segments);
  toggle.textContent = goals ? "查看窗口" : "查看任务";
  $("spectrum-legend").hidden = goals;
  const key = $("goal-key");
  key.hidden = !goals;
  const items = (state.day?.task_book?.tasks || []).filter(t => t.seconds > t.unknown).slice(0, 5);
  key.replaceChildren(...items.map(t => {
    const item = element("span");
    const dot = element("i", "dot");
    dot.style.background = taskColor(t.id);
    item.append(dot, t.name + " · " + duration(t.seconds));
    return item;
  }), element("span", "", "灰色 · 待识别或其他"), element("span", "rose", "红色 · 疑似干扰"));
  closePopover();
  const root = $("timeline");
  const annotations = $("annotations");
  annotations.hidden = !data.annotations.length;
  annotations.replaceChildren(...data.annotations.map(item => {
    const chip = element("span", "annotation");
    const label = item.start_label + " – " + item.end_label + (item.note ? " · " + item.note : "");
    const remove = button("×", "", () => updateAnnotation({ id: item.id }, true, remove));
    remove.setAttribute("aria-label", "移除线下标记 " + label);
    chip.append(icon("purple"), element("span", "", label), remove);
    return chip;
  }));

  let start = data.active_span_start, end = data.active_span_end;
  if (data.agent_pins.length) {
    if (!(end > start)) {
      start = Math.max(data.day_start_epoch, data.agent_pins[0].timestamp - 120);
      end = Math.min(data.day_end_epoch, data.agent_pins.at(-1).timestamp + 120);
    } else {
      start = Math.min(start, data.agent_pins[0].timestamp);
      end = Math.max(end, data.agent_pins.at(-1).timestamp);
    }
  }
  $("timeline-range").textContent = end > start ? time(start) + " – " + time(end) + " · 活跃跨度" : "";
  if (!(end > start)) {
    empty(root, "当天暂无活跃时段");
    return;
  }
  const span = end - start;
  const position = epoch => cap((epoch - start) / span * 100, 0, 100);
  const tracks = element("div", "tracks");
  const wave = element("div", "timeline-track wave-track");
  const samples = waveSamples(goals ? data.task_segments : track, hourly, start, end);
  const waveLabel = element("span", "track-label", goals ? "任务切换" : "窗口切换");
  waveLabel.append(element("small", "", "次 / 4 分钟"));
  wave.append(waveLabel, timelineWave(samples));

  const segments = element("div", "timeline-track segment-track");
  segments.setAttribute("role", "group");
  segments.setAttribute("aria-label", goals ? "选择工作阶段查看明细" : "注意力片段，选择片段可编辑线下标记");
  segments.append(element("span", "track-label", goals ? "工作阶段" : "窗口光谱"));
  const topicsFor = windowTopics(state.day?.task_book);
  for (const segment of track) {
    const left = position(segment.start), right = position(segment.end);
    if (right <= left) continue;
    const choice = button(null, "segment " + (kinds[segment.kind] ? segment.kind : "normal_work"));
    choice.dataset.start = segment.start;
    if (goals && segment.known) {
      choice.style.setProperty("--activity", taskColor(segment.task));
      choice.dataset.task = segment.task;
    }
    choice.style.left = left + "%";
    choice.style.width = (right - left) + "%";
    for (const side of segment.side || []) {
      const shade = element("i", "event-break");
      shade.style.left = (side.start - segment.start) / (segment.end - segment.start) * 100 + "%";
      shade.style.width = (side.end - side.start) / (segment.end - segment.start) * 100 + "%";
      choice.append(shade);
    }
    if (goals && segment.known && right - left > 5.5) {
      const label = segment.title === "浏览前端设计案例" && right-left < 10 ? "前端案例" : segment.title;
      choice.append(element("span","event-label",label));
    } else if (right - left > 4.5 && (segment.kind === "deep_focus" || segment.kind === "focused_work")) {
      choice.append(element("span", "segment-duration", number(segment.duration_seconds / 60, segment.duration_seconds >= 600 ? 0 : 1) + "m"));
    }
    const fold = folds.get(segment.start);
    choice.setAttribute("aria-controls", fold ? "event-list" : "segment-popover");
    choice.setAttribute("aria-expanded", "false");
    const description = activityLabel(segment, goals ? [] : topicsFor(segment));
    tooltipFor(choice, segment.start_label + " – " + segment.end_label + " · " + (segment.other_seconds ? "工作阶段 · 另计 " + elapsed(segment.other_seconds) : kinds[segment.kind] || "活动")
      + "\n" + description
      + "\n" + duration(segment.duration_seconds) + " · " + (goals && segment.operations ? segment.operations + " 个操作" : number(segment.switches) + " 次切换"));
    if (fold) {
      fold.addEventListener("toggle", () => choice.setAttribute("aria-expanded", String(fold.open)));
      choice.setAttribute("aria-expanded", String(fold.open));
      choice.addEventListener("click", () => {
        fold.hidden = false;
        fold.open = true;
        fold.scrollIntoView({block:"nearest"});
        fold.querySelector("summary").focus({preventScroll:true});
      });
    } else choice.addEventListener("click", () => openSegment(segment, choice, description));
    segments.append(choice);
  }

  const pins = element("div", "timeline-track pin-track");
  pins.setAttribute("role", "group");
  pins.setAttribute("aria-label", "Agent 生命周期泳道");
  const lanes = [...new Set(data.agent_pins.map(pin => pin.agent))];
  if (!lanes.length) pins.append(element("span", "track-label", "暂无 Agent 事件"));
  const laneHeight = 15;
  if (lanes.length) pins.style.height = (lanes.length * laneHeight + 10) + "px";
  lanes.forEach((name, index) => {
    const lane = element("div", "agent-lane");
    lane.style.top = (12 + index * laneHeight) + "px";
    lane.style.setProperty("--agent", appColors[name] || "var(--slate)");
    lane.append(element("span", "agent-lane-name", name));
    pins.append(lane);
  });
  const starts = new Map();
  const markers = [];
  for (const pin of data.agent_pins) {
    const x = position(pin.timestamp);
    const y = 12 + lanes.indexOf(pin.agent) * laneHeight;
    const key = pin.agent + "\n" + pin.project;
    if (pin.phase === "thinking_start") starts.set(key, x);
    if (pin.phase === "turn_end" && starts.has(key)) {
      const from = starts.get(key);
      starts.delete(key);
      if (x > from) {
        const span = element("span", "agent-span");
        span.style.left = from + "%";
        span.style.width = (x - from) + "%";
        span.style.top = y + "px";
        span.style.setProperty("--agent", appColors[pin.agent] || "var(--cyan)");
        pins.append(span);
      }
    }
    const [shape, color, label] = pinType(pin);
    const marker = button(shape, "pin " + color);
    marker.style.left = x + "%";
    marker.style.top = y + "px";
    tooltipFor(marker, [pin.time_label, pin.agent, label, pin.event, pin.project].filter(Boolean).join(" · "));
    markers.push(marker);
  }
  pins.append(...markers);

  const axis = element("div", "axis");
  const guides = element("div", "track-guides");
  guides.setAttribute("aria-hidden", "true");
  for (let index = 0; index <= 8; index++) {
    const tick = element("time", "", time(start + span * index / 8));
    const line = element("i");
    tick.style.left = line.style.left = (100 * index / 8) + "%";
    axis.append(tick);
    guides.append(line);
  }
  const cursor = element("div", "time-cursor");
  const cursorTime = element("span");
  const cursorDot = element("i", "time-dot");
  const maxRate = peak(samples.map(sample => sample.rate));
  cursor.setAttribute("aria-hidden", "true");
  cursor.append(cursorTime, cursorDot);
  tracks.append(guides, wave, segments, pins, axis, cursor);
  tracks.addEventListener("pointermove", event => {
    const bounds = tracks.getBoundingClientRect();
    const fraction = cap((event.clientX - bounds.left) / bounds.width, 0, 1);
    const clockText = time(start + fraction * span);
    const onWave = wave.contains(event.target);
    const sample = samples[Math.min(samples.length - 1, Math.floor(fraction * samples.length))];
    cursor.classList.add("visible");
    cursor.classList.toggle("on-wave", onWave);
    cursor.style.left = (onWave ? sample.x / 10 : fraction * 100) + "%";
    if (onWave) cursorDot.style.top = (53 - sample.rate / maxRate * 44) / 58 * wave.clientHeight + "px";
    cursor.classList.toggle("align-left", fraction < .05);
    cursor.classList.toggle("align-right", fraction > .95);
    cursorTime.textContent = clockText;
    if (onWave) {
      showTooltip(clockText + (sample.warning ? " · ⚠ 过载小时" : "")
        + "\n切换密度 " + number(sample.rate) + " 次 / 4 分钟", event.clientX + 14, event.clientY + 16);
    }
  });
  wave.addEventListener("pointerleave", hideTooltip);
  tracks.addEventListener("pointerleave", () => { cursor.classList.remove("visible", "on-wave"); hideTooltip(); });
  root.replaceChildren(tracks);
}

function setSessionFilter(filter) {
  if (filter === state.sessionFilter) return;
  state.sessionFilter = filter;
  renderSessions(state.day?.ai_sessions || [], state.day?.unclassified_items || []);
}

async function applyDomainRule(kind, target, role, btn) {
  if (state.loading || state.saving) return;
  const date = state.day?.date;
  state.saving = true;
  btn.disabled = true;
  try {
    await api("/api/rules", { kind, target, role });
    const loaded = await load(date, true);
    if (loaded) {
      const roleLabel = { work: "工作/创作", aux: "事务辅助（联调免罚）", distraction: "干扰源", reset: "默认自动识别" }[role] || role;
      feedback("已将 " + target + " 设为「" + roleLabel + "」，当日指标已重算。");
    }
  } catch (error) {
    feedback("保存归类规则失败。" + (error.message ? " " + error.message : ""), true);
  } finally {
    btn.disabled = false;
    state.saving = false;
  }
}

const sessionFilterKeys = ["top", "work", "ai", "polling", "rules", "all"];
const sessionFilters = sessionFilterKeys.map(filter => {
  const choice = button(null, "", () => setSessionFilter(filter));
  choice.setAttribute("aria-controls", "session-table");
  return choice;
});
$("session-filters").append(...sessionFilters);
$("session-toggle").addEventListener("click", () => setSessionFilter(state.sessionFilter === "all" ? "top" : "all"));

function sessionBadge(session) {
  if (session.over_polling) return ["rose", "⚠ 高频轮询", "打地鼠轮询 · 至少 5 段，平均停留少于 15 秒"];
  if (session.category === "work") {
    const reading = ["Obsidian", "WPS Office", "Chrome", "Edge", "Firefox", "Brave", "Safari", "Arc", "Browser", "Notion"].includes(session.host);
    if (session.avg_dwell_seconds >= 45) return ["focus", reading ? "● 沉浸阅读" : "● 沉浸创作", "单段平均驻留 ≥ 45 秒"];
    return ["neutral", reading ? "● 阅读浏览" : "● 常规创作", ""];
  }
  if (session.avg_dwell_seconds >= 45) return ["focus", "● 心流稳态", "AI 协作节奏平稳"];
  return ["neutral", "● 常规协作", ""];
}

function renderRuleRows(root, items) {
  $("session-thead").innerHTML = '<tr><th scope="col">类型</th><th scope="col">域名 / 应用</th><th scope="col">前台时长</th><th scope="col">片段</th><th scope="col">一键归类（实时重算）</th></tr>';
  if (!items.length) {
    const cell = element("td", "empty-cell", "当前无未归类域名或自定义规则");
    cell.colSpan = 5;
    const row = element("tr");
    row.append(cell);
    root.replaceChildren(row);
    return;
  }
  root.style.setProperty("--session-count", Math.max(1, Math.min(8, items.length)));
  root.replaceChildren(...items.map(item => {
    const row = element("tr");
    const kindTd = element("td");
    const pill = element("span", "host-pill", item.kind === "domain" ? "域名" : "应用");
    pill.style.setProperty("--host", item.kind === "domain" ? "var(--cyan)" : "var(--indigo)");
    kindTd.append(pill);

    const targetTd = element("td", "session-task");
    targetTd.title = item.display_target + " · " + item.sample_title;
    targetTd.append(
      element("span", "repo-tag", item.display_target),
      element("span", "task-name", item.sample_title),
    );

    const minTd = element("td", "session-minutes", number(item.active_minutes) + "m");
    const segTd = element("td", "session-visits", number(item.segments, 0));
    const actTd = element("td");
    const actions = element("div", "rule-actions");
    for (const [role, text, cls] of [
      ["work", "工作", "active-work"],
      ["aux", "事务辅助", "active-aux"],
      ["distraction", "干扰", "active-distraction"],
    ]) {
      const active = item.role === role;
      const btn = button(text, "rule-btn" + (active ? " " + cls : ""), () => {
        applyDomainRule(item.kind, item.target, active ? "reset" : role, btn);
      });
      btn.title = active ? "当前已生效，再次点击恢复默认自动识别" : "将 " + item.display_target + " 归类为" + text;
      actions.append(btn);
    }
    if (item.role && item.role !== "unclassified") {
      const resetBtn = button("重置", "rule-btn", () => applyDomainRule(item.kind, item.target, "reset", resetBtn));
      actions.append(resetBtn);
    }
    actTd.append(actions);
    row.append(kindTd, targetTd, minTd, segTd, actTd);
    return row;
  }));
}

function renderSessions(sessions, unclassifiedItems = []) {
  const root = $("sessions");
  const scrolling = $("session-table");
  const previousWidths = new Map([...root.querySelectorAll(".session-bar i")]
    .map(bar => [bar.dataset.session, bar.style.getPropertyValue("--width")]));
  const workSessions = sessions.filter(session => session.category === "work");
  const aiList = sessions.filter(session => session.category !== "work");
  const polling = sessions.filter(session => session.over_polling);
  const pollingCount = polling.length;
  const pendingCount = unclassifiedItems.filter(item => item.role === "unclassified").length;
  const filter = state.sessionFilter, all = filter === "all";
  $("session-total").textContent = (sessions.length || unclassifiedItems.length)
    ? workSessions.length + " 项阅读/创作 · " + aiList.length + " 条 AI 会话"
      + (pendingCount ? " · " + pendingCount + " 项待归类" : "") : "";
  $("session-filters").hidden = !(sessions.length || unclassifiedItems.length);
  $("session-footer").hidden = filter === "rules" || sessions.length <= 8;
  const labels = [
    "主力 Top 8",
    "阅读/创作 (" + workSessions.length + ")",
    "AI 会话 (" + aiList.length + ")",
    "高频轮询 (" + pollingCount + ")",
    "待归类/规则 (" + (pendingCount || unclassifiedItems.length) + ")",
    "全部 (" + sessions.length + ")",
  ];
  sessionFilters.forEach((choice, index) => {
    choice.textContent = labels[index];
    choice.setAttribute("aria-pressed", String(filter === sessionFilterKeys[index]));
  });
  scrolling.scrollTop = 0;
  if (filter === "rules") {
    renderRuleRows(root, unclassifiedItems);
    return;
  }
  $("session-thead").innerHTML = '<tr><th scope="col">宿主</th><th scope="col">项目 / 任务</th><th scope="col">活跃时长</th><th scope="col">访问段</th><th scope="col">状态 / 驻留</th></tr>';
  const visible = all ? sessions
    : filter === "work" ? workSessions
    : filter === "ai" ? aiList
    : filter === "polling" ? polling
    : sessions.slice(0, 8);
  root.style.setProperty("--session-count", Math.max(1, Math.min(8, visible.length)));
  const toggle = $("session-toggle");
  toggle.textContent = all ? "收起至 Top 8" : "展开全部 " + sessions.length + " 项任务与会话";
  toggle.setAttribute("aria-expanded", String(all));
  if (!visible.length) {
    const emptyMsg = !sessions.length ? "当天暂无专注任务或 AI 会话记录"
      : filter === "work" ? "当天暂无阅读 / 创作任务记录"
      : filter === "ai" ? "当天暂无 AI 会话记录"
      : "当天暂无高频轮询会话";
    const cell = element("td", "empty-cell", emptyMsg);
    cell.colSpan = 5;
    const row = element("tr");
    row.append(cell);
    root.replaceChildren(row);
    return;
  }
  const maxMinutes = Math.max(...visible.map(session => session.active_minutes));
  root.replaceChildren(...visible.map(session => {
    const row = element("tr", session.over_polling ? "session-hot" : "");
    const host = element("td");
    const hostLabel = element("span", "host-pill", session.host);
    hostLabel.style.setProperty("--host", appColors[session.host] || "var(--slate)");
    host.append(hostLabel);
    const task = element("td", "session-task");
    task.title = session.task;
    const divider = session.task.indexOf(" / ");
    if (divider >= 0) {
      task.append(element("span", "repo-tag", session.task.slice(0, divider)),
        element("span", "task-name", session.task.slice(divider + 3)));
    } else {
      task.append(element("span", "task-name", session.task));
    }
    const minutes = element("td", "session-minutes");
    const spent = element("span", "session-spent", number(session.active_minutes) + "m");
    spent.append(element("small", "", " · " + percent(session.share_percent)));
    const bar = element("div", "session-bar");
    bar.title = percent(session.share_percent) + " 的专注与会话活跃时长";
    const fill = element("i");
    fill.dataset.session = JSON.stringify([session.host, session.task]);
    fill.style.setProperty("--previous-width", previousWidths.get(fill.dataset.session) || "0%");
    fill.style.setProperty("--width", (session.active_minutes > 0 ? cap(session.active_minutes / maxMinutes * 100, 4, 100) : 0) + "%");
    bar.append(fill);
    minutes.append(spent, bar);
    const dwell = element("td");
    const [badgeTone, badgeText, badgeTitle] = sessionBadge(session);
    const badge = element("span", "badge session-status " + badgeTone, badgeText);
    if (badgeTitle) badge.title = badgeTitle;
    dwell.append(badge, element("span", "session-dwell", number(session.avg_dwell_seconds) + "s/次"));
    row.append(host, task, minutes, element("td", "session-visits", number(session.segments, 0)), dwell);
    return row;
  }));
}

function renderHourly(rows) {
  const root = $("hourly");
  const chart = root.firstElementChild || element("div", "heat");
  const maxFlash = peak(rows.map(row => row.flashes));
  const hours = new Map(rows.map(row => [Number(row.hour), row]));
  for (let hour = 0; hour < 24; hour++) {
    const row = hours.get(hour);
    const label = String(hour).padStart(2, "0");
    let cell = chart.children[hour];
    if (!cell) {
      cell = button(null, "hour");
      cell.append(element("span", "heat-top"), element("span", "heat-bottom"), element("span", "heat-hour", label),
        element("span", "heat-oom", "⚠"));
      tooltipFor(cell, label + ":00");
      chart.append(cell);
    }
    cell.classList.toggle("oom", Boolean(row?.oom_warning));
    cell.style.setProperty("--deep", ((row?.deep_minutes || 0) / 60 * 100) + "%");
    cell.style.setProperty("--flash", ((row?.flashes || 0) / maxFlash * 100) + "%");
    cell.lastElementChild.hidden = !row?.oom_warning;
    cell.dataset.tooltip = label + ":00" + (row?.oom_warning ? " · 过载提醒" : "") + "\n深水区 " + number(row?.deep_minutes || 0)
      + " 分钟 · 任务闪切 " + number(row?.flashes || 0) + " 次\n任务切换 " + number(row?.switches || 0)
      + " 次 · 疑似干扰 " + number(row?.distraction_opens || 0) + " 次";
    cell.setAttribute("aria-label", cell.dataset.tooltip.replace(/\n/g, "，"));
  }
  if (!chart.isConnected) root.replaceChildren(chart);
}

function renderShield(data) {
  const saves = data.guard_esc_saves || 0, allowed = data.guard_allowed || 0;
  const rate = saves + allowed ? Math.round(saves / (saves + allowed) * 100) : null;
  const svg = svgChart(56, 56, "Esc 拦截率 " + percent(rate));
  svg.append(graphic("circle", { cx: 28, cy: 28, r: 23, class: "shield-rail" }),
    graphic("circle", { cx: 28, cy: 28, r: 23, pathLength: 100, class: "shield-arc",
      "stroke-dasharray": (rate || 0) + " 100", transform: "rotate(-90 28 28)" }),
    graphic("text", { x: 28, y: 32, "text-anchor": "middle", class: "shield-value" }, percent(rate)));
  const detail = element("div", "shield-detail");
  const workChatNote = data.guard_work_chats ? "（含工作沟通 " + data.guard_work_chats + " 次）" : "";
  detail.append(element("h3", "", "微摩擦护盾拦截率"),
    element("p", "", rate == null ? "当天无护盾决策" : "Esc 挽回 " + saves + " 次 · 确认放行 " + allowed + " 次" + workChatNote));
  $("shield").replaceChildren(svg, detail);
}

function renderLag(rows) {
  const root = $("lag");
  $("lag-count").textContent = rows.length ? rows.length + " 段" : "";
  if (!rows.length) {
    empty(root, "当天暂无 Agent 返回延迟记录");
    return;
  }
  root.replaceChildren(...rows.map(item => {
    const row = element("div", "lag-row");
    const info = element("div");
    info.append(element("strong", "", item.agent),
      element("p", "", [item.event, displayApp(item.foreground_app)].filter(Boolean).join(" · ")));
    const tag = element("span", "lag-tag");
    tag.append(element("span", "badge " + (/线下|业务|offline/i.test(item.attribution) ? "purple" : "rose"), item.attribution),
      element("small", "", duration(item.lag_seconds)));
    row.append(element("time", "", item.time_label), info, tag);
    return row;
  }));
}

function render() {
  hideTooltip();
  renderDates();
  const day = state.day;
  const days = state.dates.days;
  renderReview(day, days.find(item => item.date === day?.date)?.baseline);
  renderHero(day, days.find(item => item.date === day?.date) || (day && {...day.kpis, oom_hours:day.hourly.filter(h=>h.oom_warning).length}), days.find(item => item.active_minutes > 0));
  renderKpis(day?.kpis || {});
  if ($("task-details").dataset.date !== day?.date) {
    $("task-details").dataset.date = day?.date || "";
    $("task-filter").value = "paths";
    $("task-edit").checked = false;
    $("task-details").open = false;
    taskLimit = 40;
    $("task-message").textContent = "";
  }
  renderTaskFlow(day);
  renderSankey(day?.sankey || { nodes: [], links: [] }, day?.kpis.distraction_opens);
  renderTrend(days, day?.date);
  renderTimeline(day?.timeline || { segments: [], agent_pins: [], annotations: [] }, day?.hourly || []);
  renderSessions(day?.ai_sessions || [], day?.unclassified_items || []);
  const hours = day?.hourly || [];
  renderHourly(day?.timeline?.task_segments ? hours.map(h => ({ ...h,
    flashes: h.task_flashes, switches: h.task_switches, deep_minutes: h.task_deep_minutes, distraction_opens: h.task_interruptions })) : hours);
  renderShield(day?.kpis || {});
  renderLag(day?.lag_episodes || []);
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const next = theme === "dark" ? "浅色" : "深色";
  $("theme-label").textContent = next;
  $("theme").setAttribute("aria-label", "切换到" + next + "主题");
}

const dashboard = document.querySelector("main");
let spotlightCard, spotlightFrame, spotlightPointer;
dashboard.addEventListener("pointermove", event => {
  if (event.pointerType === "touch") return;
  spotlightPointer = event;
  if (spotlightFrame) return;
  spotlightFrame = requestAnimationFrame(() => {
    spotlightFrame = 0;
    const { target, clientX, clientY } = spotlightPointer;
    const card = target.closest(".card");
    if (card !== spotlightCard) spotlightCard?.classList.remove("spotlit");
    spotlightCard = card;
    if (!card) return;
    const bounds = card.getBoundingClientRect();
    card.style.setProperty("--mx", (clientX - bounds.left) + "px");
    card.style.setProperty("--my", (clientY - bounds.top) + "px");
    card.classList.add("spotlit");
  });
}, { passive: true });
dashboard.addEventListener("pointerleave", () => {
  cancelAnimationFrame(spotlightFrame);
  spotlightFrame = 0;
  spotlightCard?.classList.remove("spotlit");
  spotlightCard = null;
});

$("theme").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(theme);
  try { localStorage.setItem("aw-focus-theme", theme); } catch { /* Theme still applies to this tab. */ }
});
let storedTheme = query.get("theme");
if (storedTheme !== "light" && storedTheme !== "dark") {
  try { storedTheme = localStorage.getItem("aw-focus-theme"); } catch { /* Storage can be disabled. */ }
}
applyTheme(storedTheme === "light" ? "light" : "dark");
$("refresh").addEventListener("click", () => load(state.day?.date, true));
$("focus-lock")?.addEventListener("click", toggleFocusLock);
if (!instantMotion) {
  setInterval(() => {
    if (state.focusLockUntil > 0) renderFocusLockButton();
  }, 1000);
}
$("spectrum-legend").append(...Object.entries(kinds).filter(([k]) => k !== "unclassified").map(([kind, label]) => {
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
  if (!["ArrowLeft", "ArrowRight"].includes(event.key) || event.altKey || event.ctrlKey || event.metaKey
      || event.shiftKey || event.target.closest("input, textarea, select, [contenteditable]")) return;
  const days = state.dates?.days || [];
  const index = days.findIndex(day => day.date === state.day?.date);
  const next = days[index + (event.key === "ArrowLeft" ? -1 : 1)];
  if (next) {
    event.preventDefault();
    selectDate(next.date, $("dates").contains(document.activeElement));
  }
});
function maybeAutoRefresh() {
  if ($("event-panel").contains(document.activeElement) || instantMotion || document.hidden || state.loading || state.saving || state.refreshing) return;
  if (state.dates?.mode !== "live" || !$("segment-popover").hidden || $("task-details").open) return;
  if (Date.now() - state.loadedAt > 5000) load(state.day?.date, true);
}
document.addEventListener("visibilitychange", maybeAutoRefresh);
window.addEventListener("focus", maybeAutoRefresh);
if (!instantMotion) setInterval(maybeAutoRefresh, 30000);
load(null, true);
