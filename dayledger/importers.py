"""Explicit, offline import of selected files. No account or device is scanned."""

import csv
import io
import json
import re
import time
import zipfile
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from .records import save, stable_id
from .store import timestamp

FORMATS = {
    "apple-health": "Apple Health export.xml or export.zip",
    "takeout": "Takeout ZIP, watch-history.json, BrowserHistory.json or Records.json",
    "google-fit": "Google Fit daily activity metrics CSV",
    "oura": "Oura v2 sleep or daily activity JSON",
    "letterboxd": "Letterboxd diary.csv",
    "goodreads": "Goodreads library export CSV",
    "storygraph": "StoryGraph library export CSV",
    "bank": "Bank CSV with date, description, amount and optional currency or id",
    "terminal": "Extended zsh history or timestamped bash history",
    "activitywatch": "ActivityWatch bucket JSON (VS Code, app usage, browser)",
    "discord": "Discord activity JSON or JSONL with game or activity names",
    "podcasts": "Spotify podcast listening-history JSON",
    "photos": "Geotagged JPEG with an EXIF timestamp",
    "events": "Dayledger JSON or CSV event export",
}
MAX_JSON = 256 * 1024 * 1024


def when(value):
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().replace("/", "-")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return int(datetime.fromisoformat(text).timestamp())
    # HealthKit uses a space before its numeric offset.
    return timestamp(re.sub(r" ([-+]\d{4})$", r"\1", text))


def text_rows(stream):
    return csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline=""))


def json_rows(stream, prefix="item"):
    import ijson

    try:
        yield from ijson.items(stream, prefix, use_float=True)
    except ijson.JSONError as exc:
        raise ValueError("Invalid JSON export.") from exc


def json_data(stream):
    data = stream.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise ValueError("Split JSON files larger than 256 MiB into smaller exports.")
    return json.loads(data)


class Writer:
    def __init__(self, db):
        self.db = db
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        self.counts = Counter()
        self.skipped = 0
        self.policies = {r["source"]: dict(r) for r in db.execute("SELECT * FROM policy")}
        self.now = int(time.time())

    def put(self, source, kind, title, ts, seconds=0, data=None, key=None):
        ts = when(ts)
        policy = self.policies.get(source, {})
        if policy.get("paused") or (policy.get("days") and ts < self.now - policy["days"] * 86400):
            self.skipped += 1
            return None
        key = key if key is not None else stable_id(kind, ts, title, int(seconds), data or {})
        save(self.db, source, key, kind, title, ts, seconds, data)
        self.counts[source] += 1
        return str(key)


def health(w, stream):
    from defusedxml.ElementTree import iterparse

    # Clearing the root releases completed records even for multi-GB Apple exports.
    root = None
    for action, node in iterparse(stream, events=("start", "end")):
        if action == "start":
            if root is None:
                root = node
            continue
        a = node.attrib
        if node.tag == "Record":
            typ = a.get("type", "")
            device = a.get("sourceName", "")
            if typ.endswith("StepCount"):
                w.put(
                    "apple-health",
                    "steps",
                    "Steps",
                    a["startDate"],
                    data={"value": int(float(a["value"])), "device": device},
                    key=stable_id(typ, device, a["startDate"], a["endDate"]),
                )
            elif typ.endswith("SleepAnalysis") and "Asleep" in a.get("value", ""):
                w.put(
                    "apple-health",
                    "sleep",
                    "Sleep",
                    a["startDate"],
                    when(a["endDate"]) - when(a["startDate"]),
                    {"device": device},
                )
        elif node.tag == "Workout":
            w.put(
                "apple-health",
                "workouts",
                a.get("workoutActivityType", "Workout").removeprefix("HKWorkoutActivityType"),
                a["startDate"],
                when(a["endDate"]) - when(a["startDate"]),
            )
        node.clear()
        if node.tag in ("Record", "Workout"):
            root.clear()


def fit(w, stream):
    for raw in text_rows(stream):
        row = {k.lower().strip(): v for k, v in raw.items()}
        if row.get("step count") and row.get("date"):
            w.put(
                "google-fit",
                "steps",
                "Daily steps",
                row["date"],
                data={"value": int(float(row["step count"]))},
                key=row["date"],
            )


