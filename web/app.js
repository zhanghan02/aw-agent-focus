"use strict";

const $ = id => document.getElementById(id);
const icons = {
  fold: "m6 9 6 6 6-6",
  unfold: "m9 6 6 6-6 6",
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
  pendingDate: null,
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
  if (!previous || instantMotion || motion.matches || !Number.isFinite(target) || from === target) {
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
  state.pendingDate = date;
  state.refreshing = refreshDates;
  $("refresh").disabled = true;
  feedback(state.day ? "" : "正在读取注意力数据…");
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
    if (refreshDates) {
      const lockInfo = dates.focus_lock || day?.focus_lock;
      state.focusLockUntil = lockInfo?.active ? Number(lockInfo.until) || 0 : 0;
    }
    if (!day) throw new Error("没有可供查看的日期");
    renderFocusLockButton();
    if (state.day?.date !== day.date) {
      cueKind = day.lag_episodes?.length ? "lag" : "all";
      $("drawer").hidden = true;
      $("cue-open").setAttribute("aria-expanded", "false");
    }
    state.day = day;
    state.reports = reports;
    state.loadedAt = Date.now();
    $("overview").hidden = $("full-day").hidden = false;
    render();
    feedback();
    for (const id of ["score-toggle", "choose", "focus-lock"]) $(id).disabled = false;
    if (restoreDayFocus) $("dates").querySelector('[aria-pressed="true"]')?.focus();
    return true;
  } catch (error) {
    if (request === state.request) {
      feedback("加载失败，请检查本地服务后刷新。" + (error.message ? " " + error.message : ""), true);
    }
    return false;
  } finally {
    if (request === state.request) {
      state.loading = false;
      state.pendingDate = null;
      state.refreshing = false;
      $("refresh").disabled = state.saving;
    }
  }
}

function selectDate(date, focusDay = false) {
  if (!focusDay) fold("choose", false);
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
  const remaining = Math.max(0, Math.round(state.focusLockUntil - Date.now() / 1000));
  const mins = String(Math.floor(remaining / 60)).padStart(2, "0");
  const secs = String(remaining % 60).padStart(2, "0");
  const active = remaining > 0;
  const demo = state.dates?.mode === "demo";
  btn.setAttribute("aria-pressed", String(active));
  $("lock-label").textContent = active ? mins + ":" + secs + " · 解除" : "专注锁 · 25 分";
  const action = active ? "解除专注锁，剩余 " + mins + " 分 " + secs + " 秒" : "开启 25 分钟专注锁";
  btn.title = action + (demo ? "（演示计时，不拦截应用）" : "，锁定期间打开微信会自动退回");
  btn.setAttribute("aria-label", btn.title);
  if (!active) state.focusLockUntil = 0;
}

async function toggleFocusLock() {
  if (state.saving || state.loading) return;
  const active = state.focusLockUntil - Date.now() / 1000 > 0.5;
  const btn = $("focus-lock");
  state.saving = true;
  $("refresh").disabled = true;
  btn.disabled = true;
  try {
    const res = await api("/api/focus-lock", { minutes: active ? 0 : 25 });
    state.focusLockUntil = res.focus_lock?.active ? Number(res.focus_lock.until) || 0 : 0;
    renderFocusLockButton();
    feedback(state.dates.mode === "demo" ? (active ? "已停止演示计时。" : "演示计时已开始，不拦截应用。")
      : active ? "已解除专注锁。" : "已开启 25 分钟专注锁，期间切向微信将自动退回专注窗口。");
  } catch (error) {
    feedback("切换深水区锁失败。" + (error.message ? " " + error.message : ""), true);
  } finally {
    btn.disabled = $("refresh").disabled = false;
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
  badge.textContent = mode === "demo" ? "演示数据" : aw_healthy ? "实时在线" : "采集离线";
  badge.title = mode === "live"
    ? [aw_url,
       web_watcher ? "已接入域名桶 " + (web_buckets || []).join(", ")
         : "未检测到 aw-watcher-web 浏览器扩展，当前使用窗口标题回退分类",
       t3_probe ? "已接入 T3 Code 本地只读生命周期探针" : ""].filter(Boolean).join(" · ")
    : "使用虚构工作日数据（含 aw-watcher-web 域名级融合演示）";

  const date = state.day.date;
  const index = heatDays.findIndex(v=>v.date===date);
  $("day-prev").disabled = index <= 0;
  $("day-next").disabled = index < 0 || index === heatDays.length - 1;
  $("recent").hidden = !latestSelected || date === latestSelected;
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

  const currentRow = heatDays.find(d => d.date === selectedDate) || days.find(d => d.date === selectedDate);
  const currentScore = focusScore(currentRow);
  const currentIdx = heatDays.findIndex(d => d.date === selectedDate);
  const currentWeekday = currentIdx >= 0 ? isoWeekdays[(leadPad + currentIdx) % 7] : "";
  const deepHoursText = totalDeepMinutes >= 60
    ? `${number(totalDeepMinutes / 60, 1)} 小时`
    : `${number(totalDeepMinutes, 0)} 分钟`;

  const statTile = (title, val, sub) => {
    const box = element("div", "hm-stat");
    const head = element("div", "hm-stat-label");
    head.append(element("span", "", title));
    box.append(head, element("div", "hm-stat-value", val), element("div", "hm-stat-sub", sub));
    return box;
  };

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
    ),
  );
}

