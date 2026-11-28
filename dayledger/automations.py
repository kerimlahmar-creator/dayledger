import hashlib
import json
import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from .analytics import NoRedirect, weekly
from .privacy import enforce
from .records import SLUG
from .store import METRICS, summary

ACTIONS = ("webhook", "discord", "home-assistant", "ntfy")


def rules():
    path = os.getenv("DAYLEDGER_RULES")
    if not path:
        return []
    items = json.loads(Path(path).read_text())
    if not isinstance(items, list):
        raise ValueError("Rules must be a JSON list.")
    seen = set()
    for r in items:
        if not SLUG.fullmatch(r["id"]) or r["id"] in seen:
            raise ValueError("Use a distinct ID for each rule.")
        seen.add(r["id"])
        if r["action"] not in ACTIONS or r["condition"] not in (
            "at_least",
            "inactive_minutes",
            "streak_ended",
        ):
            raise ValueError("Unknown action or condition.")
        if r["metric"] not in METRICS or type(r.get("value", 1)) != int or r.get("value", 1) < 1:
            raise ValueError("Use a supported metric and a positive integer threshold.")
        if not r.get("url_env"):
            raise ValueError("Configure the destination via url_env.")
    return items


def condition(db, r, now, today):
    metric = r["metric"]
    if r["condition"] == "at_least":
        return today[metric] >= r["value"]
    if r["condition"] == "inactive_minutes":
        last = db.execute(
            "SELECT max(ts+seconds) FROM activity WHERE kind=? AND ts<=?", (metric, now)
        ).fetchone()[0]
        return bool(last and (now - last) >= r["value"] * 60)
    yesterday = date.fromtimestamp(now) - timedelta(days=1)
    previous = summary(db, f"{yesterday - timedelta(days=1)}..{yesterday}", now)["days"]
    return previous[0][metric] > 0 and previous[1][metric] == 0


def dispatch(rule, key):
    url = os.getenv(rule["url_env"], "")
    parts = urlsplit(url)
    if (
        not parts.hostname
        or parts.username
        or parts.password
        or parts.scheme not in ("http", "https")
    ):
        raise ValueError("Configure a valid webhook destination.")
    action = rule["action"]
    message = str(rule.get("message", rule["id"]))[:1000]
    if action == "ntfy":
        body, mime = message.encode(), "text/plain; charset=utf-8"
    else:
        payload = (
            {"content": message, "allowed_mentions": {"parse": []}}
            if action == "discord"
            else {
                "event": "dayledger.rule",
                "rule": rule["id"],
                "message": message,
                "delivery_id": key,
            }
        )
        body, mime = json.dumps(payload).encode(), "application/json"
    req = Request(url, data=body, headers={"Content-Type": mime, "Idempotency-Key": key})
    with build_opener(NoRedirect()).open(req, timeout=10) as res:
        res.read(1024)


def run_rules(db, now, send=False):
    configured = rules()
    result = {}
    if not configured:
        return result
    day = str(date.fromtimestamp(now))
    today = summary(db, "today", now)["totals"]
    for rule in configured:
        name = rule["id"]
        if not condition(db, rule, now, today):
            result[name] = "waiting"
            continue
        if not send:
            result[name] = "would send"
            continue
        with db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM deliveries WHERE rule=? AND day=?", (name, day)
            ).fetchone()
            if row and (row["status"] == "sent" or row["retry"] > now):
                result[name] = row["status"]
                continue
            attempts = (row["attempts"] if row else 0) + 1
            db.execute(
                "INSERT OR REPLACE INTO deliveries VALUES(?,?,'sending',?,?)",
                (name, day, attempts, now + 300),
            )
        key = hashlib.sha256(f"{name}/{day}".encode()).hexdigest()
        try:
            dispatch(rule, key)
            status, retry = "sent", 0
        except (OSError, ValueError):
            status, retry = "failed", now + min(86400, 60 * 2 ** min(attempts, 10))
        with db:
            db.execute(
                "UPDATE deliveries SET status=?,retry=? WHERE rule=? AND day=?",
                (status, retry, name, day),
            )
        result[name] = status
    return result


def maintain(db, now):
    from .privacy import sync_lock

    with sync_lock():
        with db:
            enforce(db, now)
        weekly(db, now, generate=True)
    return run_rules(db, now, send=True)
