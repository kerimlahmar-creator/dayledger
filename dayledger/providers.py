import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode

from . import privacy, vault
from .auth import OAUTH, ProviderError, access_token, request_json, tokens
from .records import save
from .store import UPSERT, database, timestamp


def configured(source):
    if source in OAUTH:
        return bool(tokens(source))
    if source == "github":
        return bool(os.getenv("GITHUB_USER"))
    if source == "activitywatch":
        return os.getenv("DAYLEDGER_ACTIVITYWATCH") == "1"
    return source == "steam" and bool(os.getenv("STEAM_KEY") and os.getenv("STEAM_ID"))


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
        new_on_page = 0
        for item in items:
            if db.execute(
                "SELECT 1 FROM activity WHERE source='github' AND external_id=?", (item["id"],)
            ).fetchone():
                continue
            new_on_page += 1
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
        if len(items) < 100 or not new_on_page:
            break


def spotify(db, now):
    bound = db.execute(
        "SELECT MAX(external_id) FROM activity WHERE source='spotify' AND kind='plays'"
    ).fetchone()[0]
    params = {"limit": 50}
    if bound:
        try:
            params["after"] = (
                int(datetime.fromisoformat(bound.replace("Z", "+00:00")).timestamp() * 1000) - 1
            )
        except ValueError:
            pass
    items = fetch(
        "https://api.spotify.com/v1/me/player/recently-played",
        params,
        access_token("spotify"),
    )["items"]
    for play in items:
        track = play["track"]
        save(
            db,
            "spotify",
            play["played_at"],
            "plays",
            track["name"],
            timestamp(play["played_at"]),
            0,
            {
                "artists": [a["name"] for a in track.get("artists", [])],
                "track_seconds": track.get("duration_ms", 0) // 1000,
            },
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
    since = since_for(db, "strava", now)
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
    since = since_for(db, "calendar", now)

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


def since_for(db, source, now):
    row = db.execute("SELECT success FROM sync WHERE source=?", (source,)).fetchone()
    # Reconcile the long mutable window once a week. Short overlapping polls catch recent edits.
    if row and row[0] and now // 604800 == row[0] // 604800:
        return max(now - 62 * 86400, row[0] - 86400)
    return now - 62 * 86400


def github_feed(db, now):
    github(db, now)
    has_commits = db.execute(
        "SELECT 1 FROM activity WHERE source=\x27github\x27 AND kind=\x27commit\x27 LIMIT 1"
    ).fetchone()
    since = (
        datetime.fromtimestamp(
            since_for(db, "github", now) if has_commits else now - 62 * 86400, timezone.utc
        )
        .date()
        .isoformat()
    )
    query = f"author:{os.environ['GITHUB_USER']} committer-date:>={since}"
    for page in range(1, 11):
        hits = fetch(
            "https://api.github.com/search/commits",
            {"q": query, "sort": "committer-date", "order": "desc", "page": page, "per_page": 100},
            os.getenv("GITHUB_READ_TOKEN"),
        )
        for hit in hits["items"]:
            commit = hit["commit"]
            repo = hit["repository"]["full_name"]
            save(
                db,
                "github",
                "commit/" + repo + "/" + hit["sha"],
                "commit",
                commit["message"].splitlines()[0] if commit["message"] else "Commit",
                timestamp(commit["committer"]["date"]),
                data={"project": repo},
            )
        if len(hits["items"]) < 100:
            break


def spotify_feed(db, now):
    # Resolve authorization before the first SQLite write.
    token = access_token("spotify")
    spotify(db, now)
    try:
        state = fetch("https://api.spotify.com/v1/me/player/currently-playing", token=token)
    except ProviderError as exc:
        if getattr(exc, "status", None) != 403:
            raise
        state = None
    db.execute("DELETE FROM now_state WHERE source='spotify'")
    if state and state.get("is_playing") and state.get("item"):
        item = state["item"]
        remain = max(0, (item.get("duration_ms", 0) - (state.get("progress_ms") or 0)) // 1000)
        db.execute(
            "INSERT INTO now_state VALUES(?,?,?,?)", ("spotify", item["name"], now, now + remain)
        )


def steam_feed(db, now):
    steam(db, now)
    states = fetch(
        "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/",
        {"key": os.environ["STEAM_KEY"], "steamids": os.environ["STEAM_ID"]},
    )["response"]["players"]
    db.execute("DELETE FROM now_state WHERE source='steam'")
    if states and states[0].get("gameextrainfo"):
        name = states[0]["gameextrainfo"]
        db.execute("INSERT INTO now_state VALUES(?,?,?,?)", ("steam", name, now, now + 900))
        save(db, "steam", f"presence/{now}", "presence", name, now)


def activitywatch(db, now):
    from .importers import Writer, activity_bucket

    base = "http://127.0.0.1:5600/api/0/buckets"
    since = since_for(db, "activitywatch", now)
    buckets = fetch(base + "/")
    writer = Writer(db)
    for name, bucket in buckets.items():
        if not any(x in name for x in ("watcher-window", "watcher-web", "watcher-vscode")):
            continue
        url = base + "/" + quote(name, safe="") + "/events"
        # Query in daily slices to avoid silently truncating a busy browser history.
        for t in range(since, now, 86400):
            subset = fetch(
                url,
                {
                    "start": datetime.fromtimestamp(t, timezone.utc).isoformat(),
                    "end": datetime.fromtimestamp(min(t + 86400, now), timezone.utc).isoformat(),
                    "limit": -1,
                },
            )
            activity_bucket(writer, name, subset)


PULL = {
    "spotify": spotify_feed,
    "steam": steam_feed,
    "github": github_feed,
    "strava": strava,
    "calendar": calendar,
    "activitywatch": activitywatch,
}


def sync_all():
    from contextlib import closing

    from .importers import import_file

    results = {}
    try:
        with privacy.sync_lock(block=False), closing(database()) as db:
            from functools import partial

            from . import sdk

            vault.load_credentials(db)

            extensions = {r[0] for r in db.execute("SELECT id FROM live_plugins")}
            jobs = dict(PULL)
            for name in extensions:
                jobs[name] = partial(sdk.pull, name=name)
            for source, pull in jobs.items():
                state = db.execute(
                    """SELECT p.paused,c.retry FROM (SELECT ? AS source) s
                    LEFT JOIN policy p USING(source) LEFT JOIN cursors c USING(source)""",
                    (source,),
                ).fetchone()
                now = int(time.time())
                if state["paused"] or (source not in extensions and not configured(source)):
                    continue
                if (state["retry"] or 0) > now:
                    results[source] = "Waiting for provider retry window."
                    continue
                try:
                    with db:
                        pull(db, now=now)
                        privacy.enforce(db, now)
                        db.execute("INSERT OR REPLACE INTO sync VALUES(?,?,NULL)", (source, now))
                        db.execute("DELETE FROM cursors WHERE source=?", (source,))
                    results[source] = "ok"
                except Exception as exc:
                    message = (
                        str(exc)
                        if isinstance(exc, ProviderError)
                        else "Check configuration and provider response."
                    )
                    row = db.execute(
                        "SELECT failures FROM cursors WHERE source=?", (source,)
                    ).fetchone()
                    failures = (row[0] if row else 0) + 1
                    delay = max(
                        min(86400, 60 * 2 ** min(12, failures - 1)), getattr(exc, "retry_after", 0)
                    )
                    with db:
                        db.execute(
                            "INSERT OR REPLACE INTO cursors VALUES(?,NULL,?,?)",
                            (source, failures, now + delay),
                        )
                        db.execute(
                            "INSERT INTO sync VALUES(?,NULL,?) ON CONFLICT(source) DO UPDATE SET error=excluded.error",
                            (source, message),
                        )
                    results[source] = message
            for watch in db.execute("SELECT * FROM watches").fetchall():
                try:
                    path = Path(watch["path"])
                    stat = path.stat()
                    stamp = f"{stat.st_mtime_ns}/{stat.st_size}"
                    if stamp == watch["stamp"]:
                        continue
                    with db:
                        import_file(db, watch["format"], path)
                        db.execute("UPDATE watches SET stamp=? WHERE path=?", (stamp, str(path)))
                    results[watch["format"]] = "ok"
                except (OSError, ValueError):
                    results[watch["format"]] = "Watched file could not be imported."
    except BlockingIOError:
        return {"sync": "Another sync is running."}
    return results
