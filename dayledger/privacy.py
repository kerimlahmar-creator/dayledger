import fcntl
import os
import time
from contextlib import contextmanager

from . import vault
from .records import SLUG


@contextmanager
def sync_lock(block=True):
    with (vault.directory() / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if block else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def enforce(db, now=None):
    now = int(time.time()) if now is None else now
    deleted = db.execute(
        """DELETE FROM activity WHERE EXISTS (
        SELECT 1 FROM policy p WHERE activity.source=p.source AND p.days IS NOT NULL
        AND activity.ts < ?-86400*p.days)""",
        (now,),
    ).rowcount
    if deleted:
        db.execute("DELETE FROM recaps")
    return deleted


def forget(db, source, demo=False):
    if not SLUG.fullmatch(source):
        raise ValueError("Invalid source.")
    with sync_lock(), db:
        db.execute(
            "INSERT INTO policy(source,paused) VALUES(?,1) ON CONFLICT(source) DO UPDATE SET paused=1",
            (source,),
        )
        count = db.execute("DELETE FROM activity WHERE source=?", (source,)).rowcount
        for table in ("cursors", "sync", "secrets", "now_state"):
            db.execute(f"DELETE FROM {table} WHERE source=?", (source,))
        db.execute("DELETE FROM live_plugins WHERE id=?", (source,))
        db.execute("DELETE FROM recaps")
        db.execute("DELETE FROM deliveries")
        # A multi-source export can contain the forgotten source. Remove its watch registration.
        mapped = {
            "location": "takeout",
            "youtube": "takeout",
            "browser": "takeout",
            "photos": "takeout",
            "google-fit": "takeout",
        }
        db.execute(
            "DELETE FROM watches WHERE format IN (?,?,?)",
            (source, mapped.get(source, source), "events"),
        )
        if source in ("vscode", "browser", "computer"):
            db.execute("DELETE FROM watches WHERE format='activitywatch'")
        if source == "steam":
            db.execute("DELETE FROM steam_total")
        if not demo:
            for name in vault.CREDENTIAL_KEYS.get(source, ()):
                os.environ.pop(name, None)
            if source in vault.CREDENTIAL_KEYS:
                (vault.directory() / (source + "-oauth.json")).unlink(missing_ok=True)
    return {"source": source, "deleted": count, "paused": True}


def retention(db, source, days):
    if not SLUG.fullmatch(source) or (
        days is not None and (type(days) != int or not 1 <= days <= 36500)
    ):
        raise ValueError("Use a source ID and a retention window of 1–36500 days, or null.")
    with sync_lock(), db:
        db.execute(
            "INSERT INTO policy(source,days) VALUES(?,?) ON CONFLICT(source) DO UPDATE SET days=excluded.days",
            (source, days),
        )
        count = enforce(db)
    return {"source": source, "days": days, "expired": count}
