# Zapp ADB helper

Small container that installs Zapp TV app updates over network ADB, so you do not
have to stand at the TV. It is **pull-based**: it publishes no ports. It polls your
Zapp server over HTTPS for jobs and talks to the TVs on your LAN.

Version: `1.1.4-dev1` (stdlib Python + `android-tools`).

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
   `TV busy`). It never wakes the screen while waiting; the only key events are
   the post-install launch steps of step 8 (`KEYCODE_WAKEUP` only if the screen
   is asleep, `KEYCODE_HOME`, and `KEYCODE_SLEEP` only if the helper woke it).
7. Downloads the APK from Zapp to `/data/tmp`, checks size, SHA-256 and ZIP magic
   (any mismatch: file deleted, job failed).
8. `adb install -r` (keeps app data), then checks the installed `versionName`
   equals the target. Reports `installed` or `failed`.
   After `installed` only: one best-effort check-in nudge, then one app launch +
   Home (see below).
9. Always (also if the nudge or launch hangs or errors): temp APK deleted, `adb disconnect`; on Fire TV also `adb kill-server`.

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
   of the TV subnet, e.g. `192.0.2.255`; default `255.255.255.255`), optional
   `keepalive` (`false` = never probe this TV, see below; default `true`),
   optional `nudge` (`false` = no check-in nudge after install; default `true`),
   optional `launch` (`false` = no app launch + Home after install, and no screen
   wake/sleep; default `true`), optional `wake` (`false` = keep the launch but never
   wake or sleep the screen; default `true`), optional `launch_settle_s` (seconds
   between launch and Home, 1 to 30; default 6; out of range is clamped). The
   file is re-read when it changes.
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

## Keep checking TV connections

Optional. Turn it on in Zapp **Settings > TVs and updates > ADB helper** (interval
5, 10, 15, 30 or 60 min, optional quiet hours). Zapp sends the setting with the
job poll; old Zapp servers never send it, and then the helper never probes.

What one check does, and nothing else: `adb connect`, `adb get-state`, then always
`adb disconnect` (Fire TV: also `adb kill-server`). Hard limit 6 s. No shell, no
key events, no install, no Wake-on-LAN, never wakes the screen, no connection is
kept between checks. A check never counts as a job and posts no job status.

A due check is **skipped** (and retried one interval later) when:
- `quiet`: inside the quiet hours (Zapp server local time; may wrap midnight),
- `playing`: the TV is playing through Zapp right now,
- `in use`: the per-TV lock is held (a job or another adb host, e.g. an AerioTV
  updater); the helper never waits for it,
- `job`: a job is working on this TV right now (for Fire TV: any job, because
  `kill-server` would cut it).

Timing: never more than once per 5 min per TV, small random jitter (+0..20 %),
TVs spread over the interval and at least 60 s apart. After a failed check
(no route, refused, offline) the gap doubles (2x, 4x, ..., max 60 min) and resets
on the next good check. `unauthorized` counts as reachable (no backoff).

When a check finds a TV back online while an update job for it is waiting, the
job tries at once instead of waiting out its backoff.

Per TV opt-out: `"keepalive": false` in `tvs.json`.

Honest limits:
- Zapp only knows about playback through Zapp. TVs playing through other apps
  (Netflix, AerioTV, ...) are invisible to it: set quiet hours for those times.
  A check is only connect + get-state, but Fire TV allows one adb client at a time,
  which is why the lock and `kill-server` exist.
- A sleeping TV on Wi-Fi may still show "not reachable" until it wakes up.

State: `/data/state.json` (0600, rewritten atomically) keeps per TV `reachable`,
`last_adb_ok`, `last_probe`, `detail`, `skip` across restarts. Never hosts, IPs
or MACs. Hello sends the same fields per TV (`last_probe`, `detail`, `skip` only
when set). `detail` is one of `ok`, `adb refused`, `no route/timeout`,
`unauthorized`, `offline`. Log: `keepalive tv=<id> <detail>`, only on changes.
Dry run logs `dry-run: keepalive on, would check N TV(s) every X min` and makes no
adb calls.

## Check-in nudge (best effort)

Some TVs (seen on Sony) do not report the new version after an adb install: the
app never checks in. So after a **successful install and versionName check**
(never after a failed install/check, never on connection checks, never in dry
run) the helper sends one explicit broadcast to the app's own receiver, before
the disconnect:

