/* ============================================================
   MIRROR OS — calendar dashboard logic
   Data source: Flask backend at /calendar (same origin).
   Open with ?demo to run on sample data without the backend.
   ============================================================ */

"use strict";

const API_URL = "/calendar";
const REFRESH_MS = 45_000;          // calendar re-fetch interval
const NOW_WINDOW_MIN = 60;          // events started < 60 min ago count as "in progress"
const DEMO = new URLSearchParams(location.search).has("demo");

/* weather — Open-Meteo, no API key needed. Set your coordinates here. */
const WEATHER = { lat: 51.5072, lon: -0.1276, refreshMs: 15 * 60_000 };

const $ = (id) => document.getElementById(id);

const el = {
  clockHm: $("clock-hm"), clockS: $("clock-s"), dateLine: $("date-line"),
  daybandFill: $("dayband-fill"), daybandCursor: $("dayband-cursor"), daybandPct: $("dayband-pct"),
  agenda: $("agenda"), agendaScope: $("agenda-scope"), agendaCount: $("agenda-count"),
  loading: $("agenda-loading"), error: $("agenda-error"), empty: $("agenda-empty"),
  agendaMore: $("agenda-more"), feedMini: $("feed-mini"),
  wx: $("wx"), wxIcon: $("wx-icon"), wxTemp: $("wx-temp"), wxCond: $("wx-cond"), wxSub: $("wx-sub"),
  mkt: $("mkt"), mktEmpty: $("mkt-empty"), mktStat: $("mkt-stat"),
  mktSpark: $("mkt-spark"), mktSparkLabel: $("mkt-spark-label"), mktRows: $("mkt-rows"),
  mailStat: $("mail-stat"), mailEmpty: $("mail-empty"), mailRows: $("mail-rows"),
  mailEmptyMsg: $("mail-empty-msg"), mailEmptySub: $("mail-empty-sub"),
};

let events = [];        // [{start, allDay, title}]
let rows = [];          // rendered DOM refs, parallel to events
let lastSignature = ""; // change detection so refreshes don't re-animate

/* ---------- parsing / formatting --------------------------- */

const pad = (n) => String(n).padStart(2, "0");

function parseEvent(raw) {
  const allDay = !String(raw.time).includes("T");
  // date-only strings parse as UTC midnight; anchor them to local midnight
  const start = allDay
    ? new Date(raw.time + "T00:00:00")
    : new Date(raw.time);
  return { start, allDay, title: raw.title || "(untitled)" };
}

function sameDay(a, b) {
  return a.getFullYear() === b.getFullYear() &&
         a.getMonth() === b.getMonth() &&
         a.getDate() === b.getDate();
}

function dayLabel(d, now) {
  const tomorrow = new Date(now); tomorrow.setDate(now.getDate() + 1);
  const stamp = d.toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short" }).toUpperCase();
  if (sameDay(d, now)) return `TODAY · ${stamp}`;
  if (sameDay(d, tomorrow)) return `TOMORROW · ${stamp}`;
  return stamp;
}

function clockTime(d) { return `${pad(d.getHours())}:${pad(d.getMinutes())}`; }

/* status of one event relative to now */
function statusOf(ev, now) {
  if (ev.allDay) return sameDay(ev.start, now) ? "now" : "future";
  const diffMin = (ev.start - now) / 60_000;
  if (diffMin > 0) return "future";
  if (diffMin > -NOW_WINDOW_MIN) return "now";
  return "past";
}

function etaText(ev, now) {
  if (ev.allDay) return sameDay(ev.start, now) ? "ALL DAY" : "ALL DAY";
  const s = statusOf(ev, now);
  if (s === "past") return "DONE";
  if (s === "now") return "NOW";
  const min = Math.round((ev.start - now) / 60_000);
  if (min < 60) return `IN ${min} MIN`;
  if (sameDay(ev.start, now)) {
    const h = Math.floor(min / 60), m = min % 60;
    return m ? `IN ${h}H ${pad(m)}M` : `IN ${h}H`;
  }
  const midnight = new Date(now); midnight.setHours(0, 0, 0, 0);
  const days = Math.ceil((ev.start - midnight) / 86_400_000) - 1;
  return days === 1 ? "TOMORROW" : `IN ${days} DAYS`;
}

