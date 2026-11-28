"""Projection used by the separate opt-in share listener and downloadable artifacts."""

import html
import json
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from .analytics import LABELS, quantity
from .store import database, summary

SHARE_METRICS = ("gaming", "coding", "plays", "commit", "reading", "workout_count")
NOW_FIELDS = ("music", "game", "commit")


def selection(value, choices):
    parts = value.split(",") if isinstance(value, str) else value
    if not isinstance(parts, (list, tuple)) or any(p not in choices for p in parts):
        raise ValueError("Choose from " + ", ".join(choices) + ".")
    return list(dict.fromkeys(parts))


def projection(db, metrics, period, now, fields=()):
    chosen = selection(metrics, SHARE_METRICS)
    approved = selection(fields, NOW_FIELDS)
    s = summary(db, period, now)
    result = {
        "format": "dayledger-share/1",
        "start": s["start"],
        "end": s["end"],
        "metrics": {k: s["totals"][k] for k in chosen},
    }
    if approved:
        state = {}
        for key in approved:
            if key == "commit":
                row = db.execute(
                    "SELECT title,ts FROM activity WHERE kind='commit' AND ts<=? ORDER BY ts DESC LIMIT 1",
                    (now,),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT title,ts FROM now_state WHERE source=? AND expires>?",
                    ("spotify" if key == "music" else "steam", now),
                ).fetchone()
            state[key] = dict(row) if row else None
        result["now"] = state
    return result


def compare(own, friend):
    if (
        not isinstance(friend, dict)
        or friend.get("format") != "dayledger-share/1"
        or not isinstance(friend.get("metrics"), dict)
    ):
        raise ValueError("Choose a Dayledger comparison JSON.")
    if (own["start"], own["end"]) != (friend.get("start"), friend.get("end")):
        raise ValueError("Select the same date range as the shared comparison.")
    rows = []
    for k, v in own["metrics"].items():
        other = friend["metrics"].get(k)
        if type(other) != int or not 0 <= other < 10**15:
            continue
        rows.append({"metric": k, "yours": v, "theirs": other, "difference": v - other})
    return rows


def page(data, title="Year in review"):
    esc = html.escape
    cards = "".join(
        f"<article><h2>{esc(LABELS[k])}</h2><strong>{esc(quantity(k, v))}</strong></article>"
        for k, v in data["metrics"].items()
    )
    states = "".join(
        f"<p><b>{esc(k.title())}</b> · {esc(v['title']) if v else 'No recent observation'}</p>"
        for k, v in data.get("now", {}).items()
    )
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Dayledger · {esc(title)}</title>
<style>html{{color-scheme:dark;background:#0d1117;color:#e6edf3;font:17px system-ui}}main{{max-width:52rem;margin:8vh auto;padding:1.5rem}}h1{{font-size:clamp(3rem,8vw,6rem);letter-spacing:-.06em;margin:.4em 0}}section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(11rem,1fr));gap:.8rem}}article{{background:#111820;border:1px solid #303943;border-radius:.45rem;padding:1.2rem}}h2{{font-size:1rem;font-weight:500}}strong{{font-size:2.6rem}}small{{color:#67cfca;font:14px ui-monospace,monospace}}</style>
<main><small>Dayledger</small><h1>{esc(title)}</h1><p>{esc(data["start"])} – {esc(data["end"])}</p>{states}<section>{cards}</section></main></html>""".encode()


def widget(data):
    items = list(data["metrics"].items())
    height = 48 + 28 * len(items)
    lines = "".join(
        f'<text x="14" y="{52 + 28 * i}">{html.escape(LABELS[k])} · {html.escape(quantity(k, v))}</text>'
        for i, (k, v) in enumerate(items)
    )
    return f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="Dayledger activity totals" width="280" height="{height}" viewBox="0 0 280 {height}"><rect width="100%" height="100%" rx="6" fill="#111820"/><g fill="#e6edf3" font-family="monospace" font-size="15"><text x="14" y="24" font-weight="bold">Dayledger</text>{lines}</g></svg>'.encode()


def share_server(port, bind, demo, metrics, fields, period):
    if not metrics and not fields:
        raise ValueError("Choose at least one metric or now field.")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = urlsplit(self.path).path
            if path not in ("/", "/now", "/comparison.json", "/widget.svg"):
                return self.send_error(404)
            with closing(database(demo)) as db:
                data = projection(
                    db, metrics, period, int(time.time()), fields if path in ("/", "/now") else ()
                )
            if path == "/comparison.json":
                body, mime = json.dumps(data).encode(), "application/json"
            elif path == "/widget.svg":
                body, mime = widget(data), "image/svg+xml"
            else:
                body, mime = page(data, "Now"), "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'",
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer((bind, port), Handler) as server:
        print(f"Opt-in share listener · http://{bind}:{server.server_port}", flush=True)
        server.serve_forever()
