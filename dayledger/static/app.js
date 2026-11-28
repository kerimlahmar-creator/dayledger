"use strict";
const $ = (id) => document.getElementById(id);
const names = {
  github: "GitHub",
  steam: "Steam",
  strava: "Strava",
  spotify: "Spotify",
  calendar: "Calendar",
  local: "Session log",
};
const shortDate = (day) =>
  new Date(day + "T12:00:00").toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
const hours = (seconds) =>
  (seconds / 3600).toLocaleString(undefined, { maximumFractionDigits: 1 }) +
  " h";
const dateTime = (ts) =>
  new Date(ts * 1000).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
const defaultQuestion = (period) =>
  "How many hours did I game vs. code " + period + "?";
let series = [],
  loadVersion = 0,
  queryVersion = 0,
  lastPeriod = $("period").value;

function el(tag, text, cls) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
async function read(path, params) {
  const res = await fetch(path + "?" + new URLSearchParams(params));
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "Request failed.");
  return data;
}

function draw() {
  if (!series.length) return;
  const canvas = $("chart");
  const w = canvas.clientWidth,
    h = canvas.clientHeight,
    dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.scale(dpr, dpr);
  const peak = Math.max(
    1,
    Math.ceil(
      Math.max(...series.map((d) => Math.max(d.gaming, d.coding))) / 3600,
    ),
  );
  const left = 28,
    top = 10,
    height = h - top - 2,
    width = w - left;
  ctx.font = "11px monospace";
  for (let i = 0; i < 3; i++) {
    const y = top + (height * i) / 2;
    ctx.strokeStyle = "#30363d";
    ctx.beginPath();
    ctx.moveTo(left, y + 0.5);
    ctx.lineTo(w, y + 0.5);
    ctx.stroke();
    ctx.fillStyle = "#9198a1";
    ctx.fillText(String(peak * (1 - i / 2)), 0, y + 2);
  }
  const step = width / series.length,
    bar = Math.min(23, step * 0.34);
  series.forEach((day, i) => {
    const center = left + (i + 0.5) * step;
    ["gaming", "coding"].forEach((key, j) => {
      const size = (height * day[key]) / (peak * 3600);
      ctx.fillStyle = j ? "#56c5c1" : "#e9a465";
      ctx.fillRect(
        j ? center + 1 : center - bar - 1,
        top + height - size,
        bar,
        size,
      );
    });
  });
}

function render(data) {
  $("mode").textContent = data.demo ? "Demo data" : "Local data";
  $("dateline").textContent =
    shortDate(data.start) +
    " – " +
    shortDate(data.end) +
    ", " +
    data.end.slice(0, 4);
  const available = (provider) =>
    data.sources.some(
      (s) => s.source === provider && (s.demo || s.last_sync || s.count),
    );
  $("gaming").textContent = available("steam")
    ? hours(data.totals.gaming)
    : "—";
  $("coding").textContent = hours(data.totals.coding);
  $("from").textContent = shortDate(data.start);
  $("to").textContent = shortDate(data.end);
  series = data.days;
  draw();
  $("daily").replaceChildren(
    ...series.map((d) => {
      const tr = el("tr", "");
      tr.append(
        el("td", d.date),
        el("td", (d.gaming / 3600).toFixed(2)),
        el("td", (d.coding / 3600).toFixed(2)),
      );
      return tr;
    }),
  );
  const metrics = [
    ["spotify", "Music plays", data.totals.plays, "plays"],
    ["github", "GitHub events", data.totals.github, "github"],
    ["strava", "Workout time", hours(data.totals.workouts), "workouts"],
    ["calendar", "Calendar events", data.totals.events, "events"],
  ];
  $("metrics").replaceChildren(
    ...metrics.map(([provider, label, value, key]) => {
      const card = el("article", "", "metric");
      card.append(
        el("p", names[provider], "eyebrow"),
        el("span", label, "data-meta"),
        el("strong", available(provider) ? value : "—"),
      );
      const graph = document.createElement("canvas");
      graph.setAttribute("role", "img");
      graph.setAttribute("aria-label", label + " by day");
      card.append(graph);
      requestAnimationFrame(() =>
        spark(
          graph,
          series.map((day) => day[key]),
        ),
      );
      return card;
    }),
  );
  $("feedcount").textContent = data.recent.length
    ? "Latest " + data.recent.length
    : "";
  $("activity").replaceChildren(
    ...data.recent.map((row) => {
      const line = el("div", "", "row");
      line.append(
        el("span", names[row.source] || row.source, "source"),
        el("span", row.title),
        el("time", dateTime(row.ts)),
      );
      return line;
    }),
  );
  if (!data.recent.length)
    $("activity").append(
      el("p", "No activity recorded for this period.", "data-meta"),
    );
  $("connections").replaceChildren(
    ...data.sources.map((s) => {
      const status = s.demo
        ? "Sample data"
        : s.error ||
          (s.last_sync
            ? "Last synced " + dateTime(s.last_sync)
            : s.configured
              ? "Awaiting first sync"
              : "Not connected");
      const line = el("div", "", "connection");
      line.append(
        el("span", names[s.source] || s.source),
        el(
          "small",
          s.paused
            ? "Paused"
            : s.count && !s.last_sync && !s.demo
              ? s.count + " records"
              : status,
        ),
      );
      return line;
    }),
  );
}

