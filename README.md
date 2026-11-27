# Dayledger

A local activity dashboard and read-only JSON API for one person. Compare Steam playtime with logged coding sessions, count Spotify plays and GitHub events, and see Strava workouts alongside your Google Calendar. Queries run locally with a small set of supported phrases.

## Try it

From the repository directory on macOS or Linux, run with Python 3.9 or newer. The standard library includes all dependencies.

```sh
python3 -m dayledger serve --demo
```

Open [the dashboard](http://127.0.0.1:8765). Click **Run query** to compare gaming with coding this month. The period selector also supports today, this week (Monday onward) and last month. The demo uses generated records in its own SQLite database and makes no provider requests.

## Use your accounts

1. Copy the example with `cp .env.example .env` and restrict access with `chmod 600 .env`. Fill in the sources you want. Shell environment variables take precedence.
2. For each OAuth provider, register your own app, enter its ID and secret in `.env`, then run the matching connection command below on the computer running Dayledger. The browser returns authorization to `http://127.0.0.1:8766/callback`.
3. Run `python3 -m dayledger sync` to import now. Stop the demo with Ctrl-C, then run `python3 -m dayledger serve` to open the live dashboard. Use `--port 8767` to run it alongside the demo.

| Source | Setup | Measurement |
| --- | --- | --- |
| Steam | Set `STEAM_ID` to your numeric SteamID64 and `STEAM_KEY` to your Web API key. Your game details and playtime must be visible to the key. [Steam keys](https://steamcommunity.com/dev/apikey) · [Player service](https://partner.steamgames.com/doc/webapi/IPlayerService) | The first reading for each game establishes its baseline. Later increases in lifetime minutes count on the date observed. Offline gaps can shift time across a date boundary. |
| GitHub | Set `GITHUB_USER`. Public activity works with a username. For private activity use your own account and an appropriately scoped read token in `GITHUB_READ_TOKEN`. [Events API](https://docs.github.com/en/rest/activity/events) | Counts returned events, including pushes, pull requests and issues. Each sync requests up to 300 recent events. |
| Spotify | Set `SPOTIFY_CLIENT_ID` and `SPOTIFY_CLIENT_SECRET`. Register the exact callback URI above, then run `python3 -m dayledger connect spotify`. [App setup](https://developer.spotify.com/documentation/web-api/tutorials/code-flow) · [Playback history](https://developer.spotify.com/documentation/web-api/reference/get-recently-played) | Imports up to the latest 50 track plays per poll. Listening gaps longer than that window can leave missing plays. |
| Strava | Set `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET`. Register `127.0.0.1` as the authorization callback domain. Run `python3 -m dayledger connect strava` and grant activity read access. [Authorization](https://developers.strava.com/docs/authentication/) · [Activities](https://developers.strava.com/docs/reference/#api-Activities-getLoggedInAthleteActivities) | Imports workout counts and moving seconds. Each workout belongs to its start date. |
| Google Calendar | Enable the Calendar API, create a Desktop app OAuth client, and set `CALENDAR_CLIENT_ID` and `CALENDAR_CLIENT_SECRET`. Run `python3 -m dayledger connect calendar`. [Desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [Calendar events](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) | Counts primary-calendar events on their start date, including all-day and recurring events. Timed blocks whose titles start with `[code]` also contribute coding time. |

The running server syncs on startup and every 15 minutes thereafter. Change the interval with `--interval SECONDS` (minimum 300). Each source commits independently. A failed import keeps the last successful data and exposes its error in **Data sources**. Strava and Calendar reconcile a rolling 62-day window. Older imported history stays on disk.

### Log a coding session

Use a completed calendar block such as `[code] Build search`, or record actual start and end times with the CLI.

```sh
python3 -m dayledger log-code --title "Build search" \
  --start 2026-11-20T16:00:00-08:00 --end 2026-11-20T17:15:00-08:00
```

Coding totals merge overlapping intervals, split at local midnight and count elapsed time through the current instant. A GitHub push supplies an activity timestamp. Coding hours depend on the sessions you log. For a server in a different time zone, set an IANA zone such as `TZ=America/Los_Angeles` in `.env`.

## Query the API

```sh
curl -G http://127.0.0.1:8765/api/query \
  --data-urlencode 'q=How many hours did I game vs. code this month?'
curl -G http://127.0.0.1:8765/api/summary --data-urlencode 'period=last month'
curl http://127.0.0.1:8765/api/sources
```

- `/api/query` returns the answer, values with units, date range, demo flag and source status. Try “How many Spotify plays this week?”, “How many workouts last month?”, “How many minutes did I work out today?” or “Compare gaming and coding”. An explicit period in the question overrides the `period` parameter. Unsupported questions return HTTP 400.
- `/api/summary` provides totals, daily buckets and up to 12 recent activities. The keys `gaming`, `coding` and `workouts` measure seconds. The keys `plays`, `github`, `events` and `workout_count` measure counts. These totals describe records on disk. Use the source statuses to distinguish missing imports from zero activity.
- `/api/sources` returns configuration state, the last successful import time (Unix seconds) and any sync error. A provider’s first successful import can cover just part of the requested period.

## Storage and access

The server listens on the IPv4 loopback interface. Other processes on your machine can read the dashboard API. For access from another computer, use an SSH tunnel to the loopback port.

By default SQLite files, refresh tokens and sync state live in the ignored `data/` directory. Files rely on operating-system permissions for privacy. Set `DAYLEDGER_DATA` to a private directory outside the checkout for a different location. Use a separate directory per person or provider-account set. Keep the data directory and `.env` private when backing up. To disconnect a provider, revoke its app authorization on the provider's website and remove its local token file or key.

## Verify

```sh
python3 -m unittest discover -s tests -v
```

The tests use temporary databases and recorded-shape fixtures. They run offline.
