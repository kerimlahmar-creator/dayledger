import json
import re
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .providers import configured
from .store import PERIODS, SOURCES, database, summary

STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
MEASURES = {
    "gaming": ("gaming time recorded", "hours"),
    "coding": ("coding time logged", "hours"),
    "plays": ("Spotify plays", "count"),
    "workouts": ("workout moving time", "hours"),
    "workout_count": ("workouts", "count"),
    "events": ("calendar events", "count"),
    "github": ("GitHub events", "count"),
}
TOPICS = {
    "gaming": r"(?:gam(?:e|ed|ing)|play(?:ed)?(?: games)?|steam)",
    "coding": r"(?:cod(?:e|ed|ing)|programming)",
    "plays": r"(?:spotify plays|tracks|songs)",
    "workouts": r"(?:work out|workouts?|exercise|fitness|train(?:ing)?)",
    "events": r"calendar events",
    "github": r"github events",
}
PATTERN = "|".join(f"(?P<{key}>{pattern})" for key, pattern in TOPICS.items())


def source_status(db, demo):
    history = {row["source"]: dict(row) for row in db.execute("SELECT * FROM sync")}
    return [
        {
            "source": name,
            "configured": demo or configured(name),
            "demo": demo,
            "last_sync": history.get(name, {}).get("success"),
            "error": history.get(name, {}).get("error"),
        }
        for name in SOURCES
    ]


def answer(db, question, default_period, now):
    q = re.sub(r"[?.!,]", "", question.strip().lower())
    q = " ".join(q.split())
    period = default_period
    for candidate in PERIODS:
        if q.endswith(" " + candidate):
            period = candidate
            q = q[: -len(candidate)].strip()
            break
    prefix = r"^(?:(?:how (?:much time|long|many (?:hours|minutes)) (?:did i |have i |was i )?)|(?:how many )|(?:compare )|(?:show (?:me )?)|(?:time spent ))"
    body = re.sub(prefix, "", q)
    body = re.sub(r" (?:did i (?:play|have|listen to)|did i log)$", "", body)
    parts = re.split(r" (?:vs|versus|and|compared to) ", body)
    matches = [re.fullmatch(PATTERN, part) for part in parts]
    if len(parts) > 2 or not all(matches):
        raise ValueError(
            "Try “How many hours did I game vs. code this month?” or “How many Spotify plays this week?”"
        )
    keys = list(dict.fromkeys(match.lastgroup for match in matches))
    asks_count = q.startswith("how many ") and not q.startswith(
        ("how many hours ", "how many minutes ")
    )
    asks_duration = q.startswith(
        ("how long ", "how much time ", "how many hours ", "how many minutes ")
    )
    if asks_count:
        keys = ["workout_count" if k == "workouts" else k for k in keys]
    if (asks_duration and any(MEASURES[k][1] == "count" for k in keys)) or (
        asks_count and any(MEASURES[k][1] != "count" for k in keys)
    ):
        raise ValueError(
            "Ask for gaming, coding or workout time, or a count of plays, workouts or events."
        )
    data = summary(db, period, now)
    values, phrases = {}, []
    for key in keys:
        label, unit = MEASURES[key]
        value = data["totals"][key]
        if unit == "hours":
            if "minutes" in q:
                value, unit = round(value / 60, 1), "minutes"
            else:
                value = round(value / 3600, 2)
        values[key] = {"value": value, "unit": unit}
        phrases.append(
            f"{value:g} h {label}"
            if unit == "hours"
            else f"{value:g} min {label}"
            if unit == "minutes"
            else f"{value} {label}"
        )
    return {
        "answer": " · ".join(phrases),
        "values": values,
        "period": period,
        "start": data["start"],
        "end": data["end"],
    }


def add_coverage(data, sources):
    required = {
        "gaming": "steam",
        "plays": "spotify",
        "github": "github",
        "workouts": "strava",
        "workout_count": "strava",
        "events": "calendar",
    }
    unavailable = {s["source"] for s in sources if not s["demo"] and not s["last_sync"]}
    missing = [metric for metric in data.get("values", {}) if required.get(metric) in unavailable]
    if missing:
        for metric in missing:
            data["values"][metric]["value"] = None
        labels = ", ".join(required[m] for m in missing)
        data["answer"] = f"Awaiting the first {labels} sync. " + " · ".join(
            f"{v['value']:g} {v['unit']} {MEASURES[m][0]}"
            for m, v in data["values"].items()
            if m not in missing
        )
        data["answer"] = data["answer"].strip()


def serve(port, demo):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, value, mime="application/json"):
            body = json.dumps(value).encode() if mime == "application/json" else value
            self.send_response(code)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

        def do_GET(self):
            host = self.headers.get("Host", "")
            if host not in (
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            ):
                return self.reply(403, {"error": "Use the local server address."})
            request = urlsplit(self.path)
            if request.path in ASSETS:
                name, mime = ASSETS[request.path]
                return self.reply(200, (STATIC / name).read_bytes(), mime)
            params = parse_qs(request.query)
            period = params.get("period", ["this month"])[0]
            now = int(time.time())
            try:
                with closing(database(demo)) as db:
                    if request.path == "/api/summary":
                        data = summary(db, period, now)
                    elif request.path == "/api/query":
                        data = answer(db, params.get("q", [""])[0], period, now)
                    elif request.path == "/api/sources":
                        data = {}
                    else:
                        return self.reply(404, {"error": "Unknown route."})
                    data.update(demo=demo, sources=source_status(db, demo))
                    add_coverage(data, data["sources"])
                self.reply(200, data)
            except ValueError as error:
                self.reply(400, {"error": str(error)})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        print(
            f"Dayledger {'demo' if demo else 'live'} · http://127.0.0.1:{server.server_port}",
            flush=True,
        )
        server.serve_forever()
    finally:
        server.server_close()
