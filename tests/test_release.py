import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from contextlib import closing
from datetime import date
from pathlib import Path
from unittest.mock import patch

from dayledger import (
    analytics,
    auth,
    automations,
    interfaces,
    plugins,
    privacy,
    sdk,
    sharing,
    vault,
)
from dayledger.importers import import_file
from dayledger.records import save
from dayledger.service import answer, read_route, write_route
from dayledger.store import SCHEMA, database, midnight, summary, timestamp

BASE = Path(__file__).resolve().parents[1]
HEALTH = b"""<?xml version="1.0"?><!DOCTYPE HealthData [<!ELEMENT HealthData ANY>]><HealthData>
<Record type="HKQuantityTypeIdentifierStepCount" sourceName="Watch" startDate="2026-11-12 09:00:00 -0800" endDate="2026-11-12 10:00:00 -0800" value="100"/>
<Record type="HKQuantityTypeIdentifierStepCount" sourceName="Phone" startDate="2026-11-12 09:00:00 -0800" endDate="2026-11-12 10:00:00 -0800" value="60"/>
<Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Watch" startDate="2026-11-11 23:00:00 -0800" endDate="2026-11-12 07:00:00 -0800" value="HKCategoryValueSleepAnalysisAsleepCore"/>
<Workout workoutActivityType="HKWorkoutActivityTypeWalking" startDate="2026-11-12 09:00:00 -0800" endDate="2026-11-12 09:12:00 -0800"/>
</HealthData>"""


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(
            os.environ, {"DAYLEDGER_DATA": str(self.root), "TZ": "America/Los_Angeles"}, clear=True
        )
        env.start()
        self.addCleanup(time.tzset)
        self.addCleanup(env.stop)
        time.tzset()
        self.db = database()
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.day = "2026-11-12"
        self.start = midnight(date.fromisoformat(self.day))
        self.now = self.start + 22 * 3600

    def load(self, fmt, name, payload):
        if not isinstance(payload, bytes):
            payload = json.dumps(payload).encode()
        with self.db:
            return import_file(self.db, fmt, name, content=payload)

    def archive(self, files):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as z:
            for k, v in files.items():
                z.writestr(k, v)
        return stream.getvalue()

    def test_apple_zip_steps_sleep_and_retries(self):
        archive = self.archive({"apple_health_export/export.xml": HEALTH})
        for _ in range(2):
            self.assertEqual(
                self.load("apple-health", "export.zip", archive)["processed"]["apple-health"], 4
            )
        total = summary(self.db, self.day, self.now)["totals"]
        self.assertEqual(
            [total[k] for k in ("steps", "sleep", "workouts", "workout_count")],
            [100, 28800, 720, 1],
        )

    def test_takeout_native_archives_and_offline_photo_pin(self):
        from PIL import Image

        photo = io.BytesIO()
        Image.new("RGB", (30, 20), "green").save(photo, "JPEG")
        stamp = "2026-11-12T17:00:00Z"
        files = {
            "Takeout/YouTube/history/watch-history.json": json.dumps(
                [{"title": "Watched Example", "time": stamp}]
            ),
            "Takeout/Chrome/BrowserHistory.json": json.dumps(
                {
                    "Browser History": [
                        {
                            "url": "https://example.com/private?q=secret",
                            "time_usec": self.start * 10**6,
                        }
                    ]
                }
            ),
            "Takeout/Location History/Records.json": json.dumps(
                {
                    "locations": [
                        {"timestamp": stamp, "latitudeE7": 374000000, "longitudeE7": -1220000000}
                    ]
                }
            ),
            "Takeout/Fit/Daily activity metrics/data.csv": "Date,Step count\n2026-11-12,1234\n",
            "Takeout/Google Photos/2026/test.jpg": photo.getvalue(),
            "Takeout/Google Photos/2026/test.jpg.supplemental-metadata.json": json.dumps(
                {
                    "title": "test.jpg",
                    "geoDataExif": {"latitude": 37.4, "longitude": -122},
                    "photoTakenTime": {"timestamp": str(self.start)},
                }
            ),
        }
        result = self.load("takeout", "takeout.zip", self.archive(files))
        self.assertEqual(
            set(result["processed"]), {"youtube", "browser", "google-fit", "photos", "location"}
        )
        points = read_route(
            self.db, "/api/map", {"since": self.day, "until": self.day}, False, self.now
        )["points"]
        self.assertEqual(len(points), 2)
        self.assertEqual(sum(r["has_photo"] for r in points), 1)
        self.assertNotIn("q=secret", str(analytics.events(self.db, since=self.day, until=self.day)))

    def test_storygraph_only_dated_finishes_survive_reimport(self):
        csv = (BASE / "examples/storygraph.csv").read_bytes()
        for _ in range(2):
            result = self.load("storygraph", "export.csv", csv)
            self.assertEqual(result["processed"], {"storygraph": 2})
            csv = csv.replace(b"2026/11/12", b"2026-11-12")
            csv = csv.replace(b"demo-2,read,\n", b"demo-2,read\n")
        rows = self.db.execute(
            "SELECT kind, title, ts, data FROM ledger WHERE source='storygraph'"
        ).fetchall()
        self.assertEqual(len(rows), 2)
        authors = {json.loads(r["data"])["author"] for r in rows}
        self.assertEqual(authors, {"A. Example", "F. Example"})
        for row in rows:
            self.assertEqual(
                (row["kind"], row["title"], row["ts"]), ("reading", "The River, Again", self.start)
            )

    def test_media_health_terminal_computer_and_bank_formats(self):
        rows = [
            (
                "goodreads",
                "books.csv",
                b"Book Id,Title,Author,Date Read\n25,Clouds,A.,2026/11/12\n",
                "reading",
            ),
            (
                "letterboxd",
                "diary.csv",
                b"Date,Name,Year,Watched Date\n2026-11-12,Clouds,2020,2026-11-12\n",
                "movie",
            ),
            (
                "bank",
                "bank.csv",
                b"date,description,amount,currency\n2026-11-12,Sample,-10.95,USD\n2026-11-12,Sample,-10.95,USD\n",
                "transaction",
            ),
            (
                "oura",
                "oura.json",
                {
                    "data": [
                        {
                            "id": "a",
                            "bedtime_end": "2026-11-12T07:00:00-08:00",
                            "total_sleep_duration": 21600,
                        }
                    ]
                },
                "sleep",
            ),
            (
                "podcasts",
                "audio.json",
                [{"episode_name": "Sample", "ts": "2026-11-12T08:00:00Z", "ms_played": 60000}],
                "podcast",
            ),
            (
                "discord",
                "events.jsonl",
                b'{"timestamp":"2026-11-12T18:00:00Z","game_name":"Sample game"}\n',
                "presence",
            ),
            (
                "terminal",
                "history",
                f": {self.start}:5;git commit --message PRIVATE\n".encode(),
                "terminal",
            ),
            (
                "activitywatch",
                "aw.json",
                {
                    "buckets": {
                        "watcher-vscode": {
                            "events": [
                                {
                                    "id": 1,
                                    "timestamp": "2026-11-12T18:00:00Z",
                                    "duration": 600,
                                    "data": {"project": "Private project"},
                                }
                            ]
                        }
                    }
                },
                "coding",
            ),
        ]
        for fmt, name, payload, kind in rows:
            with self.subTest(fmt=fmt):
                self.load(fmt, name, payload)
                self.load(fmt, name, payload)
                self.assertEqual(
                    self.db.execute(
                        "SELECT count(*) FROM activity WHERE kind=?", (kind,)
                    ).fetchone()[0],
                    2 if kind == "transaction" else 1,
                )
        self.assertEqual(
            self.db.execute("SELECT title FROM activity WHERE kind='terminal'").fetchone()[0], "git"
        )

    def test_json_and_csv_roundtrip_unicode_and_missing_source_validation(self):
        records = [
            {
                "source": "test",
                "external_id": "001",
                "kind": "note",
                "title": "comma, newline\n🍉",
                "ts": self.start,
                "seconds": 0,
                "data": {"hello": "世界"},
            }
        ]
        self.load("events", "events.json", records)
        for fmt in ("csv", "json"):
            exported = b"".join(interfaces.export_chunks(self.db, fmt))
            self.db.execute("DELETE FROM activity")
            self.load("events", "copy." + fmt, exported)
            self.assertEqual(analytics.events(self.db, until=self.day)["events"], records)
        with self.assertRaises(ValueError):
            self.load("events", "invalid.json", [records[0], dict(records[0], source="../")])
        self.assertEqual(self.db.execute("SELECT count(*) FROM activity").fetchone()[0], 1)

    def test_catalog_install_and_reference_plugin_cursor(self):
        m = json.loads((BASE / "dayledger/catalog/ext-focus.json").read_text())
        with self.db:
            plugins.install(self.db, m)
        self.load(
            "ext-focus",
            "focus.csv",
            b"started_at,project,seconds\n2026-11-12T09:00:00-08:00,Project,600\n",
        )
        self.assertTrue(
            next(x for x in plugins.catalog(self.db) if x["id"] == "ext-focus")["installed"]
        )
        with self.assertRaises(ValueError):
            plugins.install(self.db, dict(m, exec="no"))

        class Point:
            def load(inner):
                def pull(cursor, now):
                    self.assertIn(cursor, (None, "next"))
                    return sdk.Batch([sdk.Event("stable", "reading", "Book", self.start)], "next")

                return pull

        with patch.object(sdk, "available", return_value={"ext-test": Point()}):
            sdk.enable(self.db, "ext-test")
            for _ in range(2):
                with self.db:
                    sdk.pull(self.db, "ext-test", self.now)
        self.assertEqual(self.db.execute("SELECT cursor FROM live_plugins").fetchone()[0], "next")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM activity WHERE source='ext-test'").fetchone()[0],
            1,
        )

    def test_forget_cascades_disables_and_retention_prevents_reimport(self):
        now = int(time.time())
        for source in ("photos", "music"):
            with self.db:
                save(self.db, source, "id", "note", "private", now, data={"value": "secret"})
        self.db.execute("INSERT INTO photos VALUES('photos','id',?)", (b"thumbnail",))
        self.db.execute("INSERT INTO secrets VALUES('photos','token','sample')")
        self.db.execute("INSERT INTO recaps VALUES('prior','{}')")
        self.db.commit()
        r = privacy.forget(self.db, "photos", demo=True)
        self.assertEqual(r["deleted"], 1)
        for table in ("activity", "event_data", "photos", "secrets"):
            self.assertEqual(
                self.db.execute(f"SELECT count(*) FROM {table} WHERE source='photos'").fetchone()[
                    0
                ],
                0,
            )
        self.assertEqual(self.db.execute("SELECT count(*) FROM recaps").fetchone()[0], 0)
        fresh = {"source": "photos", "kind": "note", "title": "private", "ts": now}
        self.assertEqual(self.load("events", "x.json", [fresh])["skipped_by_policy"], 1)
        privacy.retention(self.db, "music", 7)
        self.assertEqual(
            self.load("events", "x.json", [dict(fresh, source="music", ts=now - 9 * 86400)])[
                "skipped_by_policy"
            ],
            1,
        )

    def test_sql_graphql_and_scoped_sharing(self):
        with self.db:
            save(self.db, "manual", "a", "journal", "Private journal entry", self.start)
            save(self.db, "local", "b", "coding", "private/repo", self.start, 600)
            self.db.execute("INSERT INTO secrets VALUES('test','key','private-value')")
        rows = interfaces.sql(self.db, "SELECT source,COUNT(*) FROM ledger GROUP BY source")
        self.assertEqual(len(rows["rows"]), 2)
        for stmt in ("SELECT value FROM secrets", "DELETE FROM activity", "PRAGMA database_list"):
            with self.assertRaises(ValueError):
                interfaces.sql(self.db, stmt)
        result = interfaces.graphql_api(
            self.db,
            {
                "query": "query($s:String!){ events(source:$s){events{kind data}} }",
                "variables": {"s": "local"},
            },
            self.now,
        )
        self.assertEqual(result["data"]["events"]["events"], [{"kind": "coding", "data": {}}])
        projection = sharing.projection(self.db, ["coding"], self.day, self.now)
        self.assertEqual(projection["metrics"], {"coding": 600})
        for exported in (
            str(projection).encode(),
            sharing.page(projection),
            sharing.widget(projection),
        ):
            self.assertNotIn(b"private", exported.lower())
            self.assertNotIn(b"journal", exported.lower())
        self.assertEqual(
            sharing.compare(projection, dict(projection, metrics={"coding": 180, "steps": 100}))[0][
                "difference"
            ],
            420,
        )

    def test_manual_entry_respects_explicit_timestamp(self):
        body = {
            "kind": "journal",
            "title": "Finished the sample project",
            "time": "2026-11-12T15:30:00Z",
        }
        write_route(self.db, "/api/entry", body, True, self.now)
        row = self.db.execute("SELECT ts FROM ledger WHERE source='manual'").fetchone()
        self.assertEqual(row[0], timestamp(body["time"]))

    def test_replay_date_pagination_and_pitch_questions(self):
        for i in range(3):
            save(self.db, "source", str(i), "plays", str(i), self.start + i)
        save(self.db, "local", "prev", "coding", "Continues past midnight", self.start - 300, 900)
        first = analytics.replay(self.db, self.day, 2)
        second = analytics.replay(self.db, self.day, 2, first["next_offset"])
        self.assertEqual(
            [e["external_id"] for e in first["events"] + second["events"]], ["prev", "0", "1", "2"]
        )
        self.assertIn(
            "Continues past midnight",
            answer(self.db, "What was I doing on Nov 12?", "this month", self.now)["answer"],
        )
        self.assertEqual(
            answer(self.db, "Hours gaming vs. coding in November?", "today", self.now)["period"],
            "2026-11",
        )
        self.assertIn(
            "overlapping",
            answer(self.db, "What music do I play when most productive?", "last month", self.now)[
                "answer"
            ],
        )
        self.assertIn(
            "Three days",
            answer(self.db, "Do I code more on days I sleep well?", "this month", self.now)[
                "answer"
            ],
        )

    def test_correlation_requires_complete_paired_days_and_streaks(self):
        for i in range(10):
            start = self.start - (10 - i) * 86400
            save(self.db, "local", str(i), "coding", "Project", start, 60 * (i + 1))
            if i != 0:
                save(self.db, "steam", str(i), "gaming", "Game", start, 120 * (i + 1))
        result = analytics.insights(self.db, "this month", self.now)
        pair = next(p for p in result["patterns"] if p["a"] == "coding" and p["b"] == "gaming")
        self.assertEqual((pair["r"], pair["days"]), (1, 9))
        self.assertEqual(result["streaks"]["coding"]["best"], 10)
        self.assertEqual(analytics.correlation([(1, 2)] * 12), None)

    def test_automation_preview_failure_retry_deduplication(self):
        cfg = [
            {
                "id": "goal",
                "metric": "coding",
                "condition": "at_least",
                "value": 60,
                "action": "webhook",
                "url_env": "HOOK",
            }
        ]
        rulefile = self.root / "rules.json"
        rulefile.write_text(json.dumps(cfg))
        with self.db:
            save(self.db, "local", "x", "coding", "Project", self.start, 300)
        with (
            patch.dict(os.environ, DAYLEDGER_RULES=str(rulefile)),
            patch.object(automations, "dispatch", side_effect=[OSError("offline"), None]) as send,
        ):
            self.assertEqual(automations.run_rules(self.db, self.now)["goal"], "would send")
            self.assertEqual(send.call_count, 0)
            self.assertEqual(automations.run_rules(self.db, self.now, True)["goal"], "failed")
            automations.run_rules(self.db, self.now + 1, True)
            self.assertEqual(automations.run_rules(self.db, self.now + 200, True)["goal"], "sent")
            automations.run_rules(self.db, self.now + 400, True)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args_list[0].args[1], send.call_args_list[1].args[1])

    def test_encrypted_legacy_migration_and_password_unlock(self):
        with self.db:
            save(self.db, "manual", "legacy", "note", "Private Unicode 雨", self.start)
        self.db.close()
        path = auth.token_path("strava")
        path.write_text(
            json.dumps(
                {"access_token": "private-test-access", "refresh_token": "private-test-refresh"}
            )
        )
        with patch.object(vault, "_password", "correct-test-pass"):
            vault.enable(SCHEMA)
            self.assertFalse(path.exists())
            self.assertTrue(vault.encrypted())
            with closing(database()) as checked:
                self.assertEqual(
                    interfaces.sql(checked, "SELECT title FROM ledger")["rows"][0][0],
                    "Private Unicode 雨",
                )
            self.assertEqual(auth.tokens("strava")["refresh_token"], "private-test-refresh")
        self.assertNotIn(b"private-test-refresh", vault.live_path().read_bytes())
        with patch.object(vault, "_password", "wrong-test-pass"):
            with self.assertRaises(ValueError):
                database()

    def test_mcp_handshake_scope_and_real_tools(self):
        with self.db:
            save(self.db, "manual", "1", "journal", "Excluded text", self.start)
            save(self.db, "spotify", "2", "plays", "Visible track", self.start)
        self.db.close()
        password = self.root / "test-password"
        password.write_text("fixture-password")
        os.environ["DAYLEDGER_PASSWORD_FILE"] = str(password)
        cli = [sys.executable, "-m", "dayledger"]
        locked = subprocess.run(cli + ["catalog"], cwd=BASE, text=True, capture_output=True)
        self.assertNotEqual(locked.returncode, 0)
        self.assertIn("vault", locked.stderr)
        subprocess.run(cli + ["vault"], cwd=BASE, check=True, capture_output=True)
        calls = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "activity_events",
                    "arguments": {"since": self.day, "until": self.day},
                },
            },
            {
                "id": 4,
                "method": "tools/call",
                "params": {"name": "activity_summary", "arguments": {"period": self.day}},
            },
        ]
        proc = subprocess.run(
            [sys.executable, "-m", "dayledger", "mcp", "--sources", "spotify"],
            input="".join(json.dumps(dict(jsonrpc="2.0", **x)) + "\n" for x in calls),
            cwd=BASE,
            text=True,
            capture_output=True,
            check=True,
            env=os.environ.copy(),
        )
        out = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual(len(out), 4)
        self.assertEqual(len(out[1]["result"]["tools"]), 4)
        self.assertIn("Visible track", proc.stdout)
        self.assertNotIn("Excluded text", proc.stdout)
        self.assertEqual(
            json.loads(out[-1]["result"]["content"][0]["text"])["totals"]["journal"], 0
        )
