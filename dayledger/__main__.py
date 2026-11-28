import argparse
import getpass
import json
import os
import sys
import threading
import time
from contextlib import closing, nullcontext
from pathlib import Path

from . import __version__, vault
from .auth import OAUTH, ProviderError, connect
from .automations import maintain, run_rules
from .importers import FORMATS, import_file
from .interfaces import export_chunks
from .mcp import serve_stdio
from .plugins import catalog, install
from .privacy import sync_lock
from .providers import sync_all
from .records import SLUG
from .samples import enrich
from .service import serve
from .sharing import NOW_FIELDS, SHARE_METRICS, selection, share_server
from .store import SCHEMA, database, seed, timestamp


def load_env():
    path = Path(".env")
    if path.is_file():
        for line in path.read_text().splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                name, sep, value = line.partition("=")
                if not sep:
                    raise ValueError("Expected NAME=value in .env.")
                if value.strip():
                    os.environ.setdefault(name.strip(), value.strip())
    time.tzset()


def poll(interval):
    while True:
        try:
            result = sync_all()
            with closing(database()) as db:
                maintain(db, int(time.time()))
            if any(v != "ok" for v in result.values()):
                print("Sync needs attention. See Data sources.", file=sys.stderr)
        except Exception as exc:
            # Keep running after transient storage/provider failures; never log URLs or tokens.
            print(f"Maintenance failed ({type(exc).__name__}). Will retry.", file=sys.stderr)
        time.sleep(interval)


def parser():
    p = argparse.ArgumentParser(description="Dayledger local personal activity API")
    p.add_argument("--version", action="version", version=__version__)
    commands = p.add_subparsers(dest="command", required=True)

    def sub(name, help, demo=False):
        s = commands.add_parser(name, help=help)
        if demo:
            s.add_argument("--demo", action="store_true", help="Use only the synthetic profile")
        return s

    s = sub("serve", "Start the local dashboard", True)
    s.add_argument("--port", type=int, default=8765)
    s.add_argument(
        "--interval", type=int, default=3600, help="Sync interval in seconds, at least 300"
    )
    sub("vault", "Create an encrypted vault or convert a stopped legacy database")
    s = sub("credential", "Save a provider setting inside the encrypted vault")
    s.add_argument(
        "name", choices=sorted(k for group in vault.CREDENTIAL_KEYS.values() for k in group)
    )
    sub("sync", "Poll configured sources and apply retention")
    s = sub("connect", "Connect a live OAuth provider")
    s.add_argument("source", choices=OAUTH)
    s = sub("resume", "Allow a forgotten source to be imported again")
    s.add_argument("source")
    s = sub("log-code", "Log a completed coding interval")
    s.add_argument("--start", required=True)
    s.add_argument("--end", required=True)
    s.add_argument("--title", default="Coding session")
    for verb in ("import", "watch"):
        s = sub(
            verb,
            "Import a file once" if verb == "import" else "Re-import a chosen file when it changes",
        )
        s.add_argument("format", help="Connector ID (see catalog)")
        s.add_argument("file", type=Path)
    s = sub("catalog", "List live, file and marketplace connectors", True)
    s = sub("enable-plugin", "Enable a trusted, installed Python connector")
    s.add_argument("name")
    s = sub("install", "Install a reviewed connector manifest")
    s.add_argument("manifest", type=Path)
    s = sub("export", "Export all activity, metadata and photo thumbnails", True)
    s.add_argument("--format", choices=["json", "csv"], default="json")
    s.add_argument("--output", type=Path)
    s = sub("mcp", "Start a read-only MCP stdio server", True)
    s.add_argument("--sources", required=True)
    s = sub("rules", "Preview or deliver matching configured automations")
    s.add_argument("--send", action="store_true")
    s = sub("share", "Start the separate opt-in listener", True)
    s.add_argument("--metrics", default="")
    s.add_argument("--now", default="")
    s.add_argument("--period", default="this month")
    s.add_argument("--port", type=int, default=8768)
    s.add_argument("--bind", default="127.0.0.1")
    return p