/* farther-out days render dimmer so the list feels less cluttered */
function dayFade(d, now) {
  const a = new Date(d);   a.setHours(0, 0, 0, 0);
  const b = new Date(now); b.setHours(0, 0, 0, 0);
  const diff = Math.round((a - b) / 86_400_000);
  return diff <= 0 ? 1 : diff === 1 ? 0.68 : 0.45;
}

/* ---------- clock / left panel ------------------------------ */

function tick() {
  const now = new Date();

  el.clockHm.textContent = clockTime(now);
  el.clockS.textContent = pad(now.getSeconds());
  el.dateLine.textContent = now
    .toLocaleDateString("en-GB", { weekday: "long", day: "2-digit", month: "long", year: "numeric" })
    .toUpperCase().replaceAll(",", " ·");

  const pct = ((now - new Date(now).setHours(0, 0, 0, 0)) / 86_400_000) * 100;
  el.daybandFill.style.width = `${pct}%`;
  el.daybandCursor.style.left = `${pct}%`;
  el.daybandPct.textContent = `DAY ${Math.floor(pct)}% ELAPSED`;

  updateRowStates(now);
}

/* ---------- agenda rendering -------------------------------- */

function render() {
  const now = new Date();
  el.agenda.innerHTML = "";
  rows = [];

  let currentDayKey = "";
  let animIndex = 0;

  for (const ev of events) {
    const fade = dayFade(ev.start, now);
    const dayKey = ev.start.toDateString();
    if (dayKey !== currentDayKey) {
      currentDayKey = dayKey;
      const h = document.createElement("li");
      h.className = "agenda-day";
      h.textContent = dayLabel(ev.start, now);
      h.style.opacity = fade;
      el.agenda.appendChild(h);
    }

    const li = document.createElement("li");
    li.className = "agenda-item";
    li.style.setProperty("--i", animIndex++);
    li.style.setProperty("--fade", fade);

    const time = document.createElement("span");
    time.className = "agenda-time";
    time.textContent = ev.allDay ? "—————" : clockTime(ev.start);

    const title = document.createElement("span");
    title.className = "agenda-title";
    title.textContent = ev.title;

    const eta = document.createElement("span");
    eta.className = "agenda-eta";

    li.append(time, title, eta);
    el.agenda.appendChild(li);
    rows.push({ ev, li, eta });
  }

  const days = new Set(events.map((e) => e.start.toDateString())).size;
  const today = events.filter((e) => sameDay(e.start, now)).length;
  el.agendaScope.textContent = days > 1 ? `TODAY +${days - 1}D` : "TODAY";
  el.agendaCount.textContent = events.length ? `${today} TODAY` : "";

  updateRowStates(now);
  requestAnimationFrame(markOverflow);
}

/* events that don't fit get an honest "+N MORE" instead of silent clipping */
function markOverflow() {
  // offset* metrics ignore the entrance-animation transform
  const cutoff = el.agenda.offsetTop + el.agenda.offsetHeight;
  let hidden = 0;
  for (const { li } of rows) {
    // rows clipped by more than a few px of padding vanish cleanly
    const clipped = li.offsetTop + li.offsetHeight - cutoff > 8;
    li.style.visibility = clipped ? "hidden" : "";
    if (clipped) hidden++;
  }
  el.agendaMore.classList.toggle("is-hidden", hidden === 0);
  if (hidden > 0) el.agendaMore.textContent = `▾ ${hidden} MORE EVENT${hidden > 1 ? "S" : ""}`;

  // a day header with no visible rows underneath shouldn't dangle
  const children = [...el.agenda.children];
  children.forEach((node, i) => {
    if (!node.classList.contains("agenda-day")) return;
    let anyVisible = false;
    for (let j = i + 1; j < children.length && !children[j].classList.contains("agenda-day"); j++) {
      if (children[j].style.visibility !== "hidden") anyVisible = true;
    }
    node.style.visibility = anyVisible ? "" : "hidden";
  });
}
window.addEventListener("resize", markOverflow);
// row heights shift once the web fonts arrive — measure again then
document.fonts?.ready.then(markOverflow);

/* cheap per-second pass: statuses + highlight, no re-render */
function updateRowStates(now) {
  let nextMarked = false;
  for (const { ev, li, eta } of rows) {
    const s = statusOf(ev, now);
    li.classList.toggle("is-past", s === "past");
    li.classList.toggle("is-now", s === "now" && !ev.allDay);
    const isNext = !nextMarked && s === "future" && !ev.allDay;
    li.classList.toggle("is-next", isNext);
    if (isNext) nextMarked = true;
    eta.textContent = etaText(ev, now);
  }
}

