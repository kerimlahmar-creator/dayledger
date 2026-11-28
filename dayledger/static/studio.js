"use strict";
const $ = (id) => document.getElementById(id);
const tag = (name, text = "", cls = "") => {
  const n = document.createElement(name);
  n.textContent = text;
  if (cls) n.className = cls;
  return n;
};
const option = (value, label) => new Option(label, value);
const pretty = (k) =>
  ({
    github: "GitHub events",
    commit: "Commits",
    plays: "Music plays",
    steps: "Steps",
    screen: "Screen time",
    workouts: "Workout time",
    workout_count: "Workouts",
    reading: "Books finished",
    events: "Calendar events",
    gaming: "Gaming",
    coding: "Coding",
    sleep: "Sleep",
  })[k] || k;
const number = (k, v) =>
  ["gaming", "coding", "screen", "sleep", "workouts"].includes(k)
    ? (v / 3600).toLocaleString(undefined, { maximumFractionDigits: 1 }) + " h"
    : Number(v).toLocaleString();
const names = {
  replay: "Life replay",
  insights: "Patterns & habits",
  review: "Year in review",
  data: "Sources & privacy",
  developer: "Developer tools",
};
const shareKeys = [
  "coding",
  "gaming",
  "plays",
  "commit",
  "reading",
  "workout_count",
];
let status = {},
  catalog = {},
  sources = [],
  dayData = {},
  points = [],
  atlas = [],
  shown = [],
  playing = null,
  renderVersion = 0,
  reviewPeriod = "",
  selectedPin = null;
