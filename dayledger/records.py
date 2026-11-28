"""Shared event format used by live adapters, importers and connector plugins."""

import hashlib
import json
import re

EXTRA_SCHEMA = """
CREATE TABLE IF NOT EXISTS event_data(source TEXT, external_id TEXT, data TEXT NOT NULL,
 PRIMARY KEY(source,external_id));
CREATE TABLE IF NOT EXISTS photos(source TEXT,external_id TEXT,jpeg BLOB NOT NULL,
 PRIMARY KEY(source,external_id));
CREATE TRIGGER IF NOT EXISTS clean_event AFTER DELETE ON activity BEGIN
 DELETE FROM event_data WHERE source=OLD.source AND external_id=OLD.external_id;
 DELETE FROM photos WHERE source=OLD.source AND external_id=OLD.external_id;
END;
CREATE VIEW IF NOT EXISTS ledger AS SELECT a.*,coalesce(d.data,'{}') AS data FROM activity a
 LEFT JOIN event_data d USING(source,external_id);
CREATE TABLE IF NOT EXISTS secrets(source TEXT,name TEXT,value TEXT NOT NULL,PRIMARY KEY(source,name));
CREATE TABLE IF NOT EXISTS policy(source TEXT PRIMARY KEY, paused INTEGER DEFAULT 0, days INTEGER);
CREATE TABLE IF NOT EXISTS cursors(source TEXT PRIMARY KEY,cursor TEXT,failures INTEGER DEFAULT 0,retry INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS now_state(source TEXT PRIMARY KEY,title TEXT NOT NULL,ts INTEGER,expires INTEGER);
CREATE TABLE IF NOT EXISTS watches(path TEXT PRIMARY KEY,format TEXT NOT NULL,stamp TEXT);
CREATE TABLE IF NOT EXISTS recaps(week TEXT PRIMARY KEY, text TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS recap_insert AFTER INSERT ON activity BEGIN
 DELETE FROM recaps WHERE date(NEW.ts,'unixepoch','localtime') BETWEEN substr(week,1,10) AND substr(week,13,10);
END;
CREATE TRIGGER IF NOT EXISTS recap_update AFTER UPDATE ON activity WHEN NEW.ts!=OLD.ts OR NEW.seconds!=OLD.seconds OR NEW.title!=OLD.title OR NEW.kind!=OLD.kind BEGIN
 DELETE FROM recaps WHERE date(NEW.ts,'unixepoch','localtime') BETWEEN substr(week,1,10) AND substr(week,13,10)
 OR date(OLD.ts,'unixepoch','localtime') BETWEEN substr(week,1,10) AND substr(week,13,10);
END;
CREATE TABLE IF NOT EXISTS deliveries(rule TEXT,day TEXT,status TEXT,attempts INTEGER DEFAULT 0,
 retry INTEGER DEFAULT 0,PRIMARY KEY(rule,day));
CREATE TABLE IF NOT EXISTS live_plugins(id TEXT PRIMARY KEY,cursor TEXT);
CREATE TABLE IF NOT EXISTS plugins(id TEXT PRIMARY KEY,manifest TEXT NOT NULL);
"""
SLUG = re.compile(r"[a-z][a-z0-9_-]{0,48}\Z")
KINDS = {
    "gaming",
    "coding",
    "plays",
    "workouts",
    "events",
    "github",
    "commit",
    "steps",
    "sleep",
    "screen",
    "reading",
    "movie",
    "podcast",
    "video",
    "browser",
    "terminal",
    "place",
    "photo",
    "transaction",
    "mood",
    "note",
    "journal",
    "presence",
}


def stable_id(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def save(db, source, key, kind, title, ts, seconds=0, data=None):
    from .store import UPSERT

    if not SLUG.fullmatch(source) or kind not in KINDS:
        raise ValueError("Unknown activity type or invalid source ID.")
    details = data or {}
    if not isinstance(details, dict):
        raise ValueError("Event data must be a JSON object.")
    ts, seconds = int(ts), int(seconds)
    if not (0 <= ts <= 7258118400 and 0 <= seconds <= 366 * 86400):
        raise ValueError("Event time or duration is out of range.")
    title = str(title)[:2000]
    if kind in {"place", "photo"}:
        lat, lon = float(details["lat"]), float(details["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Invalid location coordinates.")
        details = dict(details, lat=lat, lon=lon)
    if kind == "steps":
        steps = int(details["value"])
        if not 0 <= steps <= 1000000:
            raise ValueError("Invalid step count.")
        details = dict(details, value=steps)
    payload = json.dumps(details, allow_nan=False)
    if len(payload) > 65536:
        raise ValueError("Event metadata exceeds 64 KiB.")
    db.execute(UPSERT, (source, str(key), kind, title, ts, seconds))
    db.execute("INSERT OR REPLACE INTO event_data VALUES(?,?,?)", (source, str(key), payload))


def event(row):
    result = dict(row)
    result["data"] = json.loads(result["data"] or "{}")
    return result
