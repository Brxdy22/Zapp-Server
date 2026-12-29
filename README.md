# Zapp

Zapp is a self-hosted web player for [Dispatcharr](https://github.com/Dispatcharr/Dispatcharr). It plays live TV, movies, series and recordings in the browser, and an Android TV app (Zapp TV) uses the same server.

It runs as one small container. The backend is Python (Starlette) with SQLite and starts ffmpeg when it needs it. The frontend is Svelte 5 with hls.js. Zapp only talks to your Dispatcharr server and, if you turn them on, a few metadata services (see [Network](#network)).

Version 1.3. Author: Brxdy22. Licence: MIT.

## Screenshots

All screenshots use made-up demo data (channels, guide, titles and artwork).

| TV guide | Movies |
| --- | --- |
| ![TV guide](docs/screenshots/guide.webp) | ![Movies grid](docs/screenshots/movies.webp) |
| **Series page** | **Settings** |
| ![Series page](docs/screenshots/series.webp) | ![Settings](docs/screenshots/settings.webp) |
| **Phone** | **Android TV (Zapp TV)** |
| ![Guide on a phone](docs/screenshots/phone-guide.webp) | ![Movies in TV mode](docs/screenshots/tv-movies.webp) |

## Contents

- [Screenshots](#screenshots)
- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Reverse proxy and HTTPS](#reverse-proxy-and-https)
- [Android TV app](#android-tv-app)
- [Security](#security)
- [Troubleshooting](#troubleshooting)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Development](#development)
- [Licence](#licence)

## Features

**Live TV and guide**
- TV guide grid with day pills (today plus 6 days, each day loads when you open it), a now line, groups, channel search, an info strip and a details panel.
- A player that keeps playing when you switch tabs, with a mini player you can drag and resize.
- Live rewind: up to 10 minutes back on a playing channel (`LIVE_DVR_SECONDS`). The segments stay in RAM, so rewinding never asks the provider again.
- Channel number entry, recent channels (`Backspace` jumps to the last one), and favourites.
- Named channel collections per profile. Hide channels or whole groups per profile.
- EPG time offset per source, applied once on the server to the guide, now/next and reminders.
- Channel profile (Settings > Channel profile, admins): limit Zapp to one Dispatcharr channel profile, or show all channels (the default). Live, the guide, favourites and reminders follow it on the web and on TVs; recordings stay visible. A profile that is gone or empty falls back to all channels.
- Reminders: you get a notification when a programme starts.
- Live failover. When a stream goes silent, Zapp reconnects first. If it is still silent, it asks Dispatcharr for the channel's next stream (this step needs an admin account). A "Reconnecting" chip shows meanwhile.
- Live now view with score chips and alerts for teams you follow. Needs Teamarr event channels and `TEAMARR_URL` (off by default).
- Report a problem on a channel. Reports go into a queue, and an admin can apply or undo the fix in Dispatcharr.

**Multiview**
- 1, 2 or 4 tiles on the web, and 2 to 4 tiles on TV. One tile plays sound.
- Spotlight makes one tile larger (`S`).

**Movies and series**
- Poster grids built on a local SQLite index. They stay fast with tens of thousands of titles.
- Sort, plus a Refine menu: rating, watch status, year, genres, categories, collections. You can save a filter as a home row.
- Title pages with backdrop, plot, cast, person pages, franchise collections, "More like this" and trailers (optional). TMDB data needs a key.
- Theme search finds titles by what they are about (keywords, cast, plot), not only by name. It has synonyms, a typo pass and a "why" chip that says why a title matched.
- Quality badges: 4K, HDR10, HLG, Dolby Vision, 5.1, 7.1.
- Zapp picks direct play, remux or transcode per file. NVENC is used when an NVIDIA GPU is present.
- Resume points, Continue watching, next-episode autoplay, mark watched.
- Skip intro, recap and credits (Next episode) from file chapters or IntroDB data (daily open-data file, looked up on the server; no title leaves your network). Episodes without marks get a Skip intro that learns the length you skip per season, else a set jump (30 to 90 s). Auto-skip is off unless a profile turns it on.
- Source picker for titles that several providers carry. When a source fails, Zapp moves to the next one.

**DVR and recordings** (uses Dispatcharr's recordings)
- Record from the guide or the player. Series rules record every episode. Programmes set to record are marked in the guide.
- A slot guard warns you before a recording would take a stream you are using, and asks first.
- Recordings page. Recordings play in the Zapp player.
- Disk guard: new recordings are refused below a free-space minimum unless you confirm. Zapp never deletes recordings on its own.

**Profiles and kids**
- "Who's watching?" profiles. Each profile has its own favourites, watch later, liked titles, history, resume points and layouts.
- Kid profiles: movie and TV age caps, and channels Dispatcharr flags as adult are hidden. The server enforces these limits.
- An optional household PIN (entered with the D-pad on TV) to leave a kid profile, and an optional Settings lock.

**Player**
- Subtitles and audio tracks, for live and VOD. Online subtitle search for movies and episodes through SubDL, if an admin adds a key.
- Toolbox: stream info, picture shape per channel (fit, fill, stretch, zoom, 16:9, 4:3), playback speed, subtitle delay, A/V delay, night mode presets and a sleep timer.
- Picture in picture, Cast / AirPlay on the web, media keys and lock-screen controls.

**Home and sync**
- Dashboard: a Catalog tab (billboard, Continue watching, top 10, genre tiles, poster rows, a tab per service) and a Server tab (status, provider connections, CPU, RAM, GPU, disk, DVR). You can drag, resize, add and remove boxes.
- My Zapp: Continue watching, Watch later, Liked, Favourite channels and History.
- Dispatcharr sync for the default profile: favourites and reminders two-way, watch progress from other apps read-only. Apps that use the same Dispatcharr app data (for example AerioTV) share them.
- Optional Trakt scrobbling and watchlist.
- Backup and restore of your Zapp data as JSON (Settings > Data).

**Android TV app**
- A 10-foot UI with D-pad navigation, and a native Media3 player for full-screen video (HDR, frame-rate match). The web player is the fallback.
- Pairing with a code or QR, launcher rows (Watch Next, favourites, Live now) and a hold-Back menu.
- A lean, player-first UI: admin work (Server tab, provider order, profiles, sync, Data tools, content editors) stays in the web app. TVs keep search, profile switch (with PIN) and Clear Continue watching / history.
- TV settings managed from the web app (Settings > TVs and updates > TVs > TV settings): one setting for all TVs plus a per-TV override. Player Native (default, falls back to the web player by itself when a title fails) or Web.

**General**
- Sign in with your Dispatcharr account. Zapp has no separate accounts.
- Installable as an app (PWA), dark and light themes, an accent colour, reduced motion and translations ([docs/I18N.md](docs/I18N.md)).
- Security headers, a strict Content Security Policy and a Docker health check.

## Requirements

- A running **Dispatcharr** that Zapp can reach over HTTP. Zapp needs a Dispatcharr service account. An **admin** account is recommended: Zapp uses it to ask for the next stream on failover, free streams at once, check sign-ins against Dispatcharr's users and apply problem reports.
- **Docker** with Compose. The image includes ffmpeg.
- Optional: a **TMDB** API key (v3 key or v4 read token) for title pages, genres, cast, theme search and trailers.
- Optional: an **NVIDIA GPU** with the NVIDIA container toolkit for NVENC transcodes. Without one, Zapp uses libx264.
- Optional: **Teamarr** for Live now and scores.
- About 2.5 GB of RAM for the tmpfs if you want 10 minutes of live rewind on 2 channels. Smaller is fine (see below).

## Quick start

```sh
curl -O https://raw.githubusercontent.com/Brxdy22/zapp/main/docker-compose.example.yml
cp docker-compose.example.yml docker-compose.yml   # edit the values
docker compose up -d
```

Or clone the repo and copy `docker-compose.example.yml` from it.

The example publishes **no ports**. Zapp is meant to sit behind a reverse proxy on a shared Docker network (see [Reverse proxy and HTTPS](#reverse-proxy-and-https)). For a quick test on a trusted LAN, uncomment the `ports:` lines and open `http://<docker-host>:8080`.

Put Zapp where it can reach Dispatcharr (on the same Docker network, or in the same network mode). Then set `DISPATCHARR_URL`, for example `http://dispatcharr:9191`.

To build from source, replace `image:` with `build: .` and run `docker compose up -d --build`.

## Configuration

All settings come from environment variables. Keep secrets (`DISPATCHARR_PASS`, `TMDB_KEY`) in an `env_file`, not in the compose file. Some keys are set by an admin in the web UI instead and stored in Zapp's database: SubDL (Settings > Online subtitles), Trakt (Settings > Trakt) and the channel profile (Settings > Channel profile, setting `channelProfile`: `"all"` or a Dispatcharr channel profile id).

**Core**

| Variable | Default | Meaning |
|---|---|---|
| `DISPATCHARR_URL` | none (required) | Base URL of Dispatcharr, e.g. `http://dispatcharr:9191`. |
| `DISPATCHARR_USER` | none (required) | Dispatcharr service account. Admin recommended (see [Requirements](#requirements)). |
| `DISPATCHARR_PASS` | none (required) | Its password. |
| `LOGIN` | `on` | `on`: every browser signs in with a Dispatcharr account. `off` (also `0`, `false`, `no`): no sign-in. Read [LOGIN=off](#loginoff) first. |
| `TRUSTED_PROXIES` | `127.0.0.1,::1` | Comma list of IPs or CIDRs (or `*`) that may set `X-Forwarded-For`, `-Proto` and `-Host`. |
| `ZAPP_PUBLIC_URL` | from the request | Public base URL for pairing links and QR codes, e.g. `https://zapp.example.com`. |
| `TMDB_KEY` | none | TMDB v3 API key or v4 read token. Turns on TMDB data. |
| `DISPATCHARR_SYNC` | `on` | Dispatcharr sync (default profile: favourites and reminders two-way, progress pulled): `on`, `read` (pull only) or `off`. `AERIO_SYNC` is an old name that still works; `DISPATCHARR_SYNC` wins. |
| `ZAPP_PIN_RESET` | unset | `1` clears the household PIN and the Settings lock at start (if you forgot the PIN). Kid profiles stay. Remove it again after one start. |
| `DATA_DIR` | `./data` (`/data` in the image) | SQLite database, caches, posters. |
| `PORT` | `8080` | HTTP port inside the container. |
| `DIST_DIR` | `frontend/dist` (`/app/dist` in the image) | Built frontend. |

**Live**

| Variable | Default | Meaning |
|---|---|---|
| `LIVE_TMP` | `DATA_DIR/tmp/live` | Live HLS segments (best on a tmpfs). |
| `LIVE_DVR_SECONDS` | `600` | Live rewind window in seconds (60 to 7200). |
| `LIVE_MAX_STREAMS` | `2` | Most upstream live channels Zapp holds at once (your provider's limit). Past it, a new channel gets a clear "limit" message and nothing running is stopped. `0` = no cap. |
| `LIVE_CHANNEL_MB` | auto | Segment cap per channel in MB. Auto: tmpfs size minus up to 256 MB for VOD, split over `LIVE_MAX_STREAMS` + 1. |
| `LIVE_GIVE_UP` | `4` | Seconds (2 to 30) the first playlist waits for the upstream backlog burst to end before playback starts anyway. |
| `LIVE_BURST_IDLE_MS` | `250` | Milliseconds (100 to 2000) without a new segment that mark the end of the start burst. Lower starts faster; `400` was the old value. |
| `LIVE_NEXT_STREAM` | `1` | `0` turns off the "ask Dispatcharr for the next stream" step of failover. |
| `LIVE_AUDIO_COPY` | `0` | `1` copies live audio as it is, instead of converting it to AAC. |

**Movies, series, recordings**

| Variable | Default | Meaning |
|---|---|---|
| `VOD_TMP` | next to `LIVE_TMP` (`.../tmp/vod`) | Movie and episode HLS segments. |
| `VOD_GPU` | `auto` | `auto` uses NVENC when a GPU works. `off` always uses libx264. |
| `VOD_TONEMAP` | `gpu` | HDR10, HLG and Dolby Vision with an HDR10 / HLG base are tone-mapped to SDR (BT.709) on the GPU (OpenCL) when a title is transcoded. `auto` is the same as `gpu` (no CPU fallback). `off`: no tone-map (pale picture). No working OpenCL: plain transcode, pale picture, with a note in the player Toolbox. Dolby Vision profile 5 / 10.0 is never tone-mapped (wrong colours when transcoded). |
| `VOD_MAXRATE` | `8M` | Maximum video bitrate of transcodes. |
| `VOD_MAX_JOBS` | `6` | ffmpeg VOD jobs at once across all viewers. |
| `VOD_MAX_TRANSCODE` | `0` (auto) | Transcodes at once. Auto: 4 with NVENC, 2 with libx264. |
| `VOD_NATIVE_AUDIO` | `auto` | TV app native player, files that need a remux: `auto` keeps AC-3, E-AC-3 and AAC as they are and turns DTS or TrueHD into E-AC-3 5.1 when the TV supports it. `aac` gives stereo AAC. |
| `VOD_CACHE` | `0` (off) | `1` turns on the VOD disk cache: read-ahead for the watched title, plus Download for later. Files go to `DATA_DIR/vod-cache`. |
| `VOD_CACHE_GB` | `60` | Size cap of the cache. |
| `VOD_CACHE_FREE_GB` | `50` | Free disk space the cache always leaves. |
| `VOD_CACHE_DAYS` | `3` | Retention of cached files and downloads, in days. A watched title leaves sooner, once playback stops. |
| `VOD_SLOW_SWITCH` | `1` | `0` stops a slow movie or episode from moving to another source mid-play. |
| `VOD_DEBUG` | `0` | `1` logs every upstream open of a movie. |
| `DVR_DIR` | `/data/recordings` | If this folder is visible inside the container, the disk guard measures it. Otherwise it measures `DATA_DIR`. Zapp itself reads recordings only through the Dispatcharr API. |

**Extras**

| Variable | Default | Meaning |
|---|---|---|
| `TEAMARR_URL` | empty (off) | Teamarr base URL for Live now, scores and team alerts, e.g. `http://teamarr:9195`. Empty: Zapp never contacts Teamarr or ESPN; Teamarr event channels (if any) still show in Live now, without scores. |

### Live rewind and RAM

Live segments are rewritten every 2 seconds, so keep them in RAM:

```yaml
    tmpfs:
      - /data/tmp:size=2560m,uid=1000
```

Each channel gets a share of the tmpfs: its size, minus up to 256 MB kept for movies, split over `LIVE_MAX_STREAMS` + 1 channels. 10 minutes at 5 to 10 Mbit/s takes 375 to 750 MB per channel, so 2 channels need about 2.5 GB. With 512 MB, each channel gets 128 MB, which is about 3 minutes at 5 Mbit/s. A channel over its share loses its oldest minutes. RAM is used only while channels play.

### GPU

Pass an NVIDIA GPU to the container (see the commented `deploy:` block in the compose example). On the first transcode Zapp tests NVENC once and uses `h264_nvenc` when it works, else libx264.

## Reverse proxy and HTTPS

Zapp publishes no ports in the example. Put it behind a reverse proxy that terminates HTTPS:

1. Put Zapp and the proxy on one Docker network.
2. Set `TRUSTED_PROXIES` to the proxy's IP or that network's subnet (`docker network inspect <network>` shows it; the examples use `192.0.2.0/24`). Only trusted peers may set forwarded headers. If the proxy is not trusted, Zapp sees every request as coming from the proxy: client IPs are lost, secure cookies and pairing links use the wrong scheme, and all sign-ins share one rate limit. `*` trusts every peer; use it only when nothing else can reach Zapp.
3. Set `ZAPP_PUBLIC_URL` if pairing links or QR codes show the wrong address.
4. Turn off response buffering for `/api/live/` and `/api/vod/` if your proxy buffers by default (nginx: `proxy_buffering off;`).
5. Add HSTS at the proxy if you want it. Zapp does not send it, so that plain-HTTP LAN setups keep working.

Traefik-style labels (example names):

```yaml
services:
  zapp:
    # ... as in docker-compose.example.yml ...
    environment:
      TRUSTED_PROXIES: "192.0.2.0/24"
      ZAPP_PUBLIC_URL: "https://zapp.example.com"
    networks: [proxy]
    labels:
      - traefik.enable=true
      - traefik.http.routers.zapp.rule=Host(`zapp.example.com`)
      - traefik.http.routers.zapp.entrypoints=websecure
      - traefik.http.routers.zapp.tls.certresolver=letsencrypt
      - traefik.http.services.zapp.loadbalancer.server.port=8080
      - traefik.http.middlewares.zapp-hsts.headers.stsSeconds=31536000
      - traefik.http.routers.zapp.middlewares=zapp-hsts

networks:
  proxy:
    external: true
```

nginx:

```nginx
location / {
    proxy_pass http://zapp:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
}
```

## Android TV app

Zapp TV is a separate repository: [Zapp-AndroidTV](https://github.com/Brxdy22/Zapp-AndroidTV). It runs on Android TV, Google TV and Fire TV (Android 7 / API 24 or newer).

1. **Install.** Download the signed APK from the [Zapp-AndroidTV releases](https://github.com/Brxdy22/Zapp-AndroidTV/releases) and sideload it, e.g. `adb install -r zapp-tv-<version>.apk`, or use a file manager on the TV.
2. **Server address.** On first start, enter your Zapp URL. Use the HTTPS hostname your proxy serves (e.g. `https://zapp.example.com`), not a LAN IP and port. You can change it later in the hold-Back menu > TV app settings.
3. **Pair.** The TV shows a 6-character code and a QR code. Scan the QR with a phone, or open Zapp in a browser > Settings > TVs and updates > TVs > Pair a TV. Sign in, name the TV, pick the profile it watches as, and press Pair device. The code expires after 10 minutes. The TV never sees a password; it gets its own token, which you can revoke there.
4. **Update.** An admin can upload a new APK in Settings > TVs and updates > App updates (web, up to 80 MB; just pick the file: Zapp reads the version name, version code and package from the APK itself and only accepts the Zapp TV app); TVs fetch it from Zapp and press Update in the TVs tab (or Update all) to ask a TV to install it. Each TV needs "Install unknown apps" allowed once for Zapp TV and a confirm on the TV. Instead of uploading, App updates can get new versions from the TV app's GitHub releases: **Automatic** Off (default), Download new versions (checks once a day, stores a newer APK) or Download and update TVs (also asks every TV with an older app to update), plus **Check now**, and a **GitHub releases** list (loaded only when you open it) to fetch one chosen release (rows at or below the stored version are grayed with the reason, e.g. "older than stored 1.2.1": Zapp never goes backwards, there is no downgrade option, and a TV already on a newer app is never asked to update). The release must ship `zapp-tv-<version>.apk` and `zapp-tv-<version>.apk.sha256`; `zapp-tv-<version>.json` (`{"versionName": "<version>", "versionCode": N}`) or a `versionCode: N` line in the release notes is optional (a hint only: Zapp reads the version from the APK after the sha256 check and refuses the release when a hint disagrees); Zapp checks the sha256, never stores an older version code and never installs anything itself. Or install the newer APK over the old one (`adb install -r`). Pairing and settings stay. TV app settings has an opt-in, once-a-day check that tells you when a newer release is on GitHub. It never installs anything by itself. The TVs tab and the Server tab show a hint when a TV's app is older than the server. **Scheduled update** (App updates, off by default): every day or on chosen days at a set time (server time), every TV with an older app is asked to update, through its app when it was on in the last 15 minutes, else through the ADB helper when it knows the TV, else the next time Zapp TV opens; "Approve automatically" skips Approve install for these runs only, and **Run now** does the same at once.

5. **TV settings.** Settings > TVs and updates > TVs > TV settings: Player (Native or Web), audio passthrough, frame-rate match and OK-opens-full-screen for all TVs, with a per-TV override. A TV picks up a change at its next start. Passthrough and frame-rate match from Zapp need TV app 1.5; older apps keep the TV's own settings. TV app 1.5 also takes the subtitle look (size, box) from Zapp and keeps only server address and pairing in its own settings.
6. **ADB helper (optional).** To install updates without touching the TV, run the small helper container from [tools/adb-helper](tools/adb-helper/README.md) on your LAN (bridge network, no ports). Create its token in Settings > TVs and updates > ADB helper, list your TVs in its `tvs.json`, allow adb once per TV, then use **Update via helper** in the TVs tab. A job is queued and installs when the TV is reachable and idle before its deadline (default 24 h); waking a TV is best effort only. Optional **Keep checking TV connections** (same pane, off by default): the helper checks each TV every few minutes with a connect-only adb probe (never while it plays through Zapp, never in quiet hours), keeps its status fresh and starts a waiting job as soon as the TV answers. Zapp cannot see other apps on the TV, so set quiet hours for those times.

APKs signed with a different key cannot update each other: uninstall, reinstall and pair again. Device API details are in [docs/DEVICE_API.md](docs/DEVICE_API.md).

## Security

- **Sign-in** uses Dispatcharr's own login. Zapp never stores the password or Dispatcharr's tokens. Any user who can log in to Dispatcharr can use Zapp.
- **Sessions** use a random token in an HttpOnly, SameSite=Lax cookie (marked Secure over HTTPS). Zapp stores only its SHA-256 hash. Without "Remember me", a session ends with the browser or after 1 day unused. With it, a session lasts 90 days from its last use. Settings > Account lists the signed-in browsers and can sign any of them out. When Zapp's account is a Dispatcharr admin, a user deleted or disabled in Dispatcharr loses their sessions (checked at most every 6 hours per user).
- **Admins and users:** only Dispatcharr admins change shared settings, run Data actions, edit profiles, manage TV devices, back up or restore, and apply reports. Everyone else gets 403.
- **Rate limits:** after 5 wrong sign-ins from one IP or for one username, the wait doubles each time (up to 5 minutes). There is also a global limit of 20 failures. The PIN and pairing have lockouts too.
- **Kid PIN** is hashed with scrypt and enforced on the server.
- **TV devices** use a revocable token. Media URLs can carry it as `?dt=`, because players cannot always set headers, so it can show up in proxy access logs. Treat those logs as sensitive, or turn off query logging for `/api/live/` and `/api/vod/`.
- **External player links** from the TV app are signed and short-lived (5 minutes to start, 8 hours at most) and work for one title and one device. The signing key is created anew at each start, so a restart ends any open links.
- **Headers:** CSP with hashes, `nosniff`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`. No CORS. HSTS is left to your proxy.
- **HTTPS:** use HTTPS (or a VPN) whenever Zapp is reachable from outside your LAN, because the password travels to Zapp on the sign-in request.
- Report security issues privately to the repository owner (GitHub security advisory), not in a public issue.

### LOGIN=off

`LOGIN=off` removes the sign-in. Anyone who can reach Zapp can then use it, and also:

- **Every browser is an admin**: settings, Data actions, profiles, devices, backup or restore, and applying reports.
- **The Settings lock does not apply.**
- **Kid profiles cannot be locked.** Their limits still hold while a kid profile is active, but nothing stops a browser from switching to another profile, so the PIN does not protect anything.
- Anyone can approve a TV pairing.

Use it only on a fully trusted network, behind another auth layer (VPN, proxy auth), or for testing.

### Network

Zapp connects out to Dispatcharr, plus:

- TMDB (`api.themoviedb.org`, `image.tmdb.org`), only with `TMDB_KEY`.
- YouTube (`youtube-nocookie.com` embeds in the browser), only when trailers are turned on.
- SubDL, only after an admin adds a key.
- Trakt, only after an admin connects it.
- Teamarr and ESPN's public scoreboard, only with `TEAMARR_URL` set, and ESPN only while a Live now or scores view is open and Teamarr events exist.
- GitHub (from the TV app, if its update check is turned on; from the server, `api.github.com` and the release download hosts under `github.com` / `githubusercontent.com`, only when an admin turns on Settings > TVs and updates > App updates > Automatic or presses Check now). No login or token is sent.

## Troubleshooting

- **Health:** `GET /api/health` answers 200 while the process runs: `{"ok": true, "name": "zapp", "upstream": "ok"}`. `upstream` is `"down"` while Dispatcharr cannot be reached. The image's `HEALTHCHECK` uses it.
- **"Dispatcharr unreachable" banner:** check that `DISPATCHARR_URL` works from inside the container (`docker exec zapp python -c "import urllib.request;print(urllib.request.urlopen('http://dispatcharr:9191').status)"`).
- **Sign-in always fails or everyone is rate limited together:** the proxy is not in `TRUSTED_PROXIES`.
- **Pairing link or QR shows the wrong address:** set `ZAPP_PUBLIC_URL`.
- **"Limit" message on a new channel:** `LIVE_MAX_STREAMS` channels are already playing. Close one, or raise the cap if your provider allows more.
- **Live stutters or keeps buffering:** set Settings > Player > Live latency to Safe (applies on the next channel start), and check that `/data/tmp` is a tmpfs with enough room.
- **Streams take long to free:** set Dispatcharr's channel shutdown delay low (1 s). Zapp frees a movie after 60 s without requests.
- **No posters or cast:** set `TMDB_KEY`. TMDB details fill in slowly in the background after the first index build.
- **Movies or series missing:** the index syncs from Dispatcharr at start and then daily. Settings > Data > Rebuild index runs it now.
- **Forgot the PIN:** start once with `ZAPP_PIN_RESET=1`, then remove it.
- **Transcodes are slow:** pass a GPU (see [GPU](#gpu)), or lower `VOD_MAXRATE`.
- **TV app says "server unreachable":** check the URL in TV app settings, and that the TV can resolve the hostname and trusts its certificate.
- Logs: `docker logs zapp`.

## Keyboard shortcuts

Press `?` anywhere for the full list. Keys do nothing while you type in a text box.

| Where | Keys |
|---|---|
| Live player | `Space`/`K` play/pause, `M` mute, `F` full screen, `A` picture shape, `Up`/`Down` volume, `1`-`4` pick a tile, `0`-`9` channel number, `S` spotlight, `P` picture in picture, `Backspace` last channel, `Esc` close the mini player |
| Movie / episode player | `Space`/`K`, `Left`/`J` and `Right`/`L` skip, `M`, `F`, `A`, `Shift+N` next episode, `P` picture in picture, `Shift+P` source picker, `Esc` back to the mini player |
| Guide | `/` search, `Down`/`Enter` into the guide, arrows move, `Enter` play, `R` reminder, `Esc` clear search |
| Anywhere | `?` help, `Esc` close |

## Development

```sh
cd backend && python -m zapp.main                 # backend on :8080
cd frontend && npm install && npm run dev         # Vite dev server, proxies /api
git archive HEAD | docker build -t zapp -         # image from committed files
cd frontend && npm ci && npm test                 # frontend unit tests (Node 22+)
docker run --rm -v "$PWD":/r:ro -w /r/backend/tests \
  -e PYTHONPATH=/r/backend:/r/backend/tests zapp python -m unittest   # backend tests, in the built image
```

- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): architecture, modules, performance rules
- [docs/DEVICE_API.md](docs/DEVICE_API.md): TV pairing and the device API
- [docs/MIGRATIONS.md](docs/MIGRATIONS.md): database schema versions
- [docs/I18N.md](docs/I18N.md): translations
- [CHANGELOG.md](CHANGELOG.md): release history

## Licence

MIT, see [LICENSE](LICENSE). Third-party components and their licences are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

This product uses the TMDB API but is not endorsed or certified by TMDB. Zapp is not affiliated with Dispatcharr, Teamarr, Trakt, SubDL or ESPN.