```
adb -s <serial> shell am broadcast -n com.brxdy22.zapp/.UpdatedReceiver -a android.intent.action.MY_PACKAGE_REPLACED
```

If that is refused (`Permission Denial` / `not allowed` / `SecurityException`) or
fails, one more try with `-a android.intent.action.BOOT_COMPLETED`. Budget 5 s
for both. The receiver only does a background `GET /api/device/me` check-in: no
activity, no screen wake, no keys, no playback change.

Both actions are protected broadcasts, so Android may refuse them from the adb
shell user. It is best effort, **untested on Sony**, and may simply not work. It
never changes the job result. Log: `job=<id> tv=<id> nudge <ok|denied|failed|timeout>
action=<MY_PACKAGE_REPLACED|BOOT_COMPLETED>`. Per TV opt-out: `"nudge": false`.

## Launch after install (best effort)

A fresh `adb install` leaves the app in Android's "stopped" state: no receivers,
no background check-in until a person opens it. So after a **successful install
and versionName check** (and after the nudge) the helper starts the app once and
returns the TV to Home, still before the disconnect:

```
adb -s <serial> shell dumpsys media_session          # idle re-check; busy now = skip
adb -s <serial> shell dumpsys power                  # mWakefulness (only with "wake" on)
adb -s <serial> shell input keyevent KEYCODE_WAKEUP  # only if Asleep/Dozing; then wait up to 4 s for Awake
adb -s <serial> shell am start -W -n com.brxdy22.zapp/.MainActivity -a android.intent.action.MAIN -c android.intent.category.LAUNCHER
# wait launch_settle_s (default 6 s)
adb -s <serial> shell input keyevent KEYCODE_HOME
adb -s <serial> shell input keyevent KEYCODE_SLEEP   # only if the helper woke the screen
```

Why the wake: an app launched while the screen sleeps never reaches the
foreground (`onResume`), so it never checks in and Zapp keeps showing "Waiting
for check-in". The helper wakes the screen only after a verified install, only if
the TV was idle at job start and is still idle right now, and only if the screen
is `Asleep` or `Dozing`. It puts the screen back to sleep only if it woke it; a TV
found awake is never put to sleep. Per TV: `"wake": false` keeps the launch but
never wakes or sleeps; `"launch": false` turns all of this off.

`am start -W` waits until the app is drawn and reports `Status` and `TotalTime`.
An error (nothing started) means no Home is sent; a timeout still gets Home (the
app may be up). The screen is put back to sleep in every case where the helper
woke it.

Explicit exported launcher activity, so the same command works on Android TV,
Google TV and Fire OS (no `monkey`). Only runs when the TV was idle at job start
(the idle gate) and is still idle; never after a failed install/check, never on
connection checks, never in dry run. If `am start` errors, no Home is sent. Any
failure is only logged and never changes the job result (`installed` stays).
Log (one line each, `job=<id> tv=<id> ...`): `woke screen` / `wake failed`,
`launch ok (waited N ms)` / `launch failed (<error|timeout|status x>)`,
`home ok` / `home failed`, `slept screen` / `sleep failed`, or
`launch skipped (TV busy)`. Per TV opt-out: `"launch": false` (all) or `"wake": false`.

## Fire TV notes

Fire OS accepts only one adb client at a time. The helper connects only while it
works on a job or runs a connection check, then runs `adb disconnect` and
`adb kill-server`.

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
- Hello reports only device id, reachable, last OK time, kind and (if set) last
  check time, check result and skip reason; never host, IP, port or MAC.
- `./adb-keys` holds a private key that every authorized TV trusts. Keep it
  `0700`, back it up privately, never commit it (see `.gitignore`).

## Env

| Var | Default | |
|---|---|---|
| `ZAPP_URL` | (required) | `https://` only |
| `ZAPP_HELPER_TOKEN_FILE` | `/run/secrets/zapp_helper_token` | token file |
| `TVS_FILE` | `/config/tvs.json` | TV list |
| `DATA_DIR` | `/data` | heartbeat, tmp APKs, state.json |
| `LOCK_DIR` | `/data/locks` | per-TV locks |
| `ADB` | `adb` | adb binary |

## Tests

```sh
docker run --rm -v "$PWD":/h:ro -w /h python:3.12-alpine python -m unittest discover -s tests -v
```

Fake adb + fake Zapp server on 127.0.0.1; no device, no LAN.
