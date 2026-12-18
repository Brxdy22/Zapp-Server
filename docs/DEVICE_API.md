# Zapp device API (TV pairing)

For TV apps (Android TV port, Zapp 0.6+). A TV talks only to Zapp. It never sees the Dispatcharr login:
Zapp keeps that on the server. A TV gets its own revocable token by pairing.

## Flow

1. TV: `POST /api/device/pair/start` (no auth). Show `code` big on screen and a QR code of `approve_url`.
2. TV: poll `GET /api/device/pair/poll?poll_id=<poll_id>` every `interval` seconds (3).
3. User: scans the QR with a phone (opens `<zapp>/#/pair?code=XXXXXX`, code prefilled) or types the code in
   Zapp web > Settings > TVs and updates > TVs, names the TV, picks the **profile** the TV watches as, presses **Pair device**.
   The browser must be signed in (Dispatcharr account): the sign-in page shows first, then the pair page.
4. TV: the next poll answers `approved` with `token`. The token is sent **once**, then the server forgets it.
   Store it safely (e.g. EncryptedSharedPreferences).
5. TV: send `Authorization: Bearer <token>` on every request.

Codes: 6 characters from `ABCDEFGHJKMNPQRSTUVWXYZ23456789` (no 0/O/1/I/L), case-insensitive, spaces and
dashes ignored, single use, expire after 10 minutes (`expires_in`). An approved token not collected by a poll
within the code window (at least 2 minutes after approval) is dropped and the device removed.

## Endpoints

| Method | Path | Auth | Answer |
|---|---|---|---|
| POST | `/api/device/pair/start` | none | `{code, poll_id, approve_url, expires_in, interval}`; 429 + `Retry-After` when rate limited |
| GET | `/api/device/pair/poll?poll_id=` | none | `{"status":"pending"}` / `{"status":"approved","token":"..."}` (once) / `{"status":"expired"}` |
| POST | `/api/device/pair/approve` `{code, name, profile?}` | web (login session); never a device token | `{"device":{id,name,created,profile}}`; 400 unknown profile; 404 bad code; 429 backoff; 409 device limit (50) |
| GET | `/api/auth/status` | device token (header or cookie) | `{"enabled":false,"ok":true,"user":null,"remember":false,"device":true}` |
| GET | `/api/device/me` | device token | `{id, name, created, profile, profile_name, tv_config}`; 401 if the token is unknown/revoked (`tv_config`: 1.1.4-dev1, see TV config below) |
| DELETE | `/api/device/me` | device token | 204; the TV unpairs itself ("Sign out") |
| GET | `/api/devices` | web | `{"devices":[{id,name,created,last_seen,profile}]}` |
| PUT | `/api/devices/<id>` `{profile}` | web | `{"device":{...}}` tie the TV to another profile; 400 unknown profile; 404 unknown |
| DELETE | `/api/devices/<id>` | web | 204 revoke one; 404 unknown |
| DELETE | `/api/devices` | web | `{"revoked": n}` revoke all |
| GET | `/api/device/app-update`, `/api/device/app-apk`; POST `/api/device/app-update/status` | device token | TV app update (1.1-dev4), see below |

Times are Unix seconds (float). `last_seen` is updated at most every 5 minutes.

### approve_url base

`<base>/#/pair?code=XXXXXX`. `base` is, in order: env `ZAPP_PUBLIC_URL` (e.g. `https://zapp.example.com`),
else `X-Forwarded-Proto` + `X-Forwarded-Host` from the reverse proxy, else the request scheme + `Host`
header the TV used. Set `ZAPP_PUBLIC_URL` when the TV reaches Zapp by a LAN address but phones should open
the public name.

## Using the token

- JSON API: `Authorization: Bearer <token>` only.
- Stream / image URLs (players that cannot set headers): `?dt=<token>` also works, only on
  `/api/live/...`, `/api/logo/...`, `/api/vod/poster/...`, `/api/vod/image/...`, `/api/vod/still/...` and
  `/api/vod/{movies|episodes}/<id>/play` + `/hls/...`. HLS playlists fetched with `?dt=` get `dt` added to
  every segment URL. Prefer the header (ExoPlayer: `DefaultHttpDataSource.Factory().setDefaultRequestProperties`);
  query tokens can end up in proxy logs.
