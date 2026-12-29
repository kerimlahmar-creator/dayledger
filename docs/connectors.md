# Sources and measurement

The live server syncs on startup and every hour. Set `serve --interval SECONDS` to change the cadence (minimum 300). Inspect the last success time and error under **Sources & privacy**. Queries count the history available locally. A first sync or a gap between syncs can leave a period incomplete.

## Live sources

For each setting below, run `python -m dayledger credential NAME` in the live profile. Use the provider's app registration to obtain your own credentials.

| Connector | Settings and setup | What lands in the ledger |
| --- | --- | --- |
| GitHub | `GITHUB_USER`, optionally `GITHUB_READ_TOKEN` with read access to the intended repositories. [Events](https://docs.github.com/en/rest/activity/events) | Recent events and searchable authored commits, with repository and commit time. A commit timestamp provides a count. Logged intervals provide coding duration. |
| Steam | `STEAM_ID` (SteamID64), `STEAM_KEY`. Enable access to game details and playtime for the key. [Player service](https://partner.steamgames.com/doc/webapi/IPlayerService) | The first poll establishes a lifetime-playtime baseline per game. Later increases count on the date observed. Current-game presence expires. |
| Spotify | `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`, then `connect spotify`. Register the exact loopback callback in the README. [Spotify OAuth](https://developer.spotify.com/documentation/web-api/tutorials/code-flow) | Up to the 50 most recent plays per poll, track and artist, plus a time-limited observation of the currently playing item when available. Gaps exceeding the API history window can lose plays. |
| Strava | `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET`, then `connect strava`. Use callback domain `127.0.0.1`. [Strava authorization](https://developers.strava.com/docs/authentication/) | Workout count and moving time on the workout start date. |
| Google Calendar | Enable Calendar API, create a desktop OAuth client, save `CALENDAR_CLIENT_ID` and `CALENDAR_CLIENT_SECRET`, then `connect calendar`. [Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) | Events on the primary calendar. Completed time in timed blocks beginning with `[code]` contributes coding duration. |
| ActivityWatch | Set `DAYLEDGER_ACTIVITYWATCH=1` in a native install on the computer running ActivityWatch. The client reads its local service on port 5600. | Window watcher supplies screen time, browser watcher supplies hostnames, VS Code watcher supplies project intervals. For a container, import a bucket export. |

GitHub's event and search APIs have history and result caps. Calendar and Strava overlap recent pulls and periodically reconcile the last 62 days. Steam totals reflect the interval between observations. Cross-source comparisons inherit these measurement limits.

## File sources

Use **Sources & privacy** for files up to 24 MiB. Larger files can go through the CLI. Reimporting an unchanged export reuses event IDs. A watch checks the selected file during normal sync.

```sh
python -m dayledger import apple-health /path/to/export.zip
python -m dayledger import storygraph /path/to/storygraph.csv
python -m dayledger watch goodreads /path/to/library_export.csv
python -m dayledger catalog --demo
```

| Format ID | Accepted input |
| --- | --- |
| `apple-health` | Health export XML or ZIP. Imports step samples, asleep intervals and workouts. |
| `google-fit`, `oura` | Fit daily activity metrics CSV with date and step count. Oura v2 sleep or daily activity JSON with reported sleep duration or steps. |
| `takeout` | Google Takeout ZIP or recognized JSON files. Supports YouTube watch history, Chrome browser history, location records, Timeline path points, Google Photos geotagged sidecars and Fit daily metrics in the archive. Choose JSON when requesting history exports. |
| `photos` | JPEG with GPS coordinates and EXIF capture time. Stores a downscaled thumbnail and a dated map pin. |
| `activitywatch`, `terminal` | ActivityWatch bucket JSON or timestamped Bash/extended zsh history. Browser imports store hostnames. Terminal imports retain executable names and discard arguments. |
| `letterboxd`, `goodreads` | Letterboxd diary CSV or Goodreads library export CSV with a read date. |
| `storygraph` | [StoryGraph CSV](../examples/storygraph.csv). Imports `Title` as a reading event only when `Read Status` is `read` and `Last Date Read` is a full date (`YYYY/MM/DD` or `YYYY-MM-DD`). Skips blank or partial dates. Uses `Authors` when present and distinguishes editions by `ISBN/UID` (or author), title and completion date. Reimporting the same finish does not duplicate it. |
| `podcasts`, `discord` | Spotify podcast listening-history JSON or Discord presence JSON/JSONL with a timestamp and game/activity name. |
| `bank` | CSV with `date,description,amount` plus optional transaction `id` and `currency`. Use ISO dates and signed decimal amounts. |
| `events` | Full Dayledger JSON/CSV activity export, including source IDs and compatible thumbnail data. |

In **Sources & privacy**, add notes, mood or journal entries with a time of your choice. Log a completed coding session from the CLI, or import it through the focus-session connector.

```sh
python -m dayledger log-code --title "Build search" \
  --start 2026-11-20T16:00:00-08:00 --end 2026-11-20T17:15:00-08:00
```

Coding and screen time merge overlapping intervals and split at local midnight. Sleep uses its wake date. Daily steps use the largest recorded device/source total to reduce overlap. Records from multiple devices therefore may differ from the total calculated by a health app.
