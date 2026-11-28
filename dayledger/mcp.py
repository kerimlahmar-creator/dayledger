"""A read-only MCP stdio server with an explicit source allowlist."""

import json
import sys
import time
from contextlib import closing

from . import __version__
from .analytics import events, insights, replay
from .records import SLUG
from .store import database, summary

PROTOCOL = "2025-11-25"
TOOLS = {
    "activity_summary": (
        "Totals and daily measurements in an ISO or named period.",
        {"period": "string"},
    ),
    "activity_events": (
        "Read dated events from allowed sources.",
        {
            "since": "string",
            "until": "string",
            "source": "string",
            "kind": "string",
            "limit": "integer",
            "offset": "integer",
        },
    ),
    "day_replay": (
        "Chronological activity for one ISO date.",
        {"date": "string", "limit": "integer", "offset": "integer"},
    ),
    "find_patterns": (
        "Exploratory paired-day correlations, streaks and alerts.",
        {"period": "string"},
    ),
}


def serve_stdio(demo, sources):
    if not sources or not all(SLUG.fullmatch(s) for s in sources):
        raise ValueError("Pass a comma-separated source allowlist.")
    with closing(database(demo)) as db:
        db.execute("CREATE TEMP TABLE permitted(source TEXT PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO permitted VALUES(?)", [(s,) for s in sources])
        db.execute(
            "CREATE TEMP VIEW activity AS SELECT * FROM main.activity WHERE source IN (SELECT source FROM permitted)"
        )
        db.execute(
            "CREATE TEMP VIEW ledger AS SELECT * FROM main.ledger WHERE source IN (SELECT source FROM permitted)"
        )
        db.execute("PRAGMA query_only=ON")
        state = "new"
        for line in sys.stdin:
            req = {}
            reply = {}
            try:
                req = json.loads(line)
                if (
                    not isinstance(req, dict)
                    or req.get("jsonrpc") != "2.0"
                    or not isinstance(req.get("method"), str)
                ):
                    raise ValueError("Invalid JSON-RPC request.")
                method = req["method"]
                params = req.get("params", {})
                if "id" not in req:
                    if method == "notifications/initialized" and state == "initializing":
                        state = "ready"
                    continue
                if method == "initialize" and state == "new":
                    offered = params.get("protocolVersion")
                    version = (
                        offered
                        if offered in (PROTOCOL, "2025-06-18", "2025-03-26", "2024-11-05")
                        else PROTOCOL
                    )
                    result = {
                        "protocolVersion": version,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "dayledger", "version": __version__},
                    }
                    state = "initializing"
                elif method == "ping":
                    result = {}
                elif state != "ready":
                    raise ValueError("Initialize the MCP session first.")
                elif method == "tools/list":
                    result = {
                        "tools": [
                            {
                                "name": name,
                                "description": desc,
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {k: {"type": v} for k, v in fields.items()},
                                    "additionalProperties": False,
                                    "required": ["date"] if name == "day_replay" else [],
                                },
                                "annotations": {"readOnlyHint": True},
                            }
                            for name, (desc, fields) in TOOLS.items()
                        ]
                    }
                elif method == "tools/call":
                    name = params.get("name")
                    args = params.get("arguments", {})
                    if name not in TOOLS:
                        raise ValueError("Unknown tool.")
                    fields = TOOLS[name][1]
                    if (
                        not isinstance(args, dict)
                        or set(args) - set(fields)
                        or any(
                            type(v) is not (int if fields[k] == "integer" else str)
                            for k, v in args.items()
                        )
                    ):
                        raise ValueError("Invalid tool arguments.")
                    now = int(time.time())
                    try:
                        if name == "activity_summary":
                            data = summary(db, args.get("period", "this month"), now)
                        elif name == "activity_events":
                            data = events(db, **args)
                        elif name == "find_patterns":
                            data = insights(db, args.get("period", "this month"), now)
                        else:
                            data = replay(db, args.pop("date"), **args)
                        result = {
                            "content": [{"type": "text", "text": json.dumps(data)}],
                            "isError": False,
                        }
                    except (KeyError, ValueError, TypeError):
                        result = {
                            "content": [
                                {"type": "text", "text": "Invalid date, range or paging arguments."}
                            ],
                            "isError": True,
                        }
                else:
                    reply = {"error": {"code": -32601, "message": "Unknown method."}}
                if not reply:
                    reply = {"result": result}
            except json.JSONDecodeError:
                req = {}
                reply = {"error": {"code": -32700, "message": "Invalid JSON."}}
            except (AttributeError, KeyError, ValueError, TypeError):
                reply = {"error": {"code": -32602, "message": "Invalid request or parameters."}}
            print(
                json.dumps(
                    dict(
                        jsonrpc="2.0", id=req.get("id") if isinstance(req, dict) else None, **reply
                    )
                ),
                flush=True,
            )