/* ---------- states / feed indicator ------------------------- */

function show(state) {
  el.loading.classList.toggle("is-hidden", state !== "loading");
  el.error.classList.toggle("is-hidden", state !== "error");
  el.empty.classList.toggle("is-hidden", state !== "empty");
}

/* connection trouble surfaces as one small amber marker on the schedule */
function setFeed(mode) {
  el.feedMini.classList.toggle("is-hidden", mode !== "down");
}

/* ---------- data fetching ----------------------------------- */

async function refresh() {
  try {
    const data = DEMO ? demoData() : await fetchCalendar();

    setFeed("live");

    const parsed = data
      .map(parseEvent)
      .filter((e) => !isNaN(e.start))
      .sort((a, b) => a.start - b.start);

    const signature = JSON.stringify(parsed.map((e) => [e.start.getTime(), e.title]));
    if (signature !== lastSignature) {
      lastSignature = signature;
      events = parsed;
      render();
    }
    show(events.length ? "none" : "empty");
  } catch (err) {
    console.warn("[mirror] calendar fetch failed:", err.message);
    setFeed("down");
    // keep showing the last good agenda if we have one
    show(events.length ? "none" : "error");
  }
}

async function fetchCalendar() {
  const res = await fetch(API_URL, { signal: AbortSignal.timeout(10_000) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  if (!Array.isArray(data)) throw new Error("unexpected payload");
  return data;
}

/* sample data for ?demo — times generated relative to now */
function demoData() {
  const at = (dayOffset, h, m) => {
    const d = new Date();
    d.setDate(d.getDate() + dayOffset);
    d.setHours(h, m, 0, 0);
    return d.toISOString();
  };
  const now = new Date();
  const inMin = (min) => new Date(Date.now() + min * 60_000).toISOString();
  return [
    { time: at(0, 7, 30), title: "Morning run" },
    { time: inMin(-20), title: "Deep work — mirror build" },
    { time: inMin(32), title: "Meeting with team" },
    { time: at(0, Math.min(now.getHours() + 4, 21), 0), title: "Gym — push day" },
    { time: at(1, 9, 0), title: "Dentist appointment" },
  ];
}

/* ---------- weather ------------------------------------------ */

/* WMO weather codes → label + line-drawn icon */
const WX_ICONS = {
  sun:     '<circle cx="12" cy="12" r="4.5"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5 5l2.1 2.1M16.9 16.9L19 19M19 5l-2.1 2.1M7.1 16.9L5 19"/>',
  suncloud:'<circle cx="8.5" cy="8" r="3.2"/><path d="M8.5 1.8v2M2.3 8h2M3.7 3.5l1.4 1.4M13.3 3.5l-1.4 1.4"/><path d="M7 20h10.5a3.5 3.5 0 0 0 .5-6.96A5 5 0 0 0 8.3 12.5 3.8 3.8 0 0 0 7 20z"/>',
  cloud:   '<path d="M6.5 19h11a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 9.8 4.6 4.6 0 0 0 6.5 19z"/>',
  fog:     '<path d="M6.5 13h11a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 3.8 4.6 4.6 0 0 0 6.5 13z"/><path d="M4 17h16M6 20.5h12"/>',
  rain:    '<path d="M6.5 15h11a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 5.8 4.6 4.6 0 0 0 6.5 15z"/><path d="M8 18l-1 3M12.5 18l-1 3M17 18l-1 3"/>',
  snow:    '<path d="M6.5 15h11a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 5.8 4.6 4.6 0 0 0 6.5 15z"/><path d="M8 19.5h.01M12.5 21h.01M17 19.5h.01" stroke-linecap="round" stroke-width="2.4"/>',
  thunder: '<path d="M6.5 14h11a4 4 0 0 0 .6-7.95A6 6 0 0 0 6.4 4.8 4.6 4.6 0 0 0 6.5 14z"/><path d="M12.5 14l-2.6 4.4h3L10.8 23"/>',
};

function wxLookup(code) {
  if (code === 0 || code === 1) return { label: code ? "MAINLY CLEAR" : "CLEAR SKY", icon: "sun" };
  if (code === 2)               return { label: "PARTLY CLOUDY", icon: "suncloud" };
  if (code === 3)               return { label: "OVERCAST", icon: "cloud" };
  if (code === 45 || code === 48) return { label: "FOG", icon: "fog" };
  if (code >= 51 && code <= 57) return { label: "DRIZZLE", icon: "rain" };
  if (code >= 61 && code <= 67) return { label: "RAIN", icon: "rain" };
  if (code >= 71 && code <= 77) return { label: "SNOW", icon: "snow" };
  if (code >= 80 && code <= 82) return { label: "SHOWERS", icon: "rain" };
  if (code === 85 || code === 86) return { label: "SNOW SHOWERS", icon: "snow" };
  if (code >= 95)               return { label: "THUNDERSTORM", icon: "thunder" };
  return { label: "—", icon: "cloud" };
}

async function refreshWeather() {
  try {
    let cur, daily;
    if (DEMO) {
      cur = { temperature_2m: 18.4, weather_code: 2, wind_speed_10m: 11 };
      daily = { temperature_2m_max: [21.6], temperature_2m_min: [13.2] };
    } else {
      const url = "https://api.open-meteo.com/v1/forecast"
        + `?latitude=${WEATHER.lat}&longitude=${WEATHER.lon}`
        + "&current=temperature_2m,weather_code,wind_speed_10m"
        + "&daily=temperature_2m_max,temperature_2m_min&forecast_days=1&timezone=auto";
      const res = await fetch(url, { signal: AbortSignal.timeout(10_000) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      ({ current: cur, daily } = await res.json());
    }

    const { label, icon } = wxLookup(cur.weather_code);
    el.wxIcon.innerHTML =
      `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round">${WX_ICONS[icon]}</svg>`;
    el.wxTemp.textContent = `${Math.round(cur.temperature_2m)}°`;
    el.wxCond.textContent = label;
    el.wxSub.textContent =
      `H ${Math.round(daily.temperature_2m_max[0])}° · L ${Math.round(daily.temperature_2m_min[0])}° · WIND ${Math.round(cur.wind_speed_10m)} KM/H`;
    el.wx.classList.remove("is-hidden");
  } catch (err) {
    console.warn("[mirror] weather fetch failed:", err.message);
    // if we've never shown a reading, retry soon instead of waiting 15 min
    if (el.wx.classList.contains("is-hidden")) setTimeout(refreshWeather, 60_000);
  }
}

/* ---------- markets (OANDA via /markets proxy) --------------- */

const MARKETS_REFRESH_MS = 2 * 60_000;
const MKT_CHART_SYMBOL = "XAU/USD";

function fmtPrice(p) {
  return p >= 100 ? p.toFixed(2) : p.toFixed(4);
}

/* 24h of M30 candlesticks in a 100×30 viewBox */
function drawCandles(candles) {
  if (!candles || candles.length < 2) { el.mktSpark.innerHTML = ""; return; }
  const lo = Math.min(...candles.map((c) => c[2]));
  const hi = Math.max(...candles.map((c) => c[1]));
  const span = hi - lo || 1;
  const y = (v) => 29 - ((v - lo) / span) * 28;
  const slot = 100 / candles.length;
  const bodyW = slot * 0.55;

  let svg = "";
  candles.forEach(([o, h, l, c], i) => {
    const cx = (i + 0.5) * slot;
    const cls = c >= o ? "cndl-up" : "cndl-dn";
    const top = y(Math.max(o, c));
    const bodyH = Math.max(Math.abs(y(o) - y(c)), 0.4);
    svg += `<line class="${cls}" x1="${cx}" y1="${y(h)}" x2="${cx}" y2="${y(l)}"/>`;
    svg += `<rect class="${cls}" x="${cx - bodyW / 2}" y="${top}" width="${bodyW}" height="${bodyH}"/>`;
  });
  el.mktSpark.innerHTML = svg;
}

async function refreshMarkets() {
  try {
    let data;
    if (DEMO) {
      let p = 3340;
      const fake = Array.from({ length: 48 }, () => {
        const o = p, c = p + (Math.random() - 0.48) * 6;
        p = c;
        return [o, Math.max(o, c) + Math.random() * 2, Math.min(o, c) - Math.random() * 2, c];
      });
      data = [
        { symbol: "XAU/USD", price: p, changePct: 0.84, tradeable: false, candles: fake },
        { symbol: "GBP/USD", price: 1.2734, changePct: -0.31, tradeable: false, candles: [] },
        { symbol: "EUR/USD", price: 1.0842, changePct: 0.12, tradeable: false, candles: [] },
      ];
    } else {
      const res = await fetch("/markets", { signal: AbortSignal.timeout(15_000) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      data = await res.json();
    }
    if (!Array.isArray(data) || data.length === 0) throw new Error("empty payload");

    el.mktRows.innerHTML = "";
    for (const m of data) {
      const li = document.createElement("li");

      const sym = document.createElement("span");
      sym.className = "mkt-sym";
      sym.textContent = m.symbol;

      const price = document.createElement("span");
      price.className = "mkt-price";
      price.textContent = fmtPrice(m.price);

      const chg = document.createElement("span");
      chg.className = `mkt-chg ${m.changePct >= 0 ? "is-up" : "is-down"}`;
      chg.textContent = `${m.changePct >= 0 ? "▲" : "▼"} ${Math.abs(m.changePct).toFixed(2)}%`;

      li.append(sym, price, chg);
      el.mktRows.appendChild(li);
    }

    const chart = data.find((m) => m.symbol === MKT_CHART_SYMBOL) ?? data[0];
    drawCandles(chart.candles);
    el.mktSparkLabel.textContent = `${chart.symbol} · 24H`;
    el.mktStat.textContent = data.every((m) => !m.tradeable) ? "CLOSED" : "LIVE";
    el.mkt.classList.remove("is-hidden");
    el.mktEmpty.classList.add("is-hidden");
  } catch (err) {
    console.warn("[mirror] markets fetch failed:", err.message);
    el.mktStat.textContent = "NO FEED";
    // keep the last reading up if we had one; show the empty frame otherwise
  }
}

/* ---------- email (Gmail via /mail proxy) --------------------- */

const MAIL_REFRESH_MS = 2 * 60_000;
const MAIL_SHOW_SUBJECTS = true; // set false to show senders only (privacy)

async function refreshMail() {
  try {
    let data;
    if (DEMO) {
      data = { unread: 3, messages: [
        { from: "Anthropic", subject: "Your Claude usage summary" },
        { from: "British Gas", subject: "Your July statement is ready" },
        { from: "Strava", subject: "Weekly progress: you ran 18 km" },
      ]};
    } else {
      const res = await fetch("/mail", { signal: AbortSignal.timeout(20_000) });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      data = await res.json();
    }

    const unread = data.unread >= 1000
      ? `${(data.unread / 1000).toFixed(data.unread >= 10_000 ? 0 : 1)}K`
      : data.unread;
    el.mailStat.textContent = data.unread > 0 ? `${unread} UNREAD` : "CLEAR";

    if (!data.messages.length) {
      el.mailRows.classList.add("is-hidden");
      el.mailEmpty.classList.remove("is-hidden");
      el.mailEmptyMsg.textContent = "Inbox clear";
      el.mailEmptySub.textContent = "No unread mail";
      return;
    }

    el.mailRows.innerHTML = "";
    for (const m of data.messages) {
      const li = document.createElement("li");
      const from = document.createElement("p");
      from.className = "mail-from";
      from.textContent = m.from;
      li.appendChild(from);
      if (MAIL_SHOW_SUBJECTS) {
        const subj = document.createElement("p");
        subj.className = "mail-subj";
        subj.textContent = m.subject;
        li.appendChild(subj);
      }
      el.mailRows.appendChild(li);
    }
    el.mailRows.classList.remove("is-hidden");
    el.mailEmpty.classList.add("is-hidden");
  } catch (err) {
    console.warn("[mirror] mail fetch failed:", err.message);
    // keep the last reading if we had one; otherwise show the offline state
    if (el.mailRows.classList.contains("is-hidden")) {
      el.mailStat.textContent = "NO LINK";
      el.mailEmptyMsg.textContent = "Inbox unreachable";
      el.mailEmptySub.textContent = "Retrying automatically";
      setTimeout(refreshMail, 60_000);
    }
  }
}

/* ---------- boot -------------------------------------------- */

show("loading");
setFeed("linking");
tick();
setInterval(tick, 1000);
refresh();
setInterval(refresh, REFRESH_MS);
refreshWeather();
setInterval(refreshWeather, WEATHER.refreshMs);
refreshMarkets();
setInterval(refreshMarkets, MARKETS_REFRESH_MS);
refreshMail();
setInterval(refreshMail, MAIL_REFRESH_MS);
