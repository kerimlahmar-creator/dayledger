import base64
import csv
import io
import json
import sqlite3
import time

from .analytics import events, insights, replay
from .store import summary

COLUMNS = ("source", "external_id", "kind", "title", "ts", "seconds", "data", "thumbnail")


def export_chunks(db, fmt):
    if fmt not in ("json", "csv"):
        raise ValueError("Choose JSON or CSV.")
    buf = io.StringIO()
    writer = csv.DictWriter(buf, COLUMNS)
    if fmt == "json":
        yield b'{"format":"dayledger-events/1","events":['
    else:
        writer.writeheader()
        yield buf.getvalue().encode()
    for i, row in enumerate(
        db.execute(
            "SELECT l.*,p.jpeg FROM ledger l LEFT JOIN photos p USING(source,external_id) ORDER BY l.ts,l.source,l.external_id"
        )
    ):
        out = dict(row)
        blob = out.pop("jpeg")
        out["thumbnail"] = base64.b64encode(blob).decode() if blob else ""
        if fmt == "json":
            out["data"] = json.loads(out["data"])
            yield (("," if i else "") + json.dumps(out, allow_nan=False)).encode()
        else:
            buf.seek(0)
            buf.truncate(0)
            writer.writerow(out)
            yield buf.getvalue().encode()
    if fmt == "json":
        yield b"]}"


def sql(db, statement):
    if not isinstance(statement, str) or not 0 < len(statement) <= 8000:
        raise ValueError("Enter a SELECT query of up to 8000 characters.")
    allowed_functions = {
        "abs",
        "avg",
        "coalesce",
        "count",
        "date",
        "datetime",
        "ifnull",
        "json_extract",
        "length",
        "lower",
        "max",
        "min",
        "nullif",
        "round",
        "strftime",
        "substr",
        "sum",
        "time",
        "total",
        "upper",
        "typeof",
        "like",
    }

    def allow(code, arg, field, *unused):
        if code == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if code == sqlite3.SQLITE_READ and arg in ("ledger", "activity", "event_data"):
            return sqlite3.SQLITE_OK
        if code == sqlite3.SQLITE_FUNCTION and field and field.lower() in allowed_functions:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    stop = time.monotonic() + 1.5
    db.set_authorizer(allow)
    db.set_progress_handler(lambda: int(time.monotonic() > stop), 1000)
    try:
        cursor = db.execute(statement)
        columns = [c[0] for c in cursor.description]
        rows = cursor.fetchmany(201)
        return {
            "columns": columns,
            "rows": [list(r) for r in rows[:200]],
            "truncated": len(rows) > 200,
        }
    except Exception:
        raise ValueError(
            "Use one read-only SELECT on ledger. The console limits expensive queries and returns 200 rows."
        ) from None
    finally:
        db.set_progress_handler(None, 0)
        db.set_authorizer(
            lambda *args: sqlite3.SQLITE_OK
        )  # Python 3.9 cannot clear a callback with None.


def graphql_api(db, body, now):
    from graphql import build_schema, graphql_sync

    schema = build_schema("""
        scalar JSON
        type Event {source:String!, external_id:String!, kind:String!, title:String!, ts:Float!, seconds:Int!, data:JSON!}
        type Page {events:[Event!]!, next_offset:Int}
        type Day {date:String!, start:Float!, end:Float!, events:[Event!]!, next_offset:Int}
        type Summary {period:String!, start:String!, end:String!, totals:JSON!, days:[JSON!]!}
        type Insights {start:String!,end:String!,patterns:[JSON!]!,alerts:[String!]!,streaks:JSON!}
        type Query {
          events(since:String,until:String,source:String,kind:String,limit:Int=100,offset:Int=0):Page!
          replay(date:String!,limit:Int=100,offset:Int=0):Day!
          summary(period:String="this month"):Summary!
          insights(period:String="this month"):Insights!
        }
    """)
    query = body.get("query")
    if not isinstance(query, str) or len(query) > 12000:
        raise ValueError("Provide a GraphQL query under 12000 characters.")
    root = {
        "events": lambda info, **kw: events(db, **kw),
        "replay": lambda info, date, **kw: replay(db, date, **kw),
        "summary": lambda info, period: summary(db, period, now),
        "insights": lambda info, period: insights(db, period, now),
    }
    for field, resolver in root.items():
        schema.query_type.fields[field].resolve = lambda obj, info, _resolver=resolver, **kw: (
            _resolver(info, **kw)
        )
    result = graphql_sync(
        schema,
        query,
        variable_values=body.get("variables"),
        operation_name=body.get("operationName"),
    )
    return result.formatted
