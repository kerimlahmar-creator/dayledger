"""Additional fictional observations for the isolated demo profile."""

import random
from datetime import date, timedelta

from .records import save
from .store import midnight


def enrich(db, now):
    today = date.fromtimestamp(now)
    paused = {row[0] for row in db.execute("SELECT source FROM policy WHERE paused=1")}

    def add(source, identifier, kind, title, ts, sec=0, details=None):
        if ts <= now and source not in paused:
            save(db, source, identifier, kind, title, ts, sec, details)

    for offset in range(62):
        day = today - timedelta(days=offset)
        t = midnight(day)
        r = random.Random(day.toordinal() + 301)
        code = db.execute(
            "SELECT seconds FROM activity WHERE source='local' AND kind='coding' AND ts>=? AND ts<?",
            (t, midnight(day + timedelta(days=1))),
        ).fetchone()
        minutes = code[0] // 60 if code else 68
        sleep = (315 + minutes + r.randrange(-10, 11)) * 60
        add("apple-health", f"sleep/{day}", "sleep", "Night's sleep", t + 7 * 3600 - sleep, sleep)
        add(
            "apple-health",
            f"steps/{day}",
            "steps",
            "Morning walk",
            t + 8 * 3600,
            0,
            {"value": r.randint(1200, 6800), "device": "Demo watch"},
        )
        add(
            "computer",
            f"screen/{day}",
            "screen",
            "Editor",
            t + 9 * 3600,
            (minutes + r.randrange(15, 40)) * 60,
        )
        for n in range(max(1, minutes // 40)):
            add(
                "github",
                f"commit/{day}/{n}",
                "commit",
                "Update activity view",
                t + (10 + n) * 3600,
                0,
                {"project": "demo/dayledger"},
            )
        if day.day % 4 != 0:
            add("goodreads", f"read/{day}", "reading", "A Field Guide", t + 21 * 3600)
        for i, (label, lat, lon, hour) in enumerate(
            [
                ("Ferry Building", 37.7955, -122.3937, 8),
                ("Yerba Buena Gardens", 37.7855, -122.4024, 10),
                ("City Lights", 37.7976, -122.4065, 16),
            ]
        ):
            add(
                "location",
                f"walk/{day}/{i}",
                "place",
                label,
                t + hour * 3600,
                0,
                {"lat": lat, "lon": lon},
            )
        add(
            "photos",
            f"sample/{day}",
            "photo",
            "Waterfront sketch",
            t + 8 * 3600 + 420,
            0,
            {"lat": 37.7956, "lon": -122.3932},
        )
    if "photos" not in paused:
        import io

        from PIL import Image, ImageDraw

        im = Image.new("RGB", (300, 170), "#c1d8cf")
        d = ImageDraw.Draw(im)
        d.ellipse((208, 17, 249, 58), fill="#edb46f")
        d.polygon(
            [(0, 109), (50, 72), (94, 101), (151, 57), (190, 94), (241, 74), (300, 108)],
            fill="#547e70",
        )
        d.rectangle((0, 109, 300, 170), fill="#7fa79e")
        d.line((0, 128, 300, 120), fill="#e2ebe0", width=3)
        out = io.BytesIO()
        im.save(out, "JPEG")
        db.execute(
            """INSERT OR IGNORE INTO photos SELECT source,external_id,? FROM activity WHERE source='photos' AND external_id LIKE 'sample/%'""",
            (out.getvalue(),),
        )
    db.commit()
