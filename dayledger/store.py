import os
import random
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path

SOURCES = ("steam", "github", "spotify", "strava", "calendar")
PERIODS = ("today", "this week", "this month", "last month")
METRICS = ("gaming", "coding", "plays", "workouts", "events", "github", "workout_count")
SCHEMA = """
CREATE TABLE IF NOT EXISTS activity(
 source TEXT, external_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL,
 ts INTEGER NOT NULL, seconds INTEGER NOT NULL CHECK(seconds >= 0),
 PRIMARY KEY(source,external_id));
CREATE INDEX IF NOT EXISTS activity_time ON activity(ts);
CREATE TABLE IF NOT EXISTS steam_total(app TEXT PRIMARY KEY, minutes INTEGER);
CREATE TABLE IF NOT EXISTS sync(source TEXT PRIMARY KEY, success INTEGER, error TEXT);
"""
UPSERT = """INSERT INTO activity VALUES(?,?,?,?,?,?) ON CONFLICT(source,external_id)
DO UPDATE SET kind=excluded.kind,title=excluded.title,ts=excluded.ts,seconds=excluded.seconds"""


def database(demo=False):
    directory = Path(os.environ.get("DAYLEDGER_DATA", "data"))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(directory / ("demo.sqlite3" if demo else "live.sqlite3"), timeout=30)
    db.row_factory = sqlite3.Row
    return db


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Include a time zone offset in timestamps.")
    return int(parsed.timestamp())


def midnight(day):
    return int(datetime.combine(day, time.min).timestamp())


def days_for(period, today):
    first = today.replace(day=1)
    if period == "today":
        return today, today
    if period == "this week":
        return today - timedelta(days=today.weekday()), today
    if period == "this month":
        return first, today
    if period == "last month":
        end = first - timedelta(days=1)
        return end.replace(day=1), end
    raise ValueError("Choose today, this week, this month or last month.")


def seed(db, now):
    # Regenerate only the dedicated demo DB, with stable history for each date.
    today = date.fromtimestamp(now)
    for offset in range(62):
        day = today - timedelta(days=offset)
        rng = random.Random(day.toordinal())
        start = midnight(day)
        specs = [
            (
                "steam",
                "gaming",
                rng.choice(["Stardew Valley", "Celeste", "Portal 2"]),
                rng.randrange(20, 140) * 60,
                20,
            ),
            (
                "local",
                "coding",
                rng.choice(["Personal API", "Dashboard layout", "Weekend project"]),
                rng.randrange(35, 195) * 60,
                10,
            ),
            (
                "calendar",
                "events",
                rng.choice(["Project catch-up", "Design review", "Reading group"]),
                1800,
                14,
            ),
            ("github", "github", "Push · studio/dayledger", 0, 15),
        ]
        if day.day % 3:
            specs.append(
                (
                    "strava",
                    "workouts",
                    rng.choice(["Morning run", "Evening ride"]),
                    60 * rng.randrange(20, 63),
                    7,
                )
            )
        for i in range(rng.randint(3, 12)):
            specs.append(
                (
                    "spotify",
                    "plays",
                    rng.choice(["Late Shift", "Night Drive", "Open Water"]),
                    0,
                    8 + i / 3,
                )
            )
        for i, (source, kind, title, seconds, hour) in enumerate(specs):
            ts = start + int(hour * 3600)
            if ts <= now:
                db.execute(UPSERT, (source, f"{day}-{i}", kind, title, ts, seconds))
    db.commit()


def merged_duration(intervals):
    total, previous_end = 0, 0
    for start, end in sorted(intervals):
        total += max(0, end - max(previous_end, start))
        previous_end = max(previous_end, end)
    return total


def summary(db, period, now):
    first, last = days_for(period, date.fromtimestamp(now))
    lo, hi = midnight(first), min(now + 1, midnight(last + timedelta(days=1)))
    rows = db.execute(
        """SELECT source,kind,title,ts,seconds FROM activity WHERE ts < ?
        AND (ts >= ? OR (kind='coding' AND ts+seconds > ?)) ORDER BY ts DESC,source,external_id""",
        (hi, lo, lo),
    ).fetchall()
    by_day = {}
    cursor = first
    while cursor <= last:
        by_day[cursor] = dict.fromkeys(METRICS, 0)
        cursor += timedelta(days=1)
    intervals = {day: [] for day in by_day}
    for row in rows:
        ts, seconds, kind = row["ts"], row["seconds"], row["kind"]
        if row["source"] == "calendar" and kind == "coding" and ts >= lo:
            by_day[date.fromtimestamp(ts)]["events"] += 1
        if kind == "workouts":
            by_day[date.fromtimestamp(ts)]["workout_count"] += 1
        if kind == "coding":
            start, end = max(ts, lo), min(ts + seconds, hi, now)
            while start < end:
                day = date.fromtimestamp(start)
                stop = min(midnight(day + timedelta(days=1)), end)
                intervals[day].append((start, stop))
                start = stop
        else:
            by_day[date.fromtimestamp(ts)][kind] += seconds if kind in ("gaming", "workouts") else 1
    for day, spans in intervals.items():
        by_day[day]["coding"] = merged_duration(spans)
    return {
        "period": period,
        "start": str(first),
        "end": str(last),
        "totals": {m: sum(v[m] for v in by_day.values()) for m in METRICS},
        "days": [dict(date=str(d), **v) for d, v in by_day.items()],
        "recent": [dict(row) for row in rows[:12]],
    }
