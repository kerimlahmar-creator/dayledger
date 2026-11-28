"""Version 1 of the explicitly enabled, installed Python connector interface."""

from dataclasses import dataclass, field
from importlib.metadata import entry_points
from typing import Iterable, Optional

from .records import SLUG

GROUP = "dayledger.connectors"


@dataclass(frozen=True)
class Event:
    key: str
    kind: str
    title: str
    timestamp: int
    seconds: int = 0
    data: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Batch:
    events: Iterable[Event]
    cursor: Optional[str] = None


def available():
    groups = entry_points()
    points = groups.select(group=GROUP) if hasattr(groups, "select") else groups.get(GROUP, [])
    return {p.name: p for p in points if SLUG.fullmatch(p.name) and p.name.startswith("ext-")}


def enable(db, name):
    points = available()
    if name not in points:
        raise ValueError(
            "Install a reviewed package exposing a dayledger.connectors entry point first."
        )
    with db:
        db.execute("INSERT OR IGNORE INTO live_plugins VALUES(?,NULL)", (name,))
        db.execute("UPDATE policy SET paused=0 WHERE source=?", (name,))


def pull(db, name, now):
    from .importers import Writer

    plugin = available().get(name)
    if not plugin:
        raise ValueError("An enabled connector package is missing.")
    cursor = db.execute("SELECT cursor FROM live_plugins WHERE id=?", (name,)).fetchone()[0]
    batch = plugin.load()(cursor, now)
    if not isinstance(batch, Batch) or (
        batch.cursor is not None and not isinstance(batch.cursor, str)
    ):
        raise ValueError("A connector must return a Batch with an optional string cursor.")
    writer = Writer(db)
    for e in batch.events:
        if not isinstance(e, Event) or not e.key:
            raise ValueError("Return events with stable keys.")
        writer.put(name, e.kind, e.title, e.timestamp, e.seconds, e.data, key=e.key)
    db.execute("UPDATE live_plugins SET cursor=? WHERE id=?", (batch.cursor, name))
