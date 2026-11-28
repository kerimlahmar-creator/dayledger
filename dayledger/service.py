import json
import os
import re
import time
from contextlib import closing
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import analytics, interfaces, openapi, plugins, privacy, sharing, vault
from .automations import run_rules
from .importers import FORMATS, Writer
from .providers import PULL, configured
from .records import KINDS, SLUG, stable_id
from .store import PERIODS, database, summary, timestamp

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
    counts = dict(db.execute("SELECT source,count(*) FROM activity GROUP BY source").fetchall())
    policies = {r["source"]: dict(r) for r in db.execute("SELECT * FROM policy")}
    enabled_live = {r[0] for r in db.execute("SELECT id FROM live_plugins")}
    names = sorted(set(PULL) | set(counts) | set(policies) | enabled_live)
    oauth_sources = {
        r[0] for r in db.execute("SELECT source FROM secrets WHERE name=\x27oauth\x27")
    }
    locked_storage = not demo and vault.encrypted()
    return [
        {
            "source": name,
            "configured": demo
            or name in enabled_live
            or (
                name in oauth_sources
                if locked_storage and name in ("spotify", "strava", "calendar")
                else name in PULL and configured(name)
            ),
            "count": counts.get(name, 0),
            "paused": bool(policies.get(name, {}).get("paused")),
            "retention_days": policies.get(name, {}).get("days"),
            "demo": demo,
            "last_sync": history.get(name, {}).get("success"),
            "error": history.get(name, {}).get("error"),
        }
        for name in names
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
    extended = analytics.extended_question(db, question, period, now)
    if extended:
        return extended
    month, m = analytics.month_from_text(q, date.fromtimestamp(now))
    if month and m.end() == len(q):
        period = month
        q = re.sub(r"\s+in$", "", q[: m.start()].strip())
    q = re.sub(r"^hours\s+", "", q)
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
    unavailable = {
        s["source"] for s in sources if not s["demo"] and not s["last_sync"] and not s.get("count")
    }
    missing = [
        metric
        for metric, v in data.get("values", {}).items()
        if required.get(metric) in unavailable and not v["value"]
    ]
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


ASSETS.update(
    {
        "/primer.css": ("vendor/primer-22.3.3.css", "text/css"),
        "/icons.svg": ("vendor/icons.svg", "image/svg+xml"),
        "/studio": ("studio.html", "text/html"),
        "/studio.js": ("studio.js", "text/javascript"),
        "/studio.css": ("studio.css", "text/css"),
        "/atlas.json": ("atlas.json", "application/json"),
    }
)


def server_zone():
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    key = os.getenv("TZ") or str(Path("/etc/localtime").resolve()).split("/zoneinfo/")[-1]
    try:
        return ZoneInfo(key).key
    except (ValueError, ZoneInfoNotFoundError):
        return None


def metrics_from(params):
    return sharing.selection(
        params.get("metrics", "coding,gaming,plays,commit"), sharing.SHARE_METRICS
    )


def read_route(db, path, p, demo, now):
    period = p.get("period", "this month")
    if path in ("/api/summary", "/api/query", "/api/sources"):
        if path == "/api/summary":
            data = summary(db, period, now)
        elif path == "/api/query":
            data = answer(db, p.get("q", ""), period, now)
        else:
            data = {}
        data.update(demo=demo, sources=source_status(db, demo))
        add_coverage(data, data["sources"])
        return data
    if path in ("/api/events", "/api/music"):
        options = {
            k: p[k] for k in ("since", "until", "source", "kind", "limit", "offset") if k in p
        }
        if path == "/api/music":
            options["kind"] = "plays"
        return analytics.events(db, **options)
    if path == "/api/replay":
        return analytics.replay(
            db, p.get("date", str(date.today())), p.get("limit", 2000), p.get("offset", 0)
        )
    if path == "/api/insights":
        return analytics.insights(db, period, now)
    if path == "/api/weekly":
        return analytics.weekly(db, now)
    if path == "/api/review":
        return analytics.recap(db, p.get("period", "this year"), now)
    if path == "/api/heatmap":
        metric = p.get("kind", "coding")
        if metric not in KINDS | {"workout_count", "all"}:
            raise ValueError("Unknown activity type.")
        s = summary(db, p.get("period", "this year"), now)
        counts = (
            dict(
                db.execute(
                    "SELECT date(ts,'unixepoch','localtime'),count(*) FROM activity WHERE ts>=? AND ts<? GROUP BY 1",
                    analytics.bounds(s["start"], s["end"]),
                )
            )
            if metric == "all"
            else {}
        )
        return {
            "kind": metric,
            "days": [
                {
                    "date": d["date"],
                    "value": counts.get(d["date"], 0) if metric == "all" else d[metric],
                }
                for d in s["days"]
            ],
        }
    if path == "/api/map":
        lo, hi = analytics.bounds(p.get("since"), p.get("until"))
        offset = int(p.get("offset", 0))
        if offset < 0:
            raise ValueError("Use a nonnegative offset.")
        rows = db.execute(
            """SELECT l.*,EXISTS(SELECT 1 FROM photos p WHERE p.source=l.source AND p.external_id=l.external_id) AS has_photo
            FROM ledger l WHERE kind IN ('place','photo') AND ts>=? AND ts<? ORDER BY ts,source,external_id LIMIT 2001 OFFSET ?""",
            (lo, hi, offset),
        ).fetchall()
        from .records import event

        return {
            "points": [event(r) for r in rows[:2000]],
            "next_offset": offset + 2000 if len(rows) > 2000 else None,
        }
    if path == "/api/catalog":
        return {
            "file": FORMATS,
            "marketplace": plugins.catalog(db),
            "kinds": sorted(KINDS),
            "live": sorted(PULL),
        }
    if path == "/api/comparison":
        return sharing.projection(db, metrics_from(p), period, now)
    if path == "/api/status":
        return {
            "demo": demo,
            "vault": False if demo else vault.encrypted(),
            "today": str(date.fromtimestamp(now)),
            "timezone": server_zone(),
            "model": bool(os.getenv("DAYLEDGER_OLLAMA_MODEL")),
            "version": "0.2.0",
        }
    raise LookupError


def write_route(db, path, p, demo, now):
    if path == "/graphql":
        return interfaces.graphql_api(db, p, now)
    if path == "/api/sql":
        return interfaces.sql(db, p.get("query", ""))
    if path == "/api/ask":
        q = p.get("question", "")
        if not isinstance(q, str) or not 1 <= len(q) <= 1000:
            raise ValueError("Enter a question under 1000 characters.")
        period = p.get("period", "this month")
        if p.get("model"):
            s = summary(db, period, now)
            context = {
                "range": [s["start"], s["end"]],
                "totals": s["totals"],
                "daily": s["days"][-31:],
                "recent": s["recent"],
            }
            return {"answer": analytics.ask_local(q, context), "start": s["start"], "end": s["end"]}
        return read_route(db, "/api/query", {"q": q, "period": period}, demo, now)
    if path == "/api/entry":
        kind = p.get("kind")
        title = p.get("title", "")
        if (
            kind not in ("note", "mood", "journal")
            or not isinstance(title, str)
            or not title.strip()
            or len(title) > 2000
        ):
            raise ValueError("Choose mood, note or journal and enter up to 2000 characters.")
        ts = timestamp(p["time"]) if p.get("time") else now
        with db:
            key = Writer(db).put("manual", kind, title.strip(), ts, key=stable_id(kind, title, ts))
        if not key:
            raise ValueError("Entry blocked by the manual source policy.")
        return {"saved": key}
    if path == "/api/retention":
        return privacy.retention(db, p["source"], p.get("days"))
    if path == "/api/forget":
        if p.get("confirm") != p.get("source") or not p.get("source"):
            raise ValueError("Type the source ID to confirm.")
        return privacy.forget(db, p["source"], demo)
    if path == "/api/plugin/install":
        path_id = p.get("id", "")
        if not SLUG.fullmatch(path_id):
            raise ValueError("Invalid connector ID.")
        item = next((m for m in plugins.catalog(db) if m["id"] == path_id), None)
        if not item:
            raise ValueError("Choose a catalog item.")
        item.pop("installed", None)
        with db:
            return {"installed": plugins.install(db, item)}
    if path == "/api/compare":
        own = sharing.projection(db, metrics_from(p), p.get("period", "this month"), now)
        return {"rows": sharing.compare(own, p["friend"])}
    if path == "/api/rules/preview":
        return {"rules": run_rules(db, now, False)}
    raise LookupError


def serve(port, demo):
    class Handler(BaseHTTPRequestHandler):
        def headers_for(self, code, mime, length=None, filename=None):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            if length is not None:
                self.send_header("Content-Length", str(length))
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()

        def reply(self, code, value, mime="application/json", filename=None):
            body = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.headers_for(code, mime, len(body), filename)
            self.wfile.write(body)

        def log_message(self, *args):
            pass

        def handle_api(self, write):
            host = self.headers.get("Host", "")
            if host not in (
                f"127.0.0.1:{self.server.server_port}",
                f"localhost:{self.server.server_port}",
            ):
                return self.reply(403, {"error": "Use the local server address."})
            request = urlsplit(self.path)
            path = request.path
            try:
                if not write and path in ASSETS:
                    name, mime = ASSETS[path]
                    return self.reply(200, (STATIC / name).read_bytes(), mime)
                p = {k: v[0] for k, v in parse_qs(request.query, max_num_fields=40).items()}
                if write and path == "/api/import":
                    if (
                        self.headers.get("Origin") not in (None, "http://" + host)
                        or self.headers.get("X-Dayledger-Local") != "1"
                        or self.headers.get_content_type() != "application/octet-stream"
                    ):
                        return self.reply(403, {"error": "Use the local file import form."})
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 24 * 1024 * 1024:
                        return self.reply(
                            413, {"error": "Use the import CLI for files larger than 24 MiB."}
                        )
                    from .importers import import_file

                    payload = self.rfile.read(size)
                    if len(payload) != size:
                        raise ValueError("Incomplete upload.")
                    with closing(database(demo)) as db, privacy.sync_lock(), db:
                        result = import_file(
                            db, p["format"], Path(p.get("name", "upload")).name, content=payload
                        )
                    return self.reply(200, result)
                if write:
                    if (
                        self.headers.get("Origin") not in (None, "http://" + host)
                        or self.headers.get_content_type() != "application/json"
                        or self.headers.get("X-Dayledger-Local") != "1"
                    ):
                        return self.reply(
                            403,
                            {"error": "Send a same-origin JSON request with X-Dayledger-Local: 1."},
                        )
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 128 * 1024:
                        return self.reply(413, {"error": "Use a JSON body under 128 KiB."})
                    p = json.loads(self.rfile.read(size))
                    if not isinstance(p, dict):
                        raise ValueError("Use a JSON object.")
                now = int(time.time())
                with closing(database(demo)) as db:
                    if not write and path == "/api/export":
                        fmt = p.get("format", "json")
                        if fmt not in ("csv", "json"):
                            raise ValueError("Choose CSV or JSON.")
                        self.headers_for(
                            200,
                            "text/csv" if fmt == "csv" else "application/json",
                            filename="dayledger." + fmt,
                        )
                        self.wfile.writelines(interfaces.export_chunks(db, fmt))
                        return
                    if not write and path == "/api/photo":
                        row = db.execute(
                            "SELECT jpeg FROM photos WHERE source=? AND external_id=?",
                            (p.get("source"), p.get("id")),
                        ).fetchone()
                        if not row:
                            raise LookupError
                        return self.reply(200, row[0], "image/jpeg")
                    if not write and path in ("/api/review.html", "/api/widget.svg"):
                        projection = sharing.projection(
                            db, metrics_from(p), p.get("period", "this year"), now
                        )
                        if path.endswith(".html"):
                            return self.reply(
                                200, sharing.page(projection), "text/html", "dayledger-review.html"
                            )
                        return self.reply(
                            200, sharing.widget(projection), "image/svg+xml", "dayledger.svg"
                        )
                    if not write and path == "/api/openapi.json":
                        return self.reply(200, openapi.description())
                    result = (
                        write_route(db, path, p, demo, now)
                        if write
                        else read_route(db, path, p, demo, now)
                    )
                self.reply(200, result)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                self.reply(400, {"error": str(exc)[:300]})
            except LookupError:
                self.reply(404, {"error": "Unknown route or record."})
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                print("Request failed:", type(exc).__name__, flush=True)
                self.reply(500, {"error": "Could not complete the local operation."})

        def do_GET(self):
            self.handle_api(False)

        def do_POST(self):
            self.handle_api(True)

    bind = "0.0.0.0" if os.environ.get("DAYLEDGER_CONTAINER") == "1" else "127.0.0.1"
    with ThreadingHTTPServer((bind, port), Handler) as server:
        print(
            f"Dayledger {'demo' if demo else 'live'} · http://127.0.0.1:{server.server_port}",
            flush=True,
        )
        server.serve_forever()
