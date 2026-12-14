# Changelog

Docker images: `brxdy22/zapp:<version>`. TV app releases live in the Zapp-AndroidTV repository.

## 1.0 (unreleased)

Since 0.5.0.1. The development builds were tagged 0.6-dev1 to 0.6-dev143, then 1.0-rc1 (TV app 1.0-rc1).

### Upgrade notes
- `TEAMARR_URL` now defaults to empty, which turns Live now scores and team alerts off. Set it (e.g. `http://teamarr:9195`) to keep them.

### Android TV app
- Zapp TV, a separate Android TV / Google TV / Fire TV app, uses this server. It pairs with a code or QR and gets its own revocable token (no password on the TV).
- TV mode in the web app: D-pad navigation, 10-foot layout, Back and hold-Back menus, double-tap Back to the top, a themed select picker, a PIN pad and text size.
- Native Media3 player for full-screen movies, episodes and live: subtitles, audio switch, night mode and A/V delay, frame-rate match and HDR / Dolby Vision rules. The web player is the fallback.
- Launcher rows (Watch Next, favourites, Live now, groups and collections) with now/next on cards, deep links and signed short-lived links for external players.
- Remote keys: OK play/pause, hold to seek, media keys, CH+/- and number entry, a full-screen channel list overlay and a recents strip.
- Settings > Devices and the Server tab show each TV's app version and a hint when it is older than the server. The check understands release candidates (0.9.6 < 1.0-rc1 < 1.0).

### Live TV and guide
- Live rewind up to 10 minutes (`LIVE_DVR_SECONDS`), kept in RAM with a cap per channel.
- Failover by silence: reconnect with a retry ladder, then ask Dispatcharr for the next stream (admin account). A "Reconnecting" chip shows meanwhile.
- Live slot guard (`LIVE_MAX_STREAMS`): a clear "limit" message instead of stopping a running stream.
- Faster channel starts and zaps (burst-end detection, `LIVE_GIVE_UP`, `LIVE_BURST_IDLE_MS`, cached channel list served at boot).
- Guide day pills (today plus 6 days, loaded per day), guide search, an info strip, and guide matching through the EPG entry's tvg_id.
- Per-source EPG time offset.
- Named channel collections per profile, hidden channels and groups, and channel reorder in Favourites and collections.
- Live latency setting (Low, Normal, Safe), and the safe delay by default on music channels.
- Live now view with score chips and follow-team alerts (Teamarr event channels). Off unless `TEAMARR_URL` is set: with it empty (the default) Zapp never contacts Teamarr or ESPN.
- Report a problem on a channel: a queue, with admin apply / undo on Dispatcharr.
- Reminder banner in the app, and reminders sync with Dispatcharr.

### DVR and recordings
- Record from the guide or the player, with series rules and guide markers.
- Slot guard: a conflict check before recording, asking before it takes a stream.
- Recordings page. Recordings play in the Zapp player.
- Disk guard with a low-disk warning. Zapp never deletes recordings on its own.

### Movies and series
- Clean display titles, quality badges (4K, HDR10, HLG, Dolby Vision, 5.1, 7.1, subtitles, new), accent- and apostrophe-insensitive search.
- Franchise collections (title page, collection page, Dashboard shelf, filter), a Trending sort, and smart home rows saved from a Refine filter.
- Trailers on title pages (optional on TV).
- Skip intro / credits from file chapters, online subtitle search (SubDL), and Trakt scrobble and watchlist.
- Continue watching shows the next episode, mark watched for episodes, seasons and series, and a History page.
- Automatic VOD retry and slow-source failover across sources, several movies at once, faster title pages and starts.
- Series episodes from every Dispatcharr relation, with fresher episode lists for shows airing now.

### Profiles and kids
- Kid profiles with movie / TV age caps and adult channels hidden, enforced on the server.
- Optional household PIN (D-pad friendly) and Settings lock. `ZAPP_PIN_RESET` clears a forgotten PIN.

### Player
- Toolbox: stream info, picture shape per channel (including forced 16:9 / 4:3), speed 0.5x to 2x, subtitle delay, A/V delay, night mode presets, sleep timer and Go live.
- Cast / AirPlay on the web, background audio, and full screen that keeps Zapp's own seek bar.

### Sync and data
- One Dispatcharr sync for accounts and VOD. The index follows new VOD ids, so pages, progress and collections survive a provider refresh.
- Backup / restore now includes kid limits, the household PIN, recordings, prefs and reminders.

### Settings and admin
- Settings in 4 groups with a section index, dark and light themes, a Settings sync panel, and first-run setup checks.

### Security
- Settings lock, revocable device tokens, signed short-lived links for external players, and a CSP test that covers every inline script. Silent error handling now logs at debug level.

### Performance
- Guide without per-cell sticky layers, lazy descriptions, smaller TV buffers, a windowed D-pad grid.
- Catalog builds and TMDB writes run in a worker thread, logos are warmed in the background, and the guide refresh pauses while the tab is hidden.

### Fixes
- Many fixes from audit rounds: sync never wipes favourites on a lost mirror, EPG times normalised to UTC, a stuck database lock heals itself, VOD seek start guards, CSP test coverage, and more.

## 0.5.0.1 (2026-11-15)
- `DISPATCHARR_SYNC` env var (old name `AERIO_SYNC` still works).
- Multiview: a full ring around the active tile.

## 0.5 (2026-11-15)
- Sign in with your Dispatcharr account (replaces the PIN lock). Admin-only settings, devices and backup.
- Subtitles and audio track picker (live and VOD), and a source picker for titles on several providers.
- Profiles ("Who's watching?"), picture in picture, recent channels, accent colour, PWA install, media keys, EPG reminders.
- TV device pairing (code + QR), database migrations, backup / restore, translations framework.
- Theme search (FTS5 index, synonyms, typo pass), a "More like this" row, the Movies / Series sort pill and Refine menu.
- Catalog tab restyle, multiview Spotlight, outage banner, clearer playback errors, reduced motion, security headers and CSP, Docker health check.

## 0.4 (2026-11-12)
- Catalog search, service tabs, a Settings tab, My Zapp (Continue watching, Watch later, Liked, Favourite channels).
- Dashboard with Catalog and Server tabs and movable, resizable boxes. Resume points.
- Favourites sync through Dispatcharr App Data. Scroll restore on Back / Forward.
- Faster backend (catalog reads off the event loop, memo caches), hls.js loaded on first play.

## 0.3 (2026-11-11)
- Movies: playback, title and cast pages, mini player, sort and filter bar, a local index with TMDB genres, Dispatcharr VOD categories.
- Series tab, series pages and episode playback.

## 0.2 (2026-11-11)
- Live player fixes, a faster guide, an exit button and a seek bar.

## 0.1 (2026-11-10)
- First release: live TV through Dispatcharr with an ffmpeg remux to HLS, a guide, favourites, a persistent player and multiview with up to 4 tiles.
