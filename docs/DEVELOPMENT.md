# Development

## Run locally

```sh
# backend (needs ffmpeg on PATH and the env vars from the README)
cd backend && pip install -r requirements.txt && python -m zapp.main

# frontend dev server (Vite, proxies /api to the backend)
cd frontend && npm install && npm run dev
```

Tests:

```sh
# frontend: Node 22+ (the glob in the test script needs it), from frontend/
cd frontend && npm ci && npm test
# bundle budgets (after a build): entry chunk <= 70 KB gz / 190 KB raw, no hls.js in the
# entry graph, TV first load (entry + tvnav + TvHome + CatSearch) <= 330 KB raw
npm run build && npm run size

# backend: stdlib unittest inside the built image (has ffmpeg and the deps).
# Mount the whole repo: some tests read frontend files.
git archive HEAD | docker build -t zapp -
docker run --rm -v "$PWD":/r:ro -w /r/backend/tests \
  -e PYTHONPATH=/r/backend:/r/backend/tests zapp python -m unittest
```

Image: `docker build -t zapp .` (two stages: Node builds the frontend, Python slim runs it with ffmpeg).

## Layout

```
backend/zapp/     Starlette app (Python 3.12, stdlib sqlite3, uvicorn)
backend/tests/    backend tests
frontend/src/     Svelte 5 app (runes), hls.js
frontend/public/  manifest, icons
docs/             these notes
```

## Backend modules

| Module | Job |
|---|---|
| `main.py` | ASGI app: routes, static files with SPA fallback, middleware |
| `edge.py` | Outer edge: forwarded headers from `TRUSTED_PROXIES`, security headers, CSP for `index.html` |
| `config.py` | Config from env vars |
| `db.py` | SQLite connection and migrations (see [MIGRATIONS.md](MIGRATIONS.md)) |
| `dispatcharr.py` | Dispatcharr API client, upstream down tracking |
| `channels.py`, `guide.py`, `logos.py` | Channel list, EPG window, shrunk logos (cached) |
| `live.py` | Live jobs: one upstream per channel, ffmpeg to HLS, shared by every viewer |
| `vod.py` | Movies and episodes: probe, direct play / remux / transcode (NVENC or libx264) |
| `sources.py` | Provider picker for movies and episodes |
| `catalog.py` | Local movie and series indexes for the grids |
| `themes.py`, `search.py` | FTS5 theme index and the search box |
| `tmdb.py`, `shows.py` | Title, person and series pages with TMDB data |
| `skipmarks.py`, `skipdb.py` | Skip intro / recap / credits: file chapters, IntroDB daily open-data file (own `skipdb.db`, sha256-checked swap, TMDB -> IMDb ids cached), learned length + skipJump prefs |
| `playback.py`, `shelves.py`, `stats.py` | Dashboard Catalog and Server tabs; resume rows, played marks, Continue watching (hide: meta `cw.hidden` per profile; mark watched / unwatched: resume row at the end / at 0) |
| `profiles.py` | Profiles and the active profile per request |
| `kids.py` | Kid profiles, optional household PIN (scrypt hash, backoff; guards leaving a kid profile, clearable while kids exist), Settings lock (needs a PIN), kid refusals, profile switch |
| `certs.py` | US age ratings (`vod_cert`, DB v7): seed from cache, free notes from title/fill calls, budgeted backfill, allowed id sets |
| `kidvod.py` | Kid VOD cap on every non-grid VOD answer: title id checks (403) and card filtering of JSON bodies |
| `settings.py` | Server-side settings, shared by every browser |
| `state.py` | Export / import (Settings > Data) |
| `auth.py` | Web login with the Dispatcharr account: sessions (hashed, sliding expiry), rate limits, `/api/auth/*`, admin-only paths (`admin_only`, mirrored by `frontend/src/access.js`) |
| `devices.py` | TV pairing and device tokens (see [DEVICE_API.md](DEVICE_API.md)) |
| `sync.py` | Dispatcharr favourites sync through Dispatcharr App Data (shared with AerioTV) |
| `dwatch.py` | Dispatcharr change watch: one server loop, three small GETs per check (channel summary, EPG sources, App Data hash); a change runs only the matching heavy refresh (channels + guide, guide, favourites merge). Mode in meta `dwatch.mode`: auto (5 s) / 1 / 5 / 15 / 60 min / off (`PUT /api/sync/mode`, admins and paired TVs). No calls while nobody used `/api/` for 10 min; errors back off to 5 min. Status under `dw` in `/api/sync` |
| `body.py` | JSON bodies gzipped once and served with an ETag |

