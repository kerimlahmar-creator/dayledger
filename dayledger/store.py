import calendar
import json
import random
import re
from datetime import date, datetime, time, timedelta

from .records import EXTRA_SCHEMA, KINDS
from .vault import open_database as database  # noqa: F401 -- public store API

SOURCES = ("steam", "github", "spotify", "strava", "calendar")
PERIODS = (
    "today",
    "yesterday",
    "this week",
    "last week",
    "this month",
    "last month",
    "this year",
    "last year",
)
METRICS = tuple(sorted(KINDS | {"workout_count"}))
SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS activity(
 source TEXT, external_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL,
 ts INTEGER NOT NULL, seconds INTEGER NOT NULL CHECK(seconds >= 0),
 PRIMARY KEY(source,external_id));
CREATE INDEX IF NOT EXISTS activity_time ON activity(ts);
CREATE TABLE IF NOT EXISTS steam_total(app TEXT PRIMARY KEY, minutes INTEGER);
CREATE TABLE IF NOT EXISTS sync(source TEXT PRIMARY KEY, success INTEGER, error TEXT);
"""
    + EXTRA_SCHEMA
)
UPSERT = """INSERT INTO activity VALUES(?,?,?,?,?,?) ON CONFLICT(source,external_id)
DO UPDATE SET kind=excluded.kind,title=excluded.title,ts=excluded.ts,seconds=excluded.seconds"""


def timestamp(value):
    value = re.sub(
        r" ?([+-][0-9]{2})([0-9]{2})$", lambda m: m[1] + ":" + m[2], value.replace("Z", "+00:00")
    )
    parsed = datetime.fromisoformat(value)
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
    monday = today - timedelta(days=today.weekday())
    if period == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if period == "last week":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if period in ("this year", "last year"):
        year = today.year - int(period == "last year")
        return date(year, 1, 1), today if year == today.year else date(year, 12, 31)
    if re.fullmatch(r"\d{4}", period):
        return date(int(period), 1, 1), date(int(period), 12, 31)
    if re.fullmatch(r"\d{4}-\d{2}", period):
        start = date.fromisoformat(period + "-01")
        return start, start.replace(day=calendar.monthrange(start.year, start.month)[1])
    parts = period.split("..")
    if len(parts) <= 2 and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", p) for p in parts):
        start, end = date.fromisoformat(parts[0]), date.fromisoformat(parts[-1])
        if 0 <= (end - start).days <= 366:
            return start, end
    raise ValueError("Choose a named period, ISO day, month, year or a range of up to 367 days.")


def seed(db, now):
    # Regenerate only the dedicated demo DB, with stable history for each date.
    today = date.fromtimestamp(now)
    paused = {r[0] for r in db.execute("SELECT source FROM policy WHERE paused=1")}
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
            if ts <= now and source not in paused:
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
    by_day = {
        first + timedelta(days=i): dict.fromkeys(METRICS, 0) for i in range((last - first).days + 1)
    }
    observed = {d: set() for d in by_day}
    intervals, step_streams, recent = {}, {}, []
    rows = db.execute(
        """SELECT source,kind,title,ts,seconds,data FROM ledger
        WHERE ts < ? AND (ts >= ? OR (kind IN ('coding','screen','sleep') AND ts+seconds >= ?))
        ORDER BY ts DESC,source,external_id""",
        (hi, lo, lo),
    )
    for row in rows:
        ts, seconds, kind = row["ts"], row["seconds"], row["kind"]
        if len(recent) < 12:
            recent.append({k: row[k] for k in ("source", "kind", "title", "ts", "seconds")})
        day = date.fromtimestamp(ts)
        if kind in ("coding", "screen"):
            start, end = max(lo, ts), min(ts + seconds, hi, now)
            while start < end:
                day = date.fromtimestamp(start)
                stop = min(midnight(day + timedelta(days=1)), end)
                intervals.setdefault((day, kind), []).append((start, stop))
                observed[day].add(kind)
                start = stop
            day = date.fromtimestamp(ts)
            if kind == "coding" and row["source"] == "calendar" and day in by_day:
                by_day[day]["events"] += 1
                observed[day].add("events")
            continue
        if kind == "sleep":
            # Assign a sleep interval to its wake date. Combine overlapping phases/devices.
            if ts + seconds > now:
                continue
            day = date.fromtimestamp(ts + seconds)
            if day in by_day:
                intervals.setdefault((day, kind), []).append((ts, ts + seconds))
                observed[day].add(kind)
            continue
        if day not in by_day or kind not in KINDS:
            continue
        observed[day].add(kind)
        if kind == "steps":
            details = json.loads(row["data"])
            stream = (row["source"], details.get("device", ""))
            per_device = step_streams.setdefault(day, {})
            per_device[stream] = per_device.get(stream, 0) + int(details.get("value", 0))
        elif kind in ("gaming", "workouts"):
            by_day[day][kind] += seconds
            if kind == "workouts":
                by_day[day]["workout_count"] += 1
                observed[day].add("workout_count")
        else:
            by_day[day][kind] += 1
    for (day, kind), spans in intervals.items():
        by_day[day][kind] = merged_duration(spans)
    for day, streams in step_streams.items():
        by_day[day]["steps"] = max(streams.values())
    return {
        "period": period,
        "start": str(first),
        "end": str(last),
        "totals": {m: sum(v[m] for v in by_day.values()) for m in METRICS},
        "days": [dict(date=str(d), observed=sorted(observed[d]), **v) for d, v in by_day.items()],
        "recent": recent,
    }