function updateEndpointLinks() {
  const period = $("period").value;
  $("queryEndpoint").href =
    "/api/query?" + new URLSearchParams({ q: $("question").value, period });
  $("summaryEndpoint").href = "/api/summary?" + new URLSearchParams({ period });
}
$("question").addEventListener("input", updateEndpointLinks);

async function refresh() {
  updateEndpointLinks();
  const version = ++loadVersion;
  try {
    const [data, today, status] = await Promise.all([
      read("/api/summary", { period: $("period").value }),
      read("/api/summary", { period: "today" }),
      read("/api/status", {}),
    ]);
    if (version !== loadVersion) return;
    $("modelChoice").hidden = !status.model;
    const labels = {
      steps: "step",
      commit: "commit",
      plays: "play",
      screen: "screen time",
      events: "calendar event",
    };
    const todayMetrics = Object.entries(labels).map(([key, label]) => {
      const measured = today.days[0].observed.includes(key);
      const value = today.totals[key];
      const display = measured
        ? key === "screen"
          ? hours(value)
          : value.toLocaleString()
        : "—";
      const unit =
        key === "screen" || (measured && value === 1) ? label : label + "s";
      return el("span", display + " " + unit);
    });
    $("todayStrip").replaceChildren(el("b", "Today"), ...todayMetrics);
    $("error").hidden = true;
    render(data);
  } catch (err) {
    if (version !== loadVersion) return;
    $("error").textContent = err.message;
    $("error").hidden = false;
  }
}
$("period").addEventListener("change", () => {
  if ($("question").value === defaultQuestion(lastPeriod))
    $("question").value = defaultQuestion($("period").value);
  lastPeriod = $("period").value;
  queryVersion++;
  $("result").textContent =
    "Ask about time, plays or events in the selected period.";
  refresh();
});
$("query").addEventListener("submit", async (e) => {
  e.preventDefault();
  const version = ++queryVersion;
  try {
    const data = $("useModel").checked
      ? await modelAnswer()
      : await read("/api/query", {
          q: $("question").value,
          period: $("period").value,
        });
    if (version !== queryVersion) return;
    $("result").textContent =
      (data.demo ? "Demo · " : "") +
      shortDate(data.start) +
      " – " +
      shortDate(data.end) +
      " · " +
      data.answer;
  } catch (err) {
    if (version === queryVersion) $("result").textContent = err.message;
  }
});
function markNav() {
  document.querySelectorAll("nav a").forEach((a) => {
    if (a.pathname === location.pathname && !a.hash)
      a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
}
window.addEventListener("hashchange", markNav);
new ResizeObserver(draw).observe($("chart"));
markNav();
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 60000);
function spark(canvas, values) {
  const ctx = canvas.getContext("2d");
  const w = canvas.clientWidth || 100,
    h = canvas.clientHeight || 32;
  canvas.width = w * 2;
  canvas.height = h * 2;
  ctx.scale(2, 2);
  const peak = Math.max(1, ...values),
    step = w / values.length;
  ctx.fillStyle = "#7296bc";
  values.forEach((v, i) => {
    const height = (h * v) / peak;
    ctx.fillRect(i * step, h - height, Math.max(1, step * 0.78), height);
  });
}
async function modelAnswer() {
  const res = await fetch("/api/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dayledger-Local": "1" },
    body: JSON.stringify({
      question: $("question").value,
      period: $("period").value,
      model: true,
    }),
  });
  const body = await res.json();
  if (!res.ok) throw Error(body.error || "Model request failed.");
  return body;
}
