# Zapp device API (TV pairing)

For TV apps (Android TV port, Zapp 0.6+). A TV talks only to Zapp. It never sees the Dispatcharr login:
Zapp keeps that on the server. A TV gets its own revocable token by pairing.

## Flow

1. TV: `POST /api/device/pair/start` (no auth). Show `code` big on screen and a QR code of `approve_url`.
2. TV: poll `GET /api/device/pair/poll?poll_id=<poll_id>` every `interval` seconds (3).
3. User: scans the QR with a phone (opens `<zapp>/#/pair?code=XXXXXX`, code prefilled) or types the code in
   Zapp web > Settings > Devices, names the TV, presses **Pair device**. If the PIN lock is on, the browser
   must be unlocked first (the lock screen shows, then the pair page).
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
| POST | `/api/device/pair/approve` `{code, name}` | web (PIN session if lock on); never a device token | `{"device":{id,name,created}}`; 404 bad code; 429 backoff; 409 device limit (50) |
| GET | `/api/device/me` | device token | `{id, name, created}`; 401 if the token is unknown/revoked |
| DELETE | `/api/device/me` | device token | 204; the TV unpairs itself ("Sign out") |
| GET | `/api/devices` | web | `{"devices":[{id,name,created,last_seen}]}` |
| DELETE | `/api/devices/<id>` | web | 204 revoke one; 404 unknown |
| DELETE | `/api/devices` | web | `{"revoked": n}` revoke all |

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
- A token works whether the PIN lock is on or off. An unknown or revoked token gets **401** at once
  (`{"error":"bad device token"}`, `WWW-Authenticate: Bearer error="invalid_token"`): drop it and pair again.
  Do not send the header to the pairing endpoints.

## Scopes

A device token may: browse (channels, guide, logos, movies, series, search, shelves, details, images), play
(live HLS, VOD play/HLS/direct, release), favourites, watch later, liked, resume/progress
(`/api/vod/resume`, `/api/vod/played`), stats/playback reporting (`/api/stats`, `/api/playback`),
`/api/device/me`.

Blocked for device tokens (**403** `{"error":"not allowed for devices"}`): `/api/settings*`, `/api/auth/*`
(PIN), `/api/device/pair/approve`, `/api/devices*`. Those need the web app.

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
Z=http://zapp.lan:8080
curl -s -X POST $Z/api/device/pair/start
# {"code":"K7QX2M","poll_id":"...","approve_url":"http://zapp.lan:8080/#/pair?code=K7QX2M","expires_in":600,"interval":3}
curl -s "$Z/api/device/pair/poll?poll_id=<poll_id>"     # {"status":"pending"}
# ...approve in the web app...
curl -s "$Z/api/device/pair/poll?poll_id=<poll_id>"     # {"status":"approved","token":"<token>"}
T=<token>
curl -s -H "Authorization: Bearer $T" $Z/api/device/me
curl -s -H "Authorization: Bearer $T" $Z/api/channels
curl -s "$Z/api/live/<channel id>/index.m3u8?v=<viewer id>&dt=$T"   # playlist; segment URLs carry dt
curl -s -X POST -H "Authorization: Bearer $T" "$Z/api/live/<channel id>/release?v=<viewer id>"   # stop watching
curl -s -X DELETE -H "Authorization: Bearer $T" $Z/api/device/me   # sign out
```
