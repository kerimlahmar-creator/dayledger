# Dayledger

Dayledger is a self-hosted activity dashboard and API. Ask “How many hours did I game vs. code this month?”, inspect the days behind the answer, or run your own SQL against the same local ledger.

![The Dayledger overview showing gaming, coding, source coverage and the query console with synthetic data](docs/dashboard.jpg)

## Run the demo

```sh
docker compose up --build
```

Open [the dashboard](http://127.0.0.1:8765). The demo seeds 62 days of synthetic activity in a separate database. It works without connecting an account. Docker publishes the dashboard on loopback. Set `TZ` to your IANA time zone for local day boundaries.

For a native install on macOS or Linux, run these commands from the checkout. Python 3.9+ is supported.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m dayledger serve --demo
```

## Explore a day

- **Overview** compares Steam playtime with recorded coding intervals, plots daily totals and shows source coverage. Coding can come from VS Code, a calendar block starting with `[code]` or a manually logged session. Overlapping intervals count once.
- **Day replay** follows music, code, games and places through a selected date. Scrub, play, or use the arrow keys. Select a map pin to inspect its timestamp and photo. The map and thumbnails load locally.
- **Patterns** shows a contribution heatmap, coding/workout/reading streaks, unusual activity and associations across completed days. Each correlation reports the sample size. Missing observations and partial days are excluded from paired comparisons.
- **Year in review** offers a written recap, rankings, and a standalone HTML page built from the totals you select. A Sunday recap covers the preceding Sunday through Saturday.
- **Sources & privacy** shows sync status, file import, manual mood/journal entries, connector installation, per-source retention and forgetting.
- **Developer tools** includes read-only SQL, a GraphQL explorer, the REST schema, streaming exports and a source-scoped MCP command. The layout uses locally bundled [Primer CSS](https://github.com/primer/css) and [Octicons](https://github.com/primer/octicons).

![Scrubbing through a synthetic day in Life replay](docs/life-replay.gif)

## Connect your accounts

Create an encrypted live profile from the native installation. The vault command prompts for a password. Choose a private data directory and keep its password available for future unlocks.

```sh
export DAYLEDGER_DATA="$PWD/data"
python -m dayledger vault
python -m dayledger credential GITHUB_USER
python -m dayledger sync
python -m dayledger serve
```

Additional `credential` commands accept provider keys and OAuth app settings through a hidden prompt. Connect Spotify, Strava or Google Calendar with `python -m dayledger connect PROVIDER`. The local OAuth callback is `http://127.0.0.1:8766/callback`. The server polls at startup and then hourly. Each source has independent sync status and retry timing. Use `--port 8767` to run live alongside a demo.

Upgrading an existing installation? Stop its processes, back up the private data directory, then run `python -m dayledger vault` with that directory selected. It verifies an encrypted copy before replacing the database, imports configured credentials and removes migrated OAuth token files. Remove migrated credential values from your old `.env`. Older backups still have their original protection. The password unlocks storage at startup. Local processes can access the API while the dashboard runs.

See [source setup and import formats](docs/connectors.md) and [Docker setup for encrypted profiles](docs/self-hosting.md).

## Query the ledger

```sh
curl -G http://127.0.0.1:8765/api/query \
  --data-urlencode 'q=How many hours did I game vs. code this month?'

curl -G http://127.0.0.1:8765/api/music \
  --data-urlencode 'since=2026-11-01' --data-urlencode 'limit=10'

curl http://127.0.0.1:8765/graphql \
  -H 'Content-Type: application/json' -H 'X-Dayledger-Local: 1' \
  -d '{"query":"{ events(source: \"github\", limit: 2) { events { ts title } } }"}'
```

Try “Do I code more on days I sleep well?”, “What music do I play when I code?” or “What was I doing on Nov 12?”. These built-in questions run locally. The optional Ollama integration accepts open-ended questions using an installed model. See [self-hosting](docs/self-hosting.md) for configuration.

In **Developer tools**, run this against the sample or your own profile.

```sql
SELECT date(ts, 'unixepoch', 'localtime') AS day,
       COUNT(*) AS plays
FROM ledger
WHERE kind = 'plays'
GROUP BY day
ORDER BY day DESC
LIMIT 7
```

The ledger exposes `source`, `external_id`, `kind`, `title`, Unix timestamp `ts`, duration `seconds` and JSON metadata `data`. The SQL console returns up to 200 rows. Paginated REST endpoints return `next_offset`. A full JSON or CSV activity export includes metadata and photo thumbnails. Share exports in **Year in review** contain only selected totals. [Local OpenAPI description](http://127.0.0.1:8765/api/openapi.json)

## Connect an assistant or build an extension

```sh
python -m dayledger mcp --demo --sources github,spotify
```

Launch this as an MCP **stdio** server from your client. It offers `activity_summary`, `activity_events`, `day_replay` and `find_patterns`. Every tool reads through the source allowlist. For live use, point the client at the unlocked profile using a private password file. A remote AI client may receive the records it requests. [Client configuration, connector SDK and examples](docs/developers.md)

## Verify a checkout

```sh
python -m unittest discover -s tests -v
docker build --target test .
```

These tests use synthetic activity, temporary databases and provider fixtures. The runtime serves its UI assets locally, including map outlines derived from the [Natural Earth low-resolution dataset](https://www.naturalearthdata.com/).

[Release notes](docs/release-0.2.md)