const url = (path, p = {}) => path + "?" + new URLSearchParams(p);
async function read(path, p = {}) {
  const r = await fetch(url(path, p));
  const x = await r.json();
  if (!r.ok) throw Error(x.error || "Request failed");
  return x;
}
async function post(path, body) {
  const r = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Dayledger-Local": "1" },
    body: JSON.stringify(body),
  });
  const x = await r.json();
  if (!r.ok) throw Error(x.error || "Request failed");
  return x;
}
function guard(fn) {
  return async (e) => {
    if (e?.preventDefault) e.preventDefault();
    $("failure").hidden = true;
    try {
      await fn(e);
    } catch (err) {
      $("failure").textContent = err.message;
      $("failure").hidden = false;
    }
  };
}
function signal(title, value) {
  const line = tag("div", "", "signal");
  line.append(tag("span", title), tag("small", value));
  return line;
}
function lane(title, value) {
  const n = tag("div", "", "lane");
  n.append(tag("small", title), tag("strong", value));
  return n;
}
function clock(ts) {
  return new Date(ts * 1000).toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    ...(status.timezone ? { timeZone: status.timezone } : {}),
  });
}
function previousDay(iso) {
  const d = new Date(iso + "T12:00:00Z");
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}
function stop() {
  clearInterval(playing);
  playing = null;
  $("play").textContent = "Play day";
}
async function allPages(path, p, key) {
  let result = [],
    page,
    offset = 0;
  do {
    page = await read(path, { ...p, offset });
    result.push(...page[key]);
    offset = page.next_offset;
  } while (offset !== null);
  return [result, page];
}
async function loadReplay() {
  stop();
  const version = ++renderVersion;
  const date = $("replayDay").value;
  if (!date) return;
  const [[entries, meta], [pins]] = await Promise.all([
    allPages("/api/replay", { date }, "events"),
    allPages("/api/map", { since: date, until: date }, "points"),
  ]);
  if (version !== renderVersion) return;
  dayData = { ...meta, events: entries };
  points = pins;
  selectedPin = null;
  $("scrub").max = Math.floor((meta.end - meta.start - 1) / 60);
  $("scrub").value = Math.min(660, Number($("scrub").max));
  $("nEvents").textContent = entries.length + " entries";
  $("timeline").replaceChildren(
    ...entries.map((e, i) => {
      const n = signal(e.title, clock(e.ts) + " · " + e.source);
      n.dataset.index = i;
      return n;
    }),
  );
  if (!entries.length)
    $("timeline").append(
      tag("p", "No recorded activity for this day.", "hint"),
    );
  position();
}
function position() {
  if (!dayData.events) return;
  const t = dayData.start + Number($("scrub").value) * 60;
  $("clock").textContent = clock(t);
  $("scrub").setAttribute("aria-valuetext", clock(t));
  const before = dayData.events.filter((e) => e.ts <= t);
  const last = (kinds, active) => {
    for (let i = before.length - 1; i >= 0; i--) {
      const e = before[i];
      if (kinds.includes(e.kind) && (!active || e.ts + e.seconds > t))
        return e.title;
    }
    return "—";
  };
  $("lanes").replaceChildren(
    lane("Latest music", last(["plays", "podcast"])),
    lane("Coding session", last(["coding"], true)),
    lane("Latest game", last(["gaming", "presence"])),
    lane("Latest place", last(["place"])),
  );
  for (const n of $("timeline").querySelectorAll("[data-index]"))
    n.className =
      "signal " + (dayData.events[n.dataset.index].ts <= t ? "past" : "future");
  shown = points.filter((p) => p.ts <= t);
  $("point").replaceChildren(
    ...shown.map((p, i) => option(String(i), clock(p.ts) + " · " + p.title)),
  );
  if (!shown.length) $("point").append(option("", "No pins yet"));
  if (selectedPin === null || selectedPin >= shown.length)
    $("point").value = String(shown.length - 1);
  else $("point").value = String(selectedPin);
  photo();
  drawMap();
}
function photo() {
  const p = shown[Number($("point").value)];
  $("photoView").replaceChildren();
  if (!p) return;
  $("photoView").append(
    tag(
      "p",
      p.data.lat.toFixed(4) + "°, " + p.data.lon.toFixed(4) + "°",
      "hint",
    ),
  );
  if (p.has_photo) {
    const img = document.createElement("img");
    img.src = url("/api/photo", { source: p.source, id: p.external_id });
    img.alt = p.title;
    $("photoView").append(img);
  }
}
let pinPositions = [];
function drawMap() {
  const canvas = $("map"),
    w = canvas.clientWidth,
    h = canvas.clientHeight;
  if (!w || !h) return;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const c = canvas.getContext("2d");
  c.scale(dpr, dpr);
  let cx = 0,
    cy = 0,
    width = 360,
    height = 180;
  if (shown.length && !$("world").checked) {
    const lons = shown.map((p) => p.data.lon),
      lats = shown.map((p) => p.data.lat);
    const a = Math.min(...lons),
      b = Math.max(...lons),
      d = Math.min(...lats),
      e = Math.max(...lats);
    cx = (a + b) / 2;
    cy = (d + e) / 2;
    width = Math.max(0.008, (b - a) * 1.65);
    height = Math.max(0.006, (e - d) * 1.65);
  }
  const scale = Math.min(w / width, h / height),
    xy = (lon, lat) => [(lon - cx) * scale + w / 2, (cy - lat) * scale + h / 2];
  c.fillStyle = "#dae7e6";
  c.fillRect(0, 0, w, h);
  c.fillStyle = "#c5d7bc";
  c.strokeStyle = "#9bb5a5";
  c.lineWidth = 0.7;
  for (const ring of atlas) {
    c.beginPath();
    ring.forEach(([lon, lat], i) => {
      const p = xy(lon, lat);
      if (i) c.lineTo(...p);
      else c.moveTo(...p);
    });
    c.closePath();
    c.fill();
    c.stroke();
  }
  c.strokeStyle = "#78988a";
  c.setLineDash([3, 4]);
  c.beginPath();
  pinPositions = shown.map((p, i) => {
    const v = xy(p.data.lon, p.data.lat);
    if (i) c.lineTo(...v);
    else c.moveTo(...v);
    return v;
  });
  c.stroke();
  c.setLineDash([]);
  pinPositions.forEach(([x, y], i) => {
    c.beginPath();
    c.arc(x, y, Number($("point").value) === i ? 8 : 5, 0, Math.PI * 2);
    c.fillStyle = shown[i].kind === "photo" ? "#b45e29" : "#22634e";
    c.fill();
    c.strokeStyle = "white";
    c.lineWidth = 2;
    c.stroke();
  });
}
$("map").onclick = (e) => {
  const rect = $("map").getBoundingClientRect();
  const idx = pinPositions.findIndex(
    ([x, y]) =>
      Math.hypot(x - (e.clientX - rect.left), y - (e.clientY - rect.top)) < 12,
  );
  if (idx >= 0) {
    selectedPin = idx;
    $("point").value = idx;
    photo();
    drawMap();
  }
};
$("point").onchange = () => {
  selectedPin = Number($("point").value);
  photo();
  drawMap();
};
$("world").onchange = drawMap;
$("scrub").oninput = () => {
  selectedPin = null;
  position();
};
$("replayDay").onchange = guard(loadReplay);
$("play").onclick = () => {
  if (playing) {
    stop();
    return;
  }
  if (Number($("scrub").value) >= Number($("scrub").max)) $("scrub").value = 0;
  $("play").textContent = "Pause";
  playing = setInterval(() => {
    const next = Math.min(
      Number($("scrub").value) + 15,
      Number($("scrub").max),
    );
    $("scrub").value = next;
    selectedPin = null;
    position();
    if (next >= Number($("scrub").max)) stop();
  }, 230);
};
new ResizeObserver(drawMap).observe($("map"));