- WebView apps: cookie `zapp_dt`. A WebView cannot add a header to `<img>` / `<video>` requests, so the app may
  set the cookie `zapp_dt=<token>` (e.g. Android `CookieManager`, `Path=/`, `HttpOnly`, `SameSite=Lax`,
  `Secure` on https) and load the web app. The cookie works on **every** `/api/` path, with the same scopes as the
  header. Order: `Authorization` header, then `?dt=` (media URLs), then the cookie. `GET /api/auth/status` with a
  device token answers `{"enabled":false,"ok":true,"user":null,"remember":false,"device":true}`, so the SPA boots
  with no login page; every other `/api/auth/*` stays 403.
  A bad or revoked **cookie** token does not 401: it counts as no token (normal web login path) and the answer
  clears it (`Set-Cookie: zapp_dt=; Max-Age=0; Path=/`). Check `GET /api/device/me` (401 = pair again).
  CSRF: there is no CSRF token (the web session cookie relies on `SameSite=Lax` too). Set the cookie
  `SameSite=Lax` or `Strict` so other sites cannot send it on POST/PUT/DELETE.
- A token works with or without the web login (`LOGIN`); the TV never sees a password. An unknown or revoked token gets **401** at once
  (`{"error":"bad device token"}`, `WWW-Authenticate: Bearer error="invalid_token"`): drop it and pair again.
  Do not send the header to the pairing endpoints.

## App version (0.6-dev68)

Send `X-Zapp-App: ZappTV/<versionName>` (e.g. `ZappTV/0.6.0`) on native requests; a WebView app may also end
its user agent with `ZappTV/<versionName>` (the header wins). The server stores the last version per device
(`devices.app`) and shows it in Settings > TVs and updates > TVs and on the Server tab, with a "TV app older than server" hint
when it is below the app version built with that server (`zapp.TV_APP`, 1.4 since 1.2). `GET /api/devices`
gives `{"devices": [{..., "app": "1.4" | null, "old": bool}], "tv_app": "1.4"}`.

## TV app update (1.1-dev4)

Pull only: the server never reaches into a TV. An admin uploads a signed APK in Settings > TVs and updates > App updates; the TV asks,
downloads, checks and installs it (Android asks the user to confirm; "Install unknown apps" must be allowed once
for Zapp TV). The TV decides when (e.g. idle); the server never blocks playback.

| Method | Path | Auth | Answer |
|---|---|---|---|
| GET | `/api/device/app-update` | device token | **204** when nothing stored is newer than the caller's `X-Zapp-App` version (else the last stored one); else `{version, code, sha256, size, url:"/api/device/app-apk", requested, approved, run}` |
| GET/HEAD | `/api/device/app-apk` | device token | the newest APK, `Content-Type: application/vnd.android.package-archive`, `ETag: "<sha256>"`, `Accept-Ranges: bytes` (`Range` gives 206, resume a cut download with `Range: bytes=<n>-` + `If-Range: "<sha256>"`); never gzip; 404 when none stored |
| POST | `/api/device/app-update/status` `{state, detail?, pct?}` | device token | 204. `state`: `downloading` / `verifying` / `awaiting-confirm` / `installed` / `failed` (1.1-dev6 also takes the optional `waiting` = waits for idle and `installing`; 1.1-dev7 `awaiting-approval`; TV 1.1 sends none of them); `detail` string (cut to 120 chars, control chars removed); `pct` int (clamped 0-100). 400 on a bad body |
| GET | `/api/device/me` | device token | adds `app_update: {version, code, sha256, size, requested, approved, run}` only when a newer APK is stored |

- `requested` = an admin pressed Update (one TV or Update all) and that run has not ended. It clears on `installed`,
  on `failed` (1.1-dev6: a failure ends the request, the admin presses Retry), or when the TV reports the stored
  version (or newer) in `X-Zapp-App` (counted as installed: the install restarts the app before it can report).
  `failed` with detail `install permission needed` is not final (the TV waits for the user to allow installs).
- 1.1-dev6: the run (step times, result) and the last 5 results per TV are kept in the server DB (restart-safe).
  Fetching the offer with `requested: true` (this route or `/me`) marks the run "TV waits for idle".
