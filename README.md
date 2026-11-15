# Zapp

Browser IPTV player for a self-hosted [Dispatcharr](https://github.com/Dispatcharr/Dispatcharr) server. One small container: Python backend (Starlette), Svelte 5 frontend, SQLite, ffmpeg on demand.

Version 0.5. Author: Brxdy22. MIT licence.

## Features

**Live TV**
- TV guide grid (12 h window, now line), channel groups, search, details panel.
- Player that keeps playing across tabs, with a draggable, resizable mini player and about 2 minutes of rewind.
- Multi view: 1, 2 or 4 tiles at once. One tile has sound.
- Spotlight: in multi view, make one tile larger (tile button or `S`, again to clear). Sound stays on the active tile.
- Favourite channels (two-way sync with AerioTV through Dispatcharr App Data).

**Movies and Series**
- Poster grids built on a local SQLite index, fast with tens of thousands of titles.
- Sort pill plus a **Refine** menu: sort, minimum rating, watch status (unwatched, in progress, watched), year, genres, categories. Kept in the address, so Back and reload keep them.
- Title pages with backdrop, plot, cast and person pages (TMDB data when a key is set).
- "More like this" row on every movie and series page: similar titles ranked on the server from TMDB keywords, collection, cast, plot words, genres, year and rating (theme search index), one row per film across providers, loaded in the background so the page opens at once.
- Direct play, remux or transcode, picked per file. Resume, Next episode, auto next.

**Dashboard**
- **Catalog** tab, like a streaming home: hero billboard, Continue watching, Top 10 movies and series, genre tiles, poster rows, per-service tabs.
- **Server** tab: live status, provider connections, CPU, RAM, GPU, disk, index fill, usage charts.
- Both tabs are boxes you can drag, resize, add, remove and save.

**Search**
- One box for channels, movies, series and people.
- Theme search: matches what a title is about, not only its name. SQLite FTS5 index over keywords, cast, directors, collections and plot, with a synonym map (for example "christmas" also finds "xmas" and "holiday"), a typo pass, and a "why" chip that says why a title matched.

**My Zapp**
- Continue watching, Watch later, Liked titles and Favourite channels, each with a View all page.

### New in 0.5

- **Subtitles:** VOD text tracks as WebVTT, live captions the stream carries. Default language in Settings.
- **Audio tracks:** pick the audio track on live channels and on movies and episodes.
- **Source picker:** a title on several providers can play from any of them. Default follows Settings > Providers order, then the best match. A source that fails is skipped and the next one plays.
- **Picture in picture** (`P`).
- **Recent channels** row, and `Backspace` jumps back to the last channel.
- **Profiles:** a "Who's watching?" picker. Each profile has its own favourites, watch later, liked, resume points, history and dashboard layouts. Catalog, settings and the PIN lock are shared.
- **Accent colour** picker.
- **Install as an app** (PWA) on desktop or phone.
- **Media keys:** OS media keys and the lock screen control playback (Media Session API).
- **EPG reminders:** set one from the guide (`R`). You get a browser notification when the programme starts, while a Zapp tab or the installed app is open.
- **Translations:** English base, drop-in locale files. See [docs/I18N.md](docs/I18N.md).
- **Backup / restore:** Settings > Data exports your data (favourites, watch later, liked, resume points, layouts, settings) as JSON and imports it again (merge or replace). No PIN, secrets or device tokens in the file.
- **Device pairing** for TV apps: a code or QR on the TV, approve in Zapp. See [docs/DEVICE_API.md](docs/DEVICE_API.md).
- **Database migrations** with a schema version. See [docs/MIGRATIONS.md](docs/MIGRATIONS.md).
- **Outage banner:** a small banner says when the Zapp server or Dispatcharr cannot be reached, and clears by itself once it is back. It costs no requests while all is well.
- **Clearer playback errors:** a movie or episode that fails shows a plain message and a Retry button that resumes at the same spot.
- **Empty states** for lists, rows, search and the guide (no matches, no favourites yet).
- **Reduced motion:** animations calm down when the OS asks for less motion.
- **Security headers** and a strict Content Security Policy.
- **Docker HEALTHCHECK** on `/api/health`.

## Quick start

```sh
cp docker-compose.example.yml docker-compose.yml   # fill in your values
docker compose up -d
```

Open `http://192.168.1.10:8080` (your host's address). The example uses the prebuilt image `brxdy22/zapp`. To build from source, use `build: .` and `docker compose up -d --build`.

Run Zapp next to Dispatcharr (same Docker network or network mode) and set `DISPATCHARR_URL` to an address Zapp can reach, for example `http://dispatcharr:9191`.

## Configuration

All config comes from environment variables.

| Variable | Purpose | Default |
|---|---|---|
| `DISPATCHARR_URL` | Base URL of your Dispatcharr server | none |
| `DISPATCHARR_USER` | Dispatcharr username (admin lets Zapp free streams at once) | none |
| `DISPATCHARR_PASS` | Dispatcharr password | none |
| `DATA_DIR` | Folder for the SQLite database and caches | `./data` (`/data` in Docker) |
| `PORT` | HTTP port | `8080` |
| `DIST_DIR` | Built frontend folder | `frontend/dist` (`/app/dist` in Docker) |
| `LIVE_TMP` | Folder for live HLS segments | `DATA_DIR/tmp/live` |
| `VOD_TMP` | Folder for movie and episode HLS segments | `DATA_DIR/tmp/vod` |
| `LIVE_AUDIO_COPY` | `1` = copy live audio as is instead of converting to AAC | `0` |
| `VOD_GPU` | `off` = never try NVENC for transcodes; `auto` uses it when the GPU works | `auto` |
| `VOD_MAXRATE` | Max video bitrate of transcodes | `8M` |
| `VOD_DEBUG` | `1` = log every upstream open of a movie | `0` |
| `AERIO_SYNC` | AerioTV favourites sync: `on` (two-way), `read` (pull only) or `off` | `on` |
| `TMDB_KEY` | Optional TMDB API key (v3 key or v4 read token) for title pages, genres, popularity and theme search | none |
| `ZAPP_PUBLIC_URL` | Public base URL used in pairing links and QR codes, e.g. `https://zapp.example.com` | from the request |
| `TRUSTED_PROXIES` | Comma list of IPs / CIDRs (or `*`) allowed to set `X-Forwarded-For`, `-Proto` and `-Host` | `127.0.0.1,::1` |

Keep secrets such as `TMDB_KEY` and the password in an env file, not in the compose file:

```yaml
    env_file: ./zapp.env
```

**Segments in RAM (recommended):** live segments are rewritten every 2 seconds. Keep them off your disk:

```yaml
    tmpfs:
      - /data/tmp:size=512m,uid=1000
```

**GPU transcode:** movie transcodes use NVENC (`h264_nvenc`) when an NVIDIA GPU is passed to the container and works, else libx264. See the commented `deploy:` block in `docker-compose.example.yml`.

## Reverse proxy

Zapp works behind Traefik, nginx or any other HTTP proxy. Point the proxy at port 8080.

Set `TRUSTED_PROXIES` to the proxy's IP or its Docker subnet, for example `172.18.0.0/16`. Only these peers may set the forwarded headers. If the proxy runs in another container and is not trusted, Zapp sees the proxy as the client: client IPs, secure cookies and pairing URLs then use the direct connection. `*` trusts every peer; use it only when nothing else can reach Zapp.

nginx example:

```nginx
location / {
    proxy_pass http://192.168.1.10:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
}
```

Set `ZAPP_PUBLIC_URL` if the proxy does not pass `X-Forwarded-Host` and pairing links show the wrong address.

## Health check

`GET /api/health` always answers 200 while the process runs:

```json
{"ok": true, "name": "zapp", "upstream": "ok"}
```

`upstream` is `"down"` while Dispatcharr is unreachable. The Docker image has a `HEALTHCHECK` on this endpoint.

## Security

- **PIN lock (optional, off by default):** Settings > Security. 4-12 digits, stored as a salted scrypt hash. Each browser unlocks once for 30 days (HttpOnly cookie). After 5 wrong tries the wait doubles (up to 5 min). One PIN covers all profiles. Forgot it: stop Zapp and run `sqlite3 zapp.db "DELETE FROM meta WHERE key='auth.pin'"` in the data folder.
- Security headers on every response, and a Content Security Policy on the page.
- The PIN is a simple lock. Use HTTPS or a VPN if Zapp is open to the internet.

## Good to know

- **Provider connections:** each different channel uses one provider connection. Four channels in multi view use four. One movie or episode uses one, freed on exit or after 60 s idle.
- **Delay behind live:** the player sits about 12 seconds behind live on purpose, to avoid buffering.
- **Freeing streams:** set Dispatcharr's channel shutdown delay low (1 s) for the fastest release.
- **Network:** Zapp talks to Dispatcharr, and to TMDB only when `TMDB_KEY` is set.
- **Indexes:** movies and series are copied from Dispatcharr into SQLite at start, then daily. TMDB details fill slowly in the background.

## Keyboard shortcuts

Press `?` anywhere for the full list. Keys do nothing while you type in a search box.

| Where | Keys |
|---|---|
| Live player | `Space`/`K` play/pause, `M` mute, `F` fullscreen, `Up`/`Down` volume, `1`-`4` pick a tile, `P` picture in picture, `Backspace` last channel, `Esc` close the mini player |
| Movie / episode player | `Space`/`K`, `Left`/`J` and `Right`/`L` skip, `M`, `F`, `Shift+N` next episode, `P` picture in picture, `Shift+P` source picker, `Esc` back to the mini player |
| Guide | `/` search, `Down`/`Enter` into the guide, arrows move, `Enter` play, `R` reminder, `Esc` clear search |
| Anywhere | `?` help, `Esc` close |

## Development

```sh
cd backend && python -m zapp.main                 # backend on :8080
cd frontend && npm install && npm run dev         # Vite dev server, proxies /api
cd frontend && node --test src/                   # frontend unit tests
cd backend && python -m pytest tests              # backend tests
docker build -t zapp .                            # full image
```

Architecture and performance rules: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Docs

- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): architecture, modules, performance rules
- [docs/I18N.md](docs/I18N.md): translations
- [docs/MIGRATIONS.md](docs/MIGRATIONS.md): database schema versions
- [docs/DEVICE_API.md](docs/DEVICE_API.md): TV pairing and device API

## License

MIT. See `LICENSE`.