def photo_bytes(w, source, key, stream):
    from PIL import Image, ImageOps

    with Image.open(stream) as image:
        if image.width * image.height > 45_000_000:
            raise ValueError("Image exceeds 45 megapixels.")
        image.thumbnail((480, 480))
        clean = ImageOps.exif_transpose(image).convert("RGB")
        out = io.BytesIO()
        clean.save(out, format="JPEG", quality=78)
        w.db.execute("INSERT OR REPLACE INTO photos VALUES(?,?,?)", (source, key, out.getvalue()))


def photo(w, path, content=None):
    from PIL import Image

    with Image.open(path if content is None else io.BytesIO(content)) as image:
        exif = image.getexif()
        gps = exif.get_ifd(34853)
        camera = exif.get_ifd(34665)
        stamp = camera.get(36867) or exif.get(306)
        if not stamp or not all(k in gps for k in (1, 2, 3, 4)):
            raise ValueError("This JPEG needs an EXIF capture date and GPS coordinates.")

        def degrees(values, ref):
            return sum(float(v) / (60**i) for i, v in enumerate(values)) * (
                -1 if ref in ("S", "W") else 1
            )

        ts = int(datetime.strptime(stamp, "%Y:%m:%d %H:%M:%S").timestamp())
        key = w.put(
            "photos",
            "photo",
            path.name,
            ts,
            data={"lat": degrees(gps[2], gps[1]), "lon": degrees(gps[4], gps[3])},
        )
    if key:
        photo_bytes(w, "photos", key, path if content is None else io.BytesIO(content))


def location(w, row):
    if "latitudeE7" in row:
        ts = row.get("timestamp") or int(row["timestampMs"]) / 1000
        w.put(
            "location",
            "place",
            "Location observation",
            ts,
            data={"lat": row["latitudeE7"] / 1e7, "lon": row["longitudeE7"] / 1e7},
        )
    elif "timelinePath" in row:
        for point in row["timelinePath"]:
            coords = re.findall(r"-?\d+(?:\.\d+)?", str(point.get("point", "")))
            if len(coords) == 2:
                ts = point.get("time") or when(row["startTime"]) + 60 * int(
                    point.get("durationMinutesOffsetFromStartTime", 0)
                )
                w.put(
                    "location",
                    "place",
                    "Location observation",
                    ts,
                    data={"lat": float(coords[0]), "lon": float(coords[1])},
                )


def takeout_member(w, name, stream, archive=None):
    filename = PurePosixPath(name).name.lower()
    if filename == "watch-history.json":
        for row in json_rows(stream):
            if row.get("time"):
                w.put(
                    "youtube",
                    "video",
                    row.get("title", "Video").removeprefix("Watched "),
                    row["time"],
                )
    elif filename in ("browserhistory.json", "browser_history.json"):
        for row in json_rows(stream, "Browser History.item"):
            w.put(
                "browser",
                "browser",
                urlsplit(row["url"]).hostname or "Local page",
                int(row["time_usec"]) // 1_000_000,
            )
    elif filename in (
        "records.json",
        "location-history.json",
        "timeline.json",
        "location-history (timeline).json",
    ):
        head = stream.read(4096).lstrip()
        stream.seek(0)
        prefix = (
            "item"
            if head.startswith(b"[")
            else "locations.item"
            if filename == "records.json" or b'"locations"' in head
            else "semanticSegments.item"
        )
        for row in json_rows(stream, prefix):
            location(w, row)
    elif filename.endswith(".csv") and (
        "fit/" in name.lower() or "activity metrics" in name.lower()
    ):
        fit(w, stream)
    elif archive and name.lower().endswith(".json") and "google photos/" in name.lower():
        row = json_data(stream)
        geo = row.get("geoDataExif") or row.get("geoData") or {}
        if geo.get("latitude") or geo.get("longitude"):
            title = row.get("title", "Photo")
            key = w.put(
                "photos",
                "photo",
                title,
                int(row["photoTakenTime"]["timestamp"]),
                data={"lat": geo["latitude"], "lon": geo["longitude"]},
            )
            member = str(PurePosixPath(name).parent / PurePosixPath(title).name)
            if (
                key
                and member in archive.NameToInfo
                and member.lower().endswith((".jpg", ".jpeg", ".png"))
            ):
                with archive.open(member) as image:
                    photo_bytes(w, "photos", key, image)
    else:
        return False
    return True