- 1.1-dev7 approval (TV 1.1.1+): after the download is verified the TV POSTs `{state:"awaiting-approval"}` and does
  not start the install session until `approved` is true. While it waits it polls `/me` about every 5 s (each poll
  also counts as "heard": no "no response" while it polls; no report for 30 min = no response). `approved` is true
  when an admin pressed Approve install for this run, or Settings `tvAppApprove` is `"off"`. The TV may also go on
  locally (its own Install now): it just reports `awaiting-confirm` / `installing` / `installed`; any of these
  counts as approved, the server is never asked. `requested` false while waiting (admin Cancel) = drop the
  download and stop. Reports of other states that arrive within 2 min after a Cancel are ignored.
- `run` (1.1-dev7) = id of the device's current / last update run, +1 per Update / Retry (also when Update restarts a
  silent run, or a TV starts a run itself); 0 = never had one. A new `run` after a failure = a fresh request
  (the TV may drop its failure pause).
- TV 1.1 ignores `approved` and `run` and never sends `awaiting-approval`: it installs as before (nothing is held
  back, the APK route needs no approval).
- Check `sha256` and `size` of the download before installing; the TV also checks the signing certificate
  (the server only checks the zip magic and size, it does not verify signatures).
- Web, no device token: these routes answer 401.

Admin (web session, Dispatcharr admin; a device token or kid profile gets 403):

| Method | Path | Answer |
|---|---|---|
| GET | `/api/devices/updates` | 1.1-dev6: update progress only (fast poll): `{now, stored, active, stale, batch, approve, devices: [{id, app, available, requested, status, hist}]}`; `status` = run `{state, detail, pct, target, from, requested_at, started, at, heard, finished, result, via, last, stale, run, approved}` (`result` `installed` / `failed` / `cancelled`; dev7 `approve` = Settings `tvAppApprove`) |
| GET | `/api/tvapp` | `{current: {versionName, versionCode, size, sha256, uploaded} \| null, previous: {...} \| null}` |
| POST | `/api/tvapp` multipart `file` (+ optional `versionName`, `versionCode`) | 1.1-dev13: version name / code / package read from the APK's binary AndroidManifest.xml; same shape plus `upload: {package, versionCode, versionName}`; 400 package not `com.brxdy22.zapp`, manifest missing / unreadable, versionName not like `1.1` (up to 4 parts), an optional field given and different from the manifest (the manifest is authoritative), not a zip / missing file; 409 versionCode lower than stored, or another upload running (1.1-dev14: no downgrade option on purpose; extra fields such as `allow_older` / `force` are ignored); 413 over 80 MB |
| DELETE | `/api/tvapp` | `{current: null, previous: null}` (all stored APKs removed) |
| POST | `/api/tvapp/check[?force=1]` | 1.1-dev5: fetch the latest GitHub release now; same shape as GET plus `result: {at, ok, version, error, stored}`; 409 while a check runs |
| GET | `/api/tvapp/releases[?refresh=1]` | 1.1-dev13: up to 30 releases of the configured repo, newest first, drafts skipped: `{repo, at, cached, throttled, items: [{tag, name, version, published, prerelease, latest, size, has_apk, has_sha, stored, newer, note}]}`. Cached 10 min in memory (ETag); `refresh=1` at most every 30 s (else served from cache, `throttled: true`); 429 GitHub rate limit, 502 GitHub error / unreachable |
| POST | `/api/tvapp/fetch` JSON `{tag}` | 1.1-dev13: store exactly that release (tag `v?N.N[.N[.N]]`, max 20 chars) through the same verified path as the auto fetch; same shape as GET plus `result: {version, code, stored}`; 400 bad tag / missing APK or .sha256 asset / bad manifest or package; 404 no such release (or draft); 409 `Older than the stored version: TVs cannot install a lower version code` (version name or code at or below the stored one; no force, extra body keys such as `allow_older` are ignored), or a fetch / upload running; 502 GitHub error, sha256 mismatch, download left github.com |
| POST | `/api/devices/<id>/update` | `{device}`; 404 unknown; 409 `no newer app` |
| POST | `/api/devices/update-all` | `{requested: n}` (devices whose app is older than the stored version) |
| POST | `/api/devices/<id>/approve` | 1.1-dev7: `{device}`; approves the current run (idempotent); 404 unknown; 409 `not waiting for approval` (no active run, or not in `awaiting-approval`) |
| POST | `/api/devices/<id>/cancel` | 1.1-dev7: `{device}`; ends the run (result `cancelled`, via `admin`), clears `requested` + `approved`; 404 unknown; 409 `no update to cancel` |
| POST | `/api/devices/approve-all` | 1.1-dev7: `{approved: n}` (every device in `awaiting-approval`, not yet approved) |
| POST | `/api/tvapp/schedule/run` | 1.1-dev11: run the scheduled-update selection now: `{result: {at, trigger, requested, via: {app, helper, queued}, skipped: {reason: n}, note}, schedule, next_run, last_run}` |