def command(args):
    cmd = args.command
    demo = getattr(args, "demo", False)
    if cmd == "vault":
        vault.unlock(create=not vault.encrypted())
        vault.enable(SCHEMA)
        print("Encrypted vault verified.")
        return 0
    if not demo:
        if not vault.encrypted():
            raise ValueError(
                "Run the vault command to create or upgrade the encrypted live profile."
            )
        vault.unlock()
    with closing(database(demo)) as db:
        db.executescript(SCHEMA)
        if not demo:
            vault.load_credentials(db)
        if demo:
            seed(db, int(time.time()))
            enrich(db, int(time.time()))
            from .privacy import enforce

            with db:
                enforce(db)
        if cmd == "log-code":
            start, end = timestamp(args.start), timestamp(args.end)
            if not 0 <= start < end <= time.time():
                raise ValueError("Choose a completed session ending after its start.")
            from .importers import Writer

            with db:
                key = Writer(db).put(
                    "local", "coding", args.title, start, end - start, key=f"{start}/{end}"
                )
            if not key:
                raise ValueError("This session is outside the local source policy.")
            print("Coding session saved.")
        elif cmd in ("import", "watch"):
            resolved = args.file.resolve(strict=True)
            with sync_lock(), db:
                result = import_file(db, args.format, resolved)
                if cmd == "watch":
                    stat = resolved.stat()
                    db.execute(
                        "INSERT OR REPLACE INTO watches VALUES(?,?,?)",
                        (str(resolved), args.format, f"{stat.st_mtime_ns}/{stat.st_size}"),
                    )
            print(json.dumps(result))
        elif cmd == "resume":
            if not SLUG.fullmatch(args.source):
                raise ValueError("Invalid source.")
            with db:
                db.execute("UPDATE policy SET paused=0 WHERE source=?", (args.source,))
            print("Source resumed. Reconnect credentials or re-import its file.")
        elif cmd == "credential":
            if not vault.encrypted():
                raise ValueError("Run the vault command first.")
            source = next(k for k, v in vault.CREDENTIAL_KEYS.items() if args.name in v)
            value = getpass.getpass(args.name + ": ")
            if not value:
                raise ValueError("Enter a value.")
            with db:
                db.execute(
                    "INSERT OR REPLACE INTO secrets VALUES(?,?,?)", (source, args.name, value)
                )
            print("Credential saved inside the vault.")
        elif cmd == "export":
            if args.output:
                from tempfile import NamedTemporaryFile

                with NamedTemporaryFile(dir=args.output.parent, delete=False) as tmp:
                    try:
                        tmp.writelines(export_chunks(db, args.format))
                        tmp.flush()
                        os.fsync(tmp.fileno())
                        os.link(tmp.name, args.output)
                    finally:
                        Path(tmp.name).unlink(missing_ok=True)
            else:
                sys.stdout.buffer.writelines(export_chunks(db, args.format))
        elif cmd == "enable-plugin":
            from .sdk import enable

            enable(db, args.name)
            print("Connector enabled.")
        elif cmd == "catalog":
            from .sdk import available

            print(
                json.dumps(
                    {
                        "installed_packages": sorted(available()),
                        "live": [
                            "github",
                            "spotify",
                            "steam",
                            "calendar",
                            "strava",
                            "activitywatch",
                        ],
                        "file": FORMATS,
                        "marketplace": catalog(db),
                    },
                    indent=2,
                )
            )
        elif cmd == "install":
            with db:
                print(install(db, json.loads(args.manifest.read_text())))
        elif cmd == "rules":
            print(json.dumps(run_rules(db, int(time.time()), args.send)))
    if cmd == "serve":
        if args.interval < 300:
            raise ValueError("Sync interval must be at least 300 seconds.")
        if not demo:
            threading.Thread(target=poll, args=(args.interval,), daemon=True).start()
        serve(args.port, demo)
    elif cmd == "sync":
        result = sync_all()
        print(json.dumps(result, indent=2))
        return int(any(v != "ok" for v in result.values()))
    elif cmd == "connect":
        connect(args.source)
        print("Provider connected.")
    elif cmd == "mcp":
        serve_stdio(demo, args.sources.split(","))
    elif cmd == "share":
        metrics = selection(args.metrics, SHARE_METRICS) if args.metrics else []
        fields = selection(args.now, NOW_FIELDS) if args.now else []
        share_server(args.port, args.bind, demo, metrics, fields, args.period)
    return 0


def main():
    os.umask(0o077)
    load_env()
    args = parser().parse_args()
    with (
        nullcontext()
        if getattr(args, "demo", False)
        else vault.instance_lock(exclusive=args.command == "vault")
    ):
        return command(args)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, ProviderError) as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        pass
