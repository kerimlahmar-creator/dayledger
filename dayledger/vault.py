"""Password-unlocked SQLCipher storage. The password lives in this process only."""

import fcntl
import getpass
import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

_password = None
CREDENTIAL_KEYS = {
    "steam": ("STEAM_KEY", "STEAM_ID"),
    "github": ("GITHUB_USER", "GITHUB_READ_TOKEN"),
    "spotify": ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"),
    "strava": ("STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"),
    "calendar": ("CALENDAR_CLIENT_ID", "CALENDAR_CLIENT_SECRET"),
}


def directory():
    root = Path(os.environ.get("DAYLEDGER_DATA", "data"))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def live_path():
    return directory() / "live.sqlite3"


def encrypted():
    path = live_path()
    if not path.exists() or not path.stat().st_size:
        return False
    with path.open("rb") as stream:
        return stream.read(16) != b"SQLite format 3\0"


@contextmanager
def instance_lock(exclusive=False):
    with (directory() / "instance.lock").open("a") as stream:
        try:
            fcntl.flock(stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(
                "Stop other Dayledger processes before changing vault storage."
            ) from None
        yield


def unlock(create=False):
    global _password
    secret_file = os.environ.get("DAYLEDGER_PASSWORD_FILE")
    if secret_file:
        password = Path(secret_file).read_text().rstrip("\r\n")
    elif sys.stdin.isatty():
        password = getpass.getpass("New vault password: " if create else "Vault password: ")
        if create and getpass.getpass("Confirm vault password: ") != password:
            raise ValueError("Passwords differ.")
    else:
        raise ValueError(
            "Unlock in a terminal or set DAYLEDGER_PASSWORD_FILE to a private secret file."
        )
    if not password or "\x00" in password:
        raise ValueError("A vault password is required.")
    _password = password


def cipher_connection(path):
    from sqlcipher3 import dbapi2 as cipher

    if not _password:
        raise ValueError("The vault is locked.")
    conn = cipher.connect(str(path), timeout=30)
    try:
        conn.execute("PRAGMA key='" + _password.replace("'", "''") + "'")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        conn.row_factory = cipher.Row
        return conn
    except cipher.DatabaseError:
        conn.close()
        raise ValueError(
            "The vault could not be unlocked. Check the password and database."
        ) from None


def open_database(demo=False):
    if not demo and encrypted():
        conn = cipher_connection(live_path())
    else:
        conn = sqlite3.connect(
            directory() / ("demo.sqlite3" if demo else "live.sqlite3"), timeout=30
        )
        conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA secure_delete=ON")
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def enable(schema):
    """Call with an exclusive instance lock. Publish only a fully verified encrypted copy."""
    target = live_path()
    if encrypted():
        with closing(cipher_connection(target)) as conn:
            conn.executescript(schema)
        return
    with tempfile.NamedTemporaryFile(dir=directory(), prefix=".new-vault-", delete=False) as temp:
        new_path = Path(temp.name)
    old_tokens = list(directory().glob("*-oauth.json"))
    try:
        with closing(cipher_connection(new_path)) as dest:
            if target.exists() and target.stat().st_size:
                with closing(sqlite3.connect(target)) as old:
                    # Stay inside an exclusive legacy DB transaction while copying.
                    old.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
                    old.execute("PRAGMA journal_mode=DELETE").fetchall()
                    old.execute("BEGIN EXCLUSIVE")
                    dest.executescript("\n".join(old.iterdump()))
            dest.executescript(schema)
            with dest:
                for source, keys in CREDENTIAL_KEYS.items():
                    for key in keys:
                        if os.getenv(key):
                            dest.execute(
                                "INSERT OR REPLACE INTO secrets VALUES(?,?,?)",
                                (source, key, os.environ[key]),
                            )
                for path in old_tokens:
                    source = path.name.removesuffix("-oauth.json")
                    if source in CREDENTIAL_KEYS:
                        payload = json.dumps(json.loads(path.read_text()))
                        dest.execute(
                            "INSERT OR REPLACE INTO secrets VALUES(?,?,?)",
                            (source, "oauth", payload),
                        )
            if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Could not verify the new vault.")
        with closing(cipher_connection(new_path)) as check:
            check.execute("SELECT count(*) FROM activity").fetchone()
        os.replace(new_path, target)
        for path in old_tokens:
            if path.name.removesuffix("-oauth.json") in CREDENTIAL_KEYS:
                path.unlink(missing_ok=True)
    finally:
        new_path.unlink(missing_ok=True)


def load_credentials(db):
    for row in db.execute("SELECT name,value FROM secrets WHERE name!='oauth'"):
        if any(row["name"] in keys for keys in CREDENTIAL_KEYS.values()):
            os.environ[row["name"]] = row["value"]