def activity_bucket(w, bucket, events):
    for row in events:
        data = row.get("data", {})
        if "project" in data:
            source, kind, title = "vscode", "coding", data["project"] or "Editor"
        elif "url" in data:
            source, kind, title = (
                "browser",
                "browser",
                urlsplit(data["url"]).hostname or "Local page",
            )
        elif "app" in data:
            source, kind, title = "computer", "screen", data["app"]
        else:
            continue
        w.put(
            source,
            kind,
            title,
            row["timestamp"],
            float(row.get("duration", 0)),
            key=stable_id(bucket, row.get("id"), row["timestamp"]),
        )


def canonical(w, row):
    data = row.get("data", {})
    if isinstance(data, str):
        data = json.loads(data or "{}")
    key = w.put(
        row["source"],
        row["kind"],
        row["title"],
        row["ts"] if isinstance(row["ts"], int) else int(row["ts"]),
        int(row.get("seconds", 0)),
        data,
        row.get("external_id"),
    )
    if key and row.get("thumbnail"):
        import base64

        photo_bytes(
            w, row["source"], key, io.BytesIO(base64.b64decode(row["thumbnail"], validate=True))
        )


def other(w, fmt, path, stream):
    if fmt == "terminal":
        pending = None
        for line in io.TextIOWrapper(stream, encoding="utf8", errors="replace"):
            m = re.match(r"^: (\d+):(\d+);(.+)", line)
            if m:
                ts, duration, command = int(m[1]), int(m[2]), m[3]
            elif re.fullmatch(r"#\d{9,12}\s*", line):
                pending = int(line[1:])
                continue
            elif pending:
                ts, duration, command = pending, 0, line.strip()
                pending = None
            else:
                continue
            # Only conventional executable names are stored, never command arguments.
            first = command.strip().split()[:1]
            name = first[0].split("/")[-1] if first else ""
            if re.fullmatch(r"[a-zA-Z0-9._+-]{1,48}", name):
                w.put("terminal", "terminal", name, ts, duration)
        return
    if fmt in ("letterboxd", "goodreads", "storygraph", "bank"):
        counts = Counter()
        for row in text_rows(stream):
            if fmt == "letterboxd":
                if row.get("Watched Date") or row.get("Date"):
                    w.put(
                        fmt,
                        "movie",
                        row["Name"],
                        row.get("Watched Date") or row["Date"],
                        data={"year": row.get("Year", "")},
                    )
            elif fmt == "storygraph":
                if (row["Read Status"] or "").strip().lower() != "read":
                    continue
                finished = (row["Last Date Read"] or "").strip().replace("/", "-")
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", finished):
                    continue
                author = row.get("Authors", "")
                w.put(
                    fmt,
                    "reading",
                    row["Title"],
                    finished,
                    data={"author": author},
                    key=stable_id(row.get("ISBN/UID") or author, row["Title"], finished),
                )
            elif fmt == "goodreads":
                if row["Date Read"]:
                    w.put(
                        fmt,
                        "reading",
                        row["Title"],
                        row["Date Read"],
                        data={"author": row.get("Author", "")},
                        key=stable_id(row.get("Book Id"), row["Title"], row["Date Read"]),
                    )
            else:
                row = {k.strip().lower(): v for k, v in row.items()}
                amount = Decimal(row["amount"].replace(",", ""))
                if not amount.is_finite():
                    raise ValueError("Invalid transaction amount.")
                identity = stable_id(
                    row["date"], row["description"], str(amount), row.get("currency", "")
                )
                counts[identity] += 1
                w.put(
                    "bank",
                    "transaction",
                    row["description"],
                    row["date"],
                    data={"amount": str(amount), "currency": row.get("currency", "")},
                    key=row.get("id") or f"{identity}/{counts[identity]}",
                )
        return
    if fmt == "events" and path.suffix.lower() == ".csv":
        for row in text_rows(stream):
            canonical(w, row)
        return
    if fmt == "events":
        head = stream.read(512).lstrip()
        stream.seek(0)
        for row in json_rows(stream, "item" if head.startswith(b"[") else "events.item"):
            canonical(w, row)
        return
    if fmt == "discord" and path.suffix.lower() in (".jsonl", ".ndjson"):
        payload = (json.loads(line) for line in stream if line.strip())
    else:
        payload = json_data(stream)
    if fmt == "activitywatch":
        buckets = payload.get("buckets", payload)
        if "events" in buckets:
            buckets = {buckets.get("id", "bucket"): buckets}
        for name, bucket in buckets.items():
            activity_bucket(w, name, bucket["events"])
        return
    rows = payload.get("data", payload.get("events", [])) if isinstance(payload, dict) else payload
    for row in rows:
        if fmt == "events":
            canonical(w, row)
        elif fmt == "oura":
            if row.get("total_sleep_duration") is not None:
                duration = int(row["total_sleep_duration"])
                # The total excludes awake gaps. Keep it as a reported total for its wake date.
                end = when(row["bedtime_end"])
                w.put(
                    fmt,
                    "sleep",
                    "Oura sleep",
                    end - duration,
                    duration,
                    {"reported_total": True},
                    row.get("id"),
                )
            elif row.get("steps") is not None:
                w.put(
                    fmt,
                    "steps",
                    "Daily steps",
                    row["day"],
                    data={"value": row["steps"]},
                    key=row.get("id", row["day"]),
                )
        elif fmt == "podcasts":
            name = row.get("episode_name") or row.get("episodeName")
            if name:
                end = when(row["ts"]) if "ts" in row else when(row["endTime"] + ":00+00:00")
                seconds = int(row.get("ms_played", row.get("msPlayed", 0))) // 1000
                w.put(fmt, "podcast", name, end - seconds, seconds)
        elif fmt == "discord":
            name = (
                row.get("game")
                or row.get("game_name")
                or row.get("application_name")
                or row.get("activity_name")
            )
            if name and row.get("timestamp"):
                w.put(fmt, "presence", str(name), row["timestamp"])


