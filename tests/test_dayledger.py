import os
import tempfile
import time
import unittest
from datetime import date
from unittest.mock import patch

from dayledger import auth, providers, vault
from dayledger.service import add_coverage, answer
from dayledger.store import SCHEMA, UPSERT, database, days_for, seed, summary, timestamp


class LedgerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(
            os.environ, {"DAYLEDGER_DATA": folder.name, "TZ": "America/Los_Angeles"}, clear=True
        )
        env.start()
        self.addCleanup(time.tzset)
        self.addCleanup(env.stop)
        time.tzset()
        self.db = database()
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.now = timestamp("2026-11-27T18:00:00-08:00")

    def test_overlap_midnight_dst_and_month(self):
        # The local clock repeats an hour on November 1.
        start = timestamp("2026-10-31T23:00:00-07:00")
        end = timestamp("2026-11-01T03:00:00-08:00")
        self.db.executemany(
            UPSERT,
            [
                ("local", "a", "coding", "Editor", start, end - start),
                ("calendar", "b", "coding", "[code] Editor", end - 600, 1200),
            ],
        )
        data = summary(self.db, "this month", self.now)
        self.assertEqual(data["totals"]["coding"], 4 * 3600 + 600)
        self.assertEqual(data["days"][0]["coding"], 4 * 3600 + 600)
        self.assertEqual(data["totals"]["events"], 1)
        self.assertEqual(summary(self.db, "last month", self.now)["totals"]["coding"], 3600)

    def test_partial_session_and_explicit_period(self):
        self.db.execute(UPSERT, ("local", "1", "coding", "Session", self.now - 300, 900))
        res = answer(self.db, "How many hours did I game vs. code this month?", "today", self.now)
        self.assertEqual(res["period"], "this month")
        self.assertEqual(res["values"]["coding"], {"value": 0.08, "unit": "hours"})
        with self.assertRaises(ValueError):
            answer(self.db, "How many hours did I code while it was raining?", "today", self.now)
        with self.assertRaises(ValueError):
            answer(self.db, "How many hours did I Spotify plays today?", "today", self.now)

    def test_record_counts_and_missing_source(self):
        self.db.execute(UPSERT, ("strava", "1", "workouts", "Run", self.now - 3600, 1800))
        for q, metric, value in [
            ("How many workouts today?", "workout_count", 1),
            ("How many minutes did I work out today?", "workouts", 30),
        ]:
            self.assertEqual(
                answer(self.db, q, "today", self.now)["values"][metric]["value"], value
            )
        result = answer(self.db, "Compare gaming and coding", "today", self.now)
        add_coverage(result, [{"source": "steam", "demo": False, "last_sync": None}])
        self.assertIsNone(result["values"]["gaming"]["value"])
        self.assertIn("Awaiting", result["answer"])

    def test_month_rollover(self):
        self.assertEqual(
            days_for("last month", date(2026, 1, 1)), (date(2025, 12, 1), date(2025, 12, 31))
        )

    def test_steam_baseline_retry_and_counter_reset(self):
        def library(minutes):
            return {
                "response": {
                    "game_count": 1,
                    "games": [{"appid": 10, "name": "Test", "playtime_forever": minutes}],
                }
            }

        with (
            patch.dict(os.environ, STEAM_ID="test", STEAM_KEY="test"),
            patch.object(
                providers, "fetch", side_effect=[library(n) for n in (1000, 1040, 1040, 990, 992)]
            ),
        ):
            for i in range(5):
                providers.steam(self.db, self.now - 10 + i)
        self.assertEqual(summary(self.db, "today", self.now)["totals"]["gaming"], 42 * 60)

    def test_github_and_spotify_retries(self):
        ts = "2026-11-27T12:00:00Z"
        gh = [{"created_at": ts, "id": "123", "type": "PushEvent", "repo": {"name": "dev/demo"}}]
        music = {"items": [{"played_at": ts, "track": {"name": "Test track"}}]}
        with (
            patch.dict(os.environ, GITHUB_USER="test"),
            patch.object(providers, "access_token", return_value="test"),
            patch.object(providers, "fetch", side_effect=[gh, music, gh, music]),
        ):
            for _ in range(2):
                providers.github(self.db, self.now)
                providers.spotify(self.db, self.now)
        totals = summary(self.db, "today", self.now)["totals"]
        self.assertEqual((totals["github"], totals["plays"], totals["coding"]), (1, 1, 0))

    def test_calendar_paginated_reconciliation(self):
        item = {
            "id": "1",
            "summary": "[code] Test",
            "start": {"dateTime": "2026-11-27T15:00:00Z"},
            "end": {"dateTime": "2026-11-27T16:00:00Z"},
        }
        all_day = {"id": "2", "start": {"date": "2026-11-27"}, "end": {"date": "2026-11-28"}}
        with (
            patch.object(providers, "access_token", return_value="test"),
            patch.object(
                providers,
                "fetch",
                side_effect=[
                    {"items": [item], "nextPageToken": "two"},
                    {"items": [all_day]},
                    {"items": [all_day]},
                ],
            ) as fetch,
        ):
            providers.calendar(self.db, self.now)
            self.assertEqual(summary(self.db, "today", self.now)["totals"]["events"], 2)
            self.assertEqual(fetch.call_args.args[1]["pageToken"], "two")
            providers.calendar(self.db, self.now)
        totals = summary(self.db, "today", self.now)["totals"]
        self.assertEqual((totals["events"], totals["coding"]), (1, 0))

    def test_failed_paginated_import_rolls_back_and_other_provider_syncs(self):
        old = ("strava", "old", "workouts", "Old", int(time.time()) - 600, 120)
        with self.db:
            self.db.execute(UPSERT, old)
        new = {"id": 2, "name": "New", "moving_time": 900, "start_date": "2026-11-27T15:00:00Z"}
        with (
            patch.object(
                providers, "configured", side_effect=lambda s: s in ("calendar", "strava")
            ),
            patch.object(providers, "access_token", return_value="test"),
            patch.object(
                providers,
                "fetch",
                side_effect=[[new], auth.ProviderError("offline"), {"items": []}],
            ),
        ):
            results = providers.sync_all()
        self.assertEqual(results, {"strava": "offline", "calendar": "ok"})
        self.assertEqual(
            [r["title"] for r in self.db.execute("SELECT title FROM activity")], ["Old"]
        )
        self.assertEqual(
            self.db.execute("SELECT error FROM sync WHERE source='strava'").fetchone()[0], "offline"
        )

    def test_oauth_rotation_and_private_storage(self):
        self.db.close()
        with patch.object(vault, "_password", "synthetic-test-password"):
            vault.enable(SCHEMA)
            self.check_encrypted_rotation()

    def check_encrypted_rotation(self):
        with (
            patch.dict(os.environ, STRAVA_CLIENT_ID="id", STRAVA_CLIENT_SECRET="secret"),
            patch.object(
                auth,
                "request_json",
                return_value={
                    "access_token": "access",
                    "refresh_token": "rotated",
                    "expires_in": 3600,
                },
            ),
        ):
            auth.exchange("strava", {}, {"refresh_token": "old"})
            self.assertEqual(auth.access_token("strava"), "access")
        self.assertEqual(auth.tokens("strava")["refresh_token"], "rotated")
        self.assertFalse(auth.token_path("strava").exists())
        self.assertNotIn(b"rotated", vault.live_path().read_bytes())

    def test_demo_isolation_and_repeatable_history(self):
        with database(demo=True) as demo:
            demo.executescript(SCHEMA)
            seed(demo, self.now)
            expected = summary(demo, "this month", self.now)
            seed(demo, self.now)
            self.assertEqual(summary(demo, "this month", self.now), expected)
            self.assertGreater(expected["totals"]["gaming"], 0)
        demo.close()
        self.assertEqual(self.db.execute("SELECT count(*) FROM activity").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