## Frontend

- Svelte 5 with runes. State lives in `*.svelte.js` modules; pure helpers in plain `*.js` files with
  `*.test.js` next to them.
- Lazy chunks: Movies, Title, Person, My Zapp, Dashboard, Settings, Devices, Keys help, the VOD player,
  the lock screen and the profile picker load with `import()` on first use. Smaller extras (live text
  tracks, reminders runner, other languages) load the same way.
- Sync indicator (`SyncDot.svelte`, foot of the nav): "Synced" + how long ago Zapp last matched Dispatcharr; a click
  syncs now. `data.svelte.js` polls the in-memory `GET /api/sync` while visible (auto: 5 s, fixed interval: 60 s,
  off: never); a new `dw.rev` refetches the channel list (ETag) and bumps `D.gen` (the guide reloads).
- `stale.js`: after a deploy an open tab reloads once if a lazy chunk is gone.
- `outage.svelte.js`: watches `fetch()` results only. A network error or 502/503/504 from `/api/` runs one
  `/api/health` check; the banner (inline in `App.svelte`, so it works while the server is down) shows only
  when that confirms it, then health is polled every 10 s until it clears.
- `motion.js`: `smooth()` gives `'auto'` under prefers-reduced-motion for script scrolls; a global CSS rule
  in `App.svelte` turns off animations and transitions.
- PWA: `vite.config.js` emits `dist/sw.js` at build time; the rules live in `src/sw-rules.js` (tested).
- Strings go through `t()` (see [I18N.md](I18N.md)).

## TV mode (Android TV app)

- `index.html` sets `html.tv` before paint when the UA carries `ZappTV/<ver>` (the Android TV app), or for
  desktop testing with `?tv=1` or `localStorage zapp.tv=1`. Only then `main.js` loads the TV chunk
  (`tvnav.js` + `tv.css`) before the first mount. A desktop never downloads it; `tvnav-core.test.js` checks no
  module imports it statically.
- `tvnav.js`: D-pad spatial nav. One window `keydown` listener kept last in the list; it yields to any handler
  that called `preventDefault` (rows, Guide, menus, players keep their keys). One rect batch per key, instant
  `scrollIntoView`, max one move per frame. Left at the page edge reaches the rail, Right from the rail goes back
  to the last spot. Focus is remembered per history entry and put back on Back; a new page focuses its first
  item; focus that drops to `<body>` is taken back. Elements with `data-nav` join the nav (OK = click).
  Pure picker and rules: `tvnav-core.js`.
- Back key: the app calls `window.zappTV.back()` and gets `true` when the web used it (a synthetic Escape that
  some handler `preventDefault`ed: menu, dialog, mini player, search; or on a rail page, focus moved to the rail).
  `false`: the app goes back in its history or exits. Escape handlers must `preventDefault` when they act.
- Scale: one CSS `zoom` on `<body>` from `--tvzoom`. Default: width / 1280 (0.5-2), so the app lays out like a
  1280 px desktop (a 960 px TV WebView gets 0.75). Override per TV: Settings > Layout > TV scale, or
  `localStorage zapp.tvzoom` (0.5-3). Under zoom, `getBoundingClientRect` / `clientX` / `innerWidth` are screen
  px but style px are screen px / zoom: JS that places fixed boxes uses `zoom()` / `unzoom()` from `tv.js`.
  Old zoom model (Chrome < 128, eg Fire TV WebView 118): rects come back in style px already; `tv.js`
  detects it (`oldZoom()`, `rectScale()`, `rz()`) and `unzoom()` / `tvnav.js` follow.
