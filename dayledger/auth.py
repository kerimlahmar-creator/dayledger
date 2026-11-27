import base64
import hashlib
import json
import os
import secrets
import tempfile
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

OAUTH = {
    "spotify": (
        "https://accounts.spotify.com/authorize",
        "https://accounts.spotify.com/api/token",
        "user-read-recently-played",
    ),
    "strava": (
        "https://www.strava.com/oauth/authorize",
        "https://www.strava.com/oauth/token",
        "activity:read_all",
    ),
    "calendar": (
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "https://www.googleapis.com/auth/calendar.events.readonly",
    ),
}
REDIRECT = "http://127.0.0.1:8766/callback"


class ProviderError(Exception):
    pass


def request_json(url, token=None, form=None, headers=None):
    fields = {"Accept": "application/json", "User-Agent": "Dayledger/1"}
    fields.update(headers or {})
    if token:
        fields["Authorization"] = "Bearer " + token
    data = urlencode(form).encode() if form is not None else None
    try:
        with urlopen(Request(url, data=data, headers=fields), timeout=20) as response:
            return json.load(response)
    except HTTPError as error:
        raise ProviderError(
            f"Provider returned HTTP {error.code}. Check authorization, access and rate limits."
        ) from None
    except (URLError, OSError, ValueError):
        raise ProviderError("Provider connection or response failed.") from None


def token_path(source):
    return Path(os.environ.get("DAYLEDGER_DATA", "data")) / (source + "-oauth.json")


def tokens(source):
    path = token_path(source)
    return json.loads(path.read_text()) if path.exists() else {}


def exchange(source, form, previous):
    prefix = source.upper()
    client = os.environ[prefix + "_CLIENT_ID"]
    secret = os.environ[prefix + "_CLIENT_SECRET"]
    headers = {}
    if source == "spotify":
        basic = base64.b64encode(f"{client}:{secret}".encode()).decode()
        headers["Authorization"] = "Basic " + basic
    else:
        form.update(client_id=client, client_secret=secret)
    result = request_json(OAUTH[source][1], form=form, headers=headers)
    stored = {k: result.get(k) or previous.get(k) for k in ("access_token", "refresh_token")}
    if not stored["access_token"] or not stored["refresh_token"]:
        raise ProviderError(
            "Authorization did not supply a renewable token. Reconnect this source."
        )
    stored["expires_at"] = time.time() + int(result.get("expires_in", 3600))
    path = token_path(source)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as tmp:
        json.dump(stored, tmp)
    os.replace(tmp.name, path)
    return stored["access_token"]


def access_token(source):
    stored = tokens(source)
    if stored.get("expires_at", 0) > time.time() + 120:
        return stored["access_token"]
    if not stored.get("refresh_token"):
        raise ProviderError(f"Run python3 -m dayledger connect {source}.")
    return exchange(
        source, {"grant_type": "refresh_token", "refresh_token": stored["refresh_token"]}, stored
    )


def connect(source):
    prefix = source.upper()
    if not all(os.getenv(prefix + k) for k in ("_CLIENT_ID", "_CLIENT_SECRET")):
        raise ValueError(f"Set {prefix}_CLIENT_ID and {prefix}_CLIENT_SECRET in .env first.")
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    query = {
        "client_id": os.environ[prefix + "_CLIENT_ID"],
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": OAUTH[source][2],
        "state": state,
    }
    if source == "calendar":
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        query.update(
            access_type="offline",
            prompt="consent",
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            parts = urlsplit(self.path)
            params = parse_qs(parts.query)
            if parts.path != "/callback" or not secrets.compare_digest(
                params.get("state", [""])[0], state
            ):
                self.send_error(400)
                return
            result.update(code=params.get("code", [""])[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Return to the terminal to see the connection result.")

    with HTTPServer(("127.0.0.1", 8766), Callback) as server:
        url = OAUTH[source][0] + "?" + urlencode(query)
        print("Open this authorization URL on the server computer:", url, sep="\n", flush=True)
        webbrowser.open(url)
        deadline = time.monotonic() + 180
        while not result and time.monotonic() < deadline:
            server.timeout = max(0, deadline - time.monotonic())
            server.handle_request()
    if not result.get("code"):
        raise ValueError("Authorization expired or was declined.")
    form = {"grant_type": "authorization_code", "code": result["code"], "redirect_uri": REDIRECT}
    if source == "calendar":
        form["code_verifier"] = verifier
    exchange(source, form, {})
