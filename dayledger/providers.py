import fcntl
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from .auth import OAUTH, ProviderError, access_token, request_json, token_path
from .store import SOURCES, UPSERT, database, timestamp


def configured(source):
    if source in OAUTH:
        return token_path(source).exists()
    if source == "github":
        return bool(os.getenv("GITHUB_USER"))
    return bool(os.getenv("STEAM_KEY") and os.getenv("STEAM_ID"))


def fetch(url, params=None, token=None):
    if params:
        url += "?" + urlencode(params)
    return request_json(url, token)


def github(db, now):
    username = quote(os.environ["GITHUB_USER"], safe="")
    for page in range(1, 4):
        items = fetch(
            f"https://api.github.com/users/{username}/events",
            {"page": page, "per_page": 100},
            os.getenv("GITHUB_READ_TOKEN"),
        )
        for item in items:
            db.execute(
                UPSERT,
                (
                    "github",
                    item["id"],
                    "github",
                    item["type"].removesuffix("Event") + " · " + item["repo"]["name"],
                    timestamp(item["created_at"]),
                    0,
                ),
            )
        if len(items) < 100:
            break


def spotify(db, now):
    items = fetch(
        "https://api.spotify.com/v1/me/player/recently-played",
        {"limit": 50},
        access_token("spotify"),
    )["items"]
    for play in items:
        track = play["track"]
        db.execute(
            UPSERT,
            ("spotify", play["played_at"], "plays", track["name"], timestamp(play["played_at"]), 0),
        )


def steam(db, now):
    params = {
        "key": os.environ["STEAM_KEY"],
        "steamid": os.environ["STEAM_ID"],
        "include_appinfo": 1,
        "include_played_free_games": 1,
        "format": "json",
    }
    data = fetch("https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/", params)[
        "response"
    ]
    if "game_count" not in data:
        raise ProviderError(
            "Steam game details are unavailable. Check the key, account ID and game visibility."
        )
    for game in data.get("games", []):
        app, minutes = str(game["appid"]), int(game["playtime_forever"])
        prior = db.execute("SELECT minutes FROM steam_total WHERE app=?", (app,)).fetchone()
        if prior and minutes > prior[0]:
            db.execute(
                UPSERT,
                (
                    "steam",
                    f"{app}/{now}",
                    "gaming",
                    game.get("name", app),
                    now,
                    60 * (minutes - prior[0]),
                ),
            )
        db.execute("INSERT OR REPLACE INTO steam_total VALUES(?,?)", (app, minutes))


def strava(db, now):
    since = now - 62 * 86400
    token = access_token("strava")
    page = 1
    db.execute("DELETE FROM activity WHERE source='strava' AND ts>? AND ts<?", (since, now))
    while True:
        items = fetch(
            "https://www.strava.com/api/v3/athlete/activities",
            {"after": since, "before": now, "per_page": 100, "page": page},
            token,
        )
        if not items:
            break
        for item in items:
            db.execute(
                UPSERT,
                (
                    "strava",
                    str(item["id"]),
                    "workouts",
                    item["name"],
                    timestamp(item["start_date"]),
                    item["moving_time"],
                ),
            )
        page += 1


def calendar(db, now):
    since = now - 62 * 86400

    def zone_time(ts):
        return datetime.fromtimestamp(ts, timezone.utc).isoformat()

    params = {
        "timeMin": zone_time(since),
        "timeMax": zone_time(now + 1),
        "singleEvents": "true",
        "maxResults": 2500,
    }
    token = access_token("calendar")
    db.execute(
        "DELETE FROM activity WHERE source='calendar' AND ts+seconds>=? AND ts<=?", (since, now)
    )
    while True:
        result = fetch(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events", params, token
        )
        for item in result["items"]:
            if item.get("status") == "cancelled":
                continue
            start, end = item["start"], item["end"]
            title = item.get("summary") or "Calendar event"
            if "dateTime" in start:
                ts = timestamp(start["dateTime"])
                seconds = timestamp(end["dateTime"]) - ts
                kind = "coding" if title.casefold().startswith("[code]") else "events"
            else:
                ts = int(datetime.fromisoformat(start["date"]).timestamp())
                seconds, kind = 0, "events"
            db.execute(UPSERT, ("calendar", item["id"], kind, title, ts, max(seconds, 0)))
        if not result.get("nextPageToken"):
            break
        params["pageToken"] = result["nextPageToken"]


PULL = {
    "spotify": spotify,
    "steam": steam,
    "github": github,
    "strava": strava,
    "calendar": calendar,
}


def sync_all():
    db = database()
    results = {}
    path = Path(os.environ.get("DAYLEDGER_DATA", "data")) / "sync.lock"
    try:
        with path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {"sync": "Another sync is running."}
            for source in SOURCES:
                if not configured(source):
                    continue
                now = int(time.time())
                try:
                    with db:
                        PULL[source](db, now)
                        db.execute("INSERT OR REPLACE INTO sync VALUES(?,?,NULL)", (source, now))
                    results[source] = "ok"
                except (ProviderError, ValueError, KeyError, TypeError, OSError) as exc:
                    message = (
                        str(exc)
                        if isinstance(exc, ProviderError)
                        else "Check configuration and provider response."
                    )
                    with db:
                        db.execute(
                            """INSERT INTO sync VALUES(?,NULL,?) ON CONFLICT(source)
                             DO UPDATE SET error=excluded.error""",
                            (source, message),
                        )
                    results[source] = message
    finally:
        db.close()
    return results