- Text fields get `inputmode="none"` for 250 ms when focus lands (a newer WebView may open the keyboard on a
  D-pad focus), then it is dropped: the WebView handles OK (DPAD_CENTER) on a text field itself and opens the
  keyboard; that OK never reaches the page (Fire TV WebView 118), and with `inputmode="none"` still on it did
  nothing. The keyboard's action key (Fire TV "Next") sends Enter: Guide search goes to the grid, the Catalog
  search box to its first result row (rows take real focus on TV, Back closes the panel), a Movies / Series
  search box moves down. A new page prefers `[data-nav-first]`, then the first non-text item.
- Sub tab rows (Dashboard tabs and services, categories, seasons, search rows) clip: the TV ring goes inside.
- Any other ring a clip would cut: `tvnav.js` `fit()` checks on each focus (after the scroll) whether the ring
  (outline, or a `.lift` tile's 3 px box-shadow) reaches past an `overflow` ancestor; then `.tvin` puts it inside
  (`tv.css`; a tile gets a border layer over its art). Focusables carry `scroll-margin` so page scroll boxes stop
  short of the edge. No tile lift on TV. Movies / Series grid (`.vod`) has 5 px side room.
- Left from the page: only a target in the same row (strict), else the rail's current item. Arrows leave a text
  field at once unless its keyboard was opened (a remote has no caret to move).
- A restore after a route change (Back) holds off the focus watchdog, so the remembered spot wins.
- Continue watching on Movies / Series (`ContCards.svelte`): Down from the header's last row and Up from the
  grid's first row land on it. Its cards and the Dashboard's (`WideRow` `more`) have a "more" button: on TV
  `tabindex=-1`, reached with Right from its card (row key handlers), so Up / Down never stop on it.
  `ActMenu.svelte` (lazy, one at a time, `watch.svelte.js` `AM`) is its menu; Esc / Back / Left / Right close it.
- Live (TV): the guide grid lets Left (channel column) and Up (first row) go to the global nav; Right from the
  channel lands on the programme on now; Left walks back to it, then the channel, then the rail. Group chips are
  a dropdown (`GroupPick.svelte`). Zaps replace the history entry; `#/live/<ch>` counts as a rail page for Back.
- Player (TV): no pop-out. The Live dock sits top right; on Movies, Series, My Zapp, Settings the player (live
  or movie mini) sits in a fixed side spot top right and `main.tvside` keeps a right gutter for it. The
  Dashboard stops playback. OK on the live tile brings up the control bar
  (`TvBar.svelte`, a `data-nav-trap`): live rewind (jump back / forward by the skip step, LIVE; `SeekBar.svelte`
  with `tv`), play, channel down/up (Live page), mute, tracks, stop, full screen. Full screen = the player box
  covers the screen by CSS (`P.full`, not the Fullscreen API): Up/Down and CH+/- zap (`zap.step`), OK / Left /
  Right bring up the bar. Back hides the bar, then leaves full screen; focus goes back where it came from.
  Movie full page: OK / Up / Down bring up the controls, Left / Right skip, Back hides them, then mini player.
  Guide on TV: OK on the playing (or just picked) channel = full screen; no resize bar, no wide mode, the dock
  has a fixed size. Back on the docked tile goes to the grid. Leaving Live keeps the guide spot (group,
  selection, scroll) in memory for the app session and puts it back on return.
- Video on Fire TV: hardware video plays on a surface under the page and shows through a hole the WebView
  punches. Keep player boxes square on TV (no `border-radius` + `overflow: hidden` around a `<video>`) and
  never give the APK WebView a hardware layer, or the picture is black with audio.
- WebView 118 ignores `checkVisibility({ visibilityProperty })`: `tvnav.js` also reads `visibility` itself so a
  hidden control bar is never a D-pad target.
- OK presses (`tvnav-core.js` `okKeys`, capture phase): a held OK arrives as more keydowns before the keyup, often with
  `repeat` false (Sony WebView 157), so one OK = one action: keydowns after the first are swallowed until the keyup.
  `[data-hold]` elements (Continue watching cards) own their press: a long press (450 ms, or the first repeat) sends a
  `tvhold` event (menu: Resume, Open details, Remove from Continue watching, Mark as watched), a short one clicks on keyup.
  Test with `adb shell input keyevent --longpress 23`.
- Action menus everywhere (0.6-dev10): every title / channel link (`#/vod/movie|series/<id>`, `#/live/<id>`,
  `tvnav-core.js` `HOLD_HREF`) is a hold target without any per-card code. One delegated handler in `App.svelte`
  (`tvhold` on TV, `contextmenu` on desktop; Shift + right-click keeps the browser menu) lazy-loads `titleacts.js`:
  Open details, Play / Resume, watched marks, Remove from Continue watching (only when in the server list), Watch
  later, Like; channels: Play, favourite. Links with their own menu (Continue watching) open theirs first.
  `[data-hold="ok"]` (Guide grid, the TV live tile) get a `tvok` event on a short press instead of a click and run
  their own OK. Guide: hold OK / right-click on a channel or programme = Watch full screen, Play, favourite, Remind
  me (future programme); the menu sits at the cell, focus goes back to the grid (`openActs(anchor, items, back)`).
  Live tile: full screen, favourite, Stop. CatSearch keeps its panel open while a row's menu is up.
- Dashboard on TV (0.6-dev11): layouts are always shown locked (`boxes.svelte.js`, no LayoutBar, no box edit
  buttons; the stored lock and the server copy stay as they are). Billboard: Left/Right walk the slide's buttons and
  past the first / last one change the slide (Left on the first slide's first button goes to the rail), Up/Down
  leave, the pager row is no D-pad stop. Shelf rows: Right on the last loaded tile waits for the next page, then
  moves on (`tvEnd`, bound on TV rows only). Components that move focus themselves call `zappTV.focus(el)`.
- Movies / Series / Title on TV (0.6-dev12): grid Down on the last loaded row waits for the next page; series
  cards show watched marks (finished episodes vs episode count, `seriesMarks` / `seriesMark` in vodfilter.js,
  same rule as the `ws` filter). Title: Down from the buttons goes to the picked season tab, Up from the first
  episode back to it, focus into the hero scrolls to the top. A disabled `[data-nav-first]` is waited for.
  VodMenu keeps every arrow on TV (no page scroll that would close it).
- Settings on TV (0.6-dev13): `[data-nav-lines]` on the page makes Up/Down go line by line, nearest sideways
  (`pickLine`, tvnav-core.js). Accent swatches and the profile picker tiles: Left/Right only, Up/Down leave.
  Provider order: OK on a grip = move mode (Up/Down move, OK / Back done), the D-pad passing by never
  reorders. Profile editor: opens on its name field, Back cancels, focus goes back to Edit / Add profile.
  Backup / restore is hidden (no file picker, no downloads in the WebView). Focus whose element got disabled
  or removed goes to the nearest one on screen (`back2`), not the page top.
- TV players (0.6-dev14): Back in live full screen leaves at once while only the banner shows (focus on the
  stage); with focus on the bar it hides the bar first. Focus coming back onto the live bar / VOD controls (a
  track menu closed) restarts their hide timer; VOD controls do not hide while a menu is open.
- Multiview on TV (0.6-dev15..19, AerioTV style; the web dock is unchanged): no layout buttons, the layout
  follows how many tiles have a channel (`mvnav.js`, tested: 2 side by side, 3 = big + 2, 4 = 2x2, spotlight =
  hero). `P.layout` is the cap on TV, `MV.order` the screen order (newest last, saved in `zapp.tiles`). Tiles stay
  positional: `MvTv.svelte` (lazy) writes inline rects on the tile boxes, no `<video>` ever moves. Full screen:
  the tiles box is the one focus stop (`[data-hold="ok"]`); arrows move a white cursor (`neighbor()`), OK = sound
  to that tile (accent badge), OK on the sound tile = control bar, CH+/- zap the sound tile (skipping channels
  another tile shows), hold OK = tile menu (full screen this tile with the others paused, change channel,
  spotlight, move, add, remove). Back: move mode, one tile, then "Leave multiview?" (Back to guide keeps all
  playing / Exit keeps the sound tile). Adding = the guide in pick mode (`MvPick.svelte`: hold OK > Add to
  multiview or the bar's multiview button; OK stages, Clear / Play / Done). Leaving Live keeps the tiles
  (side spot grid); restored tiles start 300 ms apart. Muted TV tiles: 10 s buffer ahead, 4 s back. A failed
  tile shows a short card, OK retries (no auto-retry). `localStorage zapp.mvprobe = 1` logs frames per tile.
- Bundle: `tvnav-core.js` is imported by `tvnav.js` only (lazy TV chunk); App.svelte takes `HOLD_HREF` from
  `holdhref.js`. A module shared by the main bundle and a lazy chunk lands whole in the main bundle.
- Key probe: Settings > Layout > Remote key probe (TV mode), or `?tvkeys` with TV mode on. Shows key, code,
  keyCode, repeat, Media Session actions, CSS viewport, DPR and zoom.
- `tv.css` (TV only): 3 px focus ring, slightly bigger rail labels, no `backdrop-filter`, no smooth scroll, ring without
  soft shadow on tiles, drag-only UI hidden, `cursor: none`.

## Performance rules

Zapp must stay fast and light. Check these on every change:

- **No polling when idle.** Timers run only while something needs them (a playing video, a visible
  Dashboard). They stop when the tab is hidden.
- **Lazy-load** every page and feature that the first screen does not need.
- **Pre-gzipped assets.** The Docker build gzips JS, CSS, HTML and SVG once; the server sends the `.gz`
  file as is. Large JSON answers are encoded and gzipped once and served with an ETag.
- **Cache images:** posters and logos are resized once, cached on disk and sent with long cache headers.
- **Cheap per request:** profile and proxy checks are in-memory lookups, no DB hit.
- **Index, don't scan:** grids, filters and search run on SQLite indexes, not on Dispatcharr calls.
- Background jobs (index build, TMDB fill, theme index sync) run off the event loop and never block a
  request.
- **Bundle budgets** (`npm run size`, `frontend/tools/size-check.mjs`): entry chunk at most 70 KB gzip /
  190 KB raw; hls.js (full or light) never in the entry's static import graph; TV first load (entry graph +
  `tvnav`, `TvHome`, `CatSearch` chunks and their static imports) at most 330 KB raw. Fails with exit 1.
- **TV first paint:** index.html preloads the `tvnav` chunk on every TV, and the `TvHome` chunk (+ its
  strings) when the TV starts on Home (`vite.config.js` zappTvPreload). Guide and Player are lazy chunks; their
  `guide` / `player` strings are lazy too (only the few keys the main bundle stores stay in the shell,
  `i18n-shell.js`). hls.js/light preloads on the web at load (idle), on a TV 5 s after load (idle) or as soon
  as focus lands on a live link (`#/live/<id>`); `play()` loads it anyway.
- **Play before the Player is mounted:** `playIn()` keeps the newest start per tile, fires `zappneedplayer`
  and replays it once `attach()` gets the tile's `<video>` (a stop drops it).
- **Perf marks:** open Zapp with `?perf=1` (before the `#`): `public/perf.js` logs `start`, `home-paint`,
  `first-focus` and `guide-paint` (ms since navigation start, also `performance.mark('zapp-<name>')`) to the
  console. Without the flag index.html runs one regex test and fetches nothing.