function renderHero(day, dailySummary, baseline) {
  const score = focusScore(dailySummary);
  const tone = scoreTone(score);
  document.documentElement.dataset.aura = tone;
  const date = $("hero-date");
  const localDay=new Date(day.date+"T12:00:00");
  date.textContent=localDay.toLocaleDateString("zh-CN",{year:"numeric",month:"long",day:"numeric"})+" "+weekdays.format(localDay);
  date.dateTime = day?.date || "";
  const status = $("score-status");
  status.className = "score-status " + tone;
  status.textContent = { focus: "稳定专注", amber: "轻度碎片", rose: "频繁切换", neutral: "暂无记录" }[tone];
  $("diagnosis").textContent = day?.diagnosis || "暂无可用的当日数据。";

  const scores = state.dates.days.map(focusScore).filter(value => value != null);
  const delta = $("score-delta");
  delta.hidden = score == null || !scores.length;
  if (!delta.hidden) {
    const scoreDelta = score - Math.round(scores.reduce((sum, value) => sum + value, 0) / scores.length);
    const initial = baseline?.task_interruptions;
    const openChange = initial ? Math.round((dailySummary.task_interruptions / initial - 1) * 100) : 0;
    delta.className = "badge " + (scoreDelta >= 0 ? "focus" : "rose");
    delta.textContent = "较近 7 天均分 " + signed(scoreDelta, 0) + " 分"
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
  const shieldDetail =
    "Esc/超时挽回 · " +
    number(data.guard_allowed, 0) +
    " 次放行" +
    (data.guard_work_chats ? "（含工作沟通 " + number(data.guard_work_chats, 0) + " 次）" : "") +
    (data.guard_nudges ? " · 召回 " + number(data.guard_nudges, 0) + " 次" : "");
  const cards = [
    ["持续专注", "focus", "分钟", focusDetail, "分钟", 1],
    ["疑似干扰", "rose", "次", "原始打开 " + number(data.distraction_opens, 0) + " 次 · 不含已确认协作", "次", 0],
    ["提交后干扰率", "purple", "%", "60 秒内 · " + number(data.agent_prompts, 0) + " 次提交", "百分点", 1],
    ["目标切换", "amber", "次", switchDetail, "次", 0],
    ["护盾拦截", "shield", "次", shieldDetail, "次", 0],
  ];
  const days = state.dates.days;
  const selected = days.findIndex((day) => day.date === state.day?.date);
  const firstActive = days.findIndex((day) => day.active_minutes > 0);
  const root = $("kpis");
  const existing = [...root.querySelectorAll(".kpi-number")];
  $("notes").replaceChildren();
  root.replaceChildren(
    ...cards.map(([name, color, unit, detail, deltaUnit, digits], index) => {
      const key = metricKeys[index];
      const value = data[key];
      const series = days.map((day) => (day.active_minutes ? day[key] : null));
      const diff = Number.isFinite(value) && Number.isFinite(series[firstActive]) ? value - series[firstActive] : null;
      const card = element("div", "kpi " + color);
      const heading = element("header", "kpi-head");
      heading.append(element("h3", "", name));
      const scope = ["≥20 分钟", "", "60 秒内", "", ""][index];
      if (scope) heading.append(element("small", "", scope));
      const metric = element("div", "kpi-value");
      const digit = existing[index] || element("span", "kpi-number");
      animateValue(digit, value, 450, (current) => {
        digit.textContent = number(current, digits);
      });
      metric.append(digit, element("small", "", unit));
      const baseline =
        diff == null ? "暂无首日对比" : diff === 0 ? "较首日持平" : signed(diff, digits) + " " + deltaUnit;
      const favorable = index === 0 || index === 4 ? diff > 0 : diff < 0;
      const change = element(
        "span",
        "badge kpi-delta " + (diff ? (favorable ? "focus" : "rose") : "neutral"),
        baseline,
      );
      change.title = "对比首个活跃日" + (firstActive >= 0 ? " " + days[firstActive].date : "");
      if (index === 2) heading.title = "提交后 15 秒内打开干扰应用的比例 " + percent(data.task_distraction_rate_15s);
      const note = element("div", "note");
      const defined = Number.isFinite(value);
      note.append(element("strong", "", name), element("p", "", defined ? detail : "无对应记录"), change);
      if (firstActive >= 0 && diff !== null)
        change.textContent = "较 " + shortDate(days[firstActive].date) + " " + (diff === 0 ? "持平" : baseline);
      $("notes").append(note);
      card.title = (defined ? detail + " · " : "") + change.textContent;
      card.append(heading, metric, sparkline(series, selected, unit, name, index));
      return card;
    }),
  );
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
    const select = () => selectDate(day.date);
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

function duration(seconds) {
  return seconds < 60 ? number(seconds) + " 秒" : number(seconds / 60) + " 分钟";
}

function appName(name) {
  return name === "WeChat" ? "微信" : name.replace(/\.exe$/i, "").replace(" (Web AI)", " 网页 AI");
}

function activityLabel(segment) {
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
  const title = withoutApp(segment.title);
  const fallback = segment.known === false ? (segment.kind === "distraction_glance" ? "疑似干扰" : "未识别") : "";
  return [...apps, title || fallback].filter(Boolean).join(" · ");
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
      return {
        objective: o.objective,
        seconds: o.seconds ?? sec,
        app: o.app || "",
        task: o.task || null,
        known: Boolean(o.known),
        work: Boolean(o.work),
        kind,
      };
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
  const groups = day?.timeline?.goal_groups || {};
  const display = day?.timeline?.display_groups || {};
  const displayId = (key) => display[key]?.id || key;
  const clusterMeta = new Map();
  const opClusters = normalizedOps.map((o) => {
    if (!o.known || !o.work || o.kind !== "work" || !catalog[o.task]) return null;
    const group = o.objective || groups[o.task];
    const original = group?.id || o.task;
    const id = displayId(original);
    if (!clusterMeta.has(id)) {
      clusterMeta.set(id, {
        id,
        name: display[original]?.title || group?.name || catalog[o.task].name,
        seconds: 0,
        apps: new Set(),
      });
    }
    const item = clusterMeta.get(id);
    item.seconds += o.seconds;
    item.apps.add(displayApp(appName(o.app || "其他")));
    return id;
  });
  const ranked = [...clusterMeta.values()].sort((a, b) => b.seconds - a.seconds);
  // A reused caption does not identify a project. Keep unmatched goals separate.
  const titles = new Map();
  for (const item of ranked) {
    const index = (titles.get(item.name) || 0) + 1;
    titles.set(item.name, index);
    if (index > 1) item.name += " (" + index + ")";
  }
  ranked.forEach((item, index) => {
    item.style = resolveThemeEntry(CLUSTER_THEMES[index % CLUSTER_THEMES.length], darkMode);
    if (darkMode)
      item.style.solid = [
        "#659bff",
        "#3dcab8",
        "#b58cf7",
        "#f8b463",
        "#48baf2",
        "#6cd997",
        "#f18cce",
        "#9693fd",
        "#abd072",
        "#58c5d1",
        "#f19767",
        "#c581f5",
      ][index % 12];
    item.apps = [...item.apps];
  });

  const windowColorCache = new Map();
  function windowStyle(appLabel, kind) {
    const key = kind + ":" + appLabel;
    if (windowColorCache.has(key)) return windowColorCache.get(key);
    const h = hashString(appLabel);
    const pool =
      kind === "distraction" ? DISTRACTION_THEMES : kind === "work" ? WINDOW_WORK_THEMES : WINDOW_OTHER_THEMES;
    const resolved = resolveThemeEntry(pool[h % pool.length], darkMode);
    windowColorCache.set(key, resolved);
    return resolved;
  }

  function opStyle(opIndex, appLabel, kind) {
    if (kind === "distraction") return { style: windowStyle(appLabel, "distraction"), clusterId: null };
    const cid = opClusters[opIndex] || null;
    if (cid && clusterMeta.has(cid)) {
      return { style: clusterMeta.get(cid).style, clusterId: cid };
    }
    return { style: windowStyle(appLabel, kind), clusterId: null };
  }

  const topClusters = ranked
    .filter((c) => !GENERIC_TASK_CORES.has(normalizeTaskCore(c.name)) && c.seconds >= 10)
    .slice(0, 6);

  const clusterNames = new Map([...clusterMeta.values()].map((c) => [c.id, c.name]));

  return { opStyle, topClusters, clusterNames, clusterMeta, displayId };
}

const AGENT_INK = {
  Codex: ["#09805d", "#55d7a7"],
  Claude: ["#c45615", "#ffad69"],
  Gemini: ["#2467ca", "#81b4ff"],
  DSH: ["#8051bd", "#c6a1ff"],
};
function assistantName(turn) {
  const name = turn.assistant || turn.agent || "未知助手";
  return Object.keys(AGENT_INK).find((k) => k.toLowerCase() === name?.toLowerCase()) || name;
}

function trajectoryData(day, goals, palette) {
  const data = day.timeline,
    book = day.task_book,
    epoch = data.day_start_epoch,
    darkMode = document.documentElement.dataset.theme === "dark",
    pal = palette || buildTimelinePalette(day, darkMode);
  const tasks = book?.catalog || {};
  const windows = data.segments || [];
  const ops = book?.ops?.length ? book.ops : windows;
  const stageByOperation = new Map();
  for (const stage of data.events || []) {
    for (const id of stage.ids || []) stageByOperation.set(id, stage);
  }
  // Canvas tuples: start, end, app, task ID, class, label, operation ID, stage, colorStyle, clusterId, objective evidence, original goal ID.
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
    const { style, clusterId } = pal.opStyle(opIdx, app, kind);
    events.push([
      o.start - epoch,
      o.end - epoch,
      app,
      o.task,
      kind,
      name,
      o.id,
      stageByOperation.get(o.id),
      style,
      clusterId,
      o.objective,
      clusterId ? o.objective?.id || data.goal_groups?.[o.task]?.id || o.task || clusterId : null,
    ]);
  }
  const windowTimes = (data.window_switch_times || legacySwitchTimes(windows, ops)).map((t) => t - epoch);
  const times = goals ? data.task_segments.filter((s) => s.switches).map((s) => s.start - epoch) : windowTimes;
  // The task id is still used to label a run. Only a confirmed owner
  // links it to a goal; the foreground at submit can be another project.
  function roundGoal(turn) {
    if (!turn.goal_source && day.mode !== "demo") return null;
    const key = pal.displayId(turn.goal);
    return pal.clusterMeta.has(key) ? key : null;
  }
  const ai = (book?.rounds || [])
    .map((turn) => ({
      s: turn.start - epoch,
      e: turn.end == null ? null : turn.end - epoch,
      app: assistantName(turn),
      source: turn.source,
      model: turn.model,
      modelSource: turn.model_source,
      workspace: turn.workspace,
      outcome: turn.outcome,
      key: turn.id,
      child: Boolean(turn.is_subagent),
      role: typeof turn.agent_role === "string" ? turn.agent_role.trim() : "",
      parentKey: turn.parent_round_id,
      goal: roundGoal(turn),
      individual: turn.goal_source || day.mode === "demo" ? turn.goal : null,
      t: turn.task,
      title: turn.title,
      status: turn.phase,
      continued: turn.continued,
    }))
    .sort((a, b) => a.s - b.s);
  if (!book)
    for (const pin of data.agent_pins || []) {
      ai.push({
        key: [pin.timestamp, pin.agent, pin.phase].join("/"),
        s: pin.timestamp - epoch,
        e: null,
        app: assistantName(pin),
        status: pin.phase,
        single: true,
      });
    }
  // Resolve parent IDs after sorting. A live refresh can insert an earlier round.
  const positions = new Map(ai.map((a, i) => [a.key, i]));
  for (const a of ai) a.parent = a.parentKey ? positions.get(a.parentKey) : undefined;
  return {
    times,
    windowTimes,
    events,
    ai,
    tasks,
    clusterNames: pal.clusterNames,
    length: data.day_end_epoch - epoch,
  };
}

// Group only the intersections of observed foreground intervals with the selected
// range. AI turns are annotations on these rows, never a source of time.
const OTHER_APPS = Symbol("其他应用");
const looseNames = { work: "未识别工作", distraction: "疑似干扰", other: "其他活动" };

function trackTime(seconds) {
  if (seconds <= 0) return "0秒";
  const n = Math.round(seconds);
  if (!n) return "不足1秒";
  return (
    (n >= 3600 ? Math.floor(n / 3600) + "小时" : "") +
    (Math.floor(n / 60) % 60 ? (Math.floor(n / 60) % 60) + "分" : "") +
    (n % 60 ? (n % 60) + "秒" : "")
  );
}

function trackSummary(seconds) {
  if (seconds < 60) return trackTime(seconds);
  return seconds >= 3600 ? trackTime(Math.round(seconds / 60) * 60) : number(seconds / 60) + "分";
}

function foregroundGroups(events, keyFor, left, right) {
  const groups = new Map();
  for (const z of events) {
    const seconds = Math.min(z[1], right) - Math.max(z[0], left);
    if (seconds <= 0) continue;
    const id = keyFor(z);
    if (!groups.has(id)) groups.set(id, { id, seconds: 0, front: [] });
    const group = groups.get(id);
    group.front.push(z);
    group.seconds += seconds;
  }
  return [...groups.values()].sort((a, b) => b.seconds - a.seconds);
}

// Keep one palette throughout the day, even when a zoom changes the ranking.
function foregroundPalette(events, dark) {
  const ranked = foregroundGroups(events, (z) => z[2], -Infinity, Infinity).map((g) => g.id);
  const prominent = ranked.slice(0, 4);
  const colors = dark ? ["#80a9ff", "#42d1b1", "#f3b361", "#c399ff"] : ["#386ada", "#069879", "#d48418", "#9362c8"];
  const preferred = ["T3 Code", "Chrome", "微信", "X / Twitter"];
  const available = colors.filter((_, i) => !prominent.includes(preferred[i]));
  const inks = new Map(prominent.map((app) => [app, colors[preferred.indexOf(app)] || available.shift()]));
  const extra = dark ? ["#73bcea", "#e3a0cf", "#85c997", "#b2b2ee"] : ["#387eac", "#b3538d", "#3d8b5e", "#6861bb"];
  return {
    group: (app, selected) => (inks.has(app) || app === selected ? app : OTHER_APPS),
    matches: (app, selected) => (selected === OTHER_APPS ? !inks.has(app) : app === selected),
    color: (app) => {
      if (app === OTHER_APPS) return dark ? "#91a5c0" : "#8293a9";
      if (inks.has(app)) return inks.get(app);
      return extra[hashString(app) % extra.length];
    },
    label: (app) => (app === OTHER_APPS ? "其他应用" : app === "X / Twitter" ? "X" : app),
    has: (app) => app === OTHER_APPS || ranked.includes(app),
  };
}

function trackRows(events, turns, view, names, apps) {
  const { l, r, layout, app, cluster, pin, pinApp } = view;
  const group = (list, keyFor) => foregroundGroups(list, keyFor, l, r);
  const all = events.filter((z) => z[1] > l && z[0] < r);
  const front = app ? all.filter((z) => apps.matches(z[2], app)) : all;
  const byApp = (z) => z[2];
  const appTotals = group(all, (z) => apps.group(z[2], app));
  appTotals.sort((a, b) => Number(a.id === OTHER_APPS) - Number(b.id === OTHER_APPS));
  const blocks = [];
  const tracked = new Map();
  const unowned = [];
  for (const a of turns) {
    if (!a.goal) unowned.push(a);
    else {
      if (!tracked.has(a.goal)) tracked.set(a.goal, []);
      tracked.get(a.goal).push(a);
    }
  }

  function section(kind, name, source, keyFor, limit, target) {
    const entries = group(source, keyFor);
    const goal = kind === "goals";
    const label = (id) => (goal ? names.get(id) : kind === "overview" ? name : apps.label(id));
    for (const row of entries) {
      row.name = label(row.id);
      row.kind = kind;
      row.apps = group(row.front, byApp);
      row.rounds = goal ? tracked.get(row.id) || [] : [];
    }
    const shown = entries.slice(0, limit);
    const picked = entries.find((row) => row.id === target);
    if (picked && !shown.includes(picked)) shown[shown.length - 1] = picked;
    const rest = entries.filter((row) => !shown.includes(row));
    if (rest.length) {
      const keys = new Set(rest.map((row) => row.id));
      shown.push({
        kind,
        id: null,
        name: "另外 " + rest.length + (goal ? " 个目标" : " 个应用"),
        rest,
        seconds: rest.reduce((s, row) => s + row.seconds, 0),
        front: source.filter((z) => keys.has(keyFor(z))),
        rounds: goal ? turns.filter((a) => keys.has(a.goal)) : [],
      });
    }
    const block = { kind, name, entries, shown, seconds: entries.reduce((s, row) => s + row.seconds, 0) };
    blocks.push(block);
    return block;
  }

  const catalog = [];
  if (layout === "goals") {
    const selected = turns.find((a) => a.id === view.ai);
    const main = section(
      "goals",
      "已归入目标",
      front.filter((z) => z[9]),
      (z) => z[9],
      6,
      cluster || selected?.goal || pin,
    );
    catalog.push(...main.entries);
    // Keep a background-only goal reachable in the catalog and when navigating
    // a specific AI event. It cannot take the place of a foreground goal.
    if (!app) {
      const seen = new Set(main.entries.map((row) => row.id));
      for (const [id, rounds] of tracked) {
        if (seen.has(id)) continue;
        const row = { kind: "goals", id, name: names.get(id), seconds: 0, front: [], apps: [], rounds };
        catalog.push(row);
        if (view.showAI && (id === (selected?.goal || pin) || id === cluster)) main.shown.push(row);
      }
    }
    const loose = front.filter((z) => !z[9]);
    const extra = section("loose", "未归入目标", loose, byApp, 2, pinApp);
    extra.categories = group(loose, (z) => z[4]);
  } else if (layout === "apps") {
    section("apps", "前台应用", front, byApp, 8, pinApp);
  } else {
    section("overview", "前台活动", front, () => "all", 1);
  }
  return { all, appTotals, blocks, catalog, unowned };
}

// Session membership is independent of the foreground app filter. Use the
// server's parent / fork evidence to preserve each session within a goal.
function trackSessions(row, display, left, right) {
  const parts = new Map();
  function include(item, source, turn) {
    const info = display?.[source];
    const split = info?.round_parts;
    const session = split && (turn ? split[item.key] : item[10]?.subtask);
    const id = session || info?.part || source;
    const name = split && !session ? "目标内其他记录" : info?.type || "前台记录";
    if (!parts.has(id))
      parts.set(id, {
        id,
        name,
        note: info?.note || "",
        front: [],
        rounds: [],
        seconds: 0,
        first: Infinity,
        attached: 0,
      });
    const part = parts.get(id);
    part.first = Math.min(part.first, turn ? item.s : item[0]);
    if (turn) part.rounds.push(item);
    else {
      part.front.push(item);
      const seconds = Math.min(right, item[1]) - Math.max(left, item[0]);
      part.seconds += seconds;
      if (info?.attached) part.attached += seconds;
    }
  }
  for (const z of row.front) include(z, z[11], false);
  for (const a of row.rounds) include(a, a.individual, true);
  return [...parts.values()].sort((a, b) => a.first - b.first);
}

// Use the whole day's assistant identities even when the visible time window is quiet.
// A child inherits the submitting assistant's group, never the foreground window's.
function assistantGroups(turns) {
  const groups = new Map();
  const group = (name) => {
    if (!groups.has(name)) groups.set(name, { name, children: new Map() });
    return groups.get(name);
  };
  for (const turn of turns) {
    const parent = turns[turn.parent];
    const owner = turn.child ? parent?.app || "上级未记录" : turn.app;
    turn.owner = owner;
    const g = group(owner);
    if (turn.child) {
      const label = turn.role ? turn.role + " · " + turn.app : turn.app + " 子代理";
      if (!g.children.has(label)) g.children.set(label, []);
      g.children.get(label).push(turn);
    }
  }
  const order = ["Codex", "Claude", "Gemini"];
  const rank = (name) => order.includes(name) ? order.indexOf(name) : order.length;
  return [...groups.values()].sort((a, b) => rank(a.name) - rank(b.name) || a.name.localeCompare(b.name));
}

function assistantIcon(name) {
  const svg = graphic("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: "assistant-icon" });
  if (name === "Claude") {
    for (let i = 0; i < 12; i++) {
      svg.append(graphic("path", { fill: "currentColor", d: "M11 12 10 1h3l.2 11Z", transform: `rotate(${30 * i} 12 12)` }));
    }
  } else if (name === "Gemini") {
    svg.append(graphic("path", { fill: "currentColor", d: "M12 0Q13 11 24 12Q13 13 12 24Q11 13 0 12Q11 11 12 0" }));
  } else {
    svg.append(graphic("rect", { x: 1, y: 1, width: 22, height: 22, rx: 6, fill: "currentColor" }));
    svg.append(graphic("path", {
      d: name === "Codex" ? "m9 8-4 4 4 4m6-8 4 4-4 4" : "M7 9h10M7 14h6",
      stroke: "var(--panel)", "stroke-width": 2, "stroke-linejoin": "round", "stroke-linecap": "round", fill: "none",
    }));
  }
  return svg;
}

function mountTrajectory(day, goals, previous, palette) {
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
  const extentEnd = empty ? D.length : Math.min(D.length, Math.max(extentStart + 900, Math.ceil(lastTime / 900) * 900));
  const restoreView = previous?.date === day.date ? previous : null;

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
    roundTitle = (a) => a.title || D.tasks[a.t]?.name || (a.workspace ? "工作目录 " + a.workspace : "任务未明确"),
    roundLabel = (a) => (a.child ? "子代理 · " : "") + activityLabel({ app: a.app, title: roundTitle(a) }),
    roundDetails = (a) =>
      [
        a.source === "Antigravity" ? "Antigravity（首次调用起计）" : a.source && a.source !== a.app ? a.source : "",
        a.model ? (a.modelSource || "模型") + " " + a.model : "",
      ]
        .filter(Boolean)
        .join(" · "),
    roundStart = (a) => (a.source === "Antigravity" ? "首次调用" : "提交"),
    roundEnd = (a) => a.outcome || (a.status === "blocked_waiting" ? "待确认" : "完成"),
    agentInk = (name) => AGENT_INK[name]?.[darkMode ? 1 : 0] || (darkMode ? "#adbccc" : "#607488"),
    cat = { work: "工作", distraction: "疑似干扰", other: "其他" },
    ink = darkMode ? "#d8e6f7" : "#17334a",
    gray = darkMode ? "#aec3da" : "#607888",
    blue = darkMode ? "#62bffa" : "#1267b0",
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
    active = (t) => A.filter((a) => a.s <= t && t < a.e);
  const parallel = [];
  let parallelIndex = 0;
  A.forEach((a, i) => {
    a.id = i;
    if (!(a.e > a.s) || parallel.at(-1)?.time === a.s) return;
    const live = active(a.s);
    if (live.length < 2) return;
    // If all prior turns are still running, this is the same rising peak.
    if (parallel.at(-1)?.firstEnd > a.s) parallel.pop();
    parallel.push({
      time: a.s,
      count: live.length,
      firstEnd: mi(...live.map(turn => turn.e)),
      turn: live.find(turn => turn.child) || a,
    });
  });
  parallel.sort((a, b) => b.count - a.count || a.time - b.time);
  const init = () => ({
    l: begin,
    r: end,
    layout: previous?.view.layout || "goals",
    showAI: previous?.view.showAI ?? true,
    pin: null,
    pinApp: null,
    cat: null,
    app: null,
    cluster: null,
    ai: null,
    mark: O.length ? (O.at(-1)[0] + O.at(-1)[1]) / 2 : (A.at(-1)?.s ?? begin),
    scene: null,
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
    W,
    H,
    x0,
    x1,
    y0,
    y1,
    topY,
    tiny,
    activeT = T,
    aiRows = [],
    hitPeaks = [],
    drag = null,
    hot = null,
    pending = 0,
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
    return (
      z &&
      (!q.cat || z[4] === q.cat) &&
      (!q.app || applications.matches(z[2], q.app)) &&
      (!q.cluster || z[9] === q.cluster)
    );
  }
  function matching(q) {
    return q.cat || q.app || q.cluster ? T.filter((t) => relevant(toEvent.get(t) || at(t + 0.001), q)) : T;
  }
  // Measure intersections with foreground records, never the wall-clock
  // width of a band. An excursion or a sampling gap contributes no goal time.
  function concentration(left, right, filter, original = false) {
    const totals = new Map();
    let observed = 0,
      best = 0,
      leader = null,
      selected = 0,
      last = -Infinity;
    for (let i = ma(0, index(left)); i < O.length && O[i][0] < right; i++) {
      const z = O[i];
      const seconds = mi(right, z[1]) - ma(left, z[0]);
      if (seconds <= 0) continue;
      observed += seconds;
      last = z[1];
      if (filter && relevant(z, filter)) selected += seconds;
      const id = original ? z[11] : z[9];
      if (!id) continue;
      const sum = (totals.get(id) || 0) + seconds;
      totals.set(id, sum);
      if (sum > best) {
        leader = id;
        best = sum;
      }
    }
    const seconds = filter ? selected : best;
    return { leader, seconds, observed, last, share: observed ? (100 * seconds) / observed : null };
  }
  function focusAt(t, filter) {
    const m = concentration(t - 240, t, filter, true);
    return m.observed >= 120 && t - m.last <= 15 ? m.share : null;
  }
  const selection = () => (S.cat || S.app || S.cluster ? S : null);
  function reading(t) {
    if (!focused) return density(t, activeT) + " 次";
    const share = focusAt(t, selection());
    return share === null ? "采样不足" : percent(share);
  }
  const byGoal = () => S.layout === "goals";
  const overview = () => S.layout === "overview";
  const goalColor = (id) => palette.clusterMeta.get(id)?.style.solid || (darkMode ? "#97a9bd" : "#8696a9");
  const goalTitle = (id) => D.clusterNames.get(id) || "未归属";
  const applications = foregroundPalette(O, darkMode);
  const stage = $("stage"),
    lanes = $("row-hits"),
    appKey = $("app-key"),
    toggleAI = $("ai-overlay");
  const bars = new Map();
  const tracks = new Map();
  const assistants = assistantGroups(A);
  const parents = assistants.filter(a => a.children.size);
  const expandedWorkers = new Set(restoreView?.expandedWorkers);
  const foldWorkers = $("fold-workers");
  const counters = new Map();
  function expandRelevant(q) {
    const turn = A[q.ai];
    if (turn) expandedWorkers.add(turn.owner);
    if (q.cluster) {
      for (const a of A) if (a.child && a.goal === q.cluster) expandedWorkers.add(a.owner);
    }
  }
  function toggleWorkers(name) {
    const restore = name && lanes.querySelector(".assistant-toggle:focus");
    const group = name ? [name] : parents.map(a => a.name);
    const close = group.some(id => expandedWorkers.has(id));
    for (const id of group) {
      if (close) expandedWorkers.delete(id);
      else expandedWorkers.add(id);
    }
    const running = !!frame;
    redraw();
    if (running) startPlay();
    if (restore) {
      Array.from(lanes.querySelectorAll(".assistant-toggle"))
        .find(node => node.dataset.owner === name)?.focus({ preventScroll: true });
    }
  }
  foldWorkers.onclick = () => toggleWorkers();

  function updateWorkerCounts(turns) {
    for (const [owner, counter] of counters) {
      const active = turns.filter(a => a.child && a.owner === owner).length;
      const text = active ? active + " 执行中" : "";
      if (counter.textContent !== text) counter.textContent = text;
    }
  }
  // Use the same observed return for stepping, the trajectory and the detail panel.
  const returns = new Map();
  function returnPoint(a) {
    if (!a.goal || a.e == null || at(a.e)?.[9] === a.goal) return;
    if (!returns.has(a)) {
      let i = lb(st, a.e);
      while (i < O.length && O[i][9] !== a.goal) i++;
      returns.set(a, O[i]);
    }
    return returns.get(a);
  }
  let viewRows,
    grain,
    activeBar = null;
  const segmentTime = (z) => mi(S.r, z[1]) - ma(S.l, z[0]);
  const middleOf = (z) => (mi(S.r, z[1]) + ma(S.l, z[0])) / 2;
  const appColor = (app) => applications.color(app);
  const appLabel = (app) => applications.label(app);
  function appDot(app) {
    const dot = element("i", "app-dot");
    dot.style.backgroundColor = appColor(app);
    return dot;
  }
  function appAmounts(row) {
    return row.apps.map((a) => appLabel(a.id) + " " + trackTime(a.seconds)).join(" · ");
  }
  function appFilter(key) {
    if (S.app === key) key = null;
    fold("app-toolbar-toggle", true);
    isolate({ app: key, cat: null, cluster: null, ai: null, scene: null, pin: null, pinApp: null });
    for (const el of appKey.children) if (el.getAttribute("aria-pressed") === "true") el.focus({ preventScroll: true });
  }
  function renderKey() {
    const { appTotals } = viewRows;
    const total = appTotals.reduce((n, a) => n + a.seconds, 0);
    function entry(id, seconds) {
      const label = id ? appLabel(id) : "前台";
      const node = button(null, "app-filter", () => appFilter(id));
      if (id) node.append(appDot(id));
      node.append(label, element("b", "", trackSummary(seconds)));
      node.setAttribute("aria-pressed", String(S.app === id));
      node.title =
        (id ? label : "有效前台") +
        " · " +
        trackTime(seconds) +
        " · " +
        (id && id !== S.app ? "只看这些记录" : "显示全部应用");
      return node;
    }
    const items = appTotals.map((a) => entry(a.id, a.seconds));
    if (S.app && !appTotals.some((a) => a.id === S.app)) items.push(entry(S.app, 0));
    appKey.replaceChildren(entry(null, total), ...items);
    appKey.classList.toggle("filtered", !!S.app);
    toggleAI.setAttribute("aria-checked", String(S.showAI));
    toggleAI.disabled = !A.length;
    root.classList.toggle("without-ai", !S.showAI);
    const appToggle = $("app-toolbar-toggle");
    const appText = S.app ? "筛选 · " + appLabel(S.app) : S.showAI ? "应用与轨迹" : "应用 · AI 已隐藏";
    appToggle.querySelector("span").textContent = appText;
    appToggle.setAttribute("aria-label", appText);
    appToggle.classList.toggle("filtered", !!S.app || !S.showAI);
    $("app-toolbar").hidden = appToggle.getAttribute("aria-expanded") !== "true";
  }
  toggleAI.onclick = () => {
    change({ showAI: !S.showAI, ai: null, scene: null });
    toggleAI.focus({ preventScroll: true });
  };
  function rowButton(row) {
    const label = button(null, "label-hit", () => {
      pause();
      openCatalog("row", row);
    });
    label.dataset.lane = row.kind + ":" + (row.id ?? "more");
    label.setAttribute("aria-expanded", "false");
    label.setAttribute("aria-controls", "catalog-panel");
    const copy = element("span", "lane-copy");
    const heading = element("span", "lane-top");
    const title = element("span", "lane-name");
    if (!row.rest && (row.kind === "apps" || row.kind === "loose")) title.append(appDot(row.id));
    title.append(row.name);
    heading.append(title, element("b", "lane-time", row.seconds ? trackTime(row.seconds) : "仅 AI"));
    copy.append(heading);
    const meta = element("span", "lane-meta");
    if (row.kind === "goals" && row.apps?.length) {
      for (const app of row.apps.slice(0, 2)) {
        const note = element("span", "app-note");
        note.append(appDot(app.id), element("span", "app-name", appLabel(app.id)));
        if (row.apps.length > 1)
          note.append(element("span", "app-time", trackSummary(app.seconds).replace("小时", "时")));
        meta.append(note);
      }
      if (row.apps.length > 2) meta.append(element("span", "minor", "+" + (row.apps.length - 2)));
      if (row.apps.length === 1) meta.append(element("span", "minor", row.front.length + " 段"));
    } else if (row.kind === "apps" && !row.rest) {
      const known = row.front.reduce((n, z) => n + (z[9] ? segmentTime(z) : 0), 0);
      meta.textContent = known ? "已归入目标 " + trackTime(known) : "未归入目标";
    }
    if (meta.childNodes.length) copy.append(meta);
    if (row.kind === "goals" && row.id) label.style.setProperty("--goal-color", goalColor(row.id));
    const arrow = graphic("svg", { viewBox: "0 0 18 18", "aria-hidden": "true" });
    arrow.append(graphic("path", { d: "m7 4 5 5-5 5" }));
    label.append(arrow, copy);
    label.title = [
      row.name,
      trackTime(row.seconds),
      row.kind === "overview" ? row.apps.length + " 个应用" : row.apps && appAmounts(row),
      row.rounds.length ? row.rounds.length + " 个 AI 回合" : "",
      "查看明细",
    ]
      .filter(Boolean)
      .join(" · ");
    return label;
  }
  function foregroundColor(z) {
    if (S.layout === "apps") return appColor(z[2]);
    if (z[9]) return goalColor(z[9]);
    if (z[4] === "distraction") return darkMode ? "#fb8275" : "#da5544";
    return z[4] === "work" ? (darkMode ? "#87a8c8" : "#6587aa") : darkMode ? "#8d9aac" : "#94a2b4";
  }
  function spanPosition(node, start, finish) {
    const left = clip((start - S.l) / (S.r - S.l));
    const right = clip(((finish ?? start) - S.l) / (S.r - S.l));
    node.style.left = left * 100 + "%";
    node.style.width = (right - left) * 100 + "%";
  }
  function bar(track, item, start, finish, kind, color) {
    const node = element("i", "record-bar " + kind);
    spanPosition(node, start, finish);
    if (color) node.style.backgroundColor = color;
    if (item === A[S.ai]) node.classList.add("chosen");
    node.setAttribute("role", "button");
    node.tabIndex = track.childElementCount ? -1 : 0;
    bars.set(item, node);
    track.append(node);
    return node;
  }
  // Adjacent observations can share one caption. Keep each original bar for
  // hit testing, duration accounting and movement between layouts.
  function foregroundBars(track, row) {
    let run;
    const showName = overview() || S.layout === "apps" || row.rest;
    const flush = () => {
      if (!run) return;
      const width = mi(x1, X(run.end)) - ma(x0, X(run.start));
      if (width < 30) return;
      font(overview() ? 11 : 10.5, 600);
      if (width < 64 && g.measureText(run.name).width + 8 > width) return;
      const caption = element("span", "bar-caption", run.name);
      spanPosition(caption, run.start, run.end);
      const rgb = parseInt(run.color.slice(1), 16);
      const lightness = (rgb >> 16) * 0.299 + ((rgb >> 8) & 255) * 0.587 + (rgb & 255) * 0.114;
      caption.style.color = lightness > 150 ? "#121d36" : "white";
      track.append(caption);
    };
    for (const z of row.front) {
      const color = foregroundColor(z);
      const match = relevant(z);
      const mark = bar(track, z, z[0], z[1], "foreground" + (match ? "" : " dimmed"), color);
      mark.setAttribute("aria-label", [z[2], z[9] ? goalTitle(z[9]) : looseNames[z[4]], range(z[0], z[1], true)].join("，"));
      if (z[4] === "distraction" && S.layout === "apps") mark.classList.add("interruption");
      const name =
        showName && z[9]
          ? goalTitle(z[9])
          : row.kind === "loose" || S.layout === "apps"
            ? looseNames[z[4]]
            : appLabel(z[2]);
      if (run && match && run.name === name && run.goal === z[9] && run.color === color && z[0] - run.end < 0.001) {
        run.end = z[1];
        mark.classList.add("joined");
        run.last.classList.add("continued");
        run.last = mark;
      } else {
        flush();
        run = match ? { start: z[0], end: z[1], name, color, goal: z[9], last: mark } : null;
      }
    }
    flush();
  }
  function trackFor(row) {
    const track = element("div", "track-band");
    track.setAttribute("role", "group");
    if (row.name) track.setAttribute("aria-label", row.name);
    tracks.set(track, row);
    if (row.front.length) foregroundBars(track, row);
    return track;
  }
  // Keep the full assistant name in the lane and accessible label. Shorten
  // only the text inside a bar, leaving room for both endpoint markers.
  function assistantCaption(turn, width) {
    const name = turn.app;
    const available = width - 24;
    if (available < 14) return "";
    const compact = name.replace(/\s+(?:Code|CLI|Desktop)$/i, "");
    const initials = Array.from(compact);
    const labels = [name, compact, initials.slice(0, 3).join("") + "…", initials.slice(0, 1).join("") + "…"];
    return labels.find(label => g.measureText(label).width <= available) || "";
  }
  function renderAssistants(fragment) {
    counters.clear();
    foldWorkers.hidden = !parents.length || !S.showAI;
    if (!S.showAI) return;
    const open = parents.some(g => expandedWorkers.has(g.name));
    const action = open ? "收起所有子代理" : "展开所有子代理";
    foldWorkers.replaceChildren(icon(open ? "fold" : "unfold"), element("span", "", open ? "收起子代理" : "展开子代理"));
    foldWorkers.title = action;
    foldWorkers.setAttribute("aria-label", action);
    foldWorkers.setAttribute("aria-expanded", String(open));

    font(11, 600);
    const visible = new Set(aiRows);
    const available = aiRows.filter(a => !a.child);
    function add(group, turns, worker, last = false) {
      const owner = group.name;
      const label = worker || owner;
      const rail = element("div", "track-row agent-rail " + (worker ? "child-rail" : "main-rail"));
      if (last) rail.classList.add("last-child-rail");
      const toggle = !worker && group.children.size;
      const tag = toggle ? button("", "execution-title assistant-toggle", () => toggleWorkers(owner)) : element("div", "execution-title");
      tag.dataset.owner = owner;
      tag.style.color = agentInk(worker ? turns[0].app : owner);
      if (!worker) tag.append(assistantIcon(owner));
      const name = element("span", "assistant-name", label);
      name.title = label;
      tag.append(name);
      if (toggle) {
        const hidden = !expandedWorkers.has(owner);
        const n = aiRows.filter(a => a.child && a.owner === owner).length;
        tag.setAttribute("aria-expanded", String(!hidden));
        tag.title = (hidden ? "展开" : "收起") + owner + " 的子代理 · 当前时段 " + n + " 轮";
        if (hidden) {
          const counter = element("span", "worker-active");
          tag.append(element("span", "worker-total", "+" + n), counter);
          counters.set(owner, counter);
        }
        tag.append(icon(hidden ? "unfold" : "fold"));
      }
      // Never move a turn to a different assistant. Only overlapping turns
      // inside this row need separate slots.
      const ends = [];
      for (const a of turns) {
        const free = ends.findIndex(t => t <= a.s);
        a.row = free < 0 ? ends.length : free;
        ends[a.row] = a.e ?? a.s + 20;
      }
      const pitch = clip(108 / ma(1, ends.length), 10, 16);
      const height = ma(worker ? 28 : 38, ends.length * pitch + 10);
      const offset = (height - ends.length * pitch) / 2;
      const row = { kind: "execution", front: [], rounds: turns, pitch, offset };
      const track = trackFor(row);
      track.style.height = height + "px";
      track.setAttribute("aria-label", worker ? owner + " 委派的 " + label : label);
      for (const a of turns) {
        const kind = a.child ? "worker" : "primary";
        const el = bar(track, a, a.s, a.e, kind + " execution" + (a.e == null ? " unknown-end" : ""));
        el.style.setProperty("--turn-ink", agentInk(a.app));
        el.style.top = offset + (a.row + 0.5) * pitch + "px";
        el.setAttribute("aria-label", [roundLabel(a), tm(a.s, true), a.e ? tm(a.e, true) + " " + roundEnd(a) : "结束未知"].join("，"));
        if (a.s < S.l || a.continued) el.classList.add("started-earlier");
        if (a.e > S.r) el.classList.add("ends-later");
        if (a.status === "blocked_waiting" && a.e != null && a.e <= S.r) el.classList.add("blocked");
        const width = mi(x1, X(a.e ?? a.s)) - ma(x0, X(a.s));
        const caption = pitch >= 14 ? assistantCaption(a, width) : "";
        if (caption) el.append(element("span", "execution-caption", caption));
      }
      rail.append(tag, track);
      fragment.append(rail);
    }
    for (const group of assistants) {
      add(group, available.filter(a => a.owner === group.name));
      if (!expandedWorkers.has(group.name)) continue;
      const rows = [...group.children].map(([name, turns]) => [name, turns.filter(a => visible.has(a))])
        .filter(([, turns]) => turns.length);
      rows.forEach(([label, turns], i) => add(group, turns, label, i === rows.length - 1));
    }
  }

  // Use the rendered bar coordinates. Overlap slots, a catalog expanded inside
  // the timeline, and stacked labels all change the vertical positions.
  function drawLinks() {
    const old = lanes.querySelector(".turn-links");
    if (!S.showAI || !lanes.clientWidth || !lanes.clientHeight) {
      old?.remove();
      return;
    }
    const rect = lanes.getBoundingClientRect();
    const svg = graphic("svg", {
      class: "turn-links", width: rect.width, height: rect.height, "aria-hidden": "true",
    });
    const positions = new Map();
    function pointOf(turn) {
      if (!positions.has(turn)) {
        const box = bars.get(turn)?.getBoundingClientRect();
        if (!box) return null;
        positions.set(turn, { x: box.left - rect.left, y: box.top + box.height / 2 - rect.top });
      }
      return positions.get(turn);
    }
    const path = (d, color, type) => svg.append(graphic("path", { d, stroke: color, class: type }));
    for (const a of aiRows) {
      const p = pointOf(a);
      if (!p) continue;
      const parent = A[a.parent];
      if (a.child) {
        if (!parent || a.s < S.l || a.continued) continue;
        const from = pointOf(parent);
        if (!from) continue;
        // Start on the parent interval near delegation, not on the preceding worker.
        const x = ma(from.x, mi(p.x - 7, X(parent.e ?? parent.s)));
        const y = from.y;
        const bend = mi(4, ma(0, p.x - x), Math.abs(p.y - y) / 2);
        const dy = Math.sign(p.y - y) * bend;
        path(`M${x} ${y}V${p.y - dy}q0 ${dy} ${bend} ${dy}H${p.x}`, agentInk(a.app), "delegation");
        continue;
      }
      if (!S.cluster || a.goal !== S.cluster || a.single) continue;
      const color = goalColor(a.goal);
      const start = at(a.s);
      const submit = !a.continued && a.s >= S.l && start?.[9] === a.goal && bars.get(start);
      if (submit) {
        const y = submit.getBoundingClientRect().bottom - rect.top;
        path(`M${p.x} ${y}V${p.y}`, color, "submission");
        svg.append(graphic("circle", { cx: p.x, cy: y, r: 3, fill: color, class: "submit-point" }));
      }
      if (a.e == null || a.e < S.l || a.e >= S.r || a.status === "blocked_waiting") continue;
      const back = returnPoint(a);
      if (!back || back[0] >= S.r || !bars.has(back)) continue;
      const endX = X(a.e), backX = X(back[0]), backY = bars.get(back).getBoundingClientRect().bottom - rect.top;
      path(`M${endX} ${p.y}Q${backX} ${p.y} ${backX} ${p.y - 14}V${backY + 4}`, color, "resume");
      svg.append(graphic("path", { d: `M${backX} ${backY}l-4 6h8Z`, fill: color, class: "return-arrow" }));
    }
    if (old) old.replaceWith(svg);
    else lanes.append(svg);
  }
  const linkObserver = new ResizeObserver(drawLinks);
  linkObserver.observe(lanes);
  controller.signal.addEventListener("abort", () => linkObserver.disconnect(), { once: true });

  function renderTracks() {
    const was = catalogMode && catalogState();
    const focusedLane = document.activeElement?.dataset.lane;
    if (was) closeCatalog();
    bars.clear();
    tracks.clear();
    activeBar = null;
    const fragment = document.createDocumentFragment();
    function add(row) {
      const selectedTurn = S.showAI && row.rounds.includes(A[S.ai]);
      const lane = element("div", "track-row");
      lane.classList.toggle("compact", !!row.rest || row.kind === "loose");
      if (row.kind === "goals" && row.id) lane.classList.add("named-goal");
      lane.classList.toggle("merged", !!row.rest);
      lane.classList.toggle(
        "selected",
        !!(row.id && row.id === S.cluster) || selectedTurn,
      );
      lane.append(rowButton(row), trackFor(row));
      fragment.append(lane);
    }
    for (const block of viewRows.blocks) {
      if (block.kind === "overview" && block.shown.length) {
        add(block.shown[0]);
        continue;
      }
      const header = element("div", "track-heading");
      const label = element("div", "track-heading-label");
      const units = block.kind === "goals" ? " 项" : block.kind === "apps" ? " 个" : " 个应用";
      label.append(element("h3", "", block.name));
      if (block.kind !== "overview") label.append(element("small", "", block.entries.length + units));
      label.append(element("b", "", trackTime(block.seconds)));
      header.append(label);
      if (block.categories?.length) {
        const categories = element("div", "track-categories");
        for (const { id, seconds } of block.categories) {
          const node = button(looseNames[id] + " " + trackSummary(seconds), "", () => {
            isolate({ cat: S.cat === id ? null : id, cluster: null, app: null, ai: null });
          });
          node.setAttribute("aria-pressed", String(S.cat === id));
          categories.append(node);
        }
        header.append(categories);
      } else if (block === viewRows.blocks[0]) {
        header.append(element("span", "track-instruction", "点时间片追踪 · 拖选放大 · Esc 返回"));
      }
      fragment.append(header);
      for (const row of block.shown) add(row);
      if (!block.shown.length)
        fragment.append(
          element(
            "p",
            "lane-empty",
            block.kind === "loose"
              ? "此时段没有未归入目标的记录"
              : block.kind === "goals"
                ? "此时段没有已归入目标的前台记录"
                : "此时段没有前台记录",
          ),
        );
    }
    renderAssistants(fragment);
    lanes.replaceChildren(fragment);
    if (was) restoreCatalog(was);
    drawLinks();
    if (focusedLane)
      Array.from(lanes.querySelectorAll(".label-hit"))
        .find((el) => el.dataset.lane === focusedLane)
        ?.focus({ preventScroll: true });
  }
  function syncRows() {
    $("organize").hidden = !byGoal() || empty;
    if (empty) {
      foldWorkers.hidden = true;
      lanes.replaceChildren();
      appKey.replaceChildren();
      fold("app-toolbar-toggle", false);
      const toggle = $("app-toolbar-toggle");
      toggle.classList.remove("filtered");
      toggle.querySelector("span").textContent = "应用与轨迹";
      toggle.setAttribute("aria-label", "应用与轨迹");
      return;
    }
    renderKey();
    renderTracks();
    $("catalog-toggle").disabled = !viewRows.catalog.length;
    $("more-count").textContent = "全部目标 · " + viewRows.catalog.length;
    $("unowned-toggle").hidden = !viewRows.unowned.length;
    $("unowned-toggle").textContent = "未归属 AI " + viewRows.unowned.length + " 轮";
  }
  function markTrack(z) {
    const next = bars.get(z);
    if (activeBar !== next) {
      activeBar?.classList.remove("marked");
      next?.classList.add("marked");
      activeBar = next;
    }
  }
  function selectRound(a, t = a.s) {
    const span = S.r - S.l;
    const left = t < S.l || t >= S.r ? clip(t - span / 2, begin, end - span) : S.l;
    change({ ai: a.id, l: left, r: left + span, mark: t, cat: null, app: null });
  }
  function selectForeground(z, t) {
    if (z?.[9]) {
      change({ mark: t, cluster: z[9], app: null, cat: null, ai: null, scene: null });
    } else if (S.ai != null || S.scene || (z && S.cluster)) {
      change({ mark: t, ai: null, scene: null, cluster: z ? null : S.cluster });
    } else seekTo(t);
  }

  function showFamily(a) {
    const panel = $("family");
    panel.hidden = !a || !S.showAI || (!byGoal() && !a.child);
    if (panel.hidden) return;
    const source = a.child ? A[a.parent] : a;
    const children = source ? A.filter((other) => other.parent === source.id) : [];
    const related = A.filter((other) => other.goal === a.goal);
    const rank = related.indexOf(a);
    const host = $("relative");
    host.replaceChildren();
    panel.style.setProperty("--goal-color", goalColor(a.goal));
    $("owner").textContent = goalTitle(a.goal);
    $("owner").title = [roundLabel(a), D.tasks[a.t]?.project].filter(Boolean).join(" · ");
    function dispatchTag(turn, label) {
      const text = turn ? label + " " + turn.app + "  " + tm(turn.s, true) : "发起回合未记录";
      const node = button(text, "trace", () => selectRound(turn));
      node.disabled = !turn;
      node.setAttribute("aria-pressed", String(turn === a));
      node.title = turn
        ? [
            roundTitle(turn),
            tm(turn.s, true) + " – " + (turn.e ? tm(turn.e, true) + " " + roundEnd(turn) : "结束未知"),
            roundDetails(turn),
          ]
            .filter(Boolean)
            .join("\n")
        : text;
      host.append(node);
    }
    dispatchTag(source, source?.child ? "上级代理" : a.goal || children.length ? "主代理" : "AI");
    if (a.child || children.length) {
      host.append(element("span", "forkArrow", "↳"));
      dispatchTag(a.child ? a : children[0], "子代理");
      if (children.length > 1) {
        const next = children[(children.indexOf(a) + 1) % children.length];
        const cycle = button("切换子回合（" + children.length + "）", "siblings", () => selectRound(next));
        cycle.title = "查看同一个发起回合委派的其他子代理";
        host.append(cycle);
      }
    }
    $("turnnum").textContent = rank + 1 + " / " + related.length;
    $("turnnum").title = a.goal ? "这个目标的全天回合" : "全天未归属的回合";
    $("older").disabled = rank === 0;
    $("newer").disabled = rank === related.length - 1;
    $("older").onclick = () => selectRound(related[rank - 1]);
    $("newer").onclick = () => selectRound(related[rank + 1]);

    const facts = $("facts");
    facts.replaceChildren();
    if (a.child) {
      const from = source ? "由 " + source.app + "「" + roundTitle(source) + "」委派" : "未记录上级回合";
      facts.append(element("span", "delegated-by", from));
    }
    if (a.e == null) {
      facts.append("只记录到开始时间，未计入并行时长。");
      return;
    }
    facts.append((a.child ? "子代理" : "本轮") + "历时 " + dur(a.e - a.s));
    if (!a.goal) {
      facts.append("，没有可靠的任务归属。");
      return;
    }
    // Intersect the round with measured foreground operations. Parallel
    // agents must never add extra human time, including on brief returns.
    const inside = concentration(a.s, a.e, { cluster: a.goal }).seconds;
    const after = at(a.e);
    const back = returnPoint(a);
    function point(text, t) {
      const node = button(text, "visit", () => selectRound(a, t));
      node.title = tm(t, true);
      facts.append(node);
    }
    facts.append("，本目标在前台 " + dur(inside) + "。");
    point(tm(a.e, true) + " " + roundEnd(a), a.e);
    if (after?.[9] === a.goal) facts.append("时仍在本目标。");
    else if (back) {
      facts.append("，");
      point((back[0] - a.e < 1 ? "不到 1 秒" : dur(back[0] - a.e)) + "后切回", back[0]);
    } else facts.append("后未记录到切回。");
  }

  function syncViews() {
    root.dataset.view = S.layout;
    root.querySelectorAll("button[data-view]").forEach((el) => {
      el.setAttribute("aria-pressed", String(el.dataset.view === S.layout));
    });
    $("goal-key").hidden = empty || byGoal() || !palette.topClusters.length;
    const count = aiRows.filter((a) => a.child).length;
    $("childCount").textContent = count ? "含 " + count + " 个子代理回合" : "";
    $("cycle").hidden = !byGoal() || empty;
    syncRows();
    showFamily(A[S.ai]);
  }
  root.querySelectorAll("button[data-view]").forEach((el) => {
    el.onclick = () => {
      const view = el.dataset.view;
      if (view !== S.layout) {
        change({ layout: view, cat: null, cluster: null });
      }
    };
  });
  $("cycle").onclick = () => {
    const list = active(S.mark);
    if (list.length) selectRound(list[(list.indexOf(A[S.ai]) + 1) % list.length], S.mark);
  };
  const workers = A.filter((a) => a.child);
  $("delegated").hidden = !workers.length;
  $("delegated").onclick = () => {
    if (!workers.length) return;
    const picked = workers.indexOf(A[S.ai]);
    const a = picked < 0 ? workers.find((w) => w.s >= S.mark) || workers[0] : workers[(picked + 1) % workers.length];
    const span = mi(900, end - begin);
    const left = clip(a.s - span / 3, begin, end - span);
    change({ layout: "goals", l: left, r: left + span, mark: a.s, ai: a.id, cluster: null, cat: null, app: null });
  };

  let lastTap = null;
  // An earlier run can arrive on refresh, changing every subsequent array index.
  const allCues = A.map((a) => ({ id: "turn:" + a.key, turn: a, time: a.s }));
  const lagKeys = new Map();
  const ends = day.timeline.agent_pins || [];
  const lagCues = (day.lag_episodes || []).map((lag) => {
    const pins = ends.filter((p) => p.agent === lag.agent && p.event === lag.event && p.time_label === lag.time_label);
    const pin = pins.length === 1 ? pins[0] : null;
    const parts = lag.time_label.split(":").map(Number);
    const time = pin ? pin.timestamp - epoch : parts[0] * 3600 + parts[1] * 60 + parts[2];
    const matches = !pin
      ? []
      : A.filter(
          (a) =>
            a.e != null &&
            Math.abs(a.e - time) < 0.05 &&
            (a.source === lag.agent || a.app === lag.agent) &&
            (a.status === "blocked_waiting") === (lag.event === "PermissionRequest"),
        );
    const turn = matches.length === 1 ? matches[0] : null;
    const next = day.task_book?.ops?.find((o) => o.work && o.start > epoch + time);
    const returned = next && Math.abs(next.start - epoch - time - lag.lag_seconds) < 0.12 ? next.start - epoch : null;
    const key = JSON.stringify([lag.agent, lag.event, time, lag.foreground_app]);
    const ordinal = lagKeys.get(key) || 0;
    lagKeys.set(key, ordinal + 1);
    return { id: "return:" + key + ordinal, turn, time, lag, returned, front: displayApp(appName(lag.foreground_app)) };
  });
  const cues = new Map([...allCues, ...lagCues].map((row) => [row.id, row]));
  const sets = { all: allCues, lag: lagCues, child: allCues.filter((o) => o.turn.child) };
  const lagByTurn = new Map(lagCues.filter((o) => o.turn).map((o) => [o.turn.key, o]));
  // Seek on the day's event times, independent of the current zoom. Multiple
  // records at exactly the same time must never trap the step buttons.
  let stepTimes = [], stepView;
  const stepRounds = new Map();
  function buildSteps() {
    if (stepView && stepView.cluster === S.cluster && stepView.app === S.app &&
        stepView.cat === S.cat && stepView.showAI === S.showAI) return;
    stepView = S;
    const times = new Set();
    stepRounds.clear();
    let lastStage;
    for (const z of O) {
      if (!relevant(z) || (z[7] && z[7] === lastStage)) continue;
      times.add(z[0]);
      lastStage = z[7];
    }
    function add(t, a) {
      if (t == null || t < begin || t > end) return;
      if (S.cluster && a?.goal !== S.cluster) return;
      if ((S.app || S.cat) && !relevant(at(t))) return;
      const time = mi(t, end - 0.001);
      times.add(time);
      if (a && !stepRounds.has(time)) stepRounds.set(time, a);
    }
    if (S.showAI) {
      for (const a of A) {
        if (!a.continued) add(a.s, a);
        add(a.e, a);
        add(returnPoint(a)?.[0], a);
      }
      for (const cue of lagCues) {
        add(cue.time, cue.turn);
        // A return to a work app can belong to a different goal.
        if (!S.cluster || (cue.returned != null && at(cue.returned)?.[9] === S.cluster)) add(cue.returned, cue.turn);
      }
    }
    stepTimes = [...times].sort((a, b) => a - b);
  }
  const cueRows = new Map();
  function setCues(kind) {
    cueKind = kind;
    cueRows.clear();
    const items = sets[kind];
    for (const tab of $("cue-tabs").children) {
      const k = tab.dataset.key;
      tab.setAttribute("aria-pressed", String(k === kind));
      tab.title = sets[k].length + " 条";
      tab.onclick = () => setCues(k);
    }
    const summary =
      kind === "lag"
        ? "回到工作应用的间隔"
        : kind === "all"
          ? "按提交时间排列，含子代理"
          : "按提交时间排列，显示发起目标";
    $("cue-summary").textContent = items.length + " 条 · " + summary;
    const queue = $("queue");
    queue.replaceChildren(
      ...items.map((item) => {
        const a = item.turn;
        const row = button(null, "cue", () => runEvent(item, false));
        row.dataset.cue = item.id;
        cueRows.set(item.id, row);
        const main = element("span", "cue-main"),
          detail = element("span", "cue-sub");
        const isLag = !!item.lag;
        const durText = isLag
          ? duration(item.lag.lag_seconds)
          : a.single
            ? "仅事件"
            : a.e == null
              ? "结束未知"
              : dur(a.e - a.s);
        const task = a?.goal ? goalTitle(a.goal) : a ? "未归属的 AI" : "";
        const name = isLag ? item.front : a?.single ? a.app : task;
        const who = a ? (a.child ? "子代理 · " : "") + a.app : item.lag.agent;
        main.append(element("strong", "", name), element("span", "", durText));
        const meta = isLag ? who + " · " + (item.lag.event === "PermissionRequest" ? "请求授权" : "结束") : who;
        detail.append(element("time", "", tm(item.time, true)), element("span", "", meta));
        row.style.setProperty("--pip", a ? agentInk(a.app) : gray);
        row.append(main, detail);
        row.title = [tm(item.time, true), meta, name, isLag ? task : "", durText].filter(Boolean).join(" · ");
        return row;
      }),
    );
    queue.scrollTop = 0;
    if (!items.length) queue.append(element("p", "empty", "当天没有此类事件"));
    syncCue();
    const cur = queue.querySelector("[aria-pressed=true]");
    if (cur) queue.scrollTop = cur.offsetTop - queue.clientHeight * 0.4;
  }
  function syncCue() {
    const active = cues.get(S.scene);
    const match = active?.turn || A[S.ai];
    const key =
      active && cueRows.has(active.id)
        ? active.id
        : !match
          ? null
          : cueKind === "lag"
            ? lagByTurn.get(match.key)?.id
            : allCues[match.id]?.id;
    for (const [id, node] of cueRows) node.setAttribute("aria-pressed", String(id === key));
  }
  function spanOf(cue) {
    const a = cue.turn,
      lag = cue.lag ? cue : a ? lagByTurn.get(a.key) : null;
    const first = cue.lag ? cue.time : a.s;
    const closing = lag?.returned ?? a?.e ?? cue.time;
    const right = Math.max(closing, first);
    return { first, closing: right, lag };
  }
  function runEvent(cue, play, savePosition = true) {
    if (!cue || empty) return;
    const a = cue.turn,
      { first, closing } = spanOf(cue);
    const pad = clip(0.12 * (closing - first), 8, 90);
    const d = mi(end - begin, ma(40, closing - first + pad * 2));
    const left = clip((first + closing - d) / 2, begin, end - d);
    const v = {
      scene: cue.id,
      l: left,
      r: left + d,
      mark: first,
      ai: a?.id ?? null,
      cat: null,
      app: null,
      cluster: null,
    };
    if (a?.child) v.layout = "goals";
    if (!a) v.layout = "overview";
    change(v, savePosition && S.scene !== cue.id);
    if (play) startPlay();
    if (stage.getBoundingClientRect().bottom > window.innerHeight + 48 || stage.getBoundingClientRect().top < 0)
      stage.scrollIntoView({ block: "nearest", behavior: reduce.matches ? "instant" : "smooth" });
  }
  function updateStory(t) {
    const cue = cues.get(S.scene);
    if (!cue) return;
    const a = cue.turn,
      lag = cue.lag ? cue : lagByTurn.get(a?.key);
    const events = [];
    if (!cue.lag && a) {
      const label = a.single
        ? a.status === "thinking_start"
          ? "提交"
          : roundEnd(a)
        : a.continued
          ? "跨日延续"
          : roundStart(a);
      events.push([a.s, label]);
    }
    const stop = cue.lag ? cue.time : a?.e;
    if (stop != null)
      events.push([stop, lag?.lag.event === "PermissionRequest" ? "请求授权" : a ? roundEnd(a) : "结束"]);
    if (lag?.returned != null) events.push([lag.returned, "回到工作应用"]);
    const current = events.findLastIndex((v) => t >= v[0] - 0.0001);
    const source = a ? (a.child ? "子代理 · " : "") + a.app : cue.lag.agent;
    const host = $("story-label");
    const id = cue.id + "/" + current;
    if (host.dataset.state === id) return;
    host.dataset.state = id;
    host.replaceChildren(element("strong", "", source));
    for (const [i, [x, name]] of events.entries()) {
      if (i) host.append(element("span", "arrow", "→"));
      const step = button(name + " " + tm(x, true), "story-step", () => seekTo(x));
      step.setAttribute("aria-current", String(i === current));
      host.append(step);
    }
    if (lag && lag.returned == null) host.append(element("span", "", "返回间隔 " + dur(lag.lag.lag_seconds)));
    if (stop == null) host.append(element("span", "", a?.single ? "仅记录触发时刻" : "未记录结束"));
    else if (!lag && a?.e != null) {
      const right = at(a.e);
      if (right?.[9] && right[9] === a.goal) host.append(element("span", "extra", "仍在本目标"));
      else if (right && right[4] === "work") host.append(element("span", "extra", "仍在工作应用"));
    }
  }
  function syncStudio() {
    const bar = $("scrub");
    bar.min = S.l;
    bar.max = S.r - 0.001;
    $("story").hidden = !S.scene;
    if (S.scene) updateStory(S.mark);
    syncCue();
    const tr = $("trail");
    tr.replaceChildren();
    $("earlier").hidden = $("later").hidden = S.l === begin && S.r === end;
    $("earlier").disabled = S.l <= begin;
    $("later").disabled = S.r >= end;
    if (history.length) {
      const last = button("↶ 返回", "undo", () => back());
      last.title = "返回上一步（Esc）";
      last.setAttribute("aria-label", "返回上一步");
      tr.append(last);
    }
    $("range").hidden = false;
    $("replay-event").onclick = () => runEvent(cues.get(S.scene), true);
    $("leave-event").onclick = () => {
      const i = history.findLastIndex((q) => !q.scene);
      if (i < 0) restore();
      else back(i);
    };
  }
  $("catalog-items").replaceChildren();
  $("cue-tabs").querySelector('[data-key="all"]').textContent = day.task_book ? "全部回合" : "全部事件";
  $("story-label").replaceChildren();
  delete $("story-label").dataset.state;
  setCues(cueKind);
  $("cue-open").disabled = !cues.size || empty;
  if ($("cue-open").disabled) {
    $("drawer").hidden = true;
    $("cue-open").setAttribute("aria-expanded", "false");
  }

  const catalogPanel = $("catalog-panel"),
    fieldSearch = $("find-goal"),
    catalogList = $("catalog-items");
  let catalogMode = null,
    currentBranch = null,
    restoreControl = null,
    tab = "front",
    detailApp = null,
    sessionId = null;
  function catalogState() {
    if (!catalogMode) return null;
    return {
      mode: catalogMode,
      kind: currentBranch?.kind,
      id: currentBranch?.id,
      query: fieldSearch.value,
      tab,
      detailApp,
      sessionId,
      scroll: catalogList.scrollTop,
    };
  }
  function closeCatalog(focus = false) {
    const control = restoreControl;
    control?.setAttribute("aria-expanded", "false");
    catalogMode = null;
    catalogPanel.hidden = true;
    if (catalogPanel.parentElement === lanes) $("organize").parentElement.after(catalogPanel);
    currentBranch = null;
    restoreControl = null;
    if (focus) control?.focus({ preventScroll: true });
  }
  function restoreCatalog(saved) {
    if (!saved) return;
    const branch =
      saved.mode === "row"
        ? Array.from(tracks.values()).find((row) => row.kind === saved.kind && row.id === saved.id)
        : null;
    if (saved.mode === "row" ? !branch : !byGoal()) return;
    openCatalog(saved.mode, branch, saved);
  }
  function openCatalog(mode, row = null, saved = null) {
    if (!saved && mode === catalogMode && row === currentBranch) {
      closeCatalog(true);
      return;
    }
    closeCatalog();
    catalogMode = mode;
    currentBranch = row;
    tab = saved?.tab || (row && !row.front.length ? "ai" : "front");
    sessionId = saved?.sessionId ?? null;
    detailApp = saved?.detailApp ?? null;
    if (row) {
      const track = Array.from(tracks).find(([, r]) => r === row)?.[0];
      restoreControl = track.previousElementSibling;
      track.parentElement.after(catalogPanel);
    } else restoreControl = $(mode === "all" ? "catalog-toggle" : "unowned-toggle");
    restoreControl.setAttribute("aria-expanded", "true");
    catalogPanel.hidden = false;
    fieldSearch.value = saved?.query || "";
    fieldSearch.hidden = !!row && !row.rest;
    populateCatalog();
    catalogList.scrollTop = saved?.scroll || 0;
    if (saved) return;
    if (!fieldSearch.hidden) fieldSearch.focus({ preventScroll: true });
    if (catalogPanel.getBoundingClientRect().bottom > window.innerHeight - 54)
      catalogPanel.scrollIntoView({ block: "nearest", behavior: reduce.matches ? "instant" : "smooth" });
  }
  $("catalog-close").onclick = () => closeCatalog(true);
  $("catalog-toggle").onclick = () => openCatalog("all");
  $("unowned-toggle").onclick = () => openCatalog("ai");
  fieldSearch.oninput = () => {
    populateCatalog();
    catalogList.scrollTop = 0;
  };
  fieldSearch.onkeydown = (e) => {
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      closeCatalog(true);
    }
    if (e.key === "Enter") catalogList.querySelector("button")?.click();
  };
  function pinRow(row) {
    const goal = row.kind === "goals";
    const time = row.front.length ? middleOf(row.front[0]) : ma(S.l, row.rounds[0].s);
    closeCatalog();
    change({
      [goal ? "pin" : "pinApp"]: row.id,
      ai: null,
      cluster: null,
      cat: null,
      scene: null,
      mark: time,
      showAI: S.showAI || !row.front.length,
    });
    const picked = viewRows.blocks.find((b) => b.kind === row.kind)?.shown.find((item) => item.id === row.id);
    if (picked) {
      openCatalog("row", picked);
      restoreControl?.focus({ preventScroll: true });
    }
  }
  function populateCatalog() {
    const row = currentBranch;
    const list = row?.rest || (catalogMode === "all" ? viewRows.catalog : null);
    const tabs = $("catalog-tabs"),
      filters = $("catalog-filters"),
      stats = $("catalog-stats"),
      focus = $("isolate-goal");
    tabs.replaceChildren();
    filters.replaceChildren();
    filters.classList.remove("source-list");
    const singleApp = row?.kind === "apps" || row?.kind === "loose";
    focus.hidden = !row || !!row.rest || !(singleApp || row.kind === "goals");
    if (singleApp) {
      focus.textContent = S.app === row.id ? "显示全部应用" : "仅看此应用";
      focus.onclick = () => appFilter(row.id);
    } else {
      focus.textContent = row && S.cluster === row.id ? "取消聚焦" : "聚焦此目标";
      focus.onclick = () => isolate({ cluster: S.cluster === row.id ? null : row.id, cat: null, app: null });
    }
    $("catalog-title").textContent = row?.name || (list ? "全部目标" : "未归属的 AI");
    stats.textContent = list ? "按选段内的前台用时排序" : row ? "" : "缺少可靠的目标证据";
    fieldSearch.placeholder = list ? "查找目标或应用" : "查找应用、代理或时间";
    fieldSearch.setAttribute("aria-label", fieldSearch.placeholder);
    const query = fieldSearch.value.trim().toLowerCase(),
      out = [];
    const result = (title, meta, value, color, action, weight = 0) => {
      if (query && !(title + " " + meta).toLowerCase().includes(query)) return;
      const node = button(null, "result-item", action);
      node.style.setProperty("--swatch", color);
      node.style.setProperty("--weight", weight * 100 + "%");
      node.append(element("strong", "", title), element("small", "", meta), element("span", "", value));
      node.title = [title, meta, value].join(" · ");
      out.push(node);
    };
    const option = (host, label, pressed, apply, color) => {
      const node = button(null, "", () => {
        const i = Array.from(host.children).indexOf(node);
        apply();
        populateCatalog();
        catalogList.scrollTop = 0;
        host.children[i]?.focus({ preventScroll: true });
      });
      node.setAttribute("aria-pressed", String(pressed));
      if (color) node.append(appDot(color));
      node.append(label);
      host.append(node);
      return node;
    };
    if (list) {
      const longest = ma(1, list[0]?.seconds || 0);
      for (const item of list) {
        const notes = item.kind === "goals" ? appAmounts(item) : item.front.length + " 段";
        const meta = [notes, item.rounds.length ? item.rounds.length + " 轮 AI" : ""].filter(Boolean).join(" · ");
        result(
          item.name,
          meta,
          item.seconds ? trackTime(item.seconds) : "仅 AI",
          item.kind === "goals" ? goalColor(item.id) : appColor(item.id),
          () => pinRow(item),
          item.seconds / longest,
        );
      }
    } else {
      const goal = row?.kind === "goals";
      const sessions = goal ? trackSessions(row, day.timeline.display_groups, S.l, S.r) : [];
      const parts = sessions.length > 1 || sessions[0]?.note || sessions[0]?.attached;
      const includeTurns = !row || S.showAI || !row.front.length;
      if (row?.front.length) {
        if (!includeTurns && tab === "ai") tab = "front";
        if (!parts && tab === "session") tab = "front";
        option(tabs, "前台 " + row.front.length + " 段", tab === "front", () => {
          tab = "front";
        });
        if (includeTurns && row.rounds.length) {
          const workers = row.rounds.filter((a) => a.child).length;
          option(
            tabs,
            "AI " + row.rounds.length + " 轮" + (workers ? " · 含子代理 " + workers + " 轮" : ""),
            tab === "ai",
            () => {
              tab = "ai";
            },
          );
        }
        if (parts)
          option(tabs, "来源 " + sessions.length, tab === "session", () => {
            tab = "session";
          });
      }
      let items;
      if (!row || tab === "ai") items = row?.rounds || viewRows.unowned;
      else if (tab === "session") {
        const current = sessions.find((part) => part.id === sessionId) || sessions[0];
        filters.classList.add("source-list");
        sessions.forEach((part, i) => {
          const label =
            part.name +
            (sessions.length > 1 ? " " + (i + 1) : "") +
            " · " +
            tm(part.first) +
            " · " +
            (part.seconds ? trackTime(part.seconds) : "仅 AI");
          const choice = option(filters, element("span", "source-label", label), part === current, () => {
            sessionId = part.id;
            seekTo(ma(S.l, part.first));
          });
          choice.title = [label, part.note].filter(Boolean).join(" · ");
          const strip = element("span", "source-strip");
          strip.setAttribute("aria-hidden", "true");
          strip.style.setProperty("--turn-ink", goalColor(row.id));
          for (const z of part.front) {
            const segment = element("i", "source-front");
            spanPosition(segment, z[0], z[1]);
            strip.append(segment);
          }
          if (includeTurns)
            for (const a of part.rounds) {
              const mark = element("i", a.child ? "source-child" : "source-agent");
              spanPosition(mark, a.s, a.e);
              strip.append(mark);
            }
          choice.append(strip);
        });
        stats.textContent = [
          current.note,
          current.attached ? "含同任务的其他前台记录 " + trackTime(current.attached) : "",
        ]
          .filter(Boolean)
          .join(" · ");
        items = [...current.front, ...(includeTurns ? current.rounds : [])].sort(
          (a, b) => (a.s ?? a[0]) - (b.s ?? b[0]),
        );
      } else {
        if (row.apps.length > 1) {
          option(filters, "全部应用", !detailApp, () => {
            detailApp = null;
          });
          for (const app of row.apps)
            option(
              filters,
              appLabel(app.id) + " " + trackTime(app.seconds),
              app.id === detailApp,
              () => {
                detailApp = app.id;
                seekTo(middleOf(app.front[0]));
              },
              app.id,
            );
        }
        items = row.apps.find((a) => a.id === detailApp)?.front || row.front;
      }
      for (const item of items) {
        if (Array.isArray(item)) {
          const time = range(ma(S.l, item[0]), mi(S.r, item[1]), true);
          const caption = goal
            ? item[5] === row.name
              ? ""
              : item[5]
            : item[9]
              ? goalTitle(item[9])
              : looseNames[item[4]];
          result(
            appLabel(item[2]),
            [time, caption].filter(Boolean).join(" · "),
            trackTime(segmentTime(item)),
            appColor(item[2]),
            () => {
              seekTo(middleOf(item));
              for (const el of catalogList.children) el.removeAttribute("aria-current");
              catalogList.children[items.indexOf(item)]?.setAttribute("aria-current", "true");
            },
          );
        } else {
          const source = (item.child ? "子代理 · " : "") + item.app;
          result(
            source,
            tm(item.s, true) + " · " + (item.source || item.app) + " · " + (item.e ? roundEnd(item) : "结束未知"),
            item.e ? trackTime(item.e - item.s) : "—",
            agentInk(item.app),
            () => {
              closeCatalog();
              runEvent(allCues[item.id], false);
            },
          );
        }
      }
    }
    catalogList.replaceChildren(...out);
    if (!out.length) catalogList.append(element("p", "empty", "未找到匹配的记录"));
  }
  const matched = A.filter((a) => a.goal).length;
  const assigned = workers.filter((a) => a.goal).length;
  $("coverage").textContent = !day.task_book
    ? "本日只有 AI 事件，无法判定完整回合的执行时长。"
    : "全天 " +
      A.length +
      " 个 AI 回合，" +
      matched +
      " 个已归属，" +
      (A.length - matched) +
      " 个未确认目标。其中子代理共 " +
      workers.length +
      " 个回合，" +
      assigned +
      " 个已归入发起目标。";

  function setup() {
    useUnit(S.r - S.l);
    buildSteps();
    aiRows = A.filter((a) => a.s < S.r && (a.e == null ? a.s >= S.l : a.e > S.l));
    activeT = matching(S);
    viewRows = trackRows(O, aiRows, S, D.clusterNames, applications);
  }
  function bounds() {
    W = C.clientWidth;
    tiny = W < 690;
    const stacked = W < 566;
    // Keep the switch in the same place across all three views. On a narrow
    // screen it shares the row heading so it doesn't add another toolbar row.
    const toggleHost = $(stacked ? "track-body" : "app-toolbar");
    if (toggleAI.parentElement !== toggleHost) {
      if (stacked) toggleHost.prepend(toggleAI);
      else toggleHost.append(toggleAI);
    }
    // All layouts use the same plot edges so switching keeps the time axis aligned.
    x0 = stacked ? 5 : tiny ? 162 : clip(Math.round(W * 0.15), 188, 204);
    x1 = W - (tiny ? 29 : 36);
    y0 = 27;
    y1 = y0 + (stacked ? 92 : tiny ? 104 : W < 970 ? 114 : 132);
    H = y1 + 34;
    const inset = C.getBoundingClientRect().left - C.closest("article").getBoundingClientRect().left;
    root.style.setProperty("--axis-left", inset + x0 + "px");
    root.style.setProperty("--axis-right", inset + W - x1 + "px");
    topY = y1 + (overview() ? 16 : 24);
    stage.classList.toggle("stacked", stacked);
    stage.style.setProperty("--label-width", x0 + "px");
    stage.style.setProperty("--track-end", W - x1 + "px");
    C.style.height = H + "px";
    const d = clip(devicePixelRatio, 1.5, 2.5);
    C.width = base.width = Math.ceil(W * d);
    C.height = base.height = Math.ceil(H * d);
    g.setTransform(C.width / W, 0, 0, C.height / H, 0, 0);
  }
  const y = (v) => y1 - ((y1 - y0) * v) / maxValue;
  function grid() {
    const size = tiny ? 53 : 65;
    const tick =
      [1, 2, 5, 10, 15, 30, 60, 120, 180, 300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600].find(
        (v) => (r - l) / v < (x1 - x0) / (v < 60 ? size + 17 : size),
      ) || 21600;
    const step = ((x1 - x0) * tick) / (r - l),
      first = Math.ceil(l / tick) * tick;
    lanes.style.setProperty("--tick-size", step + "px");
    lanes.style.setProperty("--tick-start", X(first) - x0 + "px");
    for (let t = first; t <= r; t += tick) {
      const xx = X(t);
      line(xx, y0 - 5, xx, y1, darkMode ? "#b6dcff1a" : "#253c6215");
      write(tm(t, tick < 60), clip(xx, 20, W - (tick < 60 ? 28 : 19)), topY, gray, tiny ? 10.5 : 11.5, "center");
    }
    for (let n = 0; n < maxValue + (focused ? 1 : 0); n += ticks) {
      const yy = y(n);
      g.setLineDash(n ? [2, 4] : []);
      line(x0, yy, x1, yy, n ? (darkMode ? "#93c4ef32" : "#56799735") : darkMode ? "#425972" : "#a8bece");
      g.setLineDash([]);
      if (!tiny || n === 0 || n === maxValue)
        write(focused ? n + "%" : n, x1 + (tiny ? 3 : 6), yy, gray, tiny ? 9.5 : 10.5);
    }
    if (!stage.classList.contains("stacked")) {
      const name = focused ? (selection() ? "前台占比" : "目标集中度") : goals ? "目标切换" : "窗口切换";
      const label = S.app ? appLabel(S.app) : S.cluster ? goalTitle(S.cluster) : cat[S.cat];
      write(name, 6, y0 + 24, ink, 14, "left", 640);
      write(focused ? "近 4 分钟" : "次 / " + shortName(), 6, y0 + 45, gray, 12);
      if (label) {
        let caption = label;
        font(12);
        while (caption.length > 1 && g.measureText(caption).width > x0 - 27) caption = caption.slice(0, -1);
        write(caption + (caption === label ? "" : "…"), 6, y0 + 66, gray, 12);
      }
    }
  }
  function drawForeground() {
    field(x0, y1 + 4, x1, y1 + 12);
    box(x0, y1 + 4, x1 - x0, 8, darkMode ? "#ffffff15" : "#142a500e", 2);
    for (let i = ma(0, index(l)); i < O.length && O[i][0] < r; i++) {
      const z = O[i];
      if (z[1] <= l) continue;
      const left = ma(x0, X(z[0]));
      g.globalAlpha = relevant(z) ? 1 : 0.15;
      g.fillStyle = appColor(z[2]);
      g.fillRect(left, y1 + 4, ma(1.2, mi(x1, X(z[1])) - left), 8);
    }
    g.restore();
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
    const step = (r - l) / mi(1900, ma(420, x1 - x0));
    hitPeaks = [];
    rawDots = [];
    field(x0, y0 - 3, x1, y1 + 1);
    const hues = darkMode
      ? ["#74dcf4", "#8faafd", "#bba3ff", "#fda3c6", "#ffc27c"]
      : ["#0686a6", "#386bdd", "#7354d8", "#c74487", "#cb641c"];
    const spectrum = gradient(
      X(begin),
      0,
      X(end),
      0,
      hues.map((v, i) => [i / 4, v]),
    );

    function draw(target, background) {
      const fill = gradient(
        0,
        y0,
        0,
        y1,
        background
          ? [
              [0, "#839bab38"],
              [1, "#839bab0a"],
            ]
          : warning
            ? [
                [0, "#eb634b99"],
                [1, "#eb634b12"],
              ]
            : [
                [0, darkMode ? "#28cdb580" : "#13ab9559"],
                [1, darkMode ? "#188eaa10" : "#108da008"],
              ],
      );
      let points = [];
      function flush() {
        if (points.length > 1) {
          const path = trace(points);
          const area = new Path2D(path);
          area.lineTo(points.at(-1)[0], y1);
          area.lineTo(points[0][0], y1);
          area.closePath();
          if (!background && !warning) {
            g.save();
            g.clip(area);
            g.globalAlpha = darkMode ? 0.125 : 0.1;
            g.fillStyle = spectrum;
            g.fillRect(x0, y0, x1 - x0, y1 - y0);
            const pitch = tiny ? 3 : 3.4;
            for (let h = y0; h < y1; h += pitch) {
              const f = (y1 - h) / (y1 - y0);
              g.globalAlpha = (darkMode ? 0.67 : 0.44) * f * f + 0.045;
              g.fillRect(x0, h, x1 - x0, 1.15);
            }
            g.restore();
          } else {
            g.fillStyle = fill;
            g.fill(area);
          }
          g.strokeStyle = background ? "#9094a582" : warning ? "#ef7658" : spectrum;
          g.lineWidth = background ? 1 : 1.65;
          if (!background && !warning && darkMode) {
            g.save();
            g.globalAlpha = 0.14;
            g.lineWidth = 5;
            g.stroke(path);
            g.restore();
          }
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
    if (!rawDots.some((pt) => pt[1] !== null)) {
      const cx = (x0 + x1) / 2,
        cy = (y0 + y1) / 2;
      box(cx - 62, cy - 12, 124, 24, darkMode ? "#171926" : "white", 5);
      write("这段时间采样不足", cx, cy, gray, 12, "center");
    }
    g.restore();
  }
  function wave() {
    if (focused) return focusWave();
    let raw = series(T),
      v = raw;
    field(x0, y0 - 5, x1, y1);
    if (selection()) {
      let p = trace(raw);
      fillTrace(p, darkMode ? "#516a8785" : "#d5e2ec85");
      g.strokeStyle = "#aec3d5";
      g.lineWidth = 1;
      g.stroke(p);
      v = raw.map(([x, n, t]) => [x, density(t, activeT), t]);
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
  function baseRender() {
    if (!W || empty) return;
    g.clearRect(0, 0, W, H);
    grid();
    wave();
    if (!overview()) drawForeground();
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
  const details = $("subtasks"),
    subtaskButton = $("subtasks-toggle");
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
    note.textContent = uncertain
      ? "Obsidian 的 README 缺少文件路径，另有 " + elapsed(uncertain) + " 未计入此目标。"
      : "";
    $("subtask-list").replaceChildren(
      ...[...parts.values()]
        .sort((a, b) => b.seconds - a.seconds)
        .map((part) => {
          const row = element("tr");
          const names = [...new Set(part.names.values())];
          const name = element("td", "", names.pop());
          if (names.length) {
            const aliases = element("small", "", "曾用名 · " + names.join("、"));
            aliases.title = aliases.textContent;
            name.append(aliases);
          }
          row.append(
            name,
            element("td", "", [...part.apps].join("、")),
            element("td", "", [...part.reasons].join("、")),
            element("td", "", elapsed(part.seconds)),
          );
          return row;
        }),
    );
  }
  subtaskButton.onclick = () => {
    expanded = !expanded;
    summary();
  };
  showSubtasks(null);
  function summary() {
    const focusLabel = S.cluster ? D.clusterNames.get(S.cluster) || "选定目标" : appLabel(S.app) || cat[S.cat];
    const times = focused ? T : activeT;
    $("switches").textContent = (lb(times, S.r) - lb(times, S.l)).toLocaleString("en-US");
    const unitLabel = $("switches").nextElementSibling;
    if (focused) {
      const stats = concentration(S.l, S.r, selection());
      const label = focusLabel || D.clusterNames.get(stats.leader) || "未识别目标";
      showSubtasks(S.app || S.cat || !stats.seconds ? null : S.cluster || stats.leader);
      $("scope-label").textContent = selection() ? "已选" : "主要目标";
      $("objective-name").textContent = label;
      $("objective-name").title = label;
      $("objective-share").textContent = percent(stats.share);
      $("objective-time").textContent = stats.observed
        ? (S.cat || S.app ? "停留 " : "投入 ") + elapsed(stats.seconds) + " · 有效前台 " + elapsed(stats.observed)
        : "无前台记录";
      $("objective-summary").title = (selection() ? "选中项" : "主要目标") + "占有效前台时间的比例";
      unitLabel.textContent = "次目标切换 · " + (lb(D.windowTimes, S.r) - lb(D.windowTimes, S.l)) + " 次窗口切换";
    } else {
      unitLabel.textContent = focusLabel ? "次切入 · " + focusLabel : goals ? "次目标切换" : "次窗口切换";
    }
    $("aiCount").textContent = aiRows.length;
    const visibleAgents = new Set(aiRows.map((a) => a.app));
    $("agent-key").replaceChildren(
      ...Array.from(visibleAgents, (name) => {
        const label = element("span"),
          mark = element("i");
        mark.style.backgroundColor = agentInk(name);
        label.append(mark, name);
        return label;
      }),
    );
    $("aiCount").nextElementSibling.textContent = day.task_book ? "个 AI 回合" : "个 AI 事件";
    $("range").textContent = range(S.l, S.r, S.r - S.l < 120);
    $("range").title = range(S.l, S.r, true);
    root.querySelectorAll("[data-size]").forEach((el) => {
      const v = Number(el.dataset.size);
      const daily = S.l === begin && S.r === end;
      const selected = daily ? v === 0 : Math.abs(S.r - S.l - v) < 0.01;
      el.classList.toggle("active", selected);
      el.setAttribute("aria-pressed", String(selected));
    });
    root.querySelectorAll("[data-cat]").forEach((el) => el.setAttribute("aria-pressed", el.dataset.cat === S.cat));
    $("goal-key")
      ?.querySelectorAll("button[data-cluster]")
      .forEach((el) => {
        el.setAttribute("aria-pressed", String(el.dataset.cluster === S.cluster));
      });
    syncViews();
    syncStudio();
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
    updateWorkerCounts(als);
    $("point-time").textContent = reading(t);
    $("density").textContent = "近 " + shortName() + (focused ? (selection() ? "占比" : "集中度") : "切换");
    const scrub = $("scrub");
    const progress = clip((t - l) / (r - l));
    scrub.value = String(mix(S.l, S.r, progress));
    scrub.setAttribute("aria-valuetext", tm(t, true));
    scrub.style.setProperty("--played", progress * 100 + "%");
    if (S.scene) updateStory(t);

    const info = $("task");
    info.textContent = z ? "" : "无前台采样";
    if (z) {
      const swatch = document.createElement("i");
      swatch.className = "status";
      swatch.style.background = appColor(z[2]);
      const topic = document.createElement("span");
      topic.textContent = z[9] ? goalTitle(z[9]) : z[5] || looseNames[z[4]];
      info.append(swatch, z[2], topic);
    }
    $("track-pick").disabled = !z?.[7];
    const objective = focused && z && (z[10] || day.timeline.goal_groups?.[z[3]]);
    $("record").textContent = z
      ? range(z[0], z[1], true) +
        "　" +
        dur(z[1] - z[0]) +
        (z[4] === "distraction" ? " · 疑似干扰" : objective && objective.name !== z[5] ? " · " + objective.name : "")
      : "用左右键查看相邻记录";
    if (byGoal()) {
      const known = new Set(als.map((turn) => turn.goal).filter(Boolean));
      const sub = als.filter((turn) => turn.child).length;
      const cycle = $("cycle");
      cycle.disabled = !als.length;
      cycle.textContent = als.length
        ? als.length + " 个回合" + (als.length > 1 ? "并行" : "执行中") + " · " + known.size + " 个已知目标"
        : "当前没有已配对的回合";
      $("agent").textContent = als.length
        ? als.length -
          sub +
          " 个主代理回合 · " +
          sub +
          " 个子代理回合" +
          (als.some((turn) => !turn.goal) ? " · 含未归属" : "")
        : "点选时间轴上的回合查看详情";
      if (z)
        $("record").textContent =
          range(z[0], z[1], true) + " · " + dur(z[1] - z[0]) + (!z[9] ? " · " + looseNames[z[4]] : "");
    } else {
      $("aiTitle").textContent = a ? roundLabel(a) : "没有已记录的执行回合";
      $("aiTitle").style.color = a ? agentInk(a.app) : "";
      if (!a) {
        $("agent").textContent = "空心标记表示未记录结束时间";
      } else if (selected && a.e) {
        $("aiTitle").textContent = roundLabel(a) + " · " + range(a.s, a.e, true);
        $("agent").textContent = [roundDetails(a), roundEnd(a), "回合内 " + aiFacts[a.id]].filter(Boolean).join(" · ");
      } else {
        const status = !a.e ? "未记录结束" : t < a.s ? roundStart(a) + "前" : t < a.e ? "执行中" : roundEnd(a);
        const times = tm(a.s, true) + " → " + (a.e ? tm(a.e, true) : "—");
        $("agent").textContent = [times + "　" + status, als.length > 1 ? als.length + " 个并行" : "", roundDetails(a)]
          .filter(Boolean)
          .join(" · ");
      }
    }
    $("prev").disabled = !stepTimes.length || S.mark <= stepTimes[0];
    $("next").disabled = !stepTimes.length || S.mark >= stepTimes.at(-1);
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
    const ai = S.showAI && (hot?.ai || A[S.ai]);
    const brush = $("track-selection");
    brush.hidden = true;
    if (ai?.e) {
      const a = clip(X(ai.s), x0, x1),
        b = clip(X(ai.e), x0, x1);
      box(a, y0 - 7, b - a, y1 - y0 + 8, agentInk(ai.app) + "16");
    }
    if (drag && Math.abs(drag.x - drag.at) > 4) {
      let a = mi(drag.x, drag.at),
        b = ma(drag.x, drag.at),
        edge = darkMode ? "#b6a3ff" : "#6754d0";
      brush.hidden = false;
      brush.style.left = a + "px";
      brush.style.width = b - a + "px";
      brush.style.top = H + "px";
      box(a, 23, b - a, H - 23, edge + "26");
      line(a, 22, a, H, edge);
      line(b, 22, b, H, edge);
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
      if (Math.abs(x - u) < 25 || (ai && Math.abs(u - X(ai.s)) < 36) || (ai && Math.abs(u - X(ai.e)) < 36)) continue;
      write(Math.round(v) + " 次", u, ma(y0 - 2, y(v) - 11), darkMode ? "#9dd5ff" : "#2b6090", 10.5, "center", 600);
    }
    let u = clip(x, x0, x1);
    line(u, 23, u, H, darkMode ? "#b4b7d099" : "#52607a99", 1);
    if (dotY !== null) {
      dot(u, dotY, 7.5, "#1666b729");
      dot(u, dotY, 4.6, "#fff");
      dot(u, dotY, 3.1, blue);
    }
    let label = tm(t, true) + "   " + reading(t),
      width = focused ? 134 : 118,
      pos = clip(u - width / 2, stage.classList.contains("stacked") ? 83 : 0, W - width);
    if (stage.classList.contains("stacked"))
      write(focused ? "近 4 分钟" : "次 / " + shortName(), x0, 11, gray, 11.5, "left", 550);
    box(pos, 0, width, 22, darkMode ? "#ebe7ff" : "#353250", 5);
    write(label, pos + width / 2, 11, darkMode ? "#201e35" : "#fff", 11.5, "center", 550);
    lanes.style.setProperty("--cursor", ((u - x0) / (x1 - x0)) * 100 + "%");
    if (S.app && !relevant(z)) z = null;
    markTrack(z);
    inspector(t, z);
  }
  let frame = 0;
  function playLabel(playing) {
    const b = $("play");
    b.title = playing ? "暂停回放" : "回放选中时段";
    b.setAttribute("aria-label", b.title);
    b.setAttribute("aria-pressed", String(playing));
    b.querySelector("path").setAttribute("d", playing ? "M6 4v10M12 4v10" : "M5 3.5L14 9 5 14.5Z");
  }
  function pause() {
    cancelAnimationFrame(frame);
    frame = 0;
    playLabel(false);
  }

  function seekTo(t) {
    pause();
    hot = null;
    $("tip").textContent = "";
    mark = S.mark = clip(t, S.l, S.r - 0.001);
    overlay();
  }
  $("scrub").oninput = (e) => seekTo(+e.target.value);
  $("scrub").onpointerdown = pause;
  $("scrub").onkeydown = (e) => {
    if (["ArrowLeft", "ArrowRight"].includes(e.key)) {
      e.preventDefault();
      e.stopPropagation();
      seekTo(S.mark + (e.key === "ArrowRight" ? 1 : -1) * Math.max(1, (S.r - S.l) / 250));
    }
  };
  function startPlay() {
    if (frame) return;
    hot = null;
    $("tip").textContent = "";
    const duration = S.r - S.l;
    const atLatest = !S.scene && S.l === begin && S.r === end && S.mark === init().mark;
    if (atLatest || S.mark > S.r - mi(1, 0.02 * duration)) S.mark = S.l;
    const automatic = ma(1, duration / (S.scene ? 12 : 48));
    let last = performance.now();
    playLabel(true);
    function tick(now) {
      const ms = mi(110, now - last);
      if (ms >= 25) {
        last = now;
        const speed = $("speed").value;
        mark = S.mark = mi(S.r - 0.001, S.mark + (ms / 1000) * (speed === "real" ? 1 : Number(speed) || automatic));
        overlay();
        if (S.mark >= S.r - 0.001) return pause();
      }
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
  }
  $("play").onclick = () => (frame ? pause() : startPlay());

  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.hidden) pause();
    },
    opts,
  );
  function halt() {
    pause();
    cancelAnimationFrame(pending);
    pending = 0;
    hot = null;
    $("tip").textContent = "";
  }
  function change(q, save = true) {
    const sameExtent = (q.l ?? S.l) === S.l && (q.r ?? S.r) === S.r;
    const rearrange = ["layout", "pin", "pinApp", "app", "showAI"].some((k) => k in q && q[k] !== S[k]);
    const resume = !!frame && rearrange && sameExtent;
    if (save) {
      history.push({ ...S });
      if (history.length > 60) history.shift();
    }
    const keepScene = q.scene !== undefined || !("l" in q || "ai" in q || ("cluster" in q && q.cluster !== null));
    expandRelevant(q);
    S = { ...S, ...q, scene: keepScene ? (q.scene === undefined ? S.scene : q.scene) : null };
    if (q.ai != null) S.showAI = true;
    if (!sameExtent && save) S.pin = S.pinApp = null;
    if (!sameExtent || rearrange || q.ai != null) closeCatalog();
    S.mark = clip(S.mark, S.l, S.r - 0.0001);
    redraw();
    if (resume) startPlay();
  }
  function back(i = history.length - 1) {
    if (i < 0) return;
    let q = history[i];
    history.length = i;
    change(q, false);
  }
  function restore() {
    history = [];
    change({ l: begin, r: end, scene: null, pin: null, pinApp: null }, false);
  }
  function zoom(a, b, t) {
    const w = clip(b - a, 12, end - begin),
      left = clip((a + b - w) / 2, begin, end - w);
    const picked = A[S.ai];
    const ai = picked && picked.s < left + w && (picked.e ?? picked.s) >= left ? picked.id : null;
    change({ l: left, r: left + w, mark: t, ai });
  }
  function around(t, d) {
    zoom(t - d / 2, t + d / 2, t);
  }
  function shiftRange(direction) {
    const width = S.r - S.l;
    const left = clip(S.l + direction * width, begin, end - width);
    change({ l: left, r: left + width, mark: left + (S.mark - S.l), ai: null });
  }
  $("earlier").onclick = () => shiftRange(-1);
  $("later").onclick = () => shiftRange(1);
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
    const b = C.getBoundingClientRect();
    const target = e.target.closest(".track-band");
    const x = clip(e.clientX - b.left, x0, x1);
    return { x, y: e.clientY - b.top, target, row: tracks.get(target), left: e.clientX - b.left < x0 };
  }
  function identify(p) {
    const t = time(p.x),
      row = p.row;
    if (!row) {
      const peak = p.y <= y1 && hitPeaks.find((pt) => Math.hypot(p.x - pt[0], p.y - y(pt[1])) < 22);
      const record = !overview() && p.y >= y1 + 3 && p.y <= y1 + 13 ? at(t) : null;
      return { t: peak ? peak[2] : t, peak, record };
    }
    const height = p.target.clientHeight;
    const yInLane = p.y + C.getBoundingClientRect().top - p.target.getBoundingClientRect().top;
    const execution = row.kind === "execution";
    if (execution) {
      const candidates = row.rounds.filter((a) => {
        if (Math.abs(yInLane - row.offset - (a.row + 0.5) * row.pitch) > row.pitch / 2) return false;
        return X(a.s) - 3 <= p.x && X(a.e ?? a.s) + 3 >= p.x;
      });
      const ongoing = candidates.filter((a) => a.s <= t && t < a.e);
      const ai = ongoing.length
        ? ongoing[(ongoing.indexOf(A[S.ai]) + 1) % ongoing.length]
        : candidates.sort((a, b) => Math.abs(a.s - t) - Math.abs(b.s - t))[0];
      return { t, ai };
    }
    // A subpixel return still has a small target. Snap only within this row.
    const exact = at(t);
    if (row.front.includes(exact)) return { t, record: exact };
    let distance = 4,
      record = null;
    for (const z of row.front) {
      const d = ma(X(z[0]) - p.x, p.x - X(z[1]), 0);
      if (d < distance) {
        distance = d;
        record = z;
      }
    }
    return { t: record ? middleOf(record) : t, record };
  }
  function hover(e) {
    if (empty || frame || !e.isPrimary) return;
    const p = point(e),
      tip = $("tip");
    if (drag) {
      drag.at = p.x;
      overlay();
      return;
    }
    if (!p.row && e.target !== C) {
      if (hot) leave();
      return;
    }
    hot = identify(p);
    const { t, ai: a, record: z } = hot;
    (p.target || C).style.cursor = a || z || hot.peak ? "pointer" : "crosshair";
    mark = p.left ? S.mark : t;
    tip.textContent = "";
    if (a)
      hint(
        roundLabel(a),
        tm(a.s, true) +
          (a.continued ? " 跨日延续　" : " " + roundStart(a) + "　") +
          (a.e ? tm(a.e, true) + " " + roundEnd(a) : "结束未知") +
          (roundDetails(a) ? "\n" + roundDetails(a) : ""),
      );
    else if (hot.peak)
      tip.textContent = period < r - l - 0.5 ? "点开这 " + (period < 12 ? "12 秒" : binName()) + "的记录" : tm(t, true);
    else if (z)
      hint(
        z[2] + " · " + (z[9] ? goalTitle(z[9]) : looseNames[z[4]]),
        range(ma(S.l, z[0]), mi(S.r, z[1]), true) + "　" + trackTime(segmentTime(z)),
      );
    if (tip.textContent) {
      tip.style.left = clip(p.x - tip.offsetWidth / 2, 1, W - tip.offsetWidth - 1) + "px";
      tip.style.top = (p.y < 94 ? p.y + 25 : p.y - tip.offsetHeight - 14) + "px";
    }
    if (!pending)
      pending = requestAnimationFrame(() => {
        pending = 0;
        overlay();
      });
  }
  function leave() {
    if (drag) return;
    hot = null;
    mark = S.mark;
    $("tip").textContent = "";
    overlay();
  }
  stage.onpointermove = hover;
  stage.onpointerdown = (e) => {
    if (e.button || !e.isPrimary || empty) return;
    const p = point(e);
    if (e.target !== C && !p.row) return;
    pause();
    C.focus({ preventScroll: true });
    stage.setPointerCapture(e.pointerId);
    drag = { ...p, at: p.x };
    $("tip").textContent = "";
  };
  stage.onpointerup = (e) => {
    if (!drag || !e.isPrimary) return;
    const start = drag,
      p = point(e);
    drag = null;
    $("track-selection").hidden = true;
    if (Math.abs(start.x - p.x) > 5) {
      const a = time(mi(start.x, p.x)),
        b = time(ma(start.x, p.x));
      zoom(a, b, (a + b) / 2);
      return;
    }
    // Pointer capture targets the stage, so use the original lane on release.
    const { t, ai, peak, record } = identify({ ...start, x: p.x });
    const now = performance.now(),
      last = lastTap;
    lastTap = null;
    if (last && last.id === S.ai && now - last.at < 390 && Math.hypot(e.clientX - last.x, e.clientY - last.y) < 10) {
      runEvent(allCues[last.id], true, false);
      return;
    }
    if (ai) {
      lastTap = { at: now, x: e.clientX, y: e.clientY, id: ai.id };
      selectRound(ai, ai.e ? clip(t, ai.s, ai.e - 0.001) : ai.s);
      return;
    }
    if (peak && period < r - l - 0.5) {
      const w = ma(12, period);
      change({ l: clip(t - w + 0.001, begin, end - w), r: clip(t + 0.001, begin + w, end), mark: t, ai: null });
      return;
    }
    if (!start.left) selectForeground(record, t);
  };
  stage.onpointerleave = leave;
  stage.onpointercancel = () => {
    drag = null;
    $("track-selection").hidden = true;
    leave();
  };
  $("latest").onclick = () => {
    let z = O.at(-1);
    zoom(z[1] - 1800, z[1], (z[0] + z[1]) / 2);
  };
  $("parallel").onclick = () => {
    if (!parallel.length) return;
    let point = parallel[parallelIndex++ % parallel.length];
    if (parallel.length > 1 && point.time === S.mark) point = parallel[parallelIndex++ % parallel.length];
    selectRound(point.turn, point.time);
  };
  $("peak").onclick = () => {
    if (focused && longest) {
      const a = longest.start - epoch,
        b = longest.end - epoch;
      zoom(a, b, (a + b) / 2);
    } else zoom(maxT - 240, maxT + 0.001, maxT);
  };
  $("period-stats").ontoggle = () => {
    if (!$("period-stats").open && !details.hidden) subtaskButton.click();
  };
  root.querySelectorAll("[data-size]").forEach(
    (b) =>
      (b.onclick = () => {
        let d = +b.dataset.size;
        if (d) around(S.mark, d);
        else if (S.l !== begin || S.r !== end || S.scene) zoom(begin, end, S.mark);
      }),
  );
  root
    .querySelectorAll("[data-cat]")
    .forEach(
      (b) =>
        (b.onclick = () => isolate({ cat: S.cat === b.dataset.cat ? null : b.dataset.cat, app: null, cluster: null })),
    );
  function step(dir) {
    pause();
    const i = lb(stepTimes, S.mark);
    const t = stepTimes[dir < 0 ? i - 1 : i + (stepTimes[i] === S.mark ? 1 : 0)];
    if (t == null) return;
    const ai = stepRounds.get(t)?.id ?? null;
    if (t < S.l || t >= S.r) {
      let w = S.r - S.l,
        left = clip(t - w / 2, begin, end - w);
      change({ l: left, r: left + w, mark: t, ai });
    } else if (ai !== S.ai || S.scene) change({ mark: t, ai });
    else seekTo(t);
  }
  $("prev").onclick = () => step(-1);
  $("next").onclick = () => step(1);
  function focusedRecord(node = document.activeElement) {
    if (!node?.matches(".record-bar")) return;
    for (const [item, bar] of bars) if (bar === node) return item;
  }
  function recordKey(item) {
    return Array.isArray(item) ? "op:" + (item[6] ?? item[0]) : "turn:" + item.key;
  }
  // One Tab stop per lane. Left/right and Home/End move within that lane,
  // skipping over captions. Activation follows the same rules as a click.
  lanes.addEventListener("focusin", (e) => {
    if (!e.target.matches(".record-bar")) return;
    const previous = e.target.parentElement.querySelector('.record-bar[tabindex="0"]');
    if (previous && previous !== e.target) previous.tabIndex = -1;
    e.target.tabIndex = 0;
  }, opts);
  function handleRecordKey(e) {
    const node = e.target;
    if (!node.matches(".record-bar")) return false;
    if (!["ArrowLeft", "ArrowRight", "Home", "End", "Enter", " "].includes(e.key)) return false;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Enter" || e.key === " ") {
      const item = focusedRecord(node);
      if (item && !e.repeat) {
        if (Array.isArray(item)) selectForeground(item, middleOf(item));
        else selectRound(item, ma(S.l, item.s));
      }
    } else {
      const siblings = Array.from(node.parentElement.querySelectorAll(".record-bar"));
      const i = siblings.indexOf(node);
      const next = e.key === "Home" ? siblings[0] : e.key === "End" ? siblings.at(-1)
        : siblings[i + (e.key === "ArrowLeft" ? -1 : 1)];
      next?.focus();
    }
    return true;
  }
  function handleStepKey(e) {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    e.stopPropagation();
    step(e.key === "ArrowLeft" ? -1 : 1);
  }
  root.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape" && (!$("calendar").hidden || !$("score-notes").hidden || !$("help").hidden)) return;
      if (
        empty ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        $("help").contains(e.target) ||
        $("stage-detail").open ||
        (e.key !== "Escape" && e.target.matches("input,select"))
      )
        return;
      if (e.key === "Escape" && catalogMode) {
        e.stopPropagation();
        closeCatalog(true);
        return;
      }
      if (e.key === "Escape" && !$("drawer").hidden) {
        e.stopPropagation();
        toggleDrawer(false);
        return;
      }
      if (e.key === "Escape") {
        e.stopPropagation();
        if (frame) pause();
        else if (!details.hidden) subtaskButton.click();
        else back();
      }
      if (handleRecordKey(e)) return;
      handleStepKey(e);
      if (e.target === C && e.key === "Enter") around(mark, 900);
    },
    opts,
  );
  function redraw() {
    if (empty) return;
    const control = document.activeElement;
    const focus = focusedRecord(control);
    const inside = root.contains(control);
    halt();
    l = S.l;
    r = S.r;
    mark = S.mark;
    setup();
    bounds();
    summary();
    baseRender();
    if (focus) (bars.get(focus) || C).focus({ preventScroll: true });
    else if (inside && document.activeElement === document.body) C.focus({ preventScroll: true });
  }
  $("goal-key").addEventListener(
    "keydown",
    (e) => {
      if (empty || e.altKey || e.ctrlKey || e.metaKey) return;
      handleStepKey(e);
      if (e.key === "Escape" && S.cluster) back();
    },
    opts,
  );

  const resizePlot = new ResizeObserver(() => {
    if (C.clientWidth && Math.abs(C.clientWidth - W) > 0) {
      const on = !!frame;
      redraw();
      if (on) startPlay();
    }
  });
  resizePlot.observe(C);
  controller.signal.addEventListener("abort", () => resizePlot.disconnect(), { once: true });
  $("switch-estimate").textContent =
    !goals && !day.timeline.window_switch_times
      ? "当前服务按连续片段内的操作边界估算切换时刻，全天总数取自窗口记录。"
      : "";
  $("objective-summary").hidden = !focused || empty;
  const peakText = focused
    ? "最长专注" + (longest ? " " + duration(longest.seconds) : "")
    : "切换最密";
  $("peak").querySelector("span").textContent = peakText;
  $("peak").setAttribute("aria-label", peakText);
  $("peak").title = focused && longest ? longest.title + " · " + longest.start_label + " – " + longest.end_label : peakText;
  $("peak").disabled = focused ? !longest : !T.length;
  $("parallel").disabled = !parallel.length;
  $("parallel").title = parallel.length ? "最多 " + parallel[0].count + " 个 AI 回合同时执行，重复点击定位下一处并行" : "没有并行的 AI 回合";
  $("latest").disabled = !O.length;
  $("track-pick").hidden = !day.task_book;
  $("track-pick").onclick = () => showStage(at(S.mark), day.task_book);
  $("stage").hidden = empty;
  $("track-empty").hidden = !empty;
  $("app-toolbar-toggle").disabled = empty;
  if (!restoreView) {
    $("period-stats").open = false;
    fold("app-toolbar-toggle", false);
    fold("info", false);
  }
  if (restoreView && !empty) {
    const roundByKey = new Map(A.map((a) => [a.key, a.id]));
    const adapt = (q) => ({
      ...q,
      cluster: D.clusterNames.has(q.cluster) ? q.cluster : null,
      pin: D.clusterNames.has(q.pin) ? q.pin : null,
      app: applications.has(q.app) ? q.app : null,
      scene: cues.has(q.scene) ? q.scene : null,
      l: Math.max(begin, q.l),
      r: q.l === restoreView.begin && q.r === restoreView.end ? end : Math.min(end, q.r),
      mark:
        q.r === restoreView.end && q.l === restoreView.begin && q.mark === restoreView.latest ? init().mark : q.mark,
      ai: q.ai == null ? null : (roundByKey.get(restoreView.roundKeys[q.ai]) ?? null),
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
    $("earlier").hidden = $("later").hidden = true;
    $("story").hidden = $("subtasks").hidden = true;
    $("trail").replaceChildren();
    $("family").hidden = $("range").hidden = true;
    $("scrub").value = 0;
    $("scrub").style.setProperty("--played", "0%");
    $("scrub").removeAttribute("aria-valuetext");
    $("cycle").textContent = "";
    $("point-time").textContent = "";
    $("cue-open").disabled = true;
    $("story-label").replaceChildren();
    $("more-count").textContent = "";
    $("unowned-toggle").textContent = "";
    root.querySelectorAll("[data-size],[data-cat]").forEach((el) => {
      el.classList.remove("active");
      el.setAttribute("aria-pressed", "false");
    });
    $("switches").nextElementSibling.textContent = goals ? "次目标切换" : "次窗口切换";
    $("aiCount").nextElementSibling.textContent = day.task_book ? "个 AI 回合" : "个 AI 事件";
    syncViews();
    for (const id of ["clock", "density", "record", "aiTitle", "agent", "range"]) $(id).textContent = "";
    $("switches").textContent = "0";
    $("aiCount").textContent = "0";
    $("agent-key").replaceChildren();
    $("goal-key").hidden = true;
  }
  root
    .querySelectorAll(
      "[data-size],[data-cat],button[data-view],#play,#prev,#next,#track-pick,#speed,#scrub,[data-mode]",
    )
    .forEach((el) => (el.disabled = empty));
  if (!empty) {
    redraw();
    if (restoreView) {
      $("queue").scrollTop = restoreView.queueTop;
      restoreCatalog(restoreView.catalog);
      if (restoreView.focusKey) {
        const item = Array.from(bars.keys()).find((record) => recordKey(record) === restoreView.focusKey);
        (bars.get(item) || C).focus({ preventScroll: true });
      }
      if (restoreView.playing) startPlay();
    } else {
      $("speed").value = "0";
    }
  }
  return {
    get busy() {
      return Boolean(frame || drag);
    },
    toggleCluster(clusterId) {
      if (empty) return;
      isolate({ cluster: S.cluster === clusterId ? null : clusterId, cat: null, app: null });
    },
    dispose() {
      const playing = !!frame;
      const focus = focusedRecord();
      const catalog = catalogState();
      closeCatalog();
      halt();
      controller.abort();
      drag = null;
      return {
        date: day.date,
        focusKey: focus && recordKey(focus),
        view: S,
        history,
        expandedWorkers: [...expandedWorkers],
        begin,
        end,
        latest: init().mark,
        expanded,
        roundKeys: A.map((a) => a.key),
        catalog,
        queueTop: $("queue").scrollTop,
        playing,
      };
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

function elapsed(seconds) {
  const n = Math.round(seconds);
  if (seconds === 0) return "0 秒";
  if (seconds < 1) return (seconds < .1 ? "<0.1" : seconds.toFixed(1)) + " 秒";
  return n < 60 ? n + " 秒" : Math.floor(n / 60) + " 分 " + String(n % 60).padStart(2, "0") + " 秒";
}

function showStage(point, book) {
  const stage = point?.[7];
  if (!stage || !book) return;
  const ids = new Set(stage.ids);
  const ops = book.ops.filter(op => ids.has(op.id));
  const dialog = $("stage-detail");
  dialog.style.setProperty("--stage-color", point[8].solid);
  $("stage-time").textContent = "工作阶段　" + stage.start_label + " – " + stage.end_label;
  $("stage-title").textContent = stage.known ? stage.title : activityLabel(stage);
  const duration = ["实际前台 " + elapsed(stage.duration_seconds)];
  if (stage.other_seconds) duration.push("其他活动另计 " + elapsed(stage.other_seconds));
  $("stage-duration").textContent = duration.join(" · ");

  const labels = book.comparison?.labels;
  const matches = labels ? ops.filter(op => op.task === stage.task).flatMap(op => labels[op.id] || []) : [];
  $("stage-compare").hidden = !matches.length;
  $("stage-compare").textContent = matches.length ? "MineContext 对照　" + [...new Set(matches)].join(" · ") : "";

  $("stage-steps").replaceChildren(...ops.map(op => {
    const row = element("tr");
    const other = op.task !== stage.task;
    if (other) row.className = "stage-other";
    if (op.id === point[6]) row.setAttribute("aria-current", "true");
    const name = op.step || (op.known ? book.catalog[op.task]?.name : "") || "未识别";
    row.append(
      element("td", "", new Date(op.start * 1000).toTimeString().slice(0, 8)),
      element("td", "", appName(op.app)), element("td", "", name),
      element("td", "", other ? "另计" : op.via), element("td", "", elapsed(op.seconds)),
    );
    return row;
  }));
  dialog.showModal();
  $("stage-steps").querySelector('[aria-current]')?.scrollIntoView({ block: "nearest" });
}

$("stage-close").onclick = () => $("stage-detail").close();

function renderTimeline(data) {
  const hasGoals = Array.isArray(data.task_segments);
  const goals = hasGoals && timelineMode !== "windows";
  const darkMode = document.documentElement.dataset.theme === "dark";
  const palette = buildTimelinePalette(state.day, darkMode);
  const toggle = $("timeline-mode");
  toggle.hidden = !hasGoals;
  for (const option of toggle.querySelectorAll("button"))
    option.setAttribute("aria-pressed", String(option.dataset.mode === timelineMode));
  const key = $("goal-key");
  const clusters = palette.topClusters;
  key.hidden = !clusters.length;
  key.replaceChildren(
    ...clusters.map(c => {
      const chip = button(null, "goal-chip", () => trajectory?.toggleCluster(c.id));
      chip.dataset.cluster = c.id;
      chip.setAttribute("aria-pressed", "false");
      chip.style.setProperty("--chip", c.style.solid);
      const appsNote = c.apps.length > 1 ? "（跨 " + c.apps.join(" / ") + "）" : "";
      chip.title = c.name + appsNote + " · " + elapsed(c.seconds);
      chip.append(element("i", "goal-swatch"), element("span","",c.name),element("small","",duration(c.seconds)));
      return chip;
    }),
    element("span", "goal-hint", "点击目标高亮对应时段 · 时长按全天累计"),
  );
  const previous = trajectory?.dispose();
  if (state.day?.timeline) trajectory = mountTrajectory(state.day, goals, previous, palette);
}

function render() {
  hideTooltip();
  renderDates();
  const day = state.day;
  const days = state.dates.days;
  const heatDays = state.dates.heatmap_days?.length ? state.dates.heatmap_days : days;
  const matchedSummary = days.find(item => item.date === day?.date) || heatDays.find(item => item.date === day?.date);
  renderHero(day, matchedSummary || (day && {...day.kpis, oom_hours:day.hourly.filter(h=>h.oom_warning).length}), days.find(item => item.active_minutes > 0) || heatDays.find(item => item.active_minutes > 0));
  renderKpis(day?.kpis || {});
  renderSankey(day?.sankey || { nodes: [], links: [] }, day?.kpis.distraction_opens);
  renderTrend(days, day?.date);
  renderTimeline(day?.timeline || { segments: [], agent_pins: [] });
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  const next = theme === "dark" ? "浅色" : "深色";
  $("theme-label").textContent = next;
  $("theme").setAttribute("aria-label", "切换到" + next + "主题");
}

// Day selection, live refresh and the player share the same mounted dashboard.
let cueKind = "lag";

function fold(buttonId, open) {
  const control = $(buttonId);
  $(control.getAttribute("aria-controls")).hidden = !open;
  control.setAttribute("aria-expanded", String(open));
  if (!open && buttonId === "info") $("help").querySelector("details").open = false;
  if (buttonId !== "choose") return;
  hideTooltip();
  if (open) {
    const track = $("heatmap-scroll");
    const selected = $("dates").querySelector('[aria-pressed="true"]');
    if (selected) {
      track.scrollLeft += selected.getBoundingClientRect().x - track.getBoundingClientRect().x
        - (track.clientWidth - selected.offsetWidth) / 2;
    }
  }
}

function toggleDrawer(open) {
  $("drawer").hidden = !open;
  $("cue-open").setAttribute("aria-expanded", String(open));
  if (!open) {
    $("cue-open").focus({ preventScroll: true });
    return;
  }
  const list = $("queue");
  const row = list.querySelector('[aria-pressed="true"]');
  if (row) list.scrollTop = row.offsetTop - list.clientHeight * .36;
}

function stepDate(step, inCalendar = false) {
  const days = state.dates?.heatmap_days?.length ? state.dates.heatmap_days : state.dates?.days || [];
  const current = days.findIndex(d => d.date === (state.pendingDate || state.day?.date));
  if (current < 0) return;
  const next = days[cap(current + step, 0, days.length - 1)];
  if (next && next !== days[current]) selectDate(next.date, inCalendar);
}

for (const id of ["choose", "score-toggle", "app-toolbar-toggle", "info"]) {
  $(id).onclick = () => fold(id, $(id).getAttribute("aria-expanded") !== "true");
}
$("close").onclick = () => {
  fold("info", false);
  $("info").focus();
};
$("day-prev").onclick = () => stepDate(-1);
$("day-next").onclick = () => stepDate(1);
$("recent").onclick = () => selectDate(state.dates?.selected_date);
$("cue-open").onclick = () => toggleDrawer($("drawer").hidden);
$("cue-close").onclick = () => toggleDrawer(false);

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
$("focus-lock").addEventListener("click", toggleFocusLock);
$("dates").addEventListener("click", event => {
  const cell = event.target.closest("button.hm-cell");
  if (cell?.dataset.date) {
    selectDate(cell.dataset.date);
    $("choose").focus({ preventScroll: true });
  }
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
document.addEventListener("keydown", event => {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
      $("stage-detail").open) return;
  if (event.key === "Escape") {
    hideTooltip();
    for (const id of ["choose", "score-toggle", "info", "cue-open"]) {
      if ($(id).getAttribute("aria-expanded") !== "true") continue;
      if (id === "cue-open") toggleDrawer(false);
      else fold(id, false);
      $(id).focus({ preventScroll: true });
      return;
    }
  }
  if (event.target.closest("input,select,textarea,[contenteditable],#help")) return;
  if (event.code === "Space" && trajectory && (event.target === document.body || event.target === $("plot"))) {
    event.preventDefault();
    $("play").click();
    return;
  }
  const inDates = $("dates").contains(document.activeElement);
  const keys = inDates
    ? { ArrowLeft: -7, ArrowRight: 7, ArrowUp: -1, ArrowDown: 1 }
    : { ArrowLeft: -1, ArrowRight: 1 };
  if (Object.hasOwn(keys, event.key)) {
    event.preventDefault();
    stepDate(keys[event.key], inDates);
  }
});

function maybeAutoRefresh() {
  if (instantMotion || document.hidden || state.loading || state.saving || state.refreshing ||
      trajectory?.busy || !$("help").hidden || $("stage-detail").open ||
      !$("catalog-panel").hidden || !$("calendar").hidden) return;
  if (state.dates?.mode === "live" && Date.now() - state.loadedAt > 5000) load(state.day?.date, true);
}
document.addEventListener("visibilitychange", maybeAutoRefresh);
window.addEventListener("focus", maybeAutoRefresh);
if (!instantMotion) {
  setInterval(() => {
    if (state.focusLockUntil > 0) renderFocusLockButton();
  }, 1000);
  setInterval(maybeAutoRefresh, 30000);
}
load(null, true);
