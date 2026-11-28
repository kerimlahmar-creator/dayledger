"""A local catalog of declarative connector plugins. Manifests contain field mappings."""

import json
from pathlib import Path

from .records import KINDS, SLUG

MARKET = Path(__file__).with_name("catalog")
FIELDS = {
    "id",
    "name",
    "description",
    "version",
    "format",
    "kind",
    "time",
    "title",
    "key",
    "seconds",
    "quantity",
    "date_format",
}


def validate(manifest):
    if not isinstance(manifest, dict) or set(manifest) - FIELDS:
        raise ValueError("Unknown connector manifest fields.")
    if not SLUG.fullmatch(manifest.get("id", "")) or not manifest["id"].startswith("ext-"):
        raise ValueError("Plugin IDs must start with ext-.")
    if manifest.get("version") != 1 or manifest.get("format") not in ("csv", "json"):
        raise ValueError("Use manifest version 1 and csv or json format.")
    if manifest.get("kind") not in KINDS - {"place", "photo"}:
        raise ValueError("Unsupported connector activity type.")
    for field in ("name", "title", "time"):
        if not isinstance(manifest.get(field), str) or not manifest[field]:
            raise ValueError(f"Manifest needs {field}.")
    if manifest["kind"] == "steps" and not manifest.get("quantity"):
        raise ValueError("Step connectors need a quantity column.")
    return manifest


def catalog(db):
    entries = {
        m["id"]: dict(m, installed=False)
        for m in (validate(json.loads(path.read_text())) for path in sorted(MARKET.glob("*.json")))
    }
    for row in db.execute("SELECT manifest FROM plugins"):
        m = json.loads(row["manifest"])
        entries[m["id"]] = dict(m, installed=True)
    return list(entries.values())


def install(db, manifest):
    m = validate(manifest)
    db.execute("INSERT OR REPLACE INTO plugins VALUES(?,?)", (m["id"], json.dumps(m)))
    return m["id"]


def import_plugin(writer, identifier, stream):
    from datetime import datetime

    from .importers import json_data, text_rows

    row = writer.db.execute("SELECT manifest FROM plugins WHERE id=?", (identifier,)).fetchone()
    if not row:
        raise ValueError("Choose an installed connector from the catalog.")
    m = json.loads(row[0])
    rows = text_rows(stream) if m["format"] == "csv" else json_data(stream)
    for row in rows:
        ts = row[m["time"]]
        if m.get("date_format"):
            ts = int(datetime.strptime(ts, m["date_format"]).timestamp())
        data = {"value": int(row[m["quantity"]])} if "quantity" in m else {}
        writer.put(
            identifier,
            m["kind"],
            row[m["title"]],
            ts,
            int(float(row[m["seconds"]])) if "seconds" in m else 0,
            data,
            row[m["key"]] if "key" in m else None,
        )
