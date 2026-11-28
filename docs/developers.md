# Developer guide

## MCP over stdio

Configure a client to start Dayledger with an explicit source list. Replace the absolute paths below with your checkout and virtual environment. This demo configuration is independent of your live ledger.

```json
{
  "mcpServers": {
    "dayledger-demo": {
      "command": "/absolute/path/to/dayledger/.venv/bin/python",
      "args": ["-m", "dayledger", "mcp", "--demo", "--sources", "github,spotify"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/dayledger",
        "DAYLEDGER_DATA": "/absolute/path/to/demo-data"
      }
    }
  }
}
```

For a live profile, remove `--demo`, set `DAYLEDGER_DATA` to the vault directory, and pass `DAYLEDGER_PASSWORD_FILE` with an absolute path to its password file. Each client receives the sources in its `--sources` list. Available tools support chronological events, a dated replay, period summaries and patterns. Use the read-only SQL or GraphQL console in the local dashboard to explore more directly.

## File connector manifests

The offline catalog ships with a focus-session CSV connector and a reading-log CSV connector. Use **Sources & privacy** to install one, or try the CLI against a live test vault.

```sh
python -m dayledger install dayledger/catalog/ext-focus.json
python -m dayledger import ext-focus examples/focus.csv
```

A manifest maps CSV columns or JSON keys onto the ledger. Start from the [focus manifest](../dayledger/catalog/ext-focus.json). Use a unique ID starting with `ext-`, `version: 1`, a format (`csv` or `json`), an activity `kind`, and field names for `time` and `title`. Optional field names include `seconds`, stable `key` and step `quantity`. Use ISO timestamps with offsets or set `date_format` for local dates. The loader reads these mappings as data. Catalog entries can ship in the repo or be installed from a reviewed manifest file.

## Python connector SDK

Use Python for a live service that needs pagination or authentication. The package runs with the server's permissions after installation and explicit activation. An entry point takes the last successful cursor and the current Unix timestamp and returns a `Batch`. Give each record a stable key within its source. Supply a new cursor only once the batch is complete.

A minimal package can consist of these two files. This example reads an owner-selected JSONL file and uses its line number as the cursor. The file should be append-only. Each line holds an `id`, Unix `ts` and `title`.

`pyproject.toml`

```toml
[build-system]
requires = ["setuptools>=61"]
build-backend = "setuptools.build_meta"

[project]
name = "dayledger-build-log"
version = "0.1.0"

[project.entry-points."dayledger.connectors"]
ext-build-log = "build_log:pull"

[tool.setuptools]
py-modules = ["build_log"]
```

`build_log.py`

```python
import json
import os
from pathlib import Path
from dayledger.sdk import Batch, Event

def pull(cursor, now):
    offset = int(cursor or 0)
    last = offset
    events = []
    with Path(os.environ["BUILD_LOG_FILE"]).open() as stream:
        for index, line in enumerate(stream, start=1):
            if index <= offset:
                continue
            row = json.loads(line)
            events.append(Event(str(row["id"]), "note", row["title"], int(row["ts"])))
            last = index
    return Batch(events=events, cursor=str(last))
```

Install the package into Dayledger's environment with `python -m pip install /path/to/package`. Set `BUILD_LOG_FILE`, run `python -m dayledger enable-plugin ext-build-log`, then `python -m dayledger sync`. The scheduler persists the cursor and events in one transaction. A failed pull rolls back the batch. Per-source retention and forgetting apply to plugins too. Known activity kinds are listed at `/api/catalog`.

## Local HTTP

`GET /api/openapi.json` describes parameters, bodies and response formats. JSON POSTs require `Content-Type: application/json` and `X-Dayledger-Local: 1`. File import takes an octet stream. The owner interface accepts localhost requests. The separate share listener exposes selected totals. See [self-hosting](self-hosting.md) for its configuration.
