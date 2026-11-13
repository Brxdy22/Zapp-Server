# Zapp

Browser IPTV player for a self-hosted [Dispatcharr](https://github.com/Dispatcharr/Dispatcharr) server. One small container: Python backend (Starlette), Svelte frontend, SQLite, ffmpeg on demand.

## Status

0.4. Live TV with multiview, Movies and Series (VOD), a Dashboard (Catalog and Server tabs), My Zapp, watch later and liked titles, two-way favourites sync with AerioTV, and a Settings tab.

**New in 0.4**
- **Dashboard:** the start page, with two tabs. **Catalog** is a streaming-style home: a rotating Spotlight billboard (in-progress titles first, then popular), Netflix-style poster rows, per-streaming-service sub tabs (billboard plus Latest and Popular rows, each with a View all grid of every title on that service), a search box for channels, movies and series, and posters that lift on hover or keyboard focus (Apple TV style, with a soft tilt). **Server** shows live status (Zapp and other Dispatcharr clients), provider connections, CPU, RAM, GPU, disk, index and TMDB fill progress, usage stats and charts. Both tabs are made of boxes you can drag, resize, add, remove, lock and save.
- **My Zapp:** Continue watching, Watch later, Liked titles and Favourite channels in one place, each with a View all page.
- **Resume:** movies and episodes remember where you stopped; Resume or Play from start.
- **Watch later and Liked:** add from a title page or the hover preview.
- **AerioTV sync:** favourite channels sync both ways with AerioTV through Dispatcharr App Data (per Dispatcharr user). AerioTV watch progress is read only: it fills Continue watching and played marks. With profiles, AerioTV sync uses the Default profile only.
- **Settings tab:** player (max multiview tiles, live latency preset, skip step, auto next), layout (guide wide mode, reset dashboard and floating player) and data (reindex, TMDB refill, clear poster cache, clear history). Stored on the server.

**Working**
- **Live tab:** TV guide grid (12 h window, 12-hour clock, now line) with channel groups, search, and a details panel for the selected program.
- **Favourites:** star channels; a Favourites group shows first. Stored locally in SQLite.
- **Multiview:** 1, 2 or 4 players at once. One tile has sound, the rest are muted.
- **Player:** keeps playing while you move between tabs, pops out to a draggable, resizable floating player, and remembers volume, mute, size and position.
- **Exit and seek:** an Exit button closes the player and gives the guide the full tab. The floating player shows a seek bar on hover (about 2 minutes of rewind, skip back/forward, LIVE button).
- **Guide:** follows the now line, resizable channel column (collapses to logo and number), hover shows the full channel name.
- **Layout:** resizable preview area, double-click a channel to enlarge, wide mode, keyboard navigation, light and dark themes, phone layout.
- **Streaming:** one Dispatcharr connection per channel, shared by every tile and viewer of that channel. Video is copied as is; audio is converted to AAC because browsers cannot play AC3. A dropped upstream is reconnected without restarting the player.

- **Movies (rough):** poster grid with a row of Dispatcharr VOD categories on top (All first, counts, horizontally scrollable; whatever categories Dispatcharr has, for example ones a sorting plugin creates), search, sort (name, year, rating, recently added, popular) and filters (year range, minimum rating, genres with match all/any, has TMDB data). Sort, filter and paging run on a local movie index in SQLite, so the grid stays fast with tens of thousands of titles; filters are kept in the address (`#/movies?...`) so Back and reload keep them. On phones the filters fold behind a Filters button. Clicking a poster opens a title page (backdrop, poster, year, runtime, rating, its categories as links, genres, tagline, plot, cast with photos); a cast member opens their page (photo, bio, and their movies that are in your catalogue). Details come from TMDB when `TMDB_KEY` is set, else from Dispatcharr. Play opens the full player; **Collapse** shrinks it to a floating mini player (drag, resize, seek on hover, Exit) that keeps playing while you browse. The player picks direct play (MP4 with H.264 + AAC), remux (video copied, audio to AAC, HLS) or transcode (H.264 via NVENC or libx264) from a probe of the file; a debug chip shows the mode and codecs and lets you force one. Seek bar and skip back/forward. One provider connection per movie, one movie at a time; freed on exit or after 60 s idle.
- **Series (rough):** same grid as Movies (categories row, search, sort, filters, `#/series?...`), built on a local series index. A series page shows backdrop, poster, years, seasons, rating, genres, plot, cast (clickable), its categories, and a season picker with the episode list (number, name, runtime, air date, still and plot from TMDB when available, else Dispatcharr's). Play starts the first episode, or the one after the last you finished on that browser; any episode plays on click. Episodes use the same player (direct / remux / transcode, mini player, one connection) with a **Next** button and an "auto next" option that starts the next episode after a short countdown (`Shift`+`N` in the full player). Cast pages list the person's series in your catalogue under their movies.

**Not yet:** watch later sync with other apps, accent-insensitive title search, non-H.264 live video.

## Good to know

- **Provider connections:** each different channel you watch uses one connection from your IPTV provider. Four different channels in multiview use four.
- **Delay behind live:** the player sits about 12 seconds behind live on purpose. Dispatcharr sends the stream in bursts, and a smaller cushion causes buffering.
- **Idle streams:** when you switch or close a channel, its provider connection is freed within a few seconds (Zapp asks Dispatcharr to drop its client at once). Set Dispatcharr's channel shutdown delay low (1 s) for the fastest release. A paused tab frees it after about 20 seconds.
- **Network:** Zapp talks to Dispatcharr, and to TMDB (`api.themoviedb.org`, `image.tmdb.org`) only when `TMDB_KEY` is set. Run it next to Dispatcharr (same Docker network or network mode) and set `DISPATCHARR_URL` to an address Zapp can reach. Zapp only logs in and, when you leave a channel, asks Dispatcharr to drop its own client (this needs an admin login; without it release takes a few seconds longer).
- **PIN lock (optional, off by default):** Settings > Security. 4-12 digits, stored only as a salted scrypt hash. Each browser enters it once and stays in for 30 days (HttpOnly cookie). Changing or turning off needs the current PIN and logs out other browsers. After 5 wrong tries the wait doubles each time (up to 5 min). Behind a reverse proxy every browser can look like the proxy's IP, so a lockout then hits everyone for a while. Forgot the PIN: stop Zapp and run `sqlite3 zapp.db "DELETE FROM meta WHERE key='auth.pin'"` in the data folder. It is a simple lock, not a replacement for HTTPS or a VPN when Zapp is open to the internet.

## Config

All config comes from environment variables.

| Variable | Purpose | Default |
|---|---|---|
| `DISPATCHARR_URL` | Base URL of your Dispatcharr server | none |
| `DISPATCHARR_USER` | Dispatcharr username | none |
| `DISPATCHARR_PASS` | Dispatcharr password | none |
| `DATA_DIR` | Where the SQLite database lives | `./data` (`/data` in Docker) |
| `PORT` | HTTP port | `8080` |
| `LIVE_TMP` | Folder for live HLS segments | `DATA_DIR/tmp/live` |
| `LIVE_AUDIO_COPY` | `1` = copy AAC audio as is instead of re-encoding (some streams then fail to play) | `0` |
| `VOD_TMP` | Folder for movie HLS segments (remux/transcode) | `DATA_DIR/tmp/vod` |
| `VOD_GPU` | `off` = never try NVENC for movie transcodes (`auto` uses it when the GPU works, else libx264) | `auto` |
| `VOD_MAXRATE` | Max video bitrate of movie transcodes | `8M` |
| `VOD_DEBUG` | `1` = log every upstream open of a movie | `0` |
| `AERIO_SYNC` | AerioTV favourites sync: `on` (two-way), `read` (pull only, never writes) or `off` | `on` |
| `TMDB_KEY` | Optional TMDB API key (v3 key or v4 read access token) for movie, series and cast pages. Without it those pages show Dispatcharr data only | none |

**TMDB (optional):** get a free key at themoviedb.org (Settings, API) and pass it in. Keep it out of the compose file itself, for example in an env file:

```yaml
    env_file: ./zapp.env   # contains TMDB_KEY=your-key
```

Answers are cached in SQLite for 30 days and images (backdrops, cast photos) are resized to WebP and cached under `DATA_DIR/tmdb`.

**Movie index:** Zapp copies the movie list from Dispatcharr into SQLite in the background (at start, then daily; Dispatcharr's own database only, no provider traffic). Dispatcharr's movie list carries no category, so the build pages it once per movie category (empty ones are near-instant) and stores each movie's categories (a movie can be in several, one per provider). The category row shows enabled categories that have movies, in Dispatcharr's order (by name) with Uncategorized last. Until the first build ends, the grid falls back to Dispatcharr search with year order. With `TMDB_KEY` set, a slow background job then fetches genres and popularity once for every movie with a `tmdb_id` (about 15 requests per second, 4 while a movie plays, pauses on TMDB rate limits, resumes after a restart; new titles are filled after the next daily build). The grid shows a small "TMDB data filling x%" note meanwhile. Until a movie is filled it keeps Dispatcharr's genres and rating and sorts last under Popular. Cast pages use the same index to match TMDB credits to your catalogue.

**Series index:** built the same way from Dispatcharr's series list and series categories (one minute after start, then daily), with its own TMDB fill (`/tv/<id>`; the shared limit stays 15 requests per second for both). Popular for series ranks by the last air year, so running shows count as recent. Episodes are read when you open a series: Dispatcharr's series info for the best provider (its own database when it fetched the episodes before; a series it never opened is fetched from the provider once, like in Dispatcharr's UI). TMDB show and season data is cached for 7 days.

**Segments in RAM (recommended):** live segments are rewritten every 2 seconds. Keep them off your disk with a tmpfs on the default segment folder:

```yaml
    tmpfs:
      - /data/tmp:size=512m,uid=1000
```

Zapp has no login of its own. Put it behind your own reverse proxy or keep it on a trusted network.

## Keys

`Space` or `K` play/pause, `M` mute, `F` fullscreen, `Up`/`Down` volume, `1`-`4` pick a multiview tile, `Esc` close the mini player, `/` search. Movie player: `Space`/`K`, `J`/`L` or arrows skip, `F`, `M`, `Esc` collapse to the mini player. Focus the mini player's title bar and use arrows to move it (`Shift` + arrows to resize).

## Run

```sh
cp docker-compose.example.yml docker-compose.yml   # fill in your values
docker compose up -d
```

The example compose file uses the prebuilt image `brxdy22/zapp` (tags `latest`, `0.4`, `0.3`, `0.2`, `0.1.1` and `0.1`). To build from source, use `build: .` and run `docker compose up -d --build`.

Dev: `cd backend && python -m zapp.main` and `cd frontend && npm install && npm run dev` (Vite proxies `/api` to the backend).

## License

MIT. See `LICENSE`.
