# Self-hosting

Run from a checkout of the release. Compose creates a named volume for the ledger and maps the web port to `127.0.0.1:8765`. The default command starts the synthetic profile. The native server works with the same database format.

## Encrypted profile in Docker

Stop the demo with `docker compose stop`. Create a password file outside the checkout, inside a directory only your account can traverse. The example below creates a new file and prompts twice. It grants read access inside that private directory so the non-root container user (UID 10001) can open the file-backed Docker secret.

```sh
export DAYLEDGER_PASSWORD_FILE="$HOME/.config/dayledger/vault-password"
python3 - <<'PY'
from getpass import getpass
from pathlib import Path
import os

path = Path(os.environ["DAYLEDGER_PASSWORD_FILE"])
path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
if path.parent.stat().st_mode & 0o077:
    raise SystemExit("Choose an owner-only directory for the password file.")
password = getpass("New vault password: ")
if not password or password != getpass("Confirm password: "):
    raise SystemExit("A matching, nonempty password is required.")
with path.open("x") as stream:
    stream.write(password)
path.chmod(0o444)
PY
export COMPOSE_FILE=compose.yaml:compose.live.yaml
docker compose run --rm dayledger vault
docker compose run --rm dayledger credential GITHUB_USER
docker compose up -d
```

Keep the password separately from your database backup. Docker passes its file into the container at `/run/secrets/vault_password`. For a native installation, use a password prompt or an owner-readable file. Docker's named volume survives `docker compose down`. Stopping all Dayledger processes before taking a backup gives you a consistent copy of the data directory.

With the live service running, run `docker compose exec dayledger python -m dayledger connect spotify` after saving your Spotify client settings. Open the authorization URL on the computer that hosts Docker. Compose forwards the OAuth callback on port 8766 to loopback. To change accounts, use a separate data directory or volume.

## Optional local model

On the native server computer, start Ollama in local-only mode (`OLLAMA_NO_CLOUD=1`) and install the model you want. Set `DAYLEDGER_OLLAMA_MODEL` to its exact installed name and restart Dayledger. The dashboard adds a model option. The model receives the selected period's local summary, recent activity and up to 31 daily buckets. Weekly recaps can also use it. The built-in questions and written recap work independently.

The integration calls `127.0.0.1:11434` and checks for local model weights. A model on the Docker host is outside a container's loopback. Use the native install when running a host-local Ollama or ActivityWatch process. [Ollama local-only mode](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

## Retention and forgetting

Set retention in days per source under **Sources & privacy**. Dayledger removes expired records immediately and enforces the policy during subsequent ingestion. Forgetting a source also removes its local credentials, sync state, thumbnails and cached recaps, and pauses reingestion. To reconnect later, run `python -m dayledger resume SOURCE`, restore its settings and reconnect or import. Original exports, prior backups and provider-side authorizations are managed separately.

## Automation

Copy [the example rules](../examples/rules.json) to your private config directory. Edit the metric, condition, destination environment variable name and message for each action. Export `DAYLEDGER_RULES` with the rules file's path and set each named destination URL in the server environment. For container use, mount the rules file read-only and pass those settings to the container.

```sh
python -m dayledger rules
```

The command previews matches. The running live server evaluates configured rules during maintenance. `python -m dayledger rules --send` also evaluates and delivers immediately. Each successful rule is recorded once per local date. Failed deliveries retry with backoff and carry the same idempotency key. A receiving service can use that key to handle duplicate network deliveries.

Supported conditions are a daily minimum (`at_least`), elapsed time since the last recorded activity (`inactive_minutes`) and a missed day after an active day (`streak_ended`). A step inactivity alert measures the time since the last imported step record. It depends on how often your source updates. Available destinations are generic JSON webhooks, Discord incoming webhooks, ntfy topics and Home Assistant webhooks. For Home Assistant, supply the URL of a POST webhook trigger in your own automation, then select the desired action there.

## Share selected fields

The review page lets you download a standalone HTML review, SVG widget, or comparison JSON. For a live read-only view, run a separate listener. This example uses synthetic data.

```sh
python -m dayledger share --demo --metrics coding,gaming \
  --now music,game --period 'this month'
```

Open `http://127.0.0.1:8768/now`, `/widget.svg` or `/comparison.json`. The listener serves only the selected projection. The optional `commit` now-field may include a commit message. A friend can import the comparison JSON in **Year in review**. Only metrics selected by both people over identical dates are displayed. Embedding a downloaded SVG in a README works without a live server. Publishing a live endpoint requires a separate hosting or proxy decision by its owner.
