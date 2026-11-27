import argparse
import json
import os
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from .auth import OAUTH, ProviderError, connect
from .providers import sync_all
from .service import serve
from .store import SCHEMA, UPSERT, database, seed, timestamp


def load_env():
    path = Path(".env")
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                name, sep, value = line.partition("=")
                if not sep:
                    raise ValueError("Expected NAME=value in .env.")
                os.environ.setdefault(name.strip(), value.strip())
    time.tzset()


def poll(interval):
    while True:
        sync_all()
        time.sleep(interval)


def main():
    os.umask(0o077)
    load_env()
    parser = argparse.ArgumentParser(description="A local personal activity API.")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve")
    server.add_argument("--demo", action="store_true")
    server.add_argument("--port", type=int, default=8765)
    server.add_argument(
        "--interval", type=int, default=900, help="Seconds between syncs (minimum 300)"
    )
    commands.add_parser("sync")
    auth = commands.add_parser("connect")
    auth.add_argument("source", choices=OAUTH)
    log = commands.add_parser("log-code")
    log.add_argument("--start", required=True, help="ISO timestamp with offset")
    log.add_argument("--end", required=True, help="ISO timestamp with offset")
    log.add_argument("--title", default="Coding session")
    args = parser.parse_args()
    demo = getattr(args, "demo", False)
    with closing(database(demo)) as db:
        db.executescript(SCHEMA)
        if demo:
            seed(db, int(time.time()))
        if args.command == "log-code":
            start, end = timestamp(args.start), timestamp(args.end)
            if end <= start or end > time.time():
                raise ValueError("Choose a completed session ending after its start.")
            with db:
                db.execute(
                    UPSERT, ("local", f"{start}/{end}", "coding", args.title, start, end - start)
                )
            print("Coding session saved.")
            return 0
    if args.command == "connect":
        connect(args.source)
        print("Connected. Run python3 -m dayledger sync to import activity.")
    elif args.command == "sync":
        results = sync_all()
        print(
            json.dumps(results, indent=2)
            if results
            else "No sources configured. See README.md for setup."
        )
        return int(any(value != "ok" for value in results.values()))
    else:
        if not demo:
            if args.interval < 300:
                raise ValueError("Sync interval must be at least 300 seconds.")
            threading.Thread(target=poll, args=(args.interval,), daemon=True).start()
        serve(args.port, demo)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, ProviderError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass
