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
  sessionFilter: "top", heatmapScrolled: false,
  loadedAt: 0, focusLockUntil: 0,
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

async function load(date, refreshDates = false, restoreDayFocus = false, forceFresh = false) {
  const request = ++state.request;
  state.loading = true;
  state.refreshing = refreshDates;
  $("refresh").disabled = true;
  feedback();
  try {
    const requestedDate = /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "";
    let dates = state.dates;
    const reports = refreshDates ? new Map() : state.reports;
    let day = null;
    if (refreshDates) {
      const params = new URLSearchParams({ include_day: "1" });
      if (requestedDate) params.set("date", requestedDate);
      if (forceFresh) params.set("fresh", "1");
      const bundle = await api("/api/dates?" + params.toString());
      const bundledDay = bundle.day_report || null;
      delete bundle.day_report;
      dates = bundle;
      const selected = requestedDate || dates.selected_date;
      if (bundledDay && bundledDay.date === selected) {
        reports.set(selected, Promise.resolve(bundledDay));
        day = bundledDay;
      } else if (selected) {
        day = await getReport(selected, reports);
      }
    } else {
      const selected = requestedDate || dates.selected_date;
      day = selected ? await getReport(selected, reports) : null;
    }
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

const isoWeekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];

function heatmapLevel(day) {
  if (!day?.active_minutes) return 0;
  const score = focusScore(day) ?? 0;
  return score >= 80 ? 5 : score >= 65 ? 4 : score >= 50 ? 3 : score >= 38 ? 2 : 1;
}

function renderDates() {
  const { days, heatmap_days: rawHeatDays, mode, aw_healthy, aw_url, web_watcher, web_buckets, t3_probe, selected_date: latestSelected } = state.dates;
  const heatDays = rawHeatDays?.length ? rawHeatDays : days;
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

  if (!heatDays.length) {
    $("dates").replaceChildren();
    $("heatmap-months").replaceChildren();
    $("heatmap-stats").replaceChildren();
    $("heatmap-range").textContent = "";
    return;
  }

  const firstDateObj = new Date(heatDays[0].date + "T12:00:00");
  const leadPad = (firstDateObj.getDay() + 6) % 7;
  const totalSlots = leadPad + heatDays.length;
  const totalWeeks = Math.ceil(totalSlots / 7);
  const trailPad = totalWeeks * 7 - totalSlots;
  const firstYm = heatDays[0].date.slice(0, 7).replace("-", ".");
  const lastYm = heatDays.at(-1).date.slice(0, 7).replace("-", ".");
  $("heatmap-range").textContent = `近 ${totalWeeks} 周 · ${firstYm} – ${lastYm}`;

  const monthsRoot = $("heatmap-months");
  monthsRoot.style.setProperty("--weeks", totalWeeks);
  const monthMarks = [];
  let seenMonth = "";
  for (let i = 0; i < heatDays.length; i++) {
    const ym = heatDays[i].date.slice(0, 7);
    if (ym !== seenMonth) {
      seenMonth = ym;
      const weekCol = Math.floor((leadPad + i) / 7);
      monthMarks.push({ weekCol, label: Number(ym.slice(5)) + "月" });
    }
  }
  const monthFrag = document.createDocumentFragment();
  let prevCol = -99;
  for (let i = 0; i < monthMarks.length; i++) {
    const { weekCol, label } = monthMarks[i];
    const nextCol = monthMarks[i + 1]?.weekCol ?? 999;
    if (i === 0 && nextCol - weekCol < 3) continue;
    if (weekCol - prevCol < 3) continue;
    const span = element("span", "", label);
    span.style.gridColumnStart = String(weekCol + 1);
    monthFrag.append(span);
    prevCol = weekCol;
  }
  monthsRoot.replaceChildren(monthFrag);

  const cellsFrag = document.createDocumentFragment();
  for (let p = 0; p < leadPad; p++) {
    const pad = element("span", "hm-cell hm-future");
    pad.setAttribute("aria-hidden", "true");
    cellsFrag.append(pad);
  }

  let activeCount = 0;
  let totalScore = 0;
  let totalDeepMinutes = 0;
  let totalSaves = 0;
  let curStreak = 0;
  let maxStreak = 0;
  const selectedDate = state.day?.date;

  for (let i = 0; i < heatDays.length; i++) {
    const day = heatDays[i];
    const active = day.active_minutes > 0;
    const score = focusScore(day);
    if (active) {
      activeCount++;
      totalScore += score ?? 0;
      totalDeepMinutes += day.task_deep_minutes || 0;
      curStreak++;
      if (curStreak > maxStreak) maxStreak = curStreak;
    } else {
      curStreak = 0;
    }
    totalSaves += day.guard_esc_saves || 0;

    const level = heatmapLevel(day);
    const dayName = isoWeekdays[(leadPad + i) % 7];
    const cell = element(
      "button",
      "hm-cell hm-level-" + level + (day.guard_esc_saves > 0 ? " has-shield" : ""),
    );
    cell.type = "button";
    cell.dataset.date = day.date;
    const tip = active
      ? `${day.date} ${dayName} · 稳态 ${number(score, 0)} 分\n深水区 ${number(day.task_deep_minutes)} 分钟 · 活跃 ${number(day.active_minutes)} 分钟\n疑似干扰 ${number(day.task_interruptions, 0)} 次`
        + (day.guard_esc_saves ? ` · 🛡 Esc 挽回 ${number(day.guard_esc_saves, 0)} 次` : "")
      : `${day.date} ${dayName}\n未采集前台活动`;
    cell.dataset.tooltip = tip;
    cell.setAttribute("aria-label", tip.replace(/\n/g, "，"));
    cell.setAttribute("aria-pressed", String(day.date === selectedDate));
    cellsFrag.append(cell);
  }

  for (let p = 0; p < trailPad; p++) {
    const pad = element("span", "hm-cell hm-future");
    pad.setAttribute("aria-hidden", "true");
    cellsFrag.append(pad);
  }
  $("dates").replaceChildren(cellsFrag);

  const scrollBox = $("heatmap-scroll");
  if (!state.heatmapScrolled && scrollBox) {
    scrollBox.scrollLeft = scrollBox.scrollWidth;
    state.heatmapScrolled = true;
  }

  const currentRow = heatDays.find(d => d.date === selectedDate) || days.find(d => d.date === selectedDate);
  const currentScore = focusScore(currentRow);
  const currentIdx = heatDays.findIndex(d => d.date === selectedDate);
  const currentWeekday = currentIdx >= 0 ? isoWeekdays[(leadPad + currentIdx) % 7] : "";
  const deepHoursText = totalDeepMinutes >= 60
    ? `${number(totalDeepMinutes / 60, 1)} 小时`
    : `${number(totalDeepMinutes, 0)} 分钟`;

  const statTile = (title, val, sub, actionNode = null) => {
    const box = element("div", "hm-stat");
    const head = element("div", "hm-stat-label");
    head.append(element("span", "", title));
    if (actionNode) head.append(actionNode);
    box.append(head, element("div", "hm-stat-value", val), element("div", "hm-stat-sub", sub));
    return box;
  };

  const jumpBack = selectedDate && latestSelected && selectedDate !== latestSelected
    ? button("回到最新", "hm-jump-btn", () => selectDate(latestSelected, true))
    : null;

  const avgScore = activeCount ? Math.round(totalScore / activeCount) : null;
  $("heatmap-stats").replaceChildren(
    statTile(
      "活跃采集 / 均分",
      activeCount ? `${activeCount} 天 · 均分 ${avgScore}` : "0 天",
      `当前连续 ${curStreak} 天 · 最长 ${maxStreak} 天`,
    ),
    statTile("累计深水区", deepHoursText, `合计 ${number(totalDeepMinutes, 0)} 分钟专注`),
    statTile("护盾累计拦截", `${number(totalSaves, 0)} 次`, `估算挽回 ${number(totalSaves * 4, 0)} 分钟`),
    statTile(
      "当前查看",
      selectedDate ? `${shortDate(selectedDate)} ${currentWeekday}` : "—",
      currentRow?.active_minutes
        ? `稳态 ${number(currentScore, 0)} 分 · 深水区 ${number(currentRow.task_deep_minutes)}m`
        : "当天无采集记录",
      jumpBack,
    ),
  );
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
  svg.append(graphic("title", {}, "按全天同一目标专注时长、疑似干扰次数、提交后打开干扰应用的比例和过载小时评分"));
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
    ["目标连续专注", "focus", "分钟", focusDetail, "分钟", 1],
    ["疑似干扰", "rose", "次", "原始打开 " + number(data.distraction_opens, 0) + " 次 · 不含已确认协作", "次", 0],
    ["提交后打开干扰应用", "purple", "%", "60 秒内 · " + number(data.agent_prompts, 0) + " 次提交", "百分点", 1],
    ["目标切换", "amber", "次", switchDetail, "次", 0],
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

// In day reports from earlier servers, recover the clock only when every
// source/destination count agrees with the foreground records.
function crossingTimes(links, nodes, ops) {
  if (links.every((l) => l.times?.length === l.count)) return links.map((l) => l.times);
  const key = (name) =>
    name
      .toLowerCase()
      .replace(/\.exe$/, "")
      .replace(/[ _-]+/g, "");
  const targets = new Map(),
    sources = new Map();
  for (const n of nodes.values()) (n.side === "target" ? targets : sources).set(key(n.label), n.id);
  const samples = links.map(() => []);
  const helpers = new Set(["pythonw", "screenclippinghost", "searchhost", "credentialuibroker"]);
  let prev = null;
  for (const op of ops) {
    const app = key(op.app),
      dst = targets.get(app);
    if (dst && prev && !targets.has(prev.app) && op.start - prev.end <= 15 && op.start >= prev.end) {
      const src = sources.get(prev.app) || "src:__other__";
      const i = links.findIndex((l) => l.source === src && l.target === dst);
      if (i >= 0) samples[i].push(op.start);
    }
    if (!helpers.has(app)) prev = { app, end: op.end };
    else if (app === "screenclippinghost" && op.seconds >= 5) prev = null;
  }
  return links.every((l, i) => samples[i].length === l.count) ? samples : null;
}

let nightView;
function renderSankey(data, distractionOpens) {
  const root = $("sankey"),
    day = state.day;
  const nodes = new Map(data.nodes.map((n) => [n.id, { ...n, flow: 0 }]));
  const links = data.links.filter(
    (l) => l.count > 0 && nodes.get(l.source)?.side === "source" && nodes.get(l.target)?.side === "target",
  );
  const total = links.reduce((sum, l) => sum + l.count, 0);
  const times = crossingTimes(links, nodes, day?.task_book?.ops || []);
  const signature = JSON.stringify([document.documentElement.dataset.theme, day?.date, distractionOpens, data, times]);
  if (nightView?.signature === signature) return;
  const saved = nightView?.destroy();
  nightView = null;
  root.replaceChildren();
  $("flow-total").textContent = number(total, 0) + " 次切出";
  $("ferry-caption").textContent = !total ? "" : times ? "一束光，一次切出" : "汇总演示";
  if (!total) {
    empty(root, "当天没有从工作应用切向干扰应用的记录");
    return;
  }
  const routes = [];
  links.forEach((l, i) => {
    const a = nodes.get(l.source),
      b = nodes.get(l.target);
    a.flow += l.count;
    b.flow += l.count;
    for (let j = 0; j < l.count; j++)
      routes.push({ a, b, link: l, t: times ? times[i][j] : (j + 0.5) / l.count });
  });
  routes
    .sort((a, b) => a.t - b.t)
    .forEach((f, i) => {
      f.id = i;
      if (!times) f.t = i;
    });
  nightView = nightFerry(
    root,
    { routes, links, nodes, total, clock: !!times, day: day.date, opens: distractionOpens || total },
    saved,
  );
  nightView.signature = signature;
}

function nightFerry(root, { routes, links, nodes, total, clock, day, opens }, saved) {
  const sides = ["source", "target"].map((side) =>
    [...nodes.values()]
      .filter((n) => n.side === side && n.flow)
      .sort((a, b) => Number(a.id === "src:__other__") - Number(b.id === "src:__other__") || b.flow - a.flow),
  );
  const anchors = sides.flat();
  const light = document.documentElement.dataset.theme === "light";
  const palette = light ? [
    ["6050bb", "087da3", "05816e", "ae651e", "416eae", "a24c8b", "517389"],
    ["d2415d", "b5680c", "a2327a", "ba512b", "8054ad"],
  ] : [
    ["b699ff", "62d9ff", "66e9ca", "ffd286", "93acff", "e699cf", "a8d6eb"],
    ["ff936f", "ffda83", "ff94c5", "ee9665", "efc3ff"],
  ];
  const aliases = new Map([
    ["WeChat", "微信"],
    ["Explorer", "资源管理器"],
    ["Systemsettings", "系统设置"],
  ]);
  for (const [side, list] of sides.entries())
    list.forEach((n, i) => {
      const hex = palette[side][i % palette[side].length];
      n.c = [0, 2, 4].map((k) => parseInt(hex.slice(k, k + 2), 16));
      n.h = "#" + hex;
      n.name = aliases.get(n.label) || displayApp(n.label);
    });
  const field = element("div", "ferry-field"),
    base = element("canvas"),
    layer = element("canvas");
  const ctx = base.getContext("2d"),
    m = layer.getContext("2d");
  field.append(base, layer);
  const controls = element("div", "ferry-controls");
  const progress = element("input", "ferry-progress");
  progress.type = "range";
  progress.min = 0;
  progress.max = routes.length - 1;
  progress.step = 1;
  progress.setAttribute("aria-label", "定位到一次切出");
  const meter = element("canvas", "ferry-strip"),
    strip = element("div", "ferry-seek");
  strip.append(meter, progress);
  const panel = element("div", "ferry-details");
  panel.tabIndex = -1;
  panel.hidden = true;
  const clockText = element("time"),
    trace = element("span", "ferry-trace");
  const info = element("div", "ferry-info");
  info.append(clockText, trace);
  const continued = day === saved?.day;
  let playing = continued ? saved.playing : !instantMotion && !motion.matches;
  let rate = continued ? saved.rate : 1,
    elapsed = 0,
    hoverNode = null,
    focus = null,
    visible = false,
    animation = 0,
    stamp = 0,
    idx = -1;
  const pi = Math.PI,
    clamp = (x, a, b) => Math.min(b, Math.max(a, x)),
    ink = (col, a) => "rgba(" + col + "," + a + ")";
  let seed = 0,
    W,
    H,
    mini;
  const rnd = () => (seed = (Math.imul(1664525, seed) + 1013904223) >>> 0) / 4294967296;
  const nameOf = (n) => n.name + " · " + n.flow + " 次（" + percent((n.flow / opens) * 100) + "）";
  const linkTitle = (l) => nodes.get(l.source).name + " → " + nodes.get(l.target).name;
  const stats = (l) =>
    "前序停留中位数 " +
    number(l.median_preceding_seconds) +
    " 秒 · 占比 " +
    percent(l.share_percent) +
    " · 提交后 30 秒内 " +
    l.within_30s_of_prompt +
    " 次";
  const matches = (f) => {
    const selected = hoverNode || focus;
    return !selected || f.a === selected || f.b === selected;
  };
  const play = button("", "ferry-play", () => toggle(!playing));
  const reset = button("↺", "ferry-replay", () => {
    elapsed = 0;
    idx = -1;
    toggle(true);
    frame(0);
  });
  reset.title = "从头回放";
  reset.setAttribute("aria-label", reset.title);
  const speed = button(rate + "×", "ferry-speed", () => {
    rate = rate === 4 ? 0.5 : rate * 2;
    speed.textContent = rate + "×";
  });
  speed.title = "调节回放速度";
  const details = button("流向明细 ↗", "ferry-more", () => inspect(null));
  details.setAttribute("aria-expanded", "false");
  controls.append(play, reset, speed, info, details);
  root.append(field, controls, strip, panel);
  function inspect(n) {
    hideTooltip();
    hoverNode = null;
    const closing = !panel.hidden && focus === n;
    focus = closing ? null : n;
    panel.hidden = closing;
    details.setAttribute("aria-expanded", String(!closing));
    panel.replaceChildren();
    if (!closing) {
      const head = element("div", "ferry-dhead");
      const close = button("×", "", () => {
        inspect(n);
        (n?.btn || details).focus({ preventScroll: true });
      });
      close.setAttribute("aria-label", "关闭流向明细");
      head.append(element("strong", "", n ? nameOf(n) : "全部切出 · " + total + " 次"), close);
      panel.append(head);
      for (const l of links) {
        if (n && l.source !== n.id && l.target !== n.id) continue;
        const row = element("div", "ferry-detail");
        row.append(
          element("strong", "", linkTitle(l)),
          element("b", "", l.count + " 次"),
          element("small", "", stats(l)),
        );
        panel.append(row);
      }
      panel.scrollTop = 0;
    }
    paint();
  }
  field.onclick = (e) => {
    if (e.target.closest("button")) return;
    const bounds = field.getBoundingClientRect();
    const node = anchors.find(
      (n) => Math.hypot(n.X - e.clientX + bounds.left, n.Y - e.clientY + bounds.top) <= 16,
    );
    if (node) inspect(node);
    else if (!panel.hidden) inspect(focus);
  };
  for (const n of anchors) {
    const label = button("", "ferry-label", () => inspect(n));
    label.style.setProperty("--node", n.h);
    label.append(element("span", "", n.name), element("b", "", n.flow + ""));
    label.setAttribute("aria-label", nameOf(n));
    n.btn = label;
    field.append(label);
    tooltipFor(
      label,
      nameOf(n) +
        "\n" +
        links
          .filter((l) => [l.source, l.target].includes(n.id))
          .map((l) => linkTitle(l) + "　" + l.count + " 次")
          .join("\n") +
        "\n点击查看流向明细",
      (active) => {
        const candidate = active ? n : null;
        if (candidate === hoverNode || !panel.hidden) return;
        hoverNode = candidate;
        paint();
        if (!playing) frame(0);
      },
    );
  }
  const layout = [
    [0.16, 0.54],
    [0.405, 0.305],
    [0.445, 0.775],
    [0.235, 0.145],
    [0.21, 0.875],
    [0.595, 0.105],
    [0.63, 0.89],
  ];
  function position(n, x, y, right) {
    n.X = W * x;
    n.Y = H * y;
    n.btn.style.maxWidth = Math.max(40, (right ? W - n.X : n.X) - 11) + "px";
    n.btn.style.left = clamp(n.X + (right ? 9 : -9 - n.btn.offsetWidth), 2, W - n.btn.offsetWidth - 2) + "px";
    n.btn.style.top = clamp(n.Y - n.btn.offsetHeight / 2, 0, H - n.btn.offsetHeight) + "px";
  }
  function resize() {
    const dpr = clamp(window.devicePixelRatio || 1, 1, 2);
    W = field.clientWidth;
    H = field.clientHeight;
    mini = W < 570;
    if (!W || !H) return;
    for (const c of [ctx, m, meter.getContext("2d")]) {
      const el = c.canvas;
      el.width = Math.round(el.clientWidth * dpr);
      el.height = Math.round(el.clientHeight * dpr);
      c.setTransform(dpr, 0, 0, dpr, 0, 0);
    }
    sides[0].forEach((n, i) => {
      let [x, y] = layout[i] || [0.25, (i + 0.5) / sides[0].length];
      if (mini) {
        x = 0.31 + (i % 2 ? 0.12 : 0);
        y = (i + 0.5) / sides[0].length;
      } else if (sides[0].length < 3) {
        x = 0.21;
        y = sides[0].length === 1 ? 0.58 : 0.29 + i * 0.45;
      }
      position(n, x, y, false);
    });
    sides[1].forEach((n, i) => {
      const count = sides[1].length;
      const x = mini ? 0.69 : count === 2 ? (i ? 0.835 : 0.775) : 0.8;
      position(n, x, count === 1 ? 0.47 : count === 2 ? (i ? 0.73 : 0.35) : (i + 0.5) / count, true);
    });
    for (const f of routes) route(f);
    paint();
    frame(0);
  }
  function paint() {
    seed = 225;
    const c = ctx;
    c.globalCompositeOperation = "source-over";
    c.fillStyle = light ? "#fff" : "#040913";
    c.fillRect(0, 0, W, H);
    if (!light) {
      c.globalCompositeOperation = "lighter";
      glow(c, W * 0.37, H * 0.52, W * 0.72, H * 0.63, [12, 36, 65], 0.74, -0.12);
      glow(c, W * 0.77, H * 0.46, W * 0.4, H * 0.55, [71, 31, 65], 0.54, -0.43);
    }
    for (let i = 0; !light && i < (W * H) / 98; i++) {
      let x = rnd() * W,
        y = rnd() * H,
        z = 0.24 + rnd() ** 7 * 1.05;
      c.fillStyle = ink([173, 201, 246], rnd() * 0.46);
      c.fillRect(x, y, z, z);
    }
    for (const a of anchors) {
      const strength = Math.sqrt(a.flow / total);
      const halo = (mini ? 89 : 174) * (0.46 + strength);
      glow(c, a.X, a.Y, halo, halo * 0.56, a.c, light ? 0.09 : 0.18, -0.36);
      a.btn.setAttribute("aria-pressed", String(a === focus));
      a.btn.classList.toggle(
        "ferry-dim",
        !!(hoverNode || focus) &&
          a !== (hoverNode || focus) &&
          !routes.some((f) => matches(f) && (f.a === a || f.b === a)),
      );
    }
    for (const f of routes) {
      const { a, b } = f,
        amount = matches(f) ? 1 : 0.07;
      const factor = clamp(Math.sqrt(120 / Math.max(1, f.link.count)), 0.62, 4.5);
      const color = c.createLinearGradient(a.X, a.Y, b.X, b.Y);
      const alpha = clamp(0.1 * factor * (f.strength + 0.58), 0.028, 0.62) * amount;
      color.addColorStop(0, ink(a.c, alpha * 1.35));
      color.addColorStop(0.52, ink(a.c, alpha));
      color.addColorStop(1, ink(b.c, alpha * 1.4));
      c.globalAlpha = 1;
      c.strokeStyle = color;
      c.lineWidth = mini ? 0.72 : 0.83;
      c.stroke(f.path);
      if (amount === 1) {
        c.globalAlpha = 0.1;
        c.lineWidth = 4;
        c.stroke(f.path);
        c.globalAlpha = 1;
        for (let k = 0; !light && k < 22; k++) {
          const t = rnd(),
            [x, y] = point(f, t),
            q = rnd() ** 4 * 14,
            size = 0.3 + rnd() ** 3 * 1.1;
          c.fillStyle = ink(t < 0.56 ? a.c : b.c, 0.1 + rnd() * 0.7);
          c.fillRect(x + q * (rnd() - 0.5), y + q * (rnd() - 0.5), size, size);
        }
      }
    }
    for (const a of anchors) {
      const w = (6 + 11 * Math.sqrt(a.flow / total)) * (focus && focus !== a ? 0.65 : 1);
      if (light) {
        glow(c, a.X, a.Y, w * 1.9, w * 1.9, a.c, 0.28);
        c.beginPath();
        c.arc(a.X, a.Y, w * 0.27 + 1.6, 0, 2 * pi);
        c.fillStyle = a.h;
        c.fill();
        c.lineWidth = 1.8;
        c.strokeStyle = "#fff";
        c.stroke();
        continue;
      }
      glow(c, a.X, a.Y, w * 3, w * 3, a.c, 0.65);
      glow(c, a.X, a.Y, w * 5, w * 0.08, a.c, 1);
      glow(c, a.X, a.Y, w * 0.078, w * 1.28, a.c, 0.88);
      glow(c, a.X, a.Y, w * 0.46, w * 0.46, [255, 247, 223], 1);
    }
  }
  function route(f) {
    seed = ((f.id + 11) * 3450781) >>> 0;
    let { a, b } = f,
      x = a.X,
      y = a.Y,
      u = b.X,
      v = b.Y,
      dx = u - x,
      dy = v - y;
    const spread = mini ? 0.34 : 0.52;
    const k = (rnd() + rnd() - 1) * spread + (a.Y < H / 2 ? -0.07 : 0.1);
    const sw = (rnd() - 0.5) * 0.24;
    const bend = H * (Math.abs(dx) / W + 0.24),
      dy1 = dy * (rnd() * 0.16 + 0.06);
    const x1 = x + dx * (0.34 + sw) - dy * k * 0.41;
    const y1 = y + dy1 + bend * (k - 0.17);
    const x2 = u - dx * (0.34 - sw) - dy * k * 0.47;
    const y2 = v - dy1 + bend * (k + 0.17);
    f.P = [x, y, x1, y1, x2, y2, u, v];
    let p = new Path2D();
    p.moveTo(x, y);
    p.bezierCurveTo(x1, y1, x2, y2, u, v);
    f.path = p;
    f.speed = 2.1 + rnd() * 1.08;
    f.strength = 0.2 + rnd() ** 3 * 1.5;
  }
  function point(f, t) {
    const [x, y, x1, y1, x2, y2, u, v] = f.P,
      s = 1 - t,
      r = s * s * s,
      z = 3 * s * s * t,
      g = 3 * s * t * t,
      k = t * t * t;
    return [x * r + x1 * z + x2 * g + u * k, y * r + y1 * z + y2 * g + v * k];
  }
  function glow(c, x, y, w, h, col, a, rot = 0) {
    c.save();
    c.translate(x, y);
    if (rot) c.rotate(rot);
    c.scale(w, h);
    let g = c.createRadialGradient(0, 0, 0, 0, 0, 1);
    g.addColorStop(0, ink(col, a));
    g.addColorStop(0.19, ink(col, a * 0.53));
    g.addColorStop(0.52, ink(col, a * 0.15));
    g.addColorStop(1, ink(col, 0));
    c.fillStyle = g;
    c.fillRect(-1, -1, 2, 2);
    c.restore();
  }
  function comet(f, t) {
    let col = f.a.c.map((v, i) => v * (1 - t) + f.b.c[i] * t),
      opacity = matches(f) ? 1 : 0.08;
    let [x, y] = point(f, t);
    let fade = opacity * Math.min(1, 7 * (1 - t) + 0.18);
    m.globalAlpha = fade;
    let l = Math.min(t, 0.3);
    for (let j = 0; j < 10; j++) {
      let [u, v] = point(f, t - (l * (j + 1)) / 10);
      m.beginPath();
      m.moveTo(x, y);
      m.lineTo(u, v);
      m.strokeStyle = ink(col, (1 - j / 10) ** 1.8 * 0.87);
      m.lineWidth = (1 - j / 10) * 1.62 + 0.48;
      m.stroke();
      x = u;
      y = v;
    }
    [x, y] = point(f, t);
    glow(m, x, y, 16, 16, col, 0.48);
    glow(m, x, y, 5.5, 5.5, col, 1);
    m.fillStyle = "#fff6e9";
    m.beginPath();
    m.arc(x, y, 1.46, 0, pi * 2);
    m.fill();
    m.globalAlpha = 1;
  }
  // The seek bar follows event order. Height shows local density over four minutes.
  let left = 0,
    right = 0;
  for (const f of routes) {
    while (left < total && routes[left].t < f.t - 120) left++;
    while (right < total && routes[right].t < f.t + 120) right++;
    f.density = clock ? right - left : 1;
  }
  const maxDensity = Math.max(...routes.map((f) => f.density));
  strip.title = clock
    ? "按时间顺序拖动定位 · 高度表示前后各两分钟内的切出次数"
    : "按流向汇总演示，缺少逐次切出时间";
  let cycle = 0;
  for (const f of routes) {
    const gap = f.id ? f.t - routes[f.id - 1].t : 0;
    cycle += clock ? clamp(Math.sqrt(gap) * 0.029, 0.078, 0.54) : 0.28;
    f.when = cycle;
  }
  cycle += 3.9;
  elapsed = continued ? Math.min(saved.elapsed, cycle - 0.01) : routes[Math.min(6, routes.length - 1)].when + 0.6;
  function drawStrip() {
    const c = meter.getContext("2d"),
      w = meter.clientWidth,
      h = meter.clientHeight;

    c.clearRect(0, 0, w, h);
    // Bar position follows the records, just like the seek control.
    const pos = ((idx + 0.5) / total) * w;
    for (const f of routes) {
      const x = ((f.id + 0.5) / total) * w;
      const size = 3 + ((h - 5) * f.density) / maxDensity;
      c.fillStyle = light ? (x <= pos ? "#168298" : "#c1d1df") : (x <= pos ? "#a5e4f4" : "#476785");
      c.fillRect(x, h - size, clamp(w / total - 1, 1, 2.8), size);
    }
    c.fillStyle = light ? "#175478" : "#ffc58b";
    c.fillRect(pos - 1, 0, 2, h);
  }
  function frame(dt) {
    if (!W || !H) return;
    elapsed = (elapsed + dt * rate) % cycle;
    if (idx < 0 || routes[idx].when > elapsed) idx = 0;
    while (idx + 1 < total && routes[idx + 1].when <= elapsed) idx++;
    const f = routes[idx];
    if (frame.current !== idx || !dt) {
      frame.current = idx;
      clockText.textContent = clock ? new Date(f.t * 1000).toTimeString().slice(0, 8) : idx + 1 + " / " + total;
      const a = element("b", "", f.a.name),
        b = element("b", "", f.b.name);
      a.style.color = f.a.h;
      b.style.color = f.b.h;
      trace.replaceChildren(a, " → ", b);
      progress.value = idx;
      progress.setAttribute("aria-valuetext", clockText.textContent + " " + trace.textContent);
      drawStrip();
    }
    m.clearRect(0, 0, W, H);
    m.globalCompositeOperation = light ? "source-over" : "lighter";
    m.lineCap = "round";
    for (let i = idx; i >= 0; i--) {
      const item = routes[i],
        age = elapsed - item.when;
      if (age > 4) break;
      if (age >= 0 && age < item.speed) comet(item, age / item.speed);
      else if (age >= item.speed && age - item.speed < 0.65 && matches(item)) {
        const q = (age - item.speed) / 0.65;
        m.beginPath();
        m.arc(item.b.X, item.b.Y, 2 + q * 18, 0, 2 * pi);
        m.strokeStyle = ink(item.b.c, 0.45 * (1 - q) ** 2);
        m.lineWidth = 0.8;
        m.stroke();
      }
    }
  }
  function tick(now) {
    if (!visible || !playing) return;
    if (now - stamp > 32) {
      frame(Math.min(0.08, (now - stamp) / 1000));
      stamp = now;
    }
    animation = requestAnimationFrame(tick);
  }
  function toggle(on) {
    playing = on;
    cancelAnimationFrame(animation);
    play.textContent = on ? "Ⅱ" : "▶";
    play.title = on ? "暂停回放" : "播放切出轨迹";
    play.setAttribute("aria-label", play.title);
    if (on && visible) {
      stamp = performance.now();
      animation = requestAnimationFrame(tick);
    }
  }
  progress.setAttribute("aria-label", clock ? "按发生顺序定位切出记录" : "浏览各条切出轨迹");
  progress.oninput = () => {
    toggle(false);
    idx = +progress.value;
    elapsed = routes[idx].when + 0.035;
    frame(0);
  };
  root.onkeydown = (e) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.stopPropagation();
      if (e.target !== progress) {
        e.preventDefault();
        progress.value = clamp(idx + (e.key === "ArrowLeft" ? -1 : 1), 0, total - 1);
        progress.oninput();
      }
    }
    if (e.key === "Escape" && !panel.hidden) {
      inspect(focus);
      details.focus({ preventScroll: true });
    }
  };
  const observer = new ResizeObserver(resize);
  observer.observe(field);
  const view = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    toggle(playing);
  });
  view.observe(root);
  toggle(playing);
  resize();
  if (continued && saved.panel) inspect(nodes.get(saved.focus) || null);
  return {
    destroy() {
      cancelAnimationFrame(animation);
      observer.disconnect();
      view.disconnect();
      root.onkeydown = null;
      return { playing, elapsed, rate, day, panel: !panel.hidden, focus: focus?.id };
    },
  };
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
  const width = 620, height = 168, left = 32, right = 590, top = 24, bottom = 118;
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
    svg.append(graphic("line", { x1: milestone, x2: milestone, y1: 17, y2: 151, class: "trend-milestone" }),
      graphic("rect", { x: labelX, y: 0, width: 144, height: 17, rx: 5, class: "milestone-label" }),
      graphic("text", { x: labelX + 72, y: 11.8, "text-anchor": "middle", class: "milestone-text" },
        state.dates.mode === "demo" ? "🛡 启用 2.5s 微摩擦网关" : "🛡 首次记录 Esc 挽回"));
  }

  for (const point of points) {
    const { day, x } = point;
    const active = day.date === selectedDate;
    const sampled = day.active_minutes > 0;
    const group = graphic("g", { class: "trend-point", role: "button", "aria-pressed": active });
    group.append(graphic("rect", { x: x - step / 2, y: 18, width: step, height: height - 18, fill: "transparent" }),
      graphic("line", { x1: x, x2: x, y1: top, y2: 149, class: "trend-crosshair" }),
      graphic("text", { x, y: 163, "text-anchor": "middle", class: active ? "selected-label" : "chart-label" }, shortDate(day.date)));
    if (sampled) {
      group.append(graphic("circle", { cx: x, cy: point.focus.y, r: active ? 4.4 : 3.2, class: "trend-focus-dot" }),
        graphic("circle", { cx: x, cy: point.opens.y, r: active ? 4.4 : 3.2, class: "trend-open-dot" }));
    } else {
      group.append(graphic("line", { x1: x - step * .42, x2: x + step * .42, y1: bottom, y2: bottom, class: "trend-missing-line" }),
        graphic("rect", { x: x - 20, y: bottom + 10, width: 40, height: 17, rx: 5, class: "trend-missing-pill" }),
        graphic("text", { x, y: bottom + 22, "text-anchor": "middle", class: "trend-missing-label" }, "未采集"));
    }
    if (day.guard_esc_saves) {
      const barHeight = 18 * day.guard_esc_saves / maxGuard;
      group.append(graphic("rect", { x: x - 8, y: 149 - barHeight, width: 16, height: barHeight, rx: 3, fill: guardFill }),
        graphic("text", { x: x + 12, y: 147, class: "guard-count" }, number(day.guard_esc_saves, 0)));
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
  $("task-summary").textContent = `跨窗口协作 ${number(metrics.task_linked_minutes)} 分钟 · 识别到目标切换 ${metrics.task_switches || 0} 次`
    + (metrics.task_return_seconds == null ? "" : ` · 干扰后返回中位 ${duration(metrics.task_return_seconds)}`);
  $("task-summary").title = "同一目标下切换子任务不重复计数。返回用时从离开到切回，不代表思路已恢复。";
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

// Keep the timeline in local-day seconds. Positions come from foreground intervals,
// never from the elapsed span of a resumed task or a background agent.
// Older servers expose a count per merged segment. Put those switches on
// recorded operation boundaries, preferring actual changes of foreground app.
function legacySwitchTimes(windows, ops) {
  const times = [];
  let i = 0;
  for (const window of windows) {
    if (!window.switches) continue;
    while (i < ops.length && ops[i].start < window.start) i++;
    const primary = [],
      extra = [];
    for (let j = i; j < ops.length && ops[j].start < window.end; j++) {
      const op = ops[j];
      const prior = ops[j - 1];
      const changed = prior && op.start - prior.end <= 15 && (op.start === window.start || op.app !== prior.app);
      (changed ? primary : extra).push(op.start);
    }
    const points = primary.concat(extra);
    for (let k = 0; k < window.switches; k++) times.push(points[k] ?? window.start);
  }
  return times.sort((a, b) => a - b);
}

const CLUSTER_THEMES = [
  { solid: "#2563eb", lightSoft: "#dbeafe", lightInk: "#1e40af", darkSoft: "#1c3564", darkInk: "#dbeafe" },
  { solid: "#0d9488", lightSoft: "#ccfbf1", lightInk: "#115e59", darkSoft: "#124241", darkInk: "#ccfbf1" },
  { solid: "#7c3aed", lightSoft: "#ede9fe", lightInk: "#5b21b6", darkSoft: "#342261", darkInk: "#ede9fe" },
  { solid: "#d97706", lightSoft: "#fef3c7", lightInk: "#92400e", darkSoft: "#4b3212", darkInk: "#fef3c7" },
  { solid: "#0284c7", lightSoft: "#e0f2fe", lightInk: "#075985", darkSoft: "#143955", darkInk: "#e0f2fe" },
  { solid: "#16a34a", lightSoft: "#dcfce7", lightInk: "#166534", darkSoft: "#164229", darkInk: "#dcfce7" },
  { solid: "#c026d3", lightSoft: "#fae8ff", lightInk: "#86198f", darkSoft: "#461c52", darkInk: "#fae8ff" },
  { solid: "#4f46e5", lightSoft: "#e0e7ff", lightInk: "#3730a3", darkSoft: "#25275f", darkInk: "#e0e7ff" },
  { solid: "#65a30d", lightSoft: "#ecfccb", lightInk: "#3f6212", darkSoft: "#2b3e14", darkInk: "#ecfccb" },
  { solid: "#0891b2", lightSoft: "#cffafe", lightInk: "#155e75", darkSoft: "#143d4c", darkInk: "#cffafe" },
  { solid: "#b45309", lightSoft: "#ffedd5", lightInk: "#7c2d12", darkSoft: "#462612", darkInk: "#ffedd5" },
  { solid: "#9333ea", lightSoft: "#f3e8ff", lightInk: "#6b21a8", darkSoft: "#3a1e5c", darkInk: "#f3e8ff" },
];
const WINDOW_WORK_THEMES = [
  { solid: "#3b82c4", lightSoft: "#e1effa", lightInk: "#1e4b75", darkSoft: "#1d3752", darkInk: "#d7eaf8" },
  { solid: "#2b9384", lightSoft: "#daf3ee", lightInk: "#17544c", darkSoft: "#173f3b", darkInk: "#d2f1eb" },
  { solid: "#6c63c9", lightSoft: "#e8e6fb", lightInk: "#3d3584", darkSoft: "#2c2856", darkInk: "#e4e1fa" },
  { solid: "#3d8b5e", lightSoft: "#dff2e6", lightInk: "#1f5436", darkSoft: "#1b3d2b", darkInk: "#d7efe0" },
  { solid: "#2c88a8", lightSoft: "#ddf0f7", lightInk: "#184e63", darkSoft: "#173a49", darkInk: "#d4ecf5" },
  { solid: "#8a5ab8", lightSoft: "#efe5f9", lightInk: "#522e75", darkSoft: "#37234d", darkInk: "#ebdDF7" },
  { solid: "#a67c2e", lightSoft: "#f7eed8", lightInk: "#634712", darkSoft: "#413216", darkInk: "#f4e7c8" },
  { solid: "#4c72b0", lightSoft: "#e3eaf6", lightInk: "#27416d", darkSoft: "#21324f", darkInk: "#dce6f5" },
];
const WINDOW_OTHER_THEMES = [
  { solid: "#7c8fa1", lightSoft: "#e2e8ee", lightInk: "#3e4f5e", darkSoft: "#273340", darkInk: "#cbd6e2" },
  { solid: "#8b879e", lightSoft: "#e7e5ee", lightInk: "#48445a", darkSoft: "#2d2b3b", darkInk: "#d4d1e2" },
  { solid: "#76948d", lightSoft: "#e0ece9", lightInk: "#3a544e", darkSoft: "#243633", darkInk: "#c8dcd7" },
  { solid: "#968a7c", lightSoft: "#ece7e1", lightInk: "#574c40", darkSoft: "#36302a", darkInk: "#dfd7cd" },
  { solid: "#7a8da8", lightSoft: "#e2e8f1", lightInk: "#3b4c63", darkSoft: "#263142", darkInk: "#cbd5e4" },
];
const DISTRACTION_THEMES = [
  { solid: "#eb634b", lightSoft: "#ffd9cf", lightInk: "#9c2b19", darkSoft: "#4e201b", darkInk: "#ffd9cf" },
  { solid: "#e04f65", lightSoft: "#ffd7df", lightInk: "#961e34", darkSoft: "#4c1d28", darkInk: "#ffd7df" },
  { solid: "#e87448", lightSoft: "#ffdfd1", lightInk: "#993815", darkSoft: "#4d2619", darkInk: "#ffdfd1" },
];
const OFFLINE_THEME = {
  solid: "#8b6fc9", lightSoft: "#ebe4fa", lightInk: "#4d3584", darkSoft: "#332850", darkInk: "#e5dcf8",
};
const GENERIC_TASK_CORES = new Set(["理解项目目标", "首页", "搜索", "欢迎回来", "新对话", "新建会话"]);

function resolveThemeEntry(entry, darkMode) {
  return {
    solid: entry.solid,
    soft: darkMode ? entry.darkSoft : entry.lightSoft,
    ink: darkMode ? entry.darkInk : entry.lightInk,
  };
}

function hashString(text) {
  let h = 2166136261;
  const s = String(text || "");
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

function normalizeTaskCore(name) {
  let s = String(name || "").trim();
  s = s.replace(/\s*[(\[（【]\d+[)\]）】]\s*$/, "");
  s = s.replace(/\s*·\s*独立$/, "");
  s = s.replace(/^(?:查阅资料\s*·\s*|查看\s+)/, "");
  return s.replace(/[\s·\-_/|:：]+/g, "").toLowerCase();
}

let currentTimelinePalette = null;

function buildTimelinePalette(day, darkMode) {
  const book = day?.task_book;
  const rawCatalog = book?.catalog || {};
  const windows = day?.timeline?.segments || [];
  const hasBookOps = Boolean(book?.ops?.length);
  const sourceOps = hasBookOps ? book.ops : windows;

  // Synthesize a lightweight catalog if task_book is absent (--original mode).
  const catalog = { ...rawCatalog };
  const normalizedOps = sourceOps.map((o, idx) => {
    const start = o.start;
    const end = o.end;
    const sec = Math.max(0, end - start);
    const kind =
      o.kind === "distraction" || o.kind === "distraction_glance"
        ? "distraction"
        : o.work || ["deep_focus", "focused_work", "co_work"].includes(o.kind)
          ? "work"
          : "other";
    if (hasBookOps) {
      return { objective: o.objective, seconds: o.seconds ?? sec, app: o.app || "", task: o.task || null, known: Boolean(o.known), work: Boolean(o.work), kind };
    }
    const rawTitle = String(o.title || "").trim();
    const known = kind === "work" && Boolean(rawTitle) && rawTitle.toLowerCase() !== String(o.app || "").toLowerCase();
    let tid = null;
    if (known) {
      const [projPart, topicPart] = rawTitle.includes(" / ") ? rawTitle.split(" / ", 2) : ["", rawTitle];
      tid = "seg:" + normalizeTaskCore(topicPart || rawTitle);
      if (!catalog[tid]) {
        catalog[tid] = { name: topicPart || rawTitle, project: projPart || "未识别项目", related: [] };
      }
    }
    return { idx, start, end, seconds: sec, app: o.app || "", task: tid, known, work: kind === "work", kind };
  });

  // The server assigns objectives before computing focus time and transitions.
  // Keep original task IDs for event details, manual corrections and drill-downs.
  const groups = day?.timeline?.goal_groups || {};
  const clusterMeta = new Map();
  const tidToCluster = new Map();
  const opClusters = normalizedOps.map(o => {
    if (!o.known || !o.work || o.kind !== "work" || !catalog[o.task]) return null;
    const group = o.objective || groups[o.task];
    const id = group?.id || o.task;
    if (!clusterMeta.has(id)) {
      clusterMeta.set(id, { id, name: group?.name || catalog[o.task].name, seconds: 0, apps: new Set() });
    }
    const item = clusterMeta.get(id);
    item.seconds += o.seconds;
    item.apps.add(displayApp(appName(o.app || "其他")));
    tidToCluster.set(o.task, id);
    return id;
  });
  const ranked = [...clusterMeta.values()].sort((a, b) => b.seconds - a.seconds);
  ranked.forEach((item, index) => {
    item.style = resolveThemeEntry(CLUSTER_THEMES[index % CLUSTER_THEMES.length], darkMode);
    item.apps = [...item.apps];
  });

  const windowColorCache = new Map();
  function windowStyle(appLabel, kind) {
    const key = kind + ":" + appLabel;
    if (windowColorCache.has(key)) return windowColorCache.get(key);
    const h = hashString(appLabel);
    const pool = kind === "distraction"
      ? DISTRACTION_THEMES
      : kind === "work"
        ? WINDOW_WORK_THEMES
        : WINDOW_OTHER_THEMES;
    const resolved = resolveThemeEntry(pool[h % pool.length], darkMode);
    windowColorCache.set(key, resolved);
    return resolved;
  }

  function opStyle(opIndex, appLabel, kind, isOffline = false) {
    if (isOffline) return { style: resolveThemeEntry(OFFLINE_THEME, darkMode), clusterId: null };
    if (kind === "distraction") return { style: windowStyle(appLabel, "distraction"), clusterId: null };
    const cid = opClusters[opIndex] || null;
    if (cid && clusterMeta.has(cid)) {
      return { style: clusterMeta.get(cid).style, clusterId: cid };
    }
    return { style: windowStyle(appLabel, kind), clusterId: null };
  }

  function taskStyle(tid, appRaw, kindRaw, known, objectiveId) {
    if (objectiveId && clusterMeta.has(objectiveId)) return clusterMeta.get(objectiveId).style;
    const appLabel = displayApp(appName(appRaw || "其他"));
    if (kindRaw === "distraction" || kindRaw === "distraction_glance") {
      return windowStyle(appLabel, "distraction");
    }
    if (known && tid && tidToCluster.has(tid)) {
      return clusterMeta.get(tidToCluster.get(tid)).style;
    }
    const normKind = kindRaw === "other" || kindRaw === "unclassified" ? "other" : "work";
    return windowStyle(appLabel, normKind);
  }

  const topClusters = ranked
    .filter(c => !GENERIC_TASK_CORES.has(normalizeTaskCore(c.name)) && c.seconds >= 10)
    .slice(0, 6);

  const clusterNames = new Map([...clusterMeta.values()].map(c => [c.id, c.name]));

  return { opStyle, taskStyle, topClusters, clusterNames, clusterMeta };
}

function trajectoryData(day, goals, palette) {
  const data = day.timeline,
    book = day.task_book,
    epoch = data.day_start_epoch,
    darkMode = document.documentElement.dataset.theme === "dark",
    pal = palette || buildTimelinePalette(day, darkMode);
  const tasks = book?.catalog || {};
  const windows = data.segments;
  const ops = book?.ops?.length ? book.ops : windows;
  // Canvas tuples: start, end, app, task ID, class, label, operation ID, detail, colorStyle, clusterId, objective evidence.
  const events = [];
  let w = 0;
  for (let opIdx = 0; opIdx < ops.length; opIdx++) {
    const o = ops[opIdx];
    if (o.end <= o.start) continue;
    while (w < windows.length && windows[w].end <= o.start) w++;
    const source = windows[w];
    const raw = source && source.start < o.end && source.app === o.app ? source : null;
    let title = o.known ? tasks[o.task]?.name : raw?.title;
    // Recover short Chinese module names clipped by the catalog tokenizer.
    const caption = o.objective?.subtask && raw?.title?.split(" / ").at(-1);
    if (caption && title && caption.includes(title) && /^(?:[A-Z]\d{1,2} +)?[\u4e00-\u9fff]{2,22}$/.test(caption))
      title = caption;
    const app = displayApp(appName(o.app || "其他"));
    const kind =
      o.kind === "distraction" || o.kind === "distraction_glance"
        ? "distraction"
        : o.work || ["deep_focus", "focused_work", "co_work"].includes(o.kind)
          ? "work"
          : "other";
    const label = activityLabel({
      app: o.app,
      title,
      known: o.known,
      kind: kind === "distraction" ? "distraction_glance" : o.kind,
    });
    const name = label.startsWith(app + " · ") ? label.slice(app.length + 3) : label === app ? "" : label;
    const detail = raw || {
      start: o.start,
      end: o.end,
      kind: o.kind,
      app: o.app,
      title: "",
      start_label: new Date(o.start * 1000).toTimeString().slice(0, 8),
      end_label: new Date(o.end * 1000).toTimeString().slice(0, 8),
      duration_seconds: o.end - o.start,
    };
    const { style, clusterId } = pal.opStyle(opIdx, app, kind, o.annotation_id != null);
    events.push([o.start - epoch, o.end - epoch, app, o.task, kind, name, o.id, detail, style, clusterId, o.objective]);
  }
  if (book?.ops?.length)
    for (const z of windows) {
      if (z.annotation_id != null) {
        const { style } = pal.opStyle(-1, "线下标记", "other", true);
        events.push([z.start - epoch, z.end - epoch, "线下标记", null, "other", z.title, null, z, style, null]);
      }
    }
  events.sort((a, b) => a[0] - b[0]);
  const windowTimes = (data.window_switch_times || legacySwitchTimes(windows, ops)).map(t => t - epoch);
  const times = goals ? data.task_segments.filter(s => s.switches).map(s => s.start - epoch) : windowTimes;
  const blocks = (data.focus_blocks || []).map(b => ({
    ...b, start: b.start - epoch, end: b.end - epoch, style: pal.clusterMeta.get(b.goal)?.style,
  })).filter(b => b.style);

  const ai = (book?.rounds || [])
    .map((turn) => ({
      s: turn.start - epoch,
      e: turn.end == null ? null : turn.end - epoch,
      app: turn.agent,
      t: turn.task,
      status: turn.phase,
      continued: turn.continued,
    }))
    .sort((a, b) => a.s - b.s);
  if (!book)
    for (const pin of data.agent_pins) {
      ai.push({ s: pin.timestamp - epoch, e: null, app: pin.agent, status: pin.phase, single: true });
    }
  return { times, windowTimes, events, ai, tasks, blocks, clusterNames: pal.clusterNames, length: data.day_end_epoch - epoch };
}

function mountTrajectory(day, goals, previous, select, palette) {
  const D = trajectoryData(day, goals, palette);
  const focused = goals && timelineMode === "focus";
  const longest = day.task_flow?.longest;
  const epoch = day.timeline.day_start_epoch;
  const darkMode = document.documentElement.dataset.theme === "dark";
  const root = document.getElementById("timeline");
  const controller = new AbortController();
  const opts = { signal: controller.signal };
  const startTime = Math.min(D.events[0]?.[0] ?? Infinity, D.ai[0]?.s ?? Infinity, D.times[0] ?? Infinity);
  const lastTime = Math.max(D.events.at(-1)?.[1] || 0, ...D.ai.map((a) => a.e || a.s), D.times.at(-1) || 0);
  const empty = !Number.isFinite(startTime);
  const extentStart = empty ? 0 : Math.max(0, Math.floor(startTime / 900) * 900);
  const extentEnd = empty
    ? D.length
    : Math.min(D.length, Math.max(extentStart + 900, Math.ceil(lastTime / 900) * 900));
  const restoreView = previous?.date === day.date ? previous : null;
  const titleOf = (z) => [z[2], z[5]].filter(Boolean).join(" · ");
  function hint(title, detail) {
    $("tip").textContent = title;
    if (detail) {
      const line = document.createElement("span");
      line.textContent = detail;
      $("tip").append(line);
    }
  }
  let period = 240,
    maxValue = 36,
    ticks = 10;
  const C = $("plot"),
    g = C.getContext("2d"),
    O = D.events,
    T = D.times,
    A = D.ai,
    st = O.map((z) => z[0]),
    toEvent = new Map(O.map((z) => [z[0], z])),
    begin = extentStart,
    end = extentEnd,
    mi = Math.min,
    ma = Math.max,
    clip = (x, l = 0, r = 1) => mi(r, ma(l, x)),
    mix = (x, y, t) => x + (y - x) * t,
    pad = (t) => String(Math.floor(t)).padStart(2, "0"),
    tm = (t, ss = false) => pad(t / 3600) + ":" + pad((t / 60) % 60) + (ss ? ":" + pad(t % 60) : ""),
    range = (l, r, s = r - l < 3600) => tm(l, s) + " – " + tm(r, s),
    dur = elapsed,
    task = (t) => D.tasks[t]?.name || "任务未明确",
    cat = { work: "工作", distraction: "疑似干扰", other: "其他" },
    ink = darkMode ? "#d8e6f7" : "#17334a",
    gray = darkMode ? "#aec3da" : "#607888",
    blue = darkMode ? "#62bffa" : "#1267b0",
    violet = darkMode ? "#bc9bf5" : "#7352b2",
    stripe = { work: "#209583", distraction: "#ef7358", other: "#a4b3bb" },
    dark = { work: "#08675e", distraction: "#ae3927", other: "#567080" },
    reduce = matchMedia("(prefers-reduced-motion:reduce)"),
    lb = (a, t) => {
      let i = 0,
        j = a.length;
      while (i < j) {
        let m = (i + j) >> 1;
        if (a[m] < t) i = m + 1;
        else j = m;
      }
      return i;
    },
    index = (t) => lb(st, t + 0.00001) - 1,
    at = (t) => {
      let z = O[index(t)];
      return z && z[1] > t ? z : null;
    },
    density = (t, times = T) => lb(times, t + 0.00001) - lb(times, t - period + 0.00001),
    maxT = T.reduce((a, b) => (density(a) >= density(b) ? a : b), T[0] ?? begin),
    lanes = [],
    active = (t) => A.filter((a) => a.s <= t && t < a.e),
    busy = A.length ? A.reduce((a, b) => (active(a.s).length >= active(b.s).length ? a : b)) : null;
  A.forEach((a, i) => {
    let row = lanes.findIndex((t) => t <= a.s);
    a.row = row < 0 ? lanes.length : row;
    lanes[a.row] = a.e || a.s + 20;
    a.id = i;
  });
  const init = () => ({
    l: begin,
    r: end,
    open: false,
    cat: null,
    app: null,
    cluster: null,
    ai: null,
    mark: O.length ? (O.at(-1)[0] + O.at(-1)[1]) / 2 : (A.at(-1)?.s ?? begin),
  });

  function unit(d) {
    return d <= 90 ? 5 : d <= 1800 ? 30 : 240;
  }
  function useUnit(d) {
    if (focused) {
      period = 240;
      ticks = 25;
      maxValue = 100;
      return;
    }
    period = unit(d);
    let max = density(S.l);
    for (let i = lb(T, S.l); i < lb(T, S.r); i++) max = ma(max, density(T[i]));
    ticks = max > 21 ? 10 : max > 12 ? 5 : max > 7 ? 3 : max > 3 ? 2 : 1;
    maxValue = ma(max * 1.09, ticks * 3.2, 4);
  }
  function binName() {
    return period === 240 ? "4 分钟" : period + " 秒";
  }
  function shortName() {
    return period === 240 ? "4 分" : period + " 秒";
  }
  let S = init(),
    history = [],
    l = begin,
    r = end,
    mark = S.mark,
    open = 0,
    W,
    H,
    x0,
    x1,
    y0,
    y1,
    bh,
    topY,
    bandY,
    aiY,
    dy,
    tiny,
    rows = [],
    activeT = T,
    emphasis = 1,
    rowIndex = new Map(),
    aiRows = [],
    hitPeaks = [],
    drag = null,
    hot = null,
    pending = 0,
    moving = 0,
    base = document.createElement("canvas"),
    baseCtx = base.getContext("2d"),
    rawDots = [];
  const X = (t) => x0 + ((x1 - x0) * (t - l)) / (r - l),
    time = (x) => l + clip((x - x0) / (x1 - x0)) * (r - l),
    line = (a, b, c, d, col, w = 1) => {
      g.strokeStyle = col;
      g.lineWidth = w;
      g.beginPath();
      g.moveTo(a, b);
      g.lineTo(c, d);
      g.stroke();
    },
    box = (a, b, w, h, c, rd = 0) => {
      g.fillStyle = c;
      if (rd) {
        g.beginPath();
        g.roundRect(a, b, ma(0.1, w), ma(0.1, h), rd);
        g.fill();
      } else g.fillRect(a, b, w, h);
    },
    dot = (a, b, n, c) => {
      g.fillStyle = c;
      g.beginPath();
      g.arc(a, b, n, 0, 7);
      g.fill();
    },
    font = (size, bold = 400) => {
      g.font = bold + " " + size + 'px "Segoe UI Variable","Segoe UI","Microsoft YaHei",sans-serif';
    },
    write = (s, x, y, c = gray, size = 12, align = "left", wt = 400) => {
      font(size, wt);
      g.textAlign = align;
      g.textBaseline = "middle";
      g.fillStyle = c;
      g.fillText(s, x, y);
    },
    field = (x, y, x2, y2) => {
      g.save();
      g.beginPath();
      g.rect(x, y, ma(0, x2 - x), ma(0, y2 - y));
      g.clip();
    },
    gradient = (a, b, c, d, v) => {
      let h = g.createLinearGradient(a, b, c, d);
      v.forEach(([s, k]) => h.addColorStop(s, k));
      return h;
    };
  function relevant(z, q = S) {
    return z && (!q.cat || z[4] === q.cat) && (!q.app || z[2] === q.app) && (!q.cluster || z[9] === q.cluster);
  }
  function matching(q) {
    return q.cat || q.app || q.cluster ? T.filter((t) => relevant(toEvent.get(t) || at(t + 0.001), q)) : T;
  }
  // Measure intersections with foreground records, never the wall-clock
  // width of a band. An excursion or a sampling gap contributes no goal time.
  function concentration(left, right, filter) {
    const totals = new Map();
    let observed = 0, best = 0, leader = null, selected = 0, last = -Infinity;
    for (let i = ma(0, index(left)); i < O.length && O[i][0] < right; i++) {
      const z = O[i];
      if (z[7]?.annotation_id != null) continue;
      const seconds = mi(right, z[1]) - ma(left, z[0]);
      if (seconds <= 0) continue;
      observed += seconds;
      last = z[1];
      if (filter && relevant(z, filter)) selected += seconds;
      const id = z[9];
      if (!id) continue;
      const sum = (totals.get(id) || 0) + seconds;
      totals.set(id, sum);
      if (sum > best) {
        leader = id;
        best = sum;
      }
    }
    const seconds = filter ? selected : best;
    return { leader, seconds, observed, last, share: observed ? 100 * seconds / observed : null };
  }
  function focusAt(t, filter) {
    const m = concentration(t - 240, t, filter);
    return m.observed >= 120 && t - m.last <= 15 ? m.share : null;
  }
  const selection = () => S.cat || S.app || S.cluster ? S : null;
  function reading(t) {
    if (!focused) return density(t, activeT) + " 次";
    const share = focusAt(t, selection());
    return share === null ? "采样不足" : percent(share);
  }
  let rowStats = new Map(),
    bandH = 28,
    pop = 0,
    solo = -1,
    grain;
  function setup() {
    useUnit(S.r - S.l);
    let t = new Map();
    for (let z of O) if (z[1] > S.l && z[0] < S.r) t.set(z[2], (t.get(z[2]) || 0) + mi(S.r, z[1]) - ma(S.l, z[0]));
    rowStats = t;
    rows = [...t.keys()].sort((a, b) => t.get(b) - t.get(a));
    if (rows.length > 7) {
      rows = rows.slice(0, 6);
      if (S.app && !rows.includes(S.app)) rows[5] = S.app;
      rows.push("其余应用");
    }
    if (!rows.length) rows = ["无记录"];
    rowIndex = new Map(rows.map((a, i) => [a, i]));
    aiRows = A.filter((a) => a.s < S.r && (a.e ?? a.s) >= S.l);
    activeT = matching(S);
  }
  function bounds(nextBandH) {
    W = C.clientWidth;
    tiny = W < 690;
    x0 = tiny ? 62 : 112;
    x1 = W - (tiny ? 9 : focused ? 36 : 24);
    bh = tiny ? 21 : 23;
    dy = tiny ? 16 : 18;
    bandH = nextBandH ?? (S.open ? bh * rows.length : 28);
    let n = ma(
      1,
      aiRows.reduce((p, a) => ma(p, a.row + 1), 0),
    );
    y0 = 32;
    y1 = y0 + (tiny ? 96 : 116);
    topY = y1 + 15;
    bandY = y1 + 28;
    aiY = bandY + bandH + 22;
    const bottomPad = !tiny ? ma(16, 25 - (n - 1) * dy) : 15;
    H = Math.ceil(aiY + (n - 1) * dy + bottomPad);
    C.style.height = H + "px";
    let d = clip(devicePixelRatio, 1.5, 2.5);
    C.width = base.width = Math.ceil(W * d);
    C.height = base.height = Math.ceil(H * d);
    g.setTransform(C.width / W, 0, 0, C.height / H, 0, 0);
  }
  function geometry() {}
  const y = (v) => y1 - ((y1 - y0) * v) / maxValue;
  function grid() {
    let tick =
      [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600].find(
        (v) => (r - l) / v < (x1 - x0) / (tiny ? 59 : 68),
      ) || 21600;
    let s = tick < 60;
    for (let j = Math.ceil(l / tick); j * tick <= r; j++) {
      let xx = X(j * tick);
      line(xx, y0 - 8, xx, y1, darkMode ? "#b6dcff16" : "#253c6211");
      line(xx, bandY - 5, xx, H - 7, darkMode ? "#b6dcff16" : "#314a6712");
      line(xx, y1 + 1, xx, y1 + 5, "#9bafbc");
      write(tm(tick * j, s), clip(xx, x0 + 6, x1 - 12), topY, gray, tiny ? 10 : 11.5, "center");
    }
    for (let n = 0; n < maxValue + (focused ? 1 : 0); n += ticks) {
      let yy = y(n);
      g.setLineDash(n ? [2, 4] : []);
      line(x0, yy, x1, yy, n ? (darkMode ? "#93c4ef32" : "#56799735") : darkMode ? "#425972" : "#a8bece");
      g.setLineDash([]);
      if (!tiny) write(focused ? n + "%" : n, x1 + 6, yy, gray, 10.5);
    }
    const name = focused ? (selection() ? "前台占比" : "目标集中度")
      : S.cluster ? D.clusterNames.get(S.cluster) || "选定目标"
      : S.cat ? cat[S.cat] : S.app || (goals ? "目标切换" : "窗口切换");
    const limit = tiny ? 5 : 8;
    write(name.length > limit ? name.slice(0, limit - 1) + "…" : name,
      tiny ? 1 : 6, y0 + 16, ink, tiny ? 11 : 12.5, "left", 600);
    write(focused ? "近 4 分钟" : "次 / " + shortName(), tiny ? 1 : 6, y0 + 34, gray, tiny ? 10 : 11.5);
    if (tiny) write("0", x0 - 5, y1, gray, 10, "right");
  }
  function series(ts) {
    let interval = ma(0.1, (r - l) / mi(1200, ma(330, (x1 - x0) / 3.5))),
      v = [];
    for (let i = Math.floor(l / interval) - 1; i <= Math.ceil(r / interval) + 1; i++) {
      let t = i * interval,
        lim = t + interval / 2;
      let a = lb(ts, t - interval / 2),
        b = lb(ts, lim);
      let n = density(t, ts);
      for (let k = a; k < b; k++) {
        let nn = density(ts[k], ts);
        if (nn > n) {
          n = nn;
          t = ts[k];
        }
      }
      v.push([X(t), n, t]);
    }
    return v;
  }
  function trace(data, h = 1) {
    let path = new Path2D();
    path.moveTo(data[0][0], y(data[0][1] * h));
    for (let i = 1; i < data.length; i++) {
      let [a, b] = data[i - 1],
        [c, d] = data[i];
      let z = (c - a) * 0.34;
      path.bezierCurveTo(a + z, y(b * h), c - z, y(d * h), c, y(d * h));
    }
    return path;
  }
  function fillTrace(p, col) {
    let a = new Path2D(p);
    a.lineTo(x1 + 10, y1);
    a.lineTo(x0 - 10, y1);
    a.closePath();
    g.fillStyle = col;
    g.fill(a);
    return a;
  }
  function focusWave() {
    const filter = selection();
    const warning = S.cat === "distraction";
    const step = (r - l) / mi(1400, ma(320, x1 - x0));
    hitPeaks = [];
    rawDots = [];
    field(x0, y0 - 3, x1, y1 + 1);
    function draw(target, background) {
      const fill = gradient(0, y0, 0, y1, background
        ? [[0, "#839bab38"], [1, "#839bab0a"]]
        : warning ? [[0, "#eb634b99"], [1, "#eb634b12"]]
        : [[0, darkMode ? "#28cdb580" : "#13ab9559"], [1, darkMode ? "#188eaa10" : "#108da008"]]);
      let points = [];
      function flush() {
        if (points.length > 1) {
          const path = trace(points);
          const area = new Path2D(path);
          area.lineTo(points.at(-1)[0], y1);
          area.lineTo(points[0][0], y1);
          area.closePath();
          g.fillStyle = fill;
          g.fill(area);
          g.strokeStyle = background ? "#8ba1b287" : warning ? "#eb634b" : darkMode ? "#60dfc5" : "#087e73";
          g.lineWidth = background ? 1 : 1.8;
          g.stroke(path);
        }
        points = [];
      }
      for (let i = 0; i <= Math.ceil((r - l) / step); i++) {
        const t = mi(r, l + step * i);
        const value = focusAt(t, target);
        const pt = [X(t), value, t];
        if (!background) rawDots.push(pt);
        if (value === null) flush();
        else points.push(pt);
      }
      flush();
    }
    if (filter) draw(null, true);
    draw(filter, false);
    g.restore();
  }
  function wave() {
    if (focused) return focusWave();
    let raw = series(T),
      v = raw;
    field(x0, y0 - 5, x1, y1);
    if (S.cat || S.app || S.cluster || emphasis < 1) {
      let p = trace(raw);
      fillTrace(p, darkMode ? "#516a8785" : "#d5e2ec85");
      g.strokeStyle = "#aec3d5";
      g.lineWidth = 1;
      g.stroke(p);
      v = raw.map(([x, n, t]) => [x, mix(n, density(t, activeT), emphasis), t]);
    }
    let p = trace(v);
    rawDots = v;
    let red = S.cat === "distraction",
      colors = red
        ? ["#751b2b", "#be3c35", "#ef7b53", "#f7b68b", "#fff3df"]
        : darkMode
          ? ["#49bade", "#238cbd", "#12648d", "#146767", "#102c40"]
          : ["#072952", "#103f82", "#1479ab", "#47b6ae", "#e1efe0"];
    let fade = gradient(
      0,
      y0,
      0,
      y1,
      colors.map((c, i) => [i / 4, c]),
    );
    let filling = fillTrace(p, fade);
    g.save();
    g.clip(filling);
    let w = ma(1, (x1 - x0) / 670);
    const lines = window.innerWidth < 700 ? 15 : 31;
    for (let i = 1; i <= lines; i++) {
      let m = 1 - i / (lines + 1);
      g.save();
      g.translate(0, y1 * (1 - m));
      g.scale(1, m);
      g.strokeStyle = i % 5 ? "#ffffff42" : "#ffffff9c";
      g.lineWidth = i % 5 ? 0.62 : 0.96;
      g.stroke(p);
      g.restore();
    }
    let sheen = gradient(x0, 0, x1, 0, [
      [0, "#27409f1c"],
      [0.27, "#29c6b427"],
      [0.48, "#3624943b"],
      [0.74, "#2cc4ba17"],
      [1, "#142e8424"],
    ]);
    box(x0, y0, x1 - x0, y1 - y0, sheen);
    if (!grain) {
      const n = document.createElement("canvas");
      n.width = 193;
      n.height = 139;
      const b = n.getContext("2d"),
        d = b.createImageData(193, 139);
      let seed = 4207;
      for (let i = 0; i < d.data.length; i += 4) {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        let c = seed >>> 31 ? 255 : 0;
        d.data[i] = d.data[i + 1] = d.data[i + 2] = c;
        d.data[i + 3] = (seed >>> 21) & 31;
      }
      b.putImageData(d, 0, 0);
      grain = g.createPattern(n, "repeat");
    }
    box(x0, y0, x1 - x0, y1 - y0, grain);

    for (let x = x0; x < x1; x += w * 2.3) line(x, y0, x, y1, "#ffffff16", 0.62);
    g.restore();
    g.strokeStyle = red ? "#be4430" : darkMode ? "#71ddf5" : "#125a9a";
    g.lineJoin = "round";
    g.lineWidth = 1.55;
    g.stroke(p);
    g.restore();
    let picks = v
      .filter(
        ([x, n], i) =>
          x > x0 + 8 &&
          x < x1 - 8 &&
          i > 0 &&
          i < v.length - 1 &&
          n >= v[i - 1][1] &&
          n > v[i + 1][1] &&
          n >= maxValue * 0.21,
      )
      .sort((a, b) => b[1] - a[1]);
    hitPeaks = [];
    for (let pt of picks) {
      if (hitPeaks.length >= (tiny ? 1 : 3)) break;
      if (hitPeaks.some((other) => Math.abs(other[0] - pt[0]) < (x1 - x0) * 0.22 + 20)) continue;
      let [xx, n, t] = pt,
        yy = y(n);
      hitPeaks.push(pt);
      dot(xx, yy, 4.8, "white");
      dot(xx, yy, 3, red ? "#da5238" : blue);
    }
  }
  function bandPos(z) {
    let i = rowIndex.get(z[2]) ?? rows.length - 1;
    return bandY + mix(14, bh * (i + 0.5), open);
  }
  function bands() {
    let labelX = tiny ? 0 : 6;
    if (open < 0.82) {
      g.globalAlpha = 1 - open;
      write(goals ? "工作目标" : "窗口光谱", labelX, bandY + 14, ink, tiny ? 11 : 12.5, "left", 600);
      g.globalAlpha = 1;
    }
    if (open > 0.1) {
      g.globalAlpha = open;
      rows.forEach((name, i) => {
        let cy = bandY + bh * (i + 0.5);
        if (solo === i && pop > 0) {
          g.globalAlpha = pop;
          box(0, cy - bh / 2 + 1, x1, bh - 2, darkMode ? "#254762" : "#e5eff9", 6);
          g.globalAlpha = open;
        }
        let nameShort = name.length > (tiny ? 8 : 12) ? name.slice(0, tiny ? 7 : 11) + "…" : name;
        write(
          nameShort,
          labelX,
          cy,
          name === S.app ? blue : ink,
          tiny ? 10 : 11.5,
          "left",
          S.app === name ? 650 : 500,
        );
        if (!tiny && nameShort.length < 9 && rowStats.has(name)) {
          let len = rowStats.get(name),
            str = len < 60 ? len.toFixed(0) + "s" : (len / 60).toFixed(1) + "m";
          if (g.measureText(nameShort).width + 33 < x0 - labelX) write(str, x0 - 8, cy, gray, 10, "right");
        }
        line(x0, cy + bh * 0.5, x1, cy + bh * 0.5, darkMode ? "#2b3f56" : "#e7edef");
      });
      g.globalAlpha = 1;
    }
    field(x0, bandY - 2, x1, aiY - 11);
    const flat = open < 0.02,
      cap = flat ? 1.45 : 0.8;
    if (flat) box(x0, bandY + 1, x1 - x0, 26, darkMode ? "#233447" : "#eff3f5", 5);
    // Collapse the same objective across apps, retaining the original
    // operations for hit-testing, filters, expansion and window mode.
    const merged = goals && flat && !S.app;
    const items = [];
    const spanning = new Map();
    let bi = 0;
    for (let i = ma(0, index(l)); i < O.length && O[i][0] < r; i++) {
      let z = O[i],
        a = ma(x0, X(z[0])),
        b = mi(x1, X(z[1]));
      if (b <= a) continue;
      let cy = bandPos(z),
        kind = z[4],
        h =
          mix(kind === "distraction" ? 26 : kind === "work" ? 21 : 15, bh - 6, open) *
          (1 - (z[2] !== rows[solo] ? pop * 0.83 : 0)),
        w = b - a;
      if (merged && z[9]) {
        while (bi < D.blocks.length && D.blocks[bi].start <= z[0]) {
          const block = D.blocks[bi++];
          spanning.set(block.goal, block);
          if (block.end <= l) continue;
          const left = ma(x0, X(block.start)), right = mi(x1, X(block.end));
          const entry = [block.start, block.end, "", null, "work", block.name, null, null, block.style, block.goal];
          items.push({ z: entry, a: left, b: right, w: right - left, cy, h, kind: "work" });
        }
        if (spanning.get(z[9])?.end > z[0]) continue;
      }
      items.push({ z, a, b, w, cy, h, kind });
    }
    for (let pass = 0; pass < 2; pass++)
      for (let { z, a, b, w, cy, h, kind } of items) {
        let ok = relevant(z);
        if ((ok && kind === "distraction" ? 1 : 0) !== pass) continue;
        const style = z[8] || { solid: stripe[kind], soft: "#bde7dc", ink: dark[kind] };
        let c = style.solid,
          wide = ma(kind === "distraction" ? cap : 0.68, w - (w > 7 ? 0.9 : 0));
        const yy = cy - h / 2;
        if (!ok) g.globalAlpha = 0.2;
        if (w < 5) {
          g.fillStyle = c;
          g.fillRect(a, yy, wide, h);
        } else {
          let pastel = open > 0.6 && w > 17;
          box(
            a,
            yy,
            wide,
            h,
            pastel ? style.soft : c,
            mi(4, w / 5),
          );
          if (pastel && h > 12) box(a, yy, 3, h, c, 1.3);
          let name = merged && z[9] ? D.clusterNames.get(z[9]) : open > 0.6 || goals ? z[5] || z[2] : z[2];
          font(11, 550);
          if (h > 12 && w > g.measureText(name).width + 14)
            write(name, (a + b) / 2, cy, pastel ? style.ink : "#fff", 11, "center", 550);
        }
        g.globalAlpha = 1;
      }
    g.restore();
  }
  function symbol(x, b, k, c) {
    g.beginPath();
    g.fillStyle = c;
    if (k === "start") {
      g.moveTo(x, b - 5);
      g.lineTo(x - 4.7, b + 3.5);
      g.lineTo(x + 4.7, b + 3.5);
      g.closePath();
    } else if (k === "blocked_waiting") {
      g.moveTo(x - 5, b);
      g.lineTo(x, b - 5);
      g.lineTo(x + 5, b);
      g.lineTo(x, b + 5);
      g.closePath();
    } else g.arc(x, b, 3.6, 0, 7);
    g.fill();
  }
  function aY(a) {
    return aiY + a.row * dy;
  }
  function agents() {
    let first = tiny ? 0 : 6;
    write("AI 执行", first, aiY + 1, ink, tiny ? 11 : 12.5, "left", 600);
    if (!tiny && H - aiY > 23) write(S.ai === null ? "点选回合" : "已选回合", first, aiY + 17, gray, 10.5);
    if (!aiRows.length) {
      write("没有已记录的回合", x0, aiY, gray, 11.5);
      return;
    }
    field(x0 - 5, aiY - 11, x1 + 5, H);
    for (let i = 0; i < lanes.length; i++) {
      let b = aiY + i * dy;
      if (b < H) line(x0, b, x1, b, darkMode ? "#3c3750" : "#e9e6f0");
    }
    A.forEach((a) => {
      let u = X(a.s),
        v = X(a.e || a.s),
        yy = aY(a);
      if (v < x0 - 5 || u > x1 + 5) return;
      let selected = S.ai === a.id,
        activeCol = selected ? "#6438ac" : violet;
      if (a.e) {
        let aa = ma(x0, u),
          bb = mi(x1, v),
          w = bb - aa;
        if (w > 0) {
          box(
            aa,
            yy - (w > 70 ? 8 : 2),
            w,
            w > 70 ? 16 : 4,
            selected ? "#cfbef6" : w > 70 ? "#e8e3f9" : "#ac98dc",
            3,
          );
          let label = activityLabel({ app: a.app, title: task(a.t) });
          font(11);
          if (w > g.measureText(label).width + 22) write(label, (aa + bb) / 2, yy, "#523985", 11, "center", 500);
        }
        symbol(v, yy, a.status, a.status === "blocked_waiting" ? "#d78b25" : activeCol);
      }
      symbol(
        u,
        yy,
        a.single && a.status !== "thinking_start" ? a.status : "start",
        a.status === "blocked_waiting" && a.single ? "#d78b25" : activeCol,
      );
      if (!a.e && !a.single) dot(u, yy, 0.95, "white");
    });
    g.restore();
  }
  function baseRender() {
    if (!W || empty) return;
    geometry();
    g.clearRect(0, 0, W, H);
    grid();
    wave();
    bands();
    agents();
    baseCtx.clearRect(0, 0, C.width, C.height);
    baseCtx.drawImage(C, 0, 0);
    overlay();
  }
  function nearestDot(x) {
    let a = 0,
      b = rawDots.length - 1;
    while (b - a > 1) {
      let i = (a + b) >> 1;
      if (rawDots[i][0] <= x) a = i;
      else b = i;
    }
    let [u, v] = rawDots[a],
      [u1, v1] = rawDots[b];
    let z = clip((x - u) / (u1 - u || 1));
    return y(mix(v, v1, z * z * (3 - 2 * z)));
  }
  let expanded = !!restoreView?.expanded;
  const details = $("subtasks"), subtaskButton = $("subtasks-toggle");
  function showSubtasks(id) {
    subtaskButton.hidden = !id;
    details.hidden = !id || !expanded;
    subtaskButton.setAttribute("aria-expanded", String(!details.hidden));
    subtaskButton.textContent = details.hidden ? "查看构成" : "收起构成";
    if (details.hidden) return;
    const parts = new Map();
    let uncertain = 0;
    for (const z of O) {
      if (z[0] >= S.r || z[1] <= S.l) continue;
      const seconds = mi(z[1], S.r) - ma(z[0], S.l);
      if (z[9] !== id) {
        if (!z[10] && z[2] === "Obsidian" && /^readme(\.md)?$/i.test(z[5])) uncertain += seconds;
        continue;
      }
      const key = z[10]?.subtask || z[3];
      if (!parts.has(key)) parts.set(key, { names: new Map(), apps: new Set(), reasons: new Set(), seconds: 0 });
      const part = parts.get(key);
      const caption = z[5] || task(z[3]);
      const known = part.names.get(z[3]);
      part.names.delete(z[3]);
      part.names.set(z[3], known && known.length > caption.length ? known : caption);
      part.apps.add(z[2]);
      part.reasons.add(z[10]?.reason || (day.timeline.goal_groups?.[z[3]] ? "相同主题" : "原任务"));
      part.seconds += seconds;
    }
    const note = $("subtask-unconfirmed");
    note.hidden = !uncertain;
    note.textContent = uncertain ? "Obsidian 的 README 缺少文件路径，另有 " + elapsed(uncertain) + " 未计入此目标。" : "";
    $("subtask-list").replaceChildren(...[...parts.values()].sort((a, b) => b.seconds - a.seconds).map(part => {
      const row = element("tr");
      const names = [...new Set(part.names.values())];
      const name = element("td", "", names.pop());
      if (names.length) {
        const aliases = element("small", "", "曾用名 · " + names.join("、"));
        aliases.title = aliases.textContent;
        name.append(aliases);
      }
      row.append(name, element("td", "", [...part.apps].join("、")),
        element("td", "", [...part.reasons].join("、")), element("td", "", elapsed(part.seconds)));
      return row;
    }));
  }
  subtaskButton.onclick = () => {
    expanded = !expanded;
    summary();
  };
  showSubtasks(null);
  function summary() {
    const focusLabel = S.cluster ? (D.clusterNames.get(S.cluster) || "选定目标") : (S.app || cat[S.cat]);
    const times = focused ? T : activeT;
    $("switches").textContent = (lb(times, S.r) - lb(times, S.l)).toLocaleString("en-US");
    const unitLabel = $("switches").nextElementSibling;
    if (focused) {
      const stats = concentration(S.l, S.r, selection());
      const label = focusLabel || D.clusterNames.get(stats.leader) || "未识别目标";
      showSubtasks(S.app || S.cat || !stats.seconds ? null : S.cluster || stats.leader);
      $("objective-name").textContent = label;
      $("objective-name").title = label;
      $("objective-share").textContent = percent(stats.share);
      $("objective-time").textContent = stats.observed
        ? (S.cat || S.app ? "停留 " : "投入 ") + elapsed(stats.seconds) + " · 有效前台 " + elapsed(stats.observed) : "无前台记录";
      $("objective-summary").title = (selection() ? "选中项" : "主要目标") + "占有效前台时间的比例";
      unitLabel.textContent = "次目标切换 · " +
        (lb(D.windowTimes, S.r) - lb(D.windowTimes, S.l)) + " 次窗口切换";
    } else {
      unitLabel.textContent = focusLabel ? "次切入 · " + focusLabel : goals ? "次目标切换" : "次窗口切换";
    }
    $("aiCount").textContent = aiRows.length;
    $("aiCount").nextElementSibling.textContent = day.task_book ? "个 AI 回合" : "个 AI 事件";
    $("range").textContent = range(S.l, S.r, S.r - S.l < 3600 || S.l % 60 !== 0 || S.r % 60 !== 0);
    root.querySelectorAll("[data-size]").forEach((el) => {
      let v = Number(el.dataset.size) || end - begin;
      el.classList.toggle("active", Math.abs(S.r - S.l - v) < 0.01);
    });
    root.querySelectorAll("[data-cat]").forEach((el) => el.setAttribute("aria-pressed", el.dataset.cat === S.cat));
    $("goal-key")?.querySelectorAll("button[data-cluster]").forEach((el) => {
      el.setAttribute("aria-pressed", String(el.dataset.cluster === S.cluster));
    });
    $("spread").setAttribute("aria-pressed", S.open);
    $("spread").lastElementChild.textContent = S.open ? "合回光谱" : "按应用展开";
    let tr = $("trail");
    tr.replaceChildren();
    if (history.length) {
      let indexList = history.length <= 2 ? history.map((_, i) => i) : [0, history.length - 1];
      indexList.forEach((i) => {
        let b = document.createElement("button");
        const histFocus = history[i].cluster
          ? D.clusterNames.get(history[i].cluster)
          : (history[i].app || cat[history[i].cat]);
        b.textContent = i ? histFocus || range(history[i].l, history[i].r) : "全天";
        b.onclick = () => back(i);
        tr.append(b);
        let arr = document.createElement("span");
        arr.textContent = "›";
        arr.className = "arr";
        tr.append(arr);
      });
      let desc = document.createElement("strong");
      desc.textContent =
        S.ai !== null
          ? "AI 回合 · " + task(A[S.ai].t)
          : S.app || S.cat || S.cluster
            ? focusLabel + " · 单独查看"
            : S.open
              ? "按应用展开"
              : "选定区间";
      tr.append(desc);
    }
  }
  const aiFacts = A.map((a) => {
    if (!a.e) return "";
    let stats = new Map();
    for (let z of O)
      if (z[0] < a.e && z[1] > a.s) stats.set(z[2], (stats.get(z[2]) || 0) + mi(a.e, z[1]) - ma(a.s, z[0]));
    let lead = [...stats.entries()].sort((a, b) => b[1] - a[1])[0];
    return (
      lb(T, a.e) - lb(T, a.s) + " 次切换" + (lead ? " · 前台最多 " + lead[0] + " " + dur(lead[1]) : " · 无前台采样")
    );
  });
  function inspector(t, z) {
    let selected = hot?.ai || A[S.ai],
      als = active(t),
      a = selected || als.at(-1);
    $("clock").textContent = tm(t, true);
    $("density").textContent = "近 " + shortName() + " " + reading(t);
    let n = index(t);
    const info = $("task");
    info.textContent = z ? "" : "无前台采样";
    if (z) {
      const swatch = document.createElement("i");
      swatch.className = "status";
      swatch.style.background = z[8]?.solid || stripe[z[4]];
      const topic = document.createElement("span");
      topic.textContent = z[5] || "";
      info.append(swatch, z[2], topic);
    }
    $("track-note").disabled = !z?.[7];
    $("track-pick").disabled = !z?.[6];
    const objective = focused && z && (z[10] || day.timeline.goal_groups?.[z[3]]);
    $("record").textContent = z
      ? range(z[0], z[1], true) + "　" + dur(z[1] - z[0])
        + (z[4] === "distraction" ? " · 疑似干扰" : objective ? " · " + objective.name : "")
      : "用左右键查看相邻记录";
    $("aiTitle").textContent = a ? activityLabel({ app: a.app, title: task(a.t) }) : "没有已确认的执行回合";
    let status = !a
      ? ""
      : !a.e
        ? "未记录结束"
        : a.status === "blocked_waiting"
          ? "阻塞"
          : t < a.s
            ? "提交前"
            : t < a.e
              ? "执行中"
              : "已完成";
    $("agent").textContent = a
      ? tm(a.s, true) +
        " → " +
        (a.e ? tm(a.e, true) : "—") +
        "　" +
        status +
        (als.length > 1 ? " · " + als.length + " 个并行" : "")
      : "空心标记表示未记录结束时间";
    if (selected && a.e) {
      $("aiTitle").textContent = task(a.t) + " · " + tm(a.s, true) + " – " + tm(a.e, true);
      $("agent").textContent = "回合内 " + aiFacts[a.id];
    }
    let prev = n - (z ? 1 : 0),
      next = n + 1;
    while (prev >= 0 && !relevant(O[prev])) prev--;
    while (next < O.length && !relevant(O[next])) next++;
    $("prev").disabled = prev < 0;
    $("next").disabled = next >= O.length;
  }
  function overlay() {
    if (!W || !rawDots.length) return;
    g.save();
    g.resetTransform();
    g.clearRect(0, 0, C.width, C.height);
    g.drawImage(base, 0, 0);
    g.restore();
    let t = clip(mark, l, r - 0.00001),
      x = X(t),
      z = at(t),
      dotY = focused ? focusAt(t, selection()) : nearestDot(x);
    if (focused && dotY !== null) dotY = y(dotY);
    let ai = hot?.ai || A[S.ai];
    if (ai && ai.e) {
      let a = clip(X(ai.s), x0, x1),
        b = clip(X(ai.e), x0, x1);
      box(a, y0 - 7, b - a, aY(ai) - y0 + 8, "#8062c90b");
      g.setLineDash([3, 3]);
      for (let u of [a, b]) line(u, y0 - 5, u, aY(ai), violet, 0.95);
      g.setLineDash([]);
      if (b - a > 98) {
        if (X(ai.s) > x0 + 10) write("提交", a, y0 - 3, violet, 10.5, "center");
        if (X(ai.e) < x1 - 10)
          write(ai.status === "blocked_waiting" ? "阻塞" : "完成", b, y0 - 3, violet, 10.5, "center");
      }
    }
    if (drag && Math.abs(drag.x - drag.at) > 4) {
      let a = mi(drag.x, drag.at),
        b = ma(drag.x, drag.at),
        veil = darkMode ? "#0d1c2fbc" : "#f7f9fbd4";
      box(x0, 23, a - x0, H - 25, veil);
      box(b, 23, x1 - b, H - 25, veil);
      box(a, 23, b - a, H - 25, "#21588c12");
      line(a, 22, a, H - 2, blue);
      line(b, 22, b, H - 2, blue);
      write(
        range(time(a), time(b), true) + " · " + dur(time(b) - time(a)),
        clip((a + b) / 2, 110, W - 110),
        11,
        ink,
        11.5,
        "center",
        600,
      );
      return;
    }
    for (let [u, v, tt] of hitPeaks) {
      if (Math.abs(x - u) < 25 || (ai && Math.abs(u - X(ai.s)) < 36) || (ai && Math.abs(u - X(ai.e)) < 36))
        continue;
      write(Math.round(v) + " 次", u, ma(y0 - 2, y(v) - 11), darkMode ? "#9dd5ff" : "#2b6090", 10.5, "center", 600);
    }
    let u = clip(x, x0, x1);
    line(u, 23, u, H - 4, darkMode ? "#c1e0ff99" : "#1739518a", 1);
    if (dotY !== null) {
      dot(u, dotY, 7.5, "#1666b729");
      dot(u, dotY, 4.6, "#fff");
      dot(u, dotY, 3.1, blue);
    }
    let label = tm(t, true) + "   " + reading(t),
      width = focused ? 134 : 118,
      pos = clip(u - width / 2, 0, W - width);
    box(pos, 0, width, 22, "#17334a", 5);
    write(label, pos + width / 2, 11, "#fff", 11.5, "center", 550);
    if (z && relevant(z)) {
      let a = clip(X(z[0]), x0, x1),
        b = clip(X(z[1]), x0, x1),
        h = mix(26, bh - 5, open),
        c = bandPos(z);
      g.strokeStyle = darkMode ? "#e0ebff" : "#122f49";
      g.lineWidth = 1.5;
      g.beginPath();
      g.roundRect(a - 1, c - h / 2, ma(3, b - a + 2), h, 2);
      g.stroke();
    }
    inspector(t, z);
  }
  function halt() {
    cancelAnimationFrame(moving);
    cancelAnimationFrame(pending);
    moving = pending = 0;
    hot = null;
    $("tip").textContent = "";
  }
  function change(q, save = true) {
    halt();
    let old = S;
    if (save) {
      history.push({ ...S });
      if (history.length > 60) history.shift();
    }
    const fromL = l,
      fromR = r,
      fromM = clip(mark, l, r),
      fromOp = open,
      fromBandH = bandH;
    S = { ...S, ...q };
    S.mark = clip(S.mark, S.l, S.r - 0.0001);
    setup();
    const toBandH = S.open ? ((C.clientWidth < 690 ? 21 : 23) * rows.length) : 28;
    bounds(fromBandH);
    summary();
    solo = rows.indexOf(S.app || old.app);
    let p0 = pop;
    let start = performance.now(),
      duration = reduce.matches || instantMotion ? 0 : 420,
      fromF = old.cat || old.app || old.cluster,
      filter = S.cat || S.app || S.cluster,
      oldTimes = matching(old);
    function tick(n) {
      let h = duration ? clip((n - start) / duration) : 1,
        k = 1 - (1 - h) ** 4,
        ease = h * h * (3 - 2 * h);
      let width = (fromR - fromL) * Math.pow((S.r - S.l) / (fromR - fromL), k);
      let ratio = mix((fromM - fromL) / (fromR - fromL), (S.mark - S.l) / (S.r - S.l), k);
      mark = mix(fromM, S.mark, k);
      l = clip(mark - ratio * width, begin, end - width);
      r = l + width;
      open = mix(fromOp, +S.open, ease);
      const curBandH = h === 1 ? toBandH : mix(fromBandH, toBandH, ease);
      if (Math.abs(curBandH - bandH) > 0.25 || (h === 1 && bandH !== toBandH)) bounds(curBandH);
      pop = mix(p0, S.app ? 1 : 0, k);
      if (fromF && !filter) {
        activeT = oldTimes;
        emphasis = 1 - k;
      } else emphasis = filter && filter !== fromF ? k : 1;
      if (h === 1) {
        l = S.l;
        r = S.r;
        mark = S.mark;
        open = +S.open;
        moving = 0;
        emphasis = 1;
        activeT = matching(S);
      }
      baseRender();
      if (h < 1) moving = requestAnimationFrame(tick);
    }
    moving = requestAnimationFrame(tick);
  }
  function back(i = history.length - 1) {
    if (i < 0) return;
    let q = history[i];
    history.length = i;
    change(q, false);
  }
  function restore() {
    history = [];
    change({ ...init(), mark: S.mark }, false);
  }
  function zoom(a, b, t, expand = true, which = null) {
    let w = clip(b - a, 12, end - begin),
      l = clip((a + b - w) / 2, begin, end - w);
    change({ l, r: l + w, mark: t, open: expand, app: null, cat: null, cluster: null, ai: which });
  }
  function around(t, d, expanded = true) {
    zoom(t - d / 2, t + d / 2, t, expanded);
  }
  function isolate(update) {
    let q = { ...S, ...update },
      z = at(q.mark);
    if ((q.app || q.cat || q.cluster) && !relevant(z, q)) {
      let best = Infinity;
      for (let e of O) {
        if (!relevant(e, q) || e[1] <= q.l || e[0] >= q.r) continue;
        let t = (mi(q.r, e[1]) + ma(q.l, e[0])) / 2;
        if (Math.abs(t - S.mark) < best) {
          best = Math.abs(t - S.mark);
          q.mark = t;
        }
      }
    }
    change(q);
  }
  function point(e) {
    let b = C.getBoundingClientRect();
    return { x: clip(e.clientX - b.left, x0, x1), y: e.clientY - b.top, left: e.clientX - b.left < x0 };
  }
  function identify(p) {
    let { x, y: yy } = p,
      ai = null,
      peak = null,
      row = null,
      dist = 12;
    if (yy >= aiY - 11) {
      for (let a of aiRows) {
        let err = Math.abs(aY(a) - yy),
          u = X(a.s),
          v = X(a.e || a.s);
        if (x < u - 6 || x > v + 6 || err > 10) continue;
        let delta = err + mi(Math.abs(x - u), Math.abs(x - v), 3);
        if (delta < dist) {
          ai = a;
          dist = delta;
        }
      }
    }
    if (yy <= y1) peak = hitPeaks.find((pt) => Math.hypot(x - pt[0], yy - y(pt[1])) < 22);
    if (yy >= bandY && yy < bandY + bh * rows.length && S.open) row = rows[Math.floor((yy - bandY) / bh)];
    return { t: peak ? peak[2] : time(x), peak, ai, row };
  }
  function hover(e) {
    if (moving || !e.isPrimary) return;
    let p = point(e),
      tip = $("tip");
    if (drag) {
      drag.at = p.x;
      overlay();
      return;
    }
    hot = identify(p);
    let a = hot.ai,
      t = hot.t,
      z = at(t);
    C.style.cursor = a || hot.peak || (p.left && hot.row) ? "pointer" : "crosshair";
    mark = p.left ? S.mark : t;
    tip.textContent = "";
    if (a)
      hint(
        activityLabel({ app: a.app, title: task(a.t) }),
        tm(a.s, true) +
          (a.continued ? " 跨日延续　" : " 提交　") +
          (a.e ? tm(a.e, true) + (a.status === "blocked_waiting" ? " 阻塞" : " 完成") : "结束未知"),
      );
    else if (hot.peak)
      tip.textContent =
        period < r - l - 0.5 ? "点开这 " + (period < 12 ? "12 秒" : binName()) + "的记录" : tm(t, true);
    else if (p.left && hot.row && hot.row !== "其余应用" && hot.row !== "无记录")
      tip.textContent = "单独查看 " + hot.row;
    else if (
      !p.left &&
      p.y > bandY - 6 &&
      p.y < aiY - 14 &&
      z &&
      (!hot.row || hot.row === z[2] || hot.row === "其余应用")
    ) {
      hint(titleOf(z), range(z[0], z[1], true) + "　" + dur(z[1] - z[0]));
    }
    if (tip.textContent) {
      tip.style.left = clip(p.x - tip.offsetWidth / 2, 1, W - tip.offsetWidth - 1) + "px";
      tip.style.top = (p.y < 94 ? p.y + 25 : p.y - tip.offsetHeight - 17) + "px";
    }
    if (!pending)
      pending = requestAnimationFrame(() => {
        pending = 0;
        overlay();
      });
  }
  C.onpointermove = hover;
  C.onpointerdown = (e) => {
    if (e.button || !e.isPrimary) return;
    C.focus({ preventScroll: true });
    if (moving) {
      halt();
      l = S.l;
      r = S.r;
      open = +S.open;
      mark = S.mark;
      emphasis = 1;
      activeT = matching(S);
      baseRender();
    }
    let p = point(e);
    C.setPointerCapture(e.pointerId);
    drag = { ...p, at: p.x };
    $("tip").textContent = "";
  };
  C.onpointerup = (e) => {
    if (!drag || !e.isPrimary) return;
    let start = drag,
      p = point(e);
    drag = null;
    let { t, ai, peak, row } = identify(p);
    if (Math.abs(start.x - p.x) > 5) {
      let a = time(mi(start.x, p.x)),
        b = time(ma(start.x, p.x));
      zoom(a, b, (a + b) / 2, !focused);
      return;
    }
    if (p.left) {
      if (row && row !== "其余应用" && row !== "无记录") isolate({ app: S.app === row ? null : row, cat: null, cluster: null });
      else if (p.y >= bandY && p.y < aiY - 12) $("spread").click();
      return;
    }
    if (ai) {
      let d = ai.e || ai.s + 60,
        z = clip((d - ai.s) * 0.15, 30, 120);
      zoom(ai.s - z, d + z, ai.s, true, ai.id);
      return;
    }
    if (peak && period < r - l - 0.5) {
      let w = ma(12, period);
      change({
        l: clip(t - w + 0.001, begin, end - w),
        r: clip(t + 0.001, begin + w, end),
        mark: t,
        open: true,
        ai: null,
      });
      return;
    }
    if (S.r - S.l > 3600) around(t, 900);
    else if (!S.open) change({ open: true, mark: t });
    else if (S.r - S.l > 300 && p.y < bandY) around(t, 240);
    else {
      mark = S.mark = t;
      overlay();
    }
  };
  C.onpointerleave = C.onpointercancel = (e) => {
    if (e.type === "pointercancel") drag = null;
    if (drag || moving) return;
    hot = null;
    mark = S.mark;
    $("tip").textContent = "";
    overlay();
  };
  $("latest").onclick = () => {
    let z = O.at(-1);
    zoom(z[1] - 1800, z[1], (z[0] + z[1]) / 2, true);
  };
  $("parallel").onclick = () => around(busy.s + 0.5, 900);
  $("peak").onclick = () => {
    if (focused && longest) {
      const a = longest.start - epoch, b = longest.end - epoch;
      zoom(a, b, (a + b) / 2, false);
    } else zoom(maxT - 240, maxT + 0.001, maxT, true);
  };
  $("spread").onclick = () => change({ open: !S.open, app: null });
  $("close").onclick = () => $("help").close();
  $("info").onclick = () => $("help").showModal();
  root.querySelectorAll("[data-size]").forEach(
    (b) =>
      (b.onclick = () => {
        let d = +b.dataset.size;
        if (d) around(S.mark, d);
        else restore();
      }),
  );
  root
    .querySelectorAll("[data-cat]")
    .forEach(
      (b) => (b.onclick = () => isolate({ cat: S.cat === b.dataset.cat ? null : b.dataset.cat, app: null, cluster: null })),
    );
  function step(dir) {
    let i = index(S.mark),
      j = dir === 1 ? i + 1 : i - (at(S.mark) ? 1 : 0);
    while (j >= 0 && j < O.length && !relevant(O[j])) j += dir;
    let z = O[j];
    if (!z) return;
    let t = (z[0] + z[1]) / 2;
    if (t < S.l || t >= S.r) {
      let w = S.r - S.l,
        left = clip(t - w / 2, begin, end - w);
      change({ l: left, r: left + w, mark: t, ai: null });
    } else {
      if (moving) halt();
      l = S.l;
      r = S.r;
      open = +S.open;
      pop = S.app ? 1 : 0;
      emphasis = 1;
      activeT = matching(S);
      mark = S.mark = t;
      hot = null;
      baseRender();
    }
  }
  $("prev").onclick = () => step(-1);
  $("next").onclick = () => step(1);
  root.addEventListener(
    "keydown",
    (e) => {
      if (empty || e.altKey || e.ctrlKey || e.metaKey || $("help").open) return;
      if (e.key === "Escape" && $("segment-popover").hidden) {
        e.stopPropagation();
        if (!details.hidden) subtaskButton.click();
        else back();
      }
      if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
        e.preventDefault();
        e.stopPropagation();
        step(e.key === "ArrowLeft" ? -1 : 1);
      }
      if (e.target === C && e.key === "Enter") around(mark, 900);
    },
    opts,
  );
  function redraw() {
    if (empty) return;
    halt();
    l = S.l;
    r = S.r;
    mark = S.mark;
    open = +S.open;
    emphasis = 1;
    setup();
    solo = rows.indexOf(S.app);
    pop = S.app ? 1 : 0;
    bounds();
    summary();
    baseRender();
  }
  $("goal-key").addEventListener("keydown", e => {
    if (e.key === "Escape" && S.cluster) back();
  }, opts);
  window.addEventListener("resize", redraw, opts);
  $("switch-estimate").textContent = !goals && !day.timeline.window_switch_times
    ? "当前服务按连续片段内的操作边界估算切换时刻，全天总数取自窗口记录。" : "";
  $("objective-summary").hidden = !focused || empty;
  $("peak").lastChild.textContent = focused ? "最长专注" + (longest ? " " + duration(longest.seconds) : "") : "切换最密";
  $("peak").title = focused && longest ? longest.title + " · " + longest.start_label + " – " + longest.end_label : "";
  $("peak").disabled = focused ? !longest : !T.length;
  $("parallel").disabled = !busy;
  $("parallel").title = busy ? "最多 " + active(busy.s).length + " 个 AI 回合同时执行" : "当天没有 AI 回合";
  $("latest").disabled = !O.length;
  $("track-date").textContent = new Date(day.date + "T12:00:00").toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
    weekday: "short",
  });
  $("track-pick").hidden = !day.task_book;
  $("track-pick").onclick = () => select(at(S.mark), false);
  $("track-note").onclick = () => select(at(S.mark), true);
  $("stage").hidden = empty;
  $("track-empty").hidden = !empty;
  if (restoreView && !empty) {
    const adapt = (q) => ({
      ...q,
      cluster: D.clusterNames.has(q.cluster) ? q.cluster : null,
      l: Math.max(begin, q.l),
      r: q.r === restoreView.end ? end : Math.min(end, q.r),
      mark: q.mark === restoreView.latest ? init().mark : q.mark,
      ai: A[q.ai] ? q.ai : null,
    });
    const q = adapt(restoreView.view);
    if (q.r - q.l >= 12) {
      S = q;
      S.mark = clip(S.mark, S.l, S.r - 0.001);
      history = restoreView.history.map(adapt).filter((x) => x.r > x.l);
    }
  }
  if (empty) {
    $("task").textContent = "暂无前台采样";
    for (const id of ["clock", "density", "record", "aiTitle", "agent", "trail", "range"]) $(id).textContent = "";
    $("switches").textContent = "0";
    $("switches").nextElementSibling.textContent = goals ? "次目标切换" : "次窗口切换";
    $("aiCount").textContent = "0";
    $("goal-key").hidden = true;
  }
  root
    .querySelectorAll("[data-size],[data-cat],#spread,#prev,#next,#track-note,#track-pick")
    .forEach((el) => (el.disabled = empty));
  if (!empty) redraw();
  return {
    toggleCluster(clusterId) {
      if (empty) return;
      isolate({ cluster: S.cluster === clusterId ? null : clusterId, cat: null, app: null });
    },
    dispose() {
      halt();
      controller.abort();
      drag = null;
      return { date: day.date, view: S, history, end, latest: init().mark, expanded };
    },
  };
}