`GET /api/devices` rows add `available` (stored version when newer than the device's app, else null), `requested`
and `status` (`{state, detail, pct, at}` or null); the answer adds `stored` (versionName or null). `old` is true
when the app is older than `tv_app` or than the stored APK.

Settings `tvAppSchedule` (1.1-dev11): `{mode: "off" | "daily" | "weekly", time: "HH:MM" (server local time), days: [0-6]
(weekly only, 0 = Monday, at least one), via: "auto" | "app" | "helper", approve: bool}`, defaults off / 03:00 / [] / auto /
true; unknown keys or bad values = 400. `GET /api/tvapp` adds `schedule`, `next_run: {at (ISO with offset), ts, tz} | null`
and `last_run` (same shape as `result` above, or null); `GET /api/devices` adds `schedule: {mode, next_run}`. A slot runs
once (kept in table `meta` key `tvapp.schedule`), a slot missed while the server was down runs on start if it passed
less than 6 h ago, and saving the schedule never fires a time that already passed. Per TV older than the stored APK
(skipped: an open run or helper job, a failed run younger than 1 h): `auto` = app request when the TV was seen in the
last 15 min, else a helper job when the helper is connected and lists the TV, else an app request that waits for the
TV (`queued`); `app` / `helper` force that path. `approve: true` marks the new runs approved (the TV's offer says
`approved: true`); manual updates keep following `tvAppApprove`. The device API is unchanged.

Settings `tvAppApprove` (1.1-dev7): `"on"` (default) | `"off"`, admin-only PUT like every setting. `GET /api/devices`
also returns `approve` (same value) and `GET /api/tvapp` `auto.approve`.

1.1-dev5: `GET /api/tvapp` also returns `auto: {mode, repo, last, running}` (`mode` = Settings `tvAppAuto`: `off` |
`fetch` | `update`; `repo` = `tvAppRepo`; `last` = last check or null) and `latest_remote: {version, code} | null`.
The GitHub fetch (server side, `tvfetch.py`) reads `https://api.github.com/repos/<repo>/releases/latest` and needs the
assets `zapp-tv-<ver>.apk` and `zapp-tv-<ver>.apk.sha256` (required); `zapp-tv-<ver>.json` (`{"versionName", "versionCode"}`) or a
`versionCode: N` line in the notes is optional since 1.1-dev13: the versionCode / versionName / package are read from the
downloaded APK's manifest after the sha256 check (a hint that disagrees fails the fetch; the APK versionName must equal the
release version). Device routes are unchanged.

Store: `DATA_DIR/tvapp/` holds `zapp-tv-<versionName>.apk`, `.sha256` (sha256sum format) and `meta.json`; newest
and previous only. File names come from the validated versionName, never the uploaded name.

## ADB helper (1.1-dev9)

Optional. A small pull-based container on the LAN (`tools/adb-helper/`) installs the stored APK on a TV with
`adb install -r`. Zapp never reaches into the LAN: the helper polls Zapp. Promise: the job is **queued** and runs when
the TV is reachable and idle before its deadline (Settings `helperDeadlineHours`, 1-72, default 24). Wake-on-LAN is
best effort only (Wi-Fi TVs often ignore it). The TV device API above is unchanged.

**Helper token.** One token, made in web Settings > TVs and updates > ADB helper (POST `/api/helper/token`, shown once; POST again =
rotate, the old one stops at once; DELETE = revoke). Stored only as sha256 (table `meta`). Sent as
`Authorization: Bearer <token>`. It is valid **only** on the four helper paths below; on every other path it gets
**403**. A device token or a web session on those four paths gets 401/403. Unknown tokens on helper paths: 401, and
after 10 bad tokens a minute from one IP: **429** (`Retry-After: 60`).