def import_file(db, fmt, path, content=None):
    path = Path(path)
    w = Writer(db)

    def open_input():
        return path.open("rb") if content is None else io.BytesIO(content)

    archive_input = path if content is None else io.BytesIO(content)
    try:
        if fmt == "photos":
            photo(w, path, content)
        elif fmt == "apple-health" and zipfile.is_zipfile(archive_input):
            with zipfile.ZipFile(archive_input) as archive:
                member = next(
                    (n for n in archive.namelist() if PurePosixPath(n).name == "export.xml"), None
                )
                if not member:
                    raise ValueError("Apple Health ZIP has no export.xml.")
                with archive.open(member) as stream:
                    health(w, stream)
        elif fmt == "takeout" and zipfile.is_zipfile(archive_input):
            matched = False
            with zipfile.ZipFile(archive_input) as archive:
                for member in archive.infolist():
                    if member.is_dir() or not member.filename.lower().endswith((".csv", ".json")):
                        continue
                    with archive.open(member) as stream:
                        matched = takeout_member(w, member.filename, stream, archive) or matched
            if not matched:
                raise ValueError("No supported Takeout files. Choose JSON for watch history.")
        else:
            with open_input() as stream:
                if fmt == "apple-health":
                    health(w, stream)
                elif fmt == "takeout":
                    if not takeout_member(w, path.name, stream):
                        raise ValueError("Unrecognized Takeout member.")
                elif fmt == "google-fit":
                    fit(w, stream)
                elif fmt in FORMATS:
                    other(w, fmt, path, stream)
                else:
                    from .plugins import import_plugin

                    import_plugin(w, fmt, stream)
    except (KeyError, IndexError, TypeError, InvalidOperation) as err:
        raise ValueError(f"Invalid {fmt} export. Check its required fields.") from err
    return {"processed": dict(w.counts), "skipped_by_policy": w.skipped}