async function loadHeat() {
  const kind = $("heatKind").value;
  const data = await read("/api/heatmap", { kind, period: "this year" });
  const max = Math.max(1, ...data.days.map((d) => d.value));
  $("heat").replaceChildren();
  const pad = (new Date(data.days[0].date + "T12:00:00Z").getUTCDay() + 6) % 7;
  for (let i = 0; i < pad; i++) $("heat").append(tag("span"));
  data.days.forEach((d) => {
    const b = tag("button");
    b.className = "l" + Math.ceil((4 * d.value) / max);
    b.title = d.date + " · " + number(kind, d.value);
    b.setAttribute("aria-label", b.title);
    b.onclick = () => {
      $("replayDay").value = d.date;
      location.hash = "replay";
    };
    $("heat").append(b);
  });
  $("heatInfo").textContent =
    data.days[0].date +
    " – " +
    data.days[data.days.length - 1].date +
    " · Choose a day to replay it.";
}
async function loadInsights() {
  const period = $("analysisPeriod").value;
  const [r, w] = await Promise.all([
    read("/api/insights", { period }),
    read("/api/weekly"),
    loadHeat(),
  ]);
  $("patterns").replaceChildren(
    ...r.patterns.map((p) => signal(p.text, "r = " + p.r)),
  );
  for (const group of r.comparisons || [])
    $("patterns").append(signal(group.text, "Group comparison"));
  if (!r.patterns.length && !r.comparisons?.length)
    $("patterns").append(
      tag("p", "No pairs met the sample and correlation thresholds.", "hint"),
    );
  $("method").textContent = r.method;
  $("weekly").textContent = w.text;
  $("weekDates").textContent = w.start + " – " + w.end + " · " + w.author;
  $("streaks").replaceChildren(
    ...Object.entries(r.streaks).map(([k, v]) =>
      signal(pretty(k), v.current + " days at period end · best " + v.best),
    ),
  );
  $("alerts").replaceChildren(
    ...(r.alerts.length ? r.alerts : ["No alerts for this period."]).map((t) =>
      tag("p", t, "hint"),
    ),
  );
}
$("analysisPeriod").onchange = guard(loadInsights);
$("heatKind").onchange = guard(loadHeat);
function selectedMetrics() {
  return [...$("shareChoices").querySelectorAll("input:checked")].map(
    (x) => x.value,
  );
}
function shareLinks() {
  const keys = selectedMetrics();
  for (const [id, path] of [
    ["downloadReview", "/api/review.html"],
    ["downloadWidget", "/api/widget.svg"],
    ["downloadCompare", "/api/comparison"],
  ]) {
    const a = $(id);
    if (keys.length) {
      a.href = url(path, { period: reviewPeriod, metrics: keys.join(",") });
      a.removeAttribute("aria-disabled");
    } else {
      a.removeAttribute("href");
      a.setAttribute("aria-disabled", "true");
    }
  }
}
async function loadReview() {
  const year = $("year").value;
  if (!/^\d{4}$/.test(year)) throw Error("Enter a four-digit year.");
  const r = await read("/api/review", { period: year });
  reviewPeriod = year;
  $("reviewHeadline").textContent = year + " in " + r.days + " recorded days";
  $("reviewText").textContent = r.text;
  $("reviewTotals").replaceChildren(
    ...["coding", "gaming", "plays", "steps"].map((k) =>
      lane(pretty(k), number(k, r.totals[k])),
    ),
  );
  $("highlights").replaceChildren(
    ...Object.entries(r.top).map(([k, v]) => signal(pretty(k), v.title)),
  );
  if (!Object.keys(r.top).length)
    $("highlights").append(
      tag("p", "No recorded highlights for this year.", "hint"),
    );
  $("comparison").replaceChildren();
  shareLinks();
}
$("makeReview").onclick = guard(loadReview);
$("shareChoices").onchange = shareLinks;
$("friend").onchange = guard(async () => {
  const file = $("friend").files[0];
  if (!file) return;
  if (file.size > 65536) throw Error("Choose a comparison JSON under 64 KiB.");
  const { rows } = await post("/api/compare", {
    friend: JSON.parse(await file.text()),
    period: reviewPeriod,
    metrics: selectedMetrics(),
  });
  $("comparison").replaceChildren(
    ...rows.map((r) =>
      signal(
        pretty(r.metric),
        "You " +
          number(r.metric, r.yours) +
          " · Friend " +
          number(r.metric, r.theirs),
      ),
    ),
  );
  if (!rows.length)
    $("comparison").append(
      tag("p", "No metrics selected by both people.", "hint"),
    );
});
async function loadData() {
  [catalog, { sources }] = await Promise.all([
    read("/api/catalog"),
    read("/api/sources"),
  ]);
  const old = $("format").value;
  $("format").replaceChildren(
    ...Object.keys(catalog.file).map((k) => option(k, k)),
    ...catalog.marketplace
      .filter((m) => m.installed)
      .map((m) => option(m.id, m.name)),
  );
  if ([...$("format").options].some((o) => o.value === old))
    $("format").value = old;
  formatHelp();
  $("market").replaceChildren(
    ...catalog.marketplace.map((m) => {
      const line = signal(m.name, m.description);
      const b = tag("button", m.installed ? "Installed" : "Install");
      b.className = "btn btn-sm";
      b.disabled = m.installed;
      b.onclick = guard(async () => {
        await post("/api/plugin/install", { id: m.id });
        await loadData();
      });
      line.append(b);
      return line;
    }),
  );
  const oldSource = $("privacySource").value;
  $("privacySource").replaceChildren(
    ...sources.map((s) =>
      option(
        s.source,
        s.source + " · " + s.count + " records" + (s.paused ? " · paused" : ""),
      ),
    ),
  );
  if (sources.some((x) => x.source === oldSource))
    $("privacySource").value = oldSource;
  $("keepDays").value =
    sources.find((s) => s.source === $("privacySource").value)
      ?.retention_days || "";
  $("vaultState").textContent = status.demo
    ? "Demo profile"
    : status.vault
      ? "Password-unlocked vault"
      : "Legacy SQLite profile";
}
function formatHelp() {
  $("formatHelp").textContent =
    (catalog.file[$("format").value] || "Installed connector") +
    " · Browser limit 24 MiB. Larger files use the import command.";
}
$("format").onchange = formatHelp;
$("importForm").onsubmit = guard(async () => {
  const f = $("importFile").files[0];
  if (!f) return;
  if (f.size > 24 * 1024 * 1024)
    throw Error("Use python -m dayledger import for files over 24 MiB.");
  const res = await fetch(
    url("/api/import", { format: $("format").value, name: f.name }),
    {
      method: "POST",
      headers: {
        "X-Dayledger-Local": "1",
        "Content-Type": "application/octet-stream",
      },
      body: f,
    },
  );
  const data = await res.json();
  if (!res.ok) throw Error(data.error);
  $("importResult").textContent =
    Object.entries(data.processed)
      .map(([s, n]) => n + " processed from " + s)
      .join(" · ") || "No supported entries processed.";
  if (data.skipped_by_policy)
    $("importResult").textContent +=
      " · " + data.skipped_by_policy + " skipped by policy.";
  await loadData();
});
$("manualForm").onsubmit = guard(async () => {
  await post("/api/entry", {
    kind: $("entryKind").value,
    title: $("entryText").value,
  });
  $("entryText").value = "";
  $("entryResult").textContent = "Entry saved.";
  await loadData();
});
$("privacySource").onchange = () => {
  $("keepDays").value =
    sources.find((s) => s.source === $("privacySource").value)
      ?.retention_days || "";
  $("confirmForget").value = "";
};
$("saveRetention").onclick = guard(async () => {
  const source = $("privacySource").value,
    days = $("keepDays").value;
  if (
    days &&
    !confirm(
      "Apply the " +
        days +
        "-day retention rule to " +
        source +
        " and remove older entries?",
    )
  )
    return;
  const r = await post("/api/retention", {
    source,
    days: days ? Number(days) : null,
  });
  $("privacyResult").textContent = r.expired + " expired entries removed.";
  await loadData();
});
$("forget").onclick = guard(async () => {
  const r = await post("/api/forget", {
    source: $("privacySource").value,
    confirm: $("confirmForget").value,
  });
  $("privacyResult").textContent =
    r.deleted + " entries removed. " + r.source + " paused.";
  $("confirmForget").value = "";
  await loadData();
});
$("sqlForm").onsubmit = guard(async () => {
  const r = await post("/api/sql", { query: $("sqlQuery").value });
  const table = tag("table");
  for (const [i, row] of [r.columns, ...r.rows].entries()) {
    const tr = tag("tr");
    tr.append(...row.map((v) => tag(i ? "td" : "th", String(v ?? ""))));
    table.append(tr);
  }
  $("sqlResult").replaceChildren(table);
  if (r.truncated) $("sqlResult").append(tag("p", "First 200 rows."));
});
$("gqlForm").onsubmit = guard(async () => {
  $("gqlResult").textContent = JSON.stringify(
    await post("/graphql", { query: $("gqlQuery").value }),
    null,
    2,
  );
});
$("rulesPreview").onclick = guard(async () => {
  const r = await post("/api/rules/preview", {});
  $("ruleResult").textContent = Object.keys(r.rules).length
    ? JSON.stringify(r.rules, null, 2)
    : "No rules configured. Set DAYLEDGER_RULES to your rules file.";
});
async function show() {
  stop();
  const key = Object.hasOwn(names, location.hash.slice(1))
    ? location.hash.slice(1)
    : "replay";
  for (const n of document.querySelectorAll(".view")) n.hidden = n.id !== key;
  for (const a of document.querySelectorAll(".rail nav a")) {
    if (a.hash === "#" + key) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  $("title").textContent = names[key];
  document.title = "Dayledger · " + names[key];
  $("failure").hidden = true;
  if (key === "replay") await loadReplay();
  else if (key === "insights") await loadInsights();
  else if (key === "review") await loadReview();
  else if (key === "data") await loadData();
}
guard(async () => {
  [status, catalog, atlas] = await Promise.all([
    read("/api/status"),
    read("/api/catalog"),
    read("/atlas.json"),
  ]);
  $("mode").textContent = status.demo ? "Demo data" : "Local data";
  $("replayDay").value = previousDay(status.today);
  $("year").value = status.today.slice(0, 4);
  $("heatKind").replaceChildren(
    ...["coding", "all", ...catalog.kinds.filter((k) => k !== "coding")].map(
      (k) => option(k, pretty(k)),
    ),
  );
  $("shareChoices").replaceChildren(
    ...shareKeys.map((k) => {
      const l = tag("label");
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = k;
      box.checked = ["coding", "gaming"].includes(k);
      l.append(box, " " + pretty(k));
      return l;
    }),
  );
  $("mcpCommand").textContent =
    "python -m dayledger mcp " +
    (status.demo ? "--demo " : "") +
    "--sources github,spotify";
  window.addEventListener("hashchange", guard(show));
  await show();
})();