let timelineMode = "focus";
let trajectory;
$("timeline-mode").addEventListener("click", event => {
  const mode = event.target.closest("button")?.dataset.mode;
  if (!mode || mode === timelineMode) return;
  timelineMode = mode;
  renderTimeline(state.day.timeline);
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

let currentEventFolds = new Map();

function buildEventList(events) {
  const root = $("event-list");
  const folds = new Map();
  if (!events?.length) {
    root.replaceChildren();
    root.dataset.dirty = "0";
    currentEventFolds = folds;
    return folds;
  }
  const opened = new Set([...root.querySelectorAll("details[open]")].map(d => d.dataset.start));
  const oldScroll = root.dataset.day === state.day?.date ? root.scrollTop : 0;
  root.dataset.day = state.day?.date || "";
  root.dataset.dirty = "0";
  const rows = new Map((state.day?.task_book?.ops || []).map(o => [o.id, o]));
  const catalog = state.day?.task_book?.catalog || {};
  const alternative = state.day?.task_book?.comparison?.labels;
  const compact = !$("brief-events").checked;
  let visibleCount = 0;
  const list = document.createDocumentFragment();
  for (const e of [...events].reverse()) {
    if (!e.ids) continue;
    const ops = e.ids.map(id => rows.get(id)).filter(Boolean);
    const panel = element("details", "event-row");
    const heading = element("summary");
    panel.dataset.start = String(e.start);
    panel.hidden = compact && e.duration_seconds < 10 && !opened.has(panel.dataset.start);
    if (!panel.hidden) visibleCount++;
    const hue = currentTimelinePalette
      ? currentTimelinePalette.taskStyle(e.task, e.app, e.kind, e.known, ops[0]?.objective?.id).solid
      : (e.known ? taskColor(e.task) : e.kind === "distraction_glance" ? "var(--rose)" : "var(--quiet)");
    panel.style.setProperty("--event", hue);
    const title = e.known ? e.title : appName(e.app) + " · " + (e.kind === "distraction_glance" ? "疑似干扰" : "待识别");
    const path = [...new Set(ops.filter(o => o.task === e.task).map(o => o.step || appName(o.app)))];
    const steps = element("span", "event-path", path.slice(0, 4).join(" → ") + (path.length > 4 ? " …" : ""));
    heading.append(element("time", "", e.start_label + " – " + e.end_label), element("strong", "", title),
      steps, element("span", "event-elapsed", elapsed(e.duration_seconds)));
    if (e.other_seconds) steps.append(element("small", "", " 另计 " + elapsed(e.other_seconds)));
    panel.append(heading);
    let bodyBuilt = false;
    const populateBody = () => {
      if (bodyBuilt) return;
      bodyBuilt = true;
      const body = element("div", "event-body");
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
        item.append(element("span", "", time(op.start) + ":" + String(new Date(op.start * 1000).getSeconds()).padStart(2, "0")),
          element("span", "", appName(op.app)), element("span", "", label),
          element("span", "", other ? "另计" : op.via), element("span", "", elapsed(op.seconds)));
        body.append(item);
      }
      panel.append(body);
    };
    panel._populateBody = populateBody;
    panel.addEventListener("toggle", () => { if (panel.open) populateBody(); });
    if (opened.has(panel.dataset.start)) {
      populateBody();
      panel.open = true;
    }
    list.append(panel);
    folds.set(e.start, panel);
  }
  $("event-count").textContent = "· 共 " + visibleCount + " 段";
  root.replaceChildren(list);
  root.scrollTop = oldScroll;
  currentEventFolds = folds;
  return folds;
}

function ensureEventList() {
  if ($("event-list").dataset.dirty === "1") {
    return buildEventList(state.day?.timeline?.events);
  }
  return currentEventFolds;
}

function renderEvents(events) {
  const root = $("event-list");
  const panelEl = $("event-panel");
  panelEl.hidden = !events?.length;
  if (!events?.length) {
    $("event-count").textContent = "";
    root.replaceChildren();
    root.dataset.dirty = "0";
    currentEventFolds = new Map();
    return currentEventFolds;
  }
  if (!panelEl.open) {
    if (root.dataset.day !== (state.day?.date || "")) {
      root.replaceChildren();
      root.dataset.day = state.day?.date || "";
    }
    const compact = !$("brief-events").checked;
    let visibleCount = 0;
    for (const e of events) {
      if (e.ids && (!compact || e.duration_seconds >= 10)) visibleCount++;
    }
    $("event-count").textContent = "· 共 " + visibleCount + " 段";
    root.dataset.dirty = "1";
    currentEventFolds = new Map();
    return currentEventFolds;
  }
  return buildEventList(events);
}

$("brief-events").addEventListener("change", () => renderTimeline(state.day.timeline));
$("event-panel").addEventListener("toggle", () => {
  const isOpen = $("event-panel").open;
  $("track-pick").setAttribute("aria-expanded", String(isOpen));
  if (isOpen) ensureEventList();
});

function renderTimeline(data) {
  const hasGoals = Array.isArray(data.task_segments);
  const goals = hasGoals && timelineMode !== "windows";
  const darkMode = document.documentElement.dataset.theme === "dark";
  currentTimelinePalette = buildTimelinePalette(state.day, darkMode);
  renderEvents(data.events);
  const toggle = $("timeline-mode");
  toggle.hidden = !hasGoals;
  for (const option of toggle.querySelectorAll("button"))
    option.setAttribute("aria-pressed", String(option.dataset.mode === timelineMode));
  const key = $("goal-key");
  const clusters = currentTimelinePalette.topClusters;
  key.hidden = !clusters.length;
  key.replaceChildren(
    ...clusters.map(c => {
      const chip = button(null, "goal-chip", () => trajectory?.toggleCluster(c.id));
      chip.dataset.cluster = c.id;
      chip.setAttribute("aria-pressed", "false");
      chip.style.setProperty("--chip", c.style.solid);
      const appsNote = c.apps.length > 1 ? "（跨 " + c.apps.join(" / ") + "）" : "";
      chip.title = c.name + appsNote + " · " + elapsed(c.seconds);
      const dot = element("i", "dot");
      dot.style.background = c.style.solid;
      chip.append(dot, element("span", "", c.name + " · " + duration(c.seconds)));
      return chip;
    }),
    element("span", "goal-hint", "点击目标高亮对应时段 · 时长按全天累计"),
  );
  closePopover();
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

  const previous = trajectory?.dispose();
  if (!state.day?.timeline) return;
  const byOperation = new Map();
  for (const e of data.events || []) for (const id of e.ids || []) byOperation.set(id, e.start);
  trajectory = mountTrajectory(state.day, goals, previous, (point, note) => {
    if (!point) return;
    const eventStart = byOperation.get(point[6]);
    if (!note && eventStart != null) {
      $("event-panel").open = true;
      const fold = ensureEventList().get(eventStart);
      if (fold) {
        fold.hidden = false;
        fold._populateBody?.();
        fold.open = true;
        fold.scrollIntoView({ block: "nearest" });
        fold.querySelector("summary").focus({ preventScroll: true });
      }
    } else if (note && point[7]) {
      const segment = point[7];
      const control = $("track-note");
      control.dataset.start = segment.start;
      openSegment(segment, control, activityLabel(segment, windowTopics(state.day.task_book)(segment)));
      $("segment-popover").scrollIntoView({ block: "nearest" });
    }
  }, currentTimelinePalette);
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
      + " 分钟 · 目标闪切 " + number(row?.flashes || 0) + " 次\n目标切换 " + number(row?.switches || 0)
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
  const heatDays = state.dates.heatmap_days?.length ? state.dates.heatmap_days : days;
  const matchedSummary = days.find(item => item.date === day?.date) || heatDays.find(item => item.date === day?.date);
  renderReview(day, matchedSummary?.baseline);
  renderHero(day, matchedSummary || (day && {...day.kpis, oom_hours:day.hourly.filter(h=>h.oom_warning).length}), days.find(item => item.active_minutes > 0) || heatDays.find(item => item.active_minutes > 0));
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
  renderTimeline(day?.timeline || { segments: [], agent_pins: [], annotations: [] });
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
  if (state.day) {
    renderSankey(state.day.sankey, state.day.kpis.distraction_opens);
    renderTimeline(state.day.timeline);
  }
  try { localStorage.setItem("aw-focus-theme", theme); } catch { /* Theme still applies to this tab. */ }
});
let storedTheme = query.get("theme");
if (storedTheme !== "light" && storedTheme !== "dark") {
  try { storedTheme = localStorage.getItem("aw-focus-theme"); } catch { /* Storage can be disabled. */ }
}
applyTheme(storedTheme === "light" ? "light" : "dark");
$("refresh").addEventListener("click", () => load(state.day?.date, true, false, true));
$("focus-lock")?.addEventListener("click", toggleFocusLock);
$("dates").addEventListener("click", event => {
  const cell = event.target.closest("button.hm-cell");
  if (cell?.dataset.date) selectDate(cell.dataset.date, true);
});
$("dates").addEventListener("pointermove", event => {
  const cell = event.target.closest("button.hm-cell");
  if (cell?.dataset.tooltip) showTooltip(cell.dataset.tooltip, event.clientX + 14, event.clientY + 16);
  else hideTooltip();
});
$("dates").addEventListener("pointerleave", hideTooltip);
$("dates").addEventListener("focusin", event => {
  const cell = event.target.closest("button.hm-cell");
  if (cell?.dataset.tooltip) {
    const anchor = cell.getBoundingClientRect();
    showTooltip(cell.dataset.tooltip, anchor.left, anchor.bottom + 8);
  }
});
$("dates").addEventListener("focusout", hideTooltip);
if (!instantMotion) {
  setInterval(() => {
    if (state.focusLockUntil > 0) renderFocusLockButton();
  }, 1000);
}
document.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    if (!$("segment-popover").hidden) closePopover(true);
    hideTooltip();
  }
  const inDates = $("dates").contains(document.activeElement);
  const navKeys = inDates ? ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"] : ["ArrowLeft", "ArrowRight"];
  if (!navKeys.includes(event.key) || event.altKey || event.ctrlKey || event.metaKey
      || event.shiftKey || event.target.closest("input, textarea, select, [contenteditable]")) return;
  const days = state.dates?.heatmap_days?.length ? state.dates.heatmap_days : (state.dates?.days || []);
  const index = days.findIndex(day => day.date === state.day?.date);
  if (index < 0) return;
  let step = event.key === "ArrowLeft" ? -1 : 1;
  if (inDates) {
    step = event.key === "ArrowUp" ? -1 : event.key === "ArrowDown" ? 1 : event.key === "ArrowLeft" ? -7 : 7;
  }
  const nextIndex = inDates && step === 7 && index < days.length - 1
    ? Math.min(days.length - 1, index + 7)
    : index + step;
  const next = days[nextIndex];
  if (next) {
    event.preventDefault();
    selectDate(next.date, inDates);
  }
});
function maybeAutoRefresh() {
  if ($("help").open || $("event-panel").contains(document.activeElement) || instantMotion || document.hidden || state.loading || state.saving || state.refreshing) return;
  if (state.dates?.mode !== "live" || !$("segment-popover").hidden || $("task-details").open) return;
  if (Date.now() - state.loadedAt > 5000) load(state.day?.date, true);
}
document.addEventListener("visibilitychange", maybeAutoRefresh);
window.addEventListener("focus", maybeAutoRefresh);
if (!instantMotion) setInterval(maybeAutoRefresh, 30000);
load(null, true);