| Method | Path | Answer |
|---|---|---|
| GET | `/api/helper/jobs` | 204 no jobs and keepalive off; 304 on a matching `If-None-Match`; else `{jobs:[{id, device_id, device_name, target:{version, code, sha256, size}, deadline, state, cancel}], poll:15, config?}` + `ETag` (over the whole body). 1.1-dev12 `config` (only while Settings `helperKeepalive.enabled`): `{keepalive:{enabled:true, interval_min:5\|10\|15\|30\|60, quiet:null\|{from,to} "HH:MM" server time, utc_offset_min}, busy:[device ids that fetched a stream in the last 120 s]}`; no `config` / 204 = off. A job stays listed until the helper reports a final state; `cancel: true` = stop now (admin cancel, TV revoked, deadline passed, or the TV already reported the target) |
| GET/HEAD | `/api/helper/apk?job=<id>` | the stored APK (Range, `ETag: "<sha256>"`, no-store). 404 unknown or closed job, 410 cancelled, **409** when the stored APK changed since the job was made |
| POST | `/api/helper/jobs/<id>/status` `{state, detail?, pct?}` | 204. `state`: `queued` / `waking` / `waiting-for-tv` / `installing` / `installed` / `failed` / `cancelled`; `detail` cut to 120 chars; only these keys (400 else). A final state cannot change (409); sending the same final state again = 204 |
| POST | `/api/helper/hello` `{version, tvs:[{device_id, reachable, last_adb_ok, kind?, last_probe?, detail?, skip?}]}` | 204. Heartbeat (~30 s). Strict allow-list: any other key (host, IP, MAC, port, ...) = 400. `kind`: `android` / `fire`; `detail` (1.1-dev12): `ok` / `adb refused` / `no route/timeout` / `unauthorized` / `offline`; `skip`: `quiet` / `playing` / `in use` / `job`; `last_probe` a timestamp. Unknown device ids are dropped. The last values are kept in meta `helper.tvs` |

Admin web only (Dispatcharr admin while the login is on; device token 403; kid profile refused):
`GET /api/helper` (token exists / created / last used, helper last seen / connected (< 60 s) / version, per-TV
reachable + last adb ok (+ last_probe, detail, skip), deadline hours, `keepalive` setting, `busy` ids, jobs), `POST|DELETE /api/helper/token`,
`POST /api/devices/<id>/helper-update` (409: no newer APK, no token, an update already running, or the helper's TV
list lacks this TV), `POST /api/devices/<id>/helper-cancel`. The existing `POST /api/devices/<id>/cancel` also
cancels an open helper job. `GET /api/devices` and `/api/devices/updates` add `helper {token, connected, last_seen,
version}` and per row `helper_tv {reachable, last_adb_ok, kind}` or null.

**Run mapping** (Settings > TVs and updates > TVs): queued = `requested` ("queued for helper"), waking / waiting-for-tv =
`waiting`, installing = `installing`, helper installed = `helper-installed` (still open: "installed by helper,
waiting for the TV to check in"). It closes as `installed` when the TV reports `X-Zapp-App` >= target (TV 1.1.2+
checks in after an install), or after 10 min without a check-in as `installed` via `helper-verified` (flagged).
Helper runs are never "no response": the deadline ends them (`failed` "TV never came online"; `installing` gets
15 min extra), and the UI shows "helper offline" from the heartbeat. Retry = a new job and run id. The TV's own
offer keeps `requested: false` during a helper run.

## Native player plan (0.6-dev118 .. dev126)

A TV app with its own player (Media3) sends its decoder caps as `cap=` on `/api/vod/<movies|episodes>/<id>/info` and
`/play`. Grammar: `v:<video>,..;a:<audio decoders>;p:<passthrough>;h:<display HDR>;c:<containers>` (lowercase,
`[a-z0-9:;,]`, max 512 chars). A missing or bad `cap` gives exactly the browser answer.

- `/info?cap=` adds `native`: `{ok, mode (direct|remux|transcode), reason, audio (pass|decode|aac|none), hdr, fps,
  heavy, hdr_src, hdr_out, hdr_warn, ac}`. `ok` false = keep the web player.
- `hdr_warn` (transcode of a non-SDR title only): `tonemapped` (1.1.2: HDR10 / HLG / DV base tone-mapped to SDR on
  the server GPU), `washed` (no tone-map: pale), `dvcolors` (DV 5 / 10.0: wrong colours), else empty. Without
  `cap` (browsers) the same note comes as `hdr_tx: {hdr_src, hdr_out: "sdr", hdr_warn}` for every non-SDR title
  (1.1.2.1: also when `auto` is remux / direct; the web player shows it only while it plays transcode).
