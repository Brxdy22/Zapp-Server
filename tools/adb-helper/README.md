# Zapp ADB helper

Small container that installs Zapp TV app updates over network ADB, so you do not
have to stand at the TV. It is **pull-based**: it publishes no ports. It polls your
Zapp server over HTTPS for jobs and talks to the TVs on your LAN.

Version: `1.1-dev9` (stdlib Python + `android-tools`).

## What it does

1. An admin starts "Update via helper" for a TV in Zapp. Zapp queues a job with a
   deadline (Settings, default **24 h**, 1..72).
2. The helper picks the job up (poll every 15 s) and reports `queued`.
3. It tries `adb connect` with backoff (30 s, doubling to 10 min). While the TV is
   off it reports `waiting-for-tv` (detail `no route/timeout` or `adb refused`).
4. If a MAC is configured and the TV does not answer, it sends a **best-effort**
   Wake-on-LAN packet (every ~10 min in the first hour, then hourly) and reports
   `waking` once. No promise: Wi-Fi TVs often ignore WoL. It never sends WoL to a
   TV that answers ADB (that could light up the screen).
5. Once connected it requires `get-state` = `device` (an unauthorized key fails
   the job: `adb not authorized`).
6. **Idle gate:** if any media session is playing (`dumpsys media_session`), the
   TV counts as busy. The helper waits and re-checks (`waiting-for-tv`, detail
   `TV busy`). It never sends key events and never wakes the screen.
7. Downloads the APK from Zapp to `/data/tmp`, checks size, SHA-256 and ZIP magic
   (any mismatch: file deleted, job failed).
8. `adb install -r` (keeps app data), then checks the installed `versionName`
   equals the target. Reports `installed` or `failed`.
9. Always: temp APK deleted, `adb disconnect`; on Fire TV also `adb kill-server`.

If the deadline passes: `failed` with `TV never came online` (or `TV busy until
deadline`). A cancel in Zapp stops the job within ~5 s.

So: the update is **queued**, and installs when the TV is reachable and idle
within the deadline. Nothing more is promised.

## Setup

```sh
mkdir -p zapp-adb-helper && cd zapp-adb-helper
# copy Dockerfile, helper.py, docker-compose.example.yml (as docker-compose.yml), tvs.example.json
mkdir -p adb-keys data config secrets
sudo chown 1000:1000 adb-keys data          # container runs as uid 1000
```

1. **Token.** Zapp web > Settings > ADB helper > create token. It is shown once.
   Save it:
   ```sh
   printf '%s' 'PASTE-TOKEN' > secrets/zapp_helper_token
   chmod 600 secrets/zapp_helper_token && sudo chown 1000:1000 secrets/zapp_helper_token
   ```
   The token is read only from the secret file (`/run/secrets/zapp_helper_token`,
   override path with `ZAPP_HELPER_TOKEN_FILE`). A token in an env var is ignored.
2. **TV list.** `cp tvs.example.json config/tvs.json` and edit. Keys are Zapp
   device ids (Zapp > Settings > Devices). Per TV: `host`, `port` (default 5555),
   `kind` (`android` or `fire`), optional `mac` and `broadcast` (directed broadcast
   of the TV subnet, e.g. `192.0.2.255`; default `255.255.255.255`). The file is
   re-read when it changes.
3. **ZAPP_URL** must be `https://...` (the helper exits otherwise). Redirects are
   never followed.
4. **Network.** Plain bridge network with LAN reach to the TVs. Not a VPN/gluetun
   network. No ports published.
5. **TVs.** On each TV turn on developer options > network/ADB debugging. A fresh
   key pair is created in `./adb-keys` on first start (keep this separate from any
   other adb host). On the first connect each TV shows "Allow USB debugging?":
   tick **Always allow from this computer** and accept. Once per TV. Until then jobs
   fail with `adb not authorized`. Tip: start the first real job for each TV
   while you sit in front of it.
6. **Dry run first:** set `command: ["--dry-run"]` and `docker compose up -d`.
   It polls, sends hello and logs what it would do. No adb, no WoL, no download, no
   status posts. Check `docker compose logs -f`. Then remove `--dry-run`.

## Fire TV notes

Fire OS accepts only one adb client at a time. The helper connects only while it
works on a job, then runs `adb disconnect` and `adb kill-server`.

Per-TV lock: before touching a TV the helper takes an exclusive `flock` on
`/data/locks/<host>.lock` (host with non `[A-Za-z0-9._-]` chars replaced by `_`;
dir set by `LOCK_DIR`). Busy lock = wait up to 30 s, then back off. Another adb
host (e.g. an AerioTV updater) can share this: mount the same host folder at its
lock path and take `fcntl.flock(fd, LOCK_EX)` on the same file name while it uses
the TV.

## Logs

One line per event: `job=<id> tv=<device id> state=<state> detail=<short>`.
Never the token, MACs, adb keys or TV hosts. Network errors are logged once per
5 minutes per kind, without tracebacks.

Health: the helper touches `/data/heartbeat` every few seconds; the Docker
HEALTHCHECK marks the container unhealthy if it is older than 90 s.

## Security notes

- Runs as uid 1000, read-only root, `cap_drop: ALL`, `no-new-privileges`, small
  memory/CPU/pids limits. Writes only to `/data`, `/keys` and tmpfs `/tmp`.
- The token can only use the 4 helper endpoints. Revoke or rotate it in Zapp
  Settings at any time. The `Authorization` header is only sent to the ZAPP_URL
  origin; every redirect is refused.
- The APK must match the size and SHA-256 Zapp announced; anything else is deleted.
- Hello reports only device id, reachable, last OK time and kind; never host, IP,
  port or MAC.
- `./adb-keys` holds a private key that every authorized TV trusts. Keep it
  `0700`, back it up privately, never commit it (see `.gitignore`).

## Env

| Var | Default | |
|---|---|---|
| `ZAPP_URL` | (required) | `https://` only |
| `ZAPP_HELPER_TOKEN_FILE` | `/run/secrets/zapp_helper_token` | token file |
| `TVS_FILE` | `/config/tvs.json` | TV list |
| `DATA_DIR` | `/data` | heartbeat, tmp APKs |
| `LOCK_DIR` | `/data/locks` | per-TV locks |
| `ADB` | `adb` | adb binary |

## Tests

```sh
docker run --rm -v "$PWD":/h:ro -w /h python:3.12-alpine python -m unittest discover -s tests -v
```

Fake adb + fake Zapp server on 127.0.0.1; no device, no LAN.
