"""OpenAPI descriptions for the local HTTP interface."""

from . import __version__

# Field names ending in * are required.
READ = {
    "summary": ("Daily buckets, totals and coverage", "period"),
    "query": ("Answer a supported activity question", "q* period"),
    "sources": ("Connector status, record counts and retention", ""),
    "events": (
        "Page through activity in chronological order",
        "source kind since until limit offset",
    ),
    "music": ("Page through recorded music plays", "source since until limit offset"),
    "replay": ("Events that start on or overlap one local day", "date limit offset"),
    "heatmap": ("Daily values for one metric", "kind period"),
    "map": ("Page through recorded locations and photo pins", "since until offset"),
    "photo": ("Read an imported photo thumbnail", "source* id*"),
    "insights": ("Observed correlations, streaks and alerts", "period"),
    "weekly": ("Read the recap of the last completed Sunday–Saturday week", ""),
    "review": ("Summarize a period with top titles and artists", "period"),
    "review.html": ("Download a standalone review with selected metrics", "period metrics"),
    "export": ("Stream activity, metadata and thumbnails", "format"),
    "catalog": ("List built-in and installed connectors", ""),
    "comparison": ("Export selected totals for a comparison", "period metrics"),
    "widget.svg": ("Export a widget with selected totals", "period metrics"),
    "status": ("Get server mode, version and local date", ""),
}

POST = {
    "/graphql": ("Run a GraphQL operation", "query* variables operationName"),
    "/api/sql": ("Run a read-only ledger query", "query*"),
    "/api/ask": ("Ask a built-in question or the configured local model", "question* period model"),
    "/api/entry": ("Save a manual note, mood or journal entry", "kind* title* time"),
    "/api/retention": ("Set a retention window and apply it immediately", "source* days"),
    "/api/forget": ("Erase one source and pause its ingestion", "source* confirm*"),
    "/api/plugin/install": ("Install a bundled connector manifest", "id*"),
    "/api/compare": (
        "Compare mutually selected totals over matching dates",
        "friend* metrics period",
    ),
    "/api/rules/preview": ("Preview matching automation rules", ""),
}

TYPES = {
    "since": {"type": "string", "format": "date"},
    "until": {"type": "string", "format": "date"},
    "date": {"type": "string", "format": "date"},
    "time": {"type": "string", "format": "date-time"},
    "limit": {"type": "integer", "minimum": 1, "maximum": 2000},
    "offset": {"type": "integer", "minimum": 0},
    "days": {"type": "integer", "nullable": True, "minimum": 1, "maximum": 36500},
    "period": {"type": "string", "example": "this month"},
    "metrics": {"type": "string", "example": "coding,gaming"},
    "variables": {"type": "object"},
    "friend": {"type": "object"},
    "model": {"type": "boolean"},
}
MEDIA = {"photo": "image/jpeg", "review.html": "text/html", "widget.svg": "image/svg+xml"}
LOCAL_HEADER = {
    "name": "X-Dayledger-Local",
    "in": "header",
    "required": True,
    "schema": {"type": "string", "enum": ["1"]},
}


def parameters(fields):
    return [
        {
            "name": f.rstrip("*"),
            "in": "query",
            "required": f.endswith("*"),
            "schema": TYPES.get(f.rstrip("*"), {"type": "string"}),
        }
        for f in fields.split()
    ]


def description():
    paths = {}
    for route, (summary, fields) in READ.items():
        types = (
            ["application/json", "text/csv"]
            if route == "export"
            else [MEDIA.get(route, "application/json")]
        )
        paths["/api/" + route] = {
            "get": {
                "summary": summary,
                "parameters": parameters(fields),
                "responses": {
                    "200": {"description": summary, "content": {mime: {} for mime in types}}
                },
            }
        }
    for route, (summary, fields) in POST.items():
        params = parameters(fields)
        schema = {"type": "object", "properties": {p["name"]: p["schema"] for p in params}}
        required = [p["name"] for p in params if p["required"]]
        if required:
            schema["required"] = required
        paths[route] = {
            "post": {
                "summary": summary,
                "parameters": [LOCAL_HEADER],
                "requestBody": {
                    "required": True,
                    "content": {"application/json": {"schema": schema}},
                },
                "responses": {
                    "200": {"description": summary},
                    "400": {"description": "Invalid input"},
                },
            }
        }
    paths["/api/import"] = {
        "post": {
            "summary": "Import a selected export (24 MiB maximum)",
            "parameters": [LOCAL_HEADER, *parameters("format* name")],
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            },
            "responses": {
                "200": {"description": "Record counts by source"},
                "413": {"description": "Use the CLI for larger files"},
            },
        }
    }
    return {
        "openapi": "3.0.3",
        "info": {"title": "Dayledger", "version": __version__},
        "paths": paths,
    }