- `/play?mode=auto&cap=` plays that plan (`X-Zapp-Native: mode;reason;ok`). An explicit `mode=` wins (e.g.
  `mode=remux` for server subtitles: text tracks as WebVTT next to the HLS segments).
- `ac` (dev126) = audio of the HLS job (remux / transcode) for this device: `copy` (the device passes or decodes the
  source AAC / AC-3 / E-AC-3: kept as is), `eac3` (DTS / TrueHD / other multichannel -> E-AC-3 5.1, 640 kbit/s,
  when the device passes or decodes E-AC-3), `aac` (stereo AAC, as for browsers). Segment URLs in the playlist
  carry `&ac=` when it is not `aac`; any other value is 400. `VOD_NATIVE_AUDIO=aac` turns copy / E-AC-3 off.

## Profile claim

Zapp has profiles (who is watching). Favourites, watch later, liked, resume points / played marks, the play log
(Dashboard activity, "because you watched") and dashboard layouts belong to one profile. Channels, guide, catalog,
search, settings and the web login are shared.

- A device token is tied to **one profile**, chosen at approve time (`profile`, default 1 = Default). It can be
  changed later in Settings > TVs and updates > TVs (`PUT /api/devices/<id>`) without pairing again: the next request already
  uses the new profile.
- **The token's profile always wins.** `X-Zapp-Profile` and the `zapp_p` cookie are ignored for device tokens.
  Since 0.6-dev50 `GET /api/profiles` lists every profile (`"device": true`, plus `kids`, `pin`, `slock`, `lock`)
  and the TV switches itself with `POST /api/profiles/switch {"id": <id>, "pin"?: "UDLR..."}` (stored as the
  device's profile). Leaving a **kid profile** needs the household PIN (4-6 D-pad directions) when one is set; the PIN is
  optional (0.6-dev51), with no PIN leaving is free and `pin` may be left out: wrong -> 403
  `{"code":"bad_pin"}`, too many tries -> 429 + Retry-After. Creating, editing or deleting profiles and the PIN /
  kid / Settings lock admin routes are 403 for devices.
- A kid profile sees only its allowed live groups, and Movies / Series only up to its US rating caps (`mcap`:
  G / PG / PG-13 / R, `tcap`: TV-Y ... TV-MA, `null` = none). Unrated titles are always hidden. Grid lists are
  filtered in SQL, other VOD answers (shelves, search, history, My Zapp, title pages) drop refused cards; the server answers
  403 `{"code":"kid"}` for the rest (Settings writes, Dashboard data, VOD titles over the cap, channels outside its groups).
- `GET /api/device/me` tells the TV its profile (`profile`, `profile_name`), e.g. to show "Watching as Kids".
- When a profile is deleted, its TVs move to the Default profile (they keep working).
- Web browsers choose with the cookie `zapp_p=<id>` (or header `X-Zapp-Profile: <id>`); unknown or missing means
  the Default profile.
- Dispatcharr sync (favourites two-way, watch progress read-only) is tied to the **Default profile (id 1) only**. A TV
  on another profile does not see AerioTV progress in its resume points / played marks, and its favourites never
  sync to AerioTV.

## Scopes

A device token may: browse (channels, guide, logos, movies, series, search, shelves, details, images), play
(live HLS, VOD play/HLS/direct, release), favourites, watch later, liked, resume/progress
(`/api/vod/resume`, `/api/vod/played`, `/api/vod/continue`, `/api/vod/continue/hide`, `/api/vod/watched`), stats/playback reporting (`/api/stats`, `/api/playback`),
`/api/device/me`, `GET /api/profiles`, `POST /api/profiles/switch`, `POST /api/profiles/pin/check`. All per-profile data is the token's profile.

Blocked for device tokens (**403** `{"error":"not allowed for devices"}`): `/api/settings*`, `/api/auth/*`
(web login and sessions; only `GET /api/auth/status` is allowed), `/api/device/pair/approve`, `/api/devices*`,
`/api/tvapp*`, `/api/helper*` (1.1-dev9). Those need the web app (or, for the four helper paths, the helper token).
1.1.4-dev1: also every admin-only write of the web login rule (`auth.admin_only`: `PUT /api/sync/mode`,
`POST /api/sync/parts`, profile edits, PIN / Settings lock, ...), so a TV never has more than a non-admin web user.
Open to a TV like to every signed-in web user: `POST /api/settings/action/clear-continue` and `.../clear-history`
(the token's own profile only; a kid profile is still refused).

`GET /api/auth/status` with a device token answers `{"enabled": false, "ok": true, "user": null, "device": true}`.
The web UI (1.1.4-dev1) treats `device: true`, and any page in TV mode (`html.tv`), as **not an admin**: no Server
tab, no admin Settings cards, no content editors on a TV. The server rules above are the real gate.

Web side: any signed-in user may approve a pairing (the TV's QR link). Listing, re-assigning and revoking
devices (`/api/devices*`) is for Dispatcharr admins (user_level 10+) only while the login is on: others get
**403** `{"error":"admin only","code":"admin"}`.

## TV config (1.1.4-dev1)

Server-pushed settings per TV, edited by admins in the web app (Settings > TVs and updates > TVs): one **all-TVs
default** plus an optional **per-TV override** (only the keys that TV changes). Stored in `meta` (`tv.cfg`) and
`devices.tvcfg` (DB v12). Additive: TV app 1.3 ignores it.

| Key | Values (first = built-in) | Applied by |
|---|---|---|
| `engine` | `native`, `web` | web layer now: `web` = always the web player on that TV. `native` = the TV app's Media3 player while the app allows it (its own Web / Native choice and 3-failures-in-24 h auto-off still win); any native failure falls back to the web player for that title |
| `passthrough` | `auto`, `off` | 1.2.1-dev1: native open field `pt` to TV app 1.5 (npVer 10) only; older apps: their local setting |
| `afr` | `vod`, `off`, `all` | 1.2.1-dev1: native open field `afr` to TV app 1.5 (npVer 10) only; older apps: their local setting |
| `ok_fullscreen` | `true`, `false` | Phase 2 web (OK on a channel opens full screen) |

| Method | Path | Auth | Answer |
|---|---|---|---|
| GET | `/api/device/me` | device token | `tv_config`: merged built-in < default < override |
| GET / PUT | `/api/devices/config` | admin (web) | `{default, builtin, fields}`; PUT a full or partial object (missing = built-in), 400 on an unknown key / bad value |
| PUT | `/api/devices/<id>` | admin (web) | `{"config": {...} \| null}` (null / `{}` = follow the default); may come with `profile`. -> `{device, tv_config}` |
| GET | `/api/devices` | admin (web) | each device carries `tvcfg` (its override); top level `tv_config` = `{default, builtin, fields}` |

The web app on a TV reads `GET /api/device/me` once per page load (idle, after first paint; last answer kept in
localStorage `zapp.tvcfg` for the next start). No polling. `pt` / `afr` go in the native open only once a stored
or fresh config is known (never the built-in default), so the app's own settings rule until then.

## First-frame metric (1.2.1-dev1)

| Method | Path | Auth | Answer |
|---|---|---|---|
| POST | `/api/device/metric` | device token only (a web login gets 401) | body `{eng: native\|web, kind: live\|vod, ff: ms 0..120000, cls?: hi\|lo\|"", zap?: {keep: bool, pl, seg, vinit, ready: ms or -1}}`, JSON, at most 512 B; unknown keys / bad values 400; 204 |
| GET | `/api/devices` | admin (web) | each device carries `ff: [{kind, eng, n, p50, p90}]` (ms, nearest rank) |

Memory only: a ring of the last 100 reports per TV (lost on restart, dropped on revoke); at most one stored per TV
per second. The TV web layer (`ffmetric.js`) posts once per open (native: first app `stats` with `ff >= 0`; web
player: first frame), on idle, at most one every 2 s, and never waits for the answer.

## Launcher rows + external player (0.6-dev53)

Device tokens only (anything else: 403 `{"code":"device"}`). Rows belong to the device's **profile**, never to the
device: TVs on the same profile get the same answer; a kid profile gets only kid-allowed titles and channels.

- `GET /api/tv/rows` -> `{"p": <profile id>, "kid": bool, "watch": [...], "fav": [...]}`, `ETag` (send
  `If-None-Match`: 304 when unchanged). `watch` (max 20, newest first): `{k: "movie"|"episode", id, sid?, t (title),
  s?, e? (season / episode), sub? (episode title), pos, dur (s), next? (1 = next episode, not started), u (last
  activity, unix s), img? (`/api/vod/...` path, fetch with the token), ar (0 = 16:9 card, 1 = 2:3 poster)}`.
  `fav` (max 30): `{id (channel), n (name), num?, img? (`/api/logo/<id>`)}`; hidden channels / groups left out.
  When `p` changes, drop every launcher row of the old profile first.
  0.6-dev141 (rows v2): also `full: 1` (the web app opens `#/live/<id>/full` straight in the full-screen player),
  `rows: [{k, name, items}]` and `wake?`. Channel items (fav and rows) gain `now? {t (title), s, e (unix s)}` and
  `nx? {t, s}` from the guide data in memory (missing = omitted). `rows` follow the profile pref `tvRows`
  (`[{k: "g:<group id>" | "c:<collection id>" | "live"}]`, <= 3 + live; never set = `[{k: "live"}]`): group /
  collection rows (max 30 channels, missing or empty = no row), `live` = "Live now" games in progress then starting
  soon (`n` "AWY @ HOM 21-17 Q3 4:12", `d` channel · league; always sent, `items: []` = drop the row). `wake` =
  earliest future programme end / game start (unix s): refresh then.
  1.2.0.1: `watch` items gain `ov?` (synopsis, at most ~200 chars, for the TV Home hero) and `bd?` (a 1280 px
  backdrop path, only when `img` is not made from it; with `ar` 0 the backdrop is `img` with `/card/` ->
  `/backdrop/`). Old apps ignore both.
- `GET /api/live/<cid>/now` (1.2.0.1, any signed-in client, kid rules apply: 403 outside its groups) ->
  `{"l": [{t, s, e (unix s)}]}`: the airing + next programmes (at most 4) from the guide data in memory; never
  fetches, `[]` when none. The web TV mini card reads it when the Live page has not kept that channel's list.
- `POST /api/tv/handoff {"kind": "movie"|"episode", "id": <id>}` -> `{"path", "title", "pos" (resume s), "ttl"}`.
  `path` = `/api/vod/<movies|episodes>/<id>/play?mode=direct&st=<signed>`: a direct byte stream (Range works) an
  external player may open without any header. The link is signed for this title and device only, starts within
  `ttl` s (300), then stays good while the player keeps reading (60 min idle max, 8 h after mint), dies when the
  device is revoked or the server restarts, and runs as the device's current profile (kid caps apply again).
  Kid titles over the cap: 403 `{"code":"kid"}`. Never put the device token itself in a URL handed to other apps.

## Limits

- start: 10 per minute per IP; at most 20 outstanding pairing requests in total.
- poll: 120 per minute per IP (poll every 3 s).
- approve: 5 wrong codes per IP, then an escalating wait (2, 4, 8 ... 300 s); 20 wrong codes across all IPs
  trigger the same global wait. Response 429 `{"error":"too many tries","wait":s}` + `Retry-After`.
- Live: send the same alphanumeric viewer id `v` on playlist and release (as the web player does) so the
  stream is shared and freed on stop.
- Tokens: 32 random bytes (base64url, 43 chars). Only sha256(token) is stored (table `devices`).

## Example (curl)

```sh
Z=https://zapp.example.com
curl -s -X POST $Z/api/device/pair/start
# {"code":"K7QX2M","poll_id":"...","approve_url":"https://zapp.example.com/#/pair?code=K7QX2M","expires_in":600,"interval":3}
curl -s "$Z/api/device/pair/poll?poll_id=<poll_id>"     # {"status":"pending"}
# ...approve in the web app...
curl -s "$Z/api/device/pair/poll?poll_id=<poll_id>"     # {"status":"approved","token":"<token>"}
T=<token>
curl -s -H "Authorization: Bearer $T" $Z/api/device/me
curl -s -H "Authorization: Bearer $T" $Z/api/channels
curl -s "$Z/api/live/<channel id>/index.m3u8?v=<viewer id>&dt=$T"   # playlist; segment URLs carry dt
curl -s -X POST -H "Authorization: Bearer $T" "$Z/api/live/<channel id>/release?v=<viewer id>"   # stop watching
curl -s -H "Authorization: Bearer $T" $Z/api/live/<channel id>/tracks   # {"audio": n, "tracks": [...]}; pick: index.m3u8?a=<n> (or al=<lang>)
curl -s -H "Authorization: Bearer $T" "$Z/api/vod/movies/<id>/subs/<n>?o=<offset>&j=<job>"   # WebVTT cues; VOD audio: .../play?a=<n>
curl -s -X DELETE -H "Authorization: Bearer $T" $Z/api/device/me   # sign out
```
