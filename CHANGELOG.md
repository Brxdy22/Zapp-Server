# Changelog

Docker images: `brxdy22/zapp:<version>`. TV app releases live in the Zapp-AndroidTV repository.

## 1.3.3.4 (2026-12-29)

### Improvements
- VOD disk cache: a movie or episode is deleted from the cache once it is watched and playback has stopped. A download goes only when the profile that saved it has watched it, and nothing goes while another profile is part way through it.
- VOD disk cache: each title's files sit in their own folder named after it (title and year, or show and SxxExx). Existing files are moved on start.

### Fixes
- Movies and series moved between categories on Dispatcharr (for example re-sorted by a plugin after a refresh) are picked up without a manual rebuild.
### Notes and limits
- Rolling back to 1.3.3.3 or older: that version cannot see the per-title cache folders, so the download list is lost there.

## 1.3.3.3 (2026-12-28)

### Features
- VOD disk cache (opt-in, off unless `VOD_CACHE=1`): the title being watched is read ahead to disk and played from there, with one upstream connection per file, shared by viewers.
- Download for later (needs `VOD_CACHE=1`): download a movie or episode from its title page. Downloads run one at a time, stop for any playback or live start, retry on failure, survive restarts, and respect kid profiles. A Downloads row appears in My Zapp.
- Account health page in Settings (admin, web).

### Improvements
- A slow or failed movie or episode moves to another usable source at the same spot, including a hand-picked one. `VOD_SLOW_SWITCH=0` turns this off.
- No move to an account that is refusing or has just returned a server error.
- A stalled or under-bitrate source can be reported to Gluetun AutoSwitch, which may change the VPN exit once.
- With the cache on, the seek bar shows what is cached and the Server tab shows used and free space, with a clear button.

### Fixes
- A one-off upstream server error when opening a title is retried before giving up.
- A stuck provider slot is left alone for 60 seconds; another source takes over, or the player says so.

### Notes and limits
- The cache and downloads are off by default. Set `VOD_CACHE=1` to enable. Files live in the data folder: `VOD_CACHE_GB` (60) caps the size, `VOD_CACHE_FREE_GB` (50) is the free space always kept, `VOD_CACHE_DAYS` (3) is the retention.
- The Android TV app is unchanged (1.5.1).

## 1.3.3.2 (2026-12-27)

### Series
- Series pages now show a newly added episode right away when only a backup account has it, instead of up to a day later.

## 1.3.3.1 (2026-12-24)

### TV Guide
- The focus ring is now one clean white outline on every header row: the Teamarr row, the channel categories and the EPG day jump pills (the Today pill shows it too).
- The TV channel categories moved above the EPG day jump pills. Remote navigation follows the new order (search Down goes to the categories).

## 1.3.3 (2026-12-24)

### Live now
- Boxing and MMA events now show up in Live now, with round and clock on fight cards and the same color theming as other games.
- Live, finished and upcoming come from the ESPN and TheSportsDB status APIs; a duration guess is only a fallback.
- Feed names match Teamarr; untagged feeds show "National Feed". Fight cards use Main Card / Prelims labels.
- Back on the TV remote steps back one level inside Live now instead of leaving the app.

### Playback
- A playing VOD never switches provider mid-play unless the source really fails.
- A slow source is remembered for 30 minutes and played last at the next start (a hand pick still wins).

## 1.3.1 (2026-12-19)

Live now gets sections, clearer colors and a time-left sort; the Guide group chips move to their own row.

### Live now
- League chips under the title (All plus one per league, with counts) filter the view; All shows the games under league headings.
- Card stripe colors are consistent: white = just started, blue = about halfway (late 1st half to early 2nd half), orange = late in the game, red = late and close, grey = final. Games not started yet get a plain border.
- Games are sorted by time left: the game closest to the end first, then games not started, then finals.
- The server list carries a game progress value (`pg`, 0-100, from period and clock; falls back to time since start).

### Guide
- Channel group chips sit on their own row under the search box and the Live now pill, on web and on TV (the TV group dropdown is replaced by the same chip row).

## 1.3 (2026-12-18)

TV barebones, phases 3 and 4 plus the 1.2 leftovers. Server 1.3 pairs with TV app 1.5: passthrough, frame-rate match and subtitle look from Zapp, the warm player and native first-picture numbers need TV app 1.5 (native bridge 10). Everything else works with TV app 1.3 and 1.4 as before. Contains the local builds 1.2.0.1-dev1, 1.2.1-dev1 and 1.2.1-dev2.

### TV
- TV Home hero shows the synopsis for Continue watching titles (`/api/tv/rows` items carry `ov`, and `bd` when needed).
- Kid profiles get TV Home too: the same rows, kid-capped (rating caps, allowed groups, kid OK recordings only); kids start on Home.
- Home shows up to 9 rows (was 6): every row you can turn on fits, so a chosen group row is never cut.
- Series hero Play resumes the series' Continue watching episode (or plays the next one); without one it opens the series page.
- The mini player card shows the airing programme even when the Live page was not opened first (one small read, at most once a minute).
- Passthrough and frame-rate match from Settings > TVs (all-TVs default or per-TV override) now reach the TV app 1.5 player with every native open, once Zapp has the TV's config.
- Subtitle look (size, box) reaches the TV app 1.5 native player.
- TV app 1.5 can build its player early: a playable card that keeps the focus on TV Home asks for it (at most every 30 s; never on older apps).
- First-picture time: each play on a paired TV reports once how long the first picture took (native: the app's own number; web player: from the start of the play). Small, sent after the picture shows, never delays playback, at most one report every 2 s.
- Settings > TVs and the Server tab now flag TVs on an app older than 1.5.

### Movies
- Dolby Vision profile 5 / DV 10.0 transcodes are reshaped and tone-mapped on the GPU (libplacebo / Vulkan) when the probe passes; else the dvcolors path as before.

### Settings
- Devices: one "First picture" line per TV: typical (median) and slow (1 in 10) time for live and movies, per player, from the last 100 plays since Zapp started (memory only).

### API
- `GET /api/live/<cid>/now`: airing + next programmes of one channel from guide memory (never fetches).
- `POST /api/device/metric` (device token only, at most 512 bytes): `{eng, kind, ff, cls, zap?}`; 204, 400 bad body, 401 without a device token.
- `GET /api/devices`: each device gains `ff` = `[{kind, eng, n, p50, p90}]`.

## 1.2 (2026-12-18)

TV barebones, phase 2: a new Apple TV style TV Home, a 5-item rail, OK opens full screen, seamless Back to the mini player, better guide navigation and a lighter TV start. Server and ADB helper 1.2. Seamless Back needs TV app 1.4; everything else works with TV app 1.3.

### TV
- New TV Home (the start page) in Apple TV style: full-width hero billboard (Play / More info), small search pill, then rows: Continue watching, Live now, Recently added movies and series, My list, your TV rows, and Recordings only when there are playable recordings. Bigger rounded cards with fixed sizes, lift and quiet focus, thin progress bar, no shimmer. At most 6 rows of 15 cards, drawn as you move.
- 5-item rail: Home, Live, Movies, Series, Settings; Recordings shows only when recordings exist.
- OK on a channel (guide or a Home Live card) opens it full screen at once. Uses the TV setting "OK opens full screen" (`ok_fullscreen`, on by default); off = the old two-step (preview first).
- Seamless Back from full screen (needs TV app 1.4, native protocol 9): the native player moves into the mini box without restarting. Older TV apps keep the previous fallback.
- Back from full screen is quicker: it leaves native at once and starts the web player after paint; Back from a Home Live card returns to Home.
- The TV mini player is a floating rounded card (logo, channel, airing title, LIVE badge, progress) with no controls: OK or a click brings it back to full screen.
- TV Guide: held Up/Down pages 8 rows, held Up (or OK on the Today pill) jumps to the top / now, steadier time column. Every focused guide header control (including the selected day pill) shows a clear focus ring; Down from the mini card lands on the selected day pill.
- Settings > TVs and updates > TVs and the Server tab now flag TVs on an app older than 1.4 ("TV app older than server").

### Fixes
- Recently added rows had no thumbnails (the poster id was used as the image URL).
- The first TV Home card outline is no longer clipped on the left.

### Performance
- Guide and live Player are their own chunks: Home, Movies or Settings start without parsing them. Their strings load with them.
- hls.js stays out of a TV's first paint: it preloads 5 s after load (when the TV is idle) or as soon as focus lands on a live channel card.
- A TV that starts on Home preloads the Home chunk and its strings together with the main bundle (one round trip less).
- Starting a channel from another page before the player is ready (first seconds after start) no longer does nothing: the start waits and runs once the player is mounted.
- Bundle budgets checked by `npm run size`: main bundle at most 70 KB gzip / 190 KB raw, no hls.js in it, TV first load at most 330 KB.
- `?perf=1` logs start, Home paint, first focus and guide paint times to the browser console (developer aid; nothing is sent).

### Notes
- Kid profiles have no TV Home yet; TV Home shows at most 6 rows.

## 1.1.4 (2026-12-18)

TV barebones, phase 1: Zapp web is the control center, the TV gets a lean, player-first UI. Server only (no new TV app needed). Server and ADB helper 1.1.4.

### TV
- A TV is never an admin in the UI any more. Its device token got `{"enabled": false, "device": true}` from `/api/auth/status`, which the web read as "login off = admin": admin cards showed on the TV and the server then refused them (403). `device: true` and TV mode (`html.tv`) now both mean "not an admin".
- Web only now (hidden on TVs): Dashboard Server tab (its 3 s stats poll never starts on a TV; `#/dashboard/server` shows Catalog), provider order, profiles editor, Dispatcharr sync, Data tools (rebuild index, TMDB refill, clear posters), content editors (launcher rows, hidden channels, channel collections, smart rows, sports), Account box. Empty Settings groups (Content, People) drop out of the TV index.
- Kept on TVs: search, profile switch (main / kids, with PIN), Clear Continue watching and Clear history (own profile only; now also allowed for device tokens on the server, kid profiles still refused).
- The TV reads its server config from `GET /api/device/me` once per start (idle, after first paint, last copy kept for the next start). Player "Web" in Zapp keeps that TV on the web player; "Native" (default) uses the TV app's native player, which falls back to the web player by itself when a title fails.

### Web
- Settings > TVs and updates > TVs: new "TV settings" block: one setting for all TVs plus a per-TV override (Player native / web, audio passthrough, frame-rate match, OK on a channel opens full screen). Admins only.

### Server
- Device tokens can no longer use any admin-only write of the web login rule (Dispatcharr sync interval and Sync now, profile edits, PIN / Settings lock), so a TV never has more rights than a non-admin web user.
- New TV config: `GET/PUT /api/devices/config` (all-TVs default), `PUT /api/devices/<id> {"config"}` (per-TV override), `tv_config` in `GET /api/device/me` and `GET /api/devices`. Unknown keys or values: 400. See docs/DEVICE_API.md.
- Database v12: column `devices.tvcfg` (additive; 1.1.3 on a v12 database ignores it).

### Notes
- TV app 1.3 needs no update. Audio passthrough and frame-rate match from Zapp need a later TV app; until then the TV's own settings apply. OK-opens-full-screen is stored now and used by the coming TV Home (phase 2).

## 1.1.3 (2026-12-17)

Accurate Skip intro from IntroDB. Server and ADB helper 1.1.3.

### Improvements
- Episodes now get real intro, recap, credits and post-credits times from IntroDB (introdb.app). Zapp downloads IntroDB's daily open-data file once a day in the background, checks it against the published SHA-256, and swaps it into its own small database (`skipdb.db` in the data folder) in one step. A bad, cut or wrong file keeps the last good data. Lookups are local: no title, id or episode is sent anywhere when you play.
- Series are matched by their TMDB id (TMDB external ids, cached 30 days; a title with no IMDb id is asked again after a day) and the season / episode numbers. Needs `TMDB_KEY`. No key, offline or no data: the player works as before.
- Order per episode: file chapters, then IntroDB, then the length you skipped last time in that season, then a plain jump. "Skip intro" jumps to the exact IntroDB end.
- New "Next episode" button during IntroDB credits (or "Skip credits" when there is no next episode or a post-credits scene follows). Chapter credits keep the Up Next countdown.
- Learned intros are now stored as a length: the next Skip intro in that season jumps that far from where you press it. Any seek within 20 s after a skip, back or forward, corrects it. Older saved intros keep working.
- New setting "Skip intro jump" per profile: 30, 45, 60 (default, was 85), 75 or 90 s.
- Auto-skip stays off on every profile (kids included) unless turned on; when on it also skips IntroDB intros and starts the Up Next countdown at IntroDB credits.
- Server tab (About box) shows the IntroDB data status: marks, data date, last good check, last error.
- Credit line in Settings and the Server tab: "Contains data from IntroDB (introdb.app), available under the ODbL."

### Notes
- IntroDB numbers seasons in TVDB aired order. Shows whose provider numbering differs (anime, specials, split seasons) can get no marks or wrong ones; marks that do not fit the file (too long, past the end, intro in the second half, credits in the first) are dropped.
- `GET /api/vod/episodes/<id>/marks` now also returns `src` per mark, `none` and `pending`.

## 1.1.2.1 (2026-12-17)

Web player HDR note fix. Server and ADB helper 1.1.2.1.

### Fixes
- Web player Toolbox: the HDR row ("tone-mapped to SDR on the server GPU", or the pale / wrong colours note) was missing when an HDR title that plays as remux or direct by default was switched to transcode by hand or by the fallback. The tone-map itself already ran; only the note was missing. `/info` now carries `hdr_tx` for every HDR title, and the web player shows it only while it really plays transcode (no extra request).

## 1.1.2 (2026-12-16)

HDR tone-map on transcode, Vulkan prep (libegl1), Continue watching fix. Server and ADB helper 1.1.2.

### Improvements
- HDR movies, episodes and finished recordings that the server transcodes (every HEVC / 10-bit title in a web browser; on TVs only what the TV cannot decode) are now tone-mapped from HDR10, HLG or Dolby Vision with an HDR10 / HLG base layer (profiles 8.1, 8.4, 7, 4) to SDR BT.709 on the GPU (`tonemap_opencl`, hable). Before, they played pale. 4K is scaled to 1080p first, then tone-mapped. Live TV and recordings still in progress copy the video and are unchanged.
- OpenCL is checked once in the background at start (like the NVENC check). No OpenCL, or a tone-map failure on a title: plain transcode as before (pale), never a failed play; a title that failed once plays plain until restart.
- New env `VOD_TONEMAP` = `gpu` (default) | `auto` (same, no CPU fallback by choice) | `off`.
- Player Toolbox HDR row: "tone-mapped to SDR on the server GPU" when it runs; the web player now shows the HDR row and its notes too ("pale" without tone-map, "wrong colours" for Dolby Vision 5 / 10.0).
- Image now includes `libegl1` so Vulkan / libplacebo can initialise on an NVIDIA GPU (needed later for Dolby Vision 5; not used yet).

### Fixes
- "Remove from Continue watching" on a title page did nothing visible: the item stayed and so did the card, because the menu showed it by the resume spot (kept on purpose when hiding) instead of the Continue watching list. The item now follows the list (also for a series shown as next up, and while the title plays in the mini player), the card leaves every list at once, a status line says "Removed from Continue watching", and a failed request puts it back with a message. The server no longer serves the old list for up to 15 s when a hide lands during a list build, and a player still open on the hidden title stops reporting its position (which put it back) until it is played again.
- Every transcode now writes BT.709 colour tags. Before, the 8-bit SDR output kept the source's BT.2020 / PQ tags (pale or banded on some players). SD sources (BT.601) keep their own tags.

### Notes
- Dolby Vision profile 5 / 10.0 (no base layer) is still not reshaped: on TVs without a DV decoder for it (onn, Fire) it still transcodes with wrong (green / purple) colours, with the note. Fixing it needs libplacebo (Vulkan), a later step.

## 1.1.1 (2026-12-16)

ADB helper fix. Server code unchanged apart from the version (1.1.1). ADB helper 1.1.1.

### Fixes
- ADB helper: after an install, a TV whose screen was asleep stayed on "Waiting for check-in", because an app launched on a sleeping screen never comes to the foreground. The helper now checks the screen state (`dumpsys power`) right before the launch; if it is asleep or dozing it sends one `KEYCODE_WAKEUP`, waits briefly for the screen, launches, goes Home, then sends `KEYCODE_SLEEP` so the TV ends as it was found. A TV found awake is never put to sleep. Only after a verified install, only when the TV is still idle (re-checked right before), never during playback, never on connection checks.
- ADB helper: the launch now uses `am start -W` and logs the real result: `launch ok (waited N ms)` or `launch failed (...)`, plus `woke screen`, `slept screen`, `home ok`, `launch skipped (TV busy)`.
- ADB helper: wait between launch and Home raised from 2.5 s to 6 s.

### New per-TV options (tvs.json)
- `"wake": false` keeps the launch but never wakes or sleeps the screen (default true). `"launch": false` still turns off launch, Home and wake/sleep together.
- `"launch_settle_s"`: seconds between launch and Home, 1 to 30 (default 6; out of range is clamped with a warning).

### Notes
- A launch, wake or sleep failure is only logged; the job stays `installed`.

## 1.1 (2026-12-16)

Since 1.0. The development builds were tagged 1.1-dev1 to 1.1-dev14; their detailed notes follow below. Server and ADB helper are both version 1.1.

### Features
- Channel profile (Settings, admins): limit Zapp to one Dispatcharr channel profile, or keep all channels (default). Live, guide, favourites and reminders follow it on web and TVs; a missing or empty profile falls back to all channels.
- New Settings section **TVs and updates** with three tabs: TVs (versions, last seen, per-TV Update / Update via helper / Approve / Cancel, Update all, Pair a TV), App updates and ADB helper. A summary line shows TVs up to date, helper state and the next scheduled update.

### TV updates and ADB helper
- Update the TV app from Zapp: store an APK by upload (just pick the APK; version, code and package are read from its manifest) or from the TV app's GitHub releases (Automatic off / download / download and update TVs, Check now, and a GitHub releases list to fetch one chosen release).
- Live update progress per TV (steps, progress bar, last 5 results, Update all summary), saved across restarts. Install approval (on by default): approve or cancel each install in Zapp.
- Scheduled TV update: every day or on chosen days at a set time, with "Approve automatically" and Run now.
- Optional ADB helper container (`tools/adb-helper/`): polls Zapp and installs the stored app over adb when a TV is reachable and idle, verifies the version, nudges a check-in, launches the app once and returns to Home. Optional "Keep checking TV connections" with quiet hours. Zapp still opens no port and never reaches into your network.
- Zapp never goes backwards: older or same versions are refused (no downgrade option), and a TV already on a newer app is never asked to update. Grayed release rows say why.

### Settings and UI
- Settings regrouped into 6 groups (Playback, Home and content, Look and layout, Accounts and services, Profiles and access, System and data) with sticky group pills on narrow screens.
- Settings fills the page: 1 or 2 columns per group by available room; Playback split into Player, Intro and credits, Audio and subtitles.
- Tabs work with the keyboard and load only when first opened.

### Playback and channels
- Channel profile changes in Dispatcharr are picked up by the change watch; lists and guide reload in the background.
- Recordings of channels outside the profile stay visible and playable; favourites and marks outside it are kept, just hidden.

### Fixes
- Settings > TVs shows the true state of each TV (installed version, last seen, "Unconfirmed" when stale); finished updates show one result line only.
- Updates close as installed as soon as the TV's reported version meets the target; stale runs of revoked or re-paired TVs are dropped.
- After a confirmed update only the green result shows (no duplicate "Installed" line).

### Notes
- No database schema change since 1.0. The TV app device API stays compatible; approval needs TV app 1.1.1 or newer, self check-in 1.1.2 or newer.
- The ADB helper is optional and runs on your LAN on a normal bridge network; its token works only on the helper paths.

## 1.1-dev13 to 1.1-dev14

### 1.1-dev14: GitHub releases list says why a row is grayed

#### Improvements
- Settings > TVs and updates > App updates > GitHub releases: a grayed row now says why, with the stored version: "older than stored 1.2.1" or "same as stored 1.2" in the row text, and a longer reason as the row tooltip where the browser shows one.
- Under the list, when a row is grayed as stored or older: "Zapp never goes backwards: only newer versions can be fetched."

#### Notes
- No downgrade option, on purpose: an older or same APK is still refused (409) on upload and on Fetch selected; unknown fields such as `allow_older` / `force` are ignored. A TV whose app is at or above the stored version is never offered or asked to update (single Update, Update all, GitHub update mode, schedule, ADB helper); new tests cover this existing behaviour.
- Server version string is now 1.1-dev14, matching the helper.

### ADB helper 1.1-dev14: launch once after install

#### Features
- ADB helper: after a successful install, version check and check-in nudge, the helper starts the TV app once (clears Android's "stopped" state so the app can check in on its own), waits 2.5 s, then sends the TV back to Home. Only when the TV was idle at job start and is still idle; never on connection checks. A launch or Home failure is only logged; the job stays `installed`. Per TV opt-out in tvs.json: `"launch": false` (default on).

#### Notes
- Helper change, shipped with server 1.1-dev14. Launch on real TVs is untested so far.

### 1.1-dev13: APK-only upload, GitHub release picker, helper check-in nudge

#### Features
- Settings > TVs and updates > App updates: the upload form is just the APK picker. Zapp reads the version name, version code and package from the APK's own manifest and shows "Stored 1.2.1 (35), read from the APK". The version boxes, the optional version (.json) file, the file name prefill and the Swap hint are gone.
- New **GitHub releases** list under the upload form: shows the TV app's releases (latest, pre-release, stored and older marked), loaded only when you open it, with **Refresh list** and **Fetch selected**. A chosen release is downloaded through the same checked path as the automatic fetch and stored like an upload.
- ADB helper: after a successful install and version check, the helper sends the TV app one "app updated" broadcast so the TV can report its new version without being opened (best effort, see notes).

#### Improvements
- GitHub releases no longer need the `zapp-tv-<version>.json` asset or a `versionCode: N` notes line: the version comes from the APK after the sha256 check. Either one is still read as a hint; if it disagrees with the APK the fetch fails with a clear message.
- API callers may still send `versionName` / `versionCode` with an upload, but they must match the APK (the manifest wins; a mismatch is a 400).

#### Fixes
- Settings > TVs: after a confirmed update a TV showed "Installed: TV app 1.2.1" and, right under it, "Installed 1.2.1" with the green check. Now only the green result shows; the status line stays for running, failed and cancelled updates.

#### Notes and limits
- Uploads and fetches are refused unless the APK is the Zapp TV app (`com.brxdy22.zapp`) with a version name like 1.2 or 1.2.1. A version at or below the stored one is refused ("Older than the stored version: TVs cannot install a lower version code"); there is no force option.
- The release list uses GitHub without a login (60 requests an hour): it is cached for 10 minutes and a refresh is allowed every 30 seconds.
- The manifest reader is small and built in (no new dependency): it only opens AndroidManifest.xml inside the APK, with size limits, and never runs anything.
- Helper nudge: Android may refuse this broadcast from adb (protected system broadcast); then nothing changes and the TV reports its version the next time the app runs. Untested on a real TV (Sony included). Per TV `"nudge": false` in tvs.json turns it off. It never opens an app, wakes the screen or sends keys, and never fails the job.

## 1.1-dev12

### 1.1-dev12: keep checking TV connections (ADB helper)

#### Features
- Settings > TVs and updates > ADB helper: new "Keep checking TV connections" (off by default). When on, the helper checks each TV every 5, 10, 15, 30 or 60 minutes, so "Reachable" and "last adb OK" stay fresh instead of only changing while a job runs.
- A waiting "Update via helper" job starts as soon as a check finds its TV reachable again, instead of waiting for its next retry.
- Optional quiet hours (server time, may cross midnight): no checks at all in that window.
- The TV list in the pane now also shows "last checked" and a note when a check was skipped (quiet hours, playing through Zapp, another adb tool was using the TV, an update job was working on it) or why the TV did not answer (adb refused, no answer, adb not allowed yet, adb offline).

#### Improvements
- The setting reaches the helper on its normal job poll: no helper restart and no compose change. Saving changes it within about 15 seconds.
- The helper keeps its last check results in its data folder and Zapp keeps the last values it heard, so the pane is filled after a restart of either.
- Per TV `"keepalive": false` in the helper's tvs.json leaves that TV out of the checks.

#### Notes and limits
- A check only connects, reads the adb state and disconnects at once (Fire TV: also stops the helper's adb server). No commands, no key presses, no screen wake, no connection kept open. Each check is cut off after 6 seconds.
- TVs that play through Zapp (live, movies, episodes, recordings in the last 2 minutes) are never checked. Zapp cannot see other apps on the TV: use quiet hours for the times you watch those.
- Never more than one check per TV every 5 minutes; checks are spread out with random jitter, and a TV that does not answer is checked less often (2x, 4x, up to once an hour) until it answers again.
- A TV that is in use by another adb tool (shared lock folder) or by a running helper job is skipped, never fought over.
- A sleeping TV on Wi-Fi may still show "Not reachable"; that is normal.
- Needs helper 1.1-dev12; older helpers ignore the setting. No database schema change; the TV app device API is unchanged.

### 1.1-dev11: TVs and updates in one place, scheduled TV update

#### Features
- Scheduled TV update (Settings > TVs and updates > App updates): off, every day or on chosen days at a set time (server time, shown next to the box). At that time every TV with an older app than the stored one is asked to update. "How": best way for each TV (a TV that was on in the last 15 minutes is asked through its app, otherwise the ADB helper installs it if it is connected and knows the TV, otherwise the TV updates the next time Zapp TV opens), always through the TV app, or always through the ADB helper.
- "Approve automatically" (on by default) lets scheduled updates install without waiting for Approve install. Sony and Fire TV may still show Android's own confirm screen. Updates started by hand keep the Install approval setting.
- "Run now" picks the same TVs right away. The pane shows the next run and what the last run did (how many TVs were asked, by which way, and why others were skipped).

#### Improvements
- New Settings section "TVs and updates" between Accounts and services and Profiles and access. It holds everything about TVs in one card with three tabs: TVs (paired TVs with versions, last seen, per-TV Update / Update via helper / Approve / Cancel, progress, Update all, and a "Pair a TV" button that opens the pair form in place), App updates (stored app, GitHub, install approval, schedule, upload) and ADB helper. A line above the tabs sums it up: how many TVs, how many up to date, helper state and the next scheduled update.
- Tabs work with the keyboard (arrow keys, Home, End), remember the last one in this browser tab, and each tab loads only when first opened.
- The section is for admins on the web only; TVs, kid profiles and other users do not see it (as before for the TV app and helper cards).

#### Notes and limits
- A scheduled slot runs once, also across restarts. If Zapp was down at that time it runs once on start when the time passed less than 6 hours ago; older missed slots are skipped. Saving a schedule never fires for a time that already passed today.
- TVs whose last update failed less than an hour ago and TVs that are already updating are left alone. Nothing new polls: the server checks the clock every 45 seconds.
- Zapp still never reaches a TV: a TV that is off only updates when it opens Zapp TV or when the ADB helper reaches it.
- No database schema change (state in the existing meta table). The TV app device API is unchanged.

### 1.1-dev10: easier TV app upload form

#### Improvements
- Settings > TV app > Upload APK: the version name and version code boxes now have visible labels with examples (e.g. 1.2, e.g. 34) instead of placeholders only.
- Picking `zapp-tv-<version>.apk` fills the version name from the file name (a `v` prefix is fine). Other file names leave the box as it is.
- New optional "Version file" picker for the release's `zapp-tv-<version>.json`: it fills both boxes and says "Filled from zapp-tv-1.2.json". The APK picker also takes both files at once. The file is read in the browser (2 KB max) and never uploaded; a broken or wrong file is ignored with a clear message. If its version differs from the APK file name, a warning says so.
- Errors now name the wrong box and mark it (red border, screen readers told): "Version name looks like 1.2 or 1.2.1", "Version code is a whole number like 34". Spaces and a leading `v` are cleaned up before the check (v1.2 becomes 1.2).
- When the boxes look swapped (a plain number as the name, a dotted version as the code), a "Swap" button fixes it in one click.

#### Notes and limits
- Server checks are unchanged and still strict. No database or API change.

### 1.1-dev9: ADB helper (install TV app updates over adb from a small LAN container)

#### Features
- New optional ADB helper container (`tools/adb-helper/`): it polls Zapp, and when a TV is reachable and idle it installs the stored TV app with `adb install -r`, checks the installed version and always disconnects. Zapp never reaches into your network and opens no port.
- Settings > Devices: "Update via helper" next to Update (when the helper is connected and a newer app is stored). The row says "Queued for helper, until <time>", then waiting for the TV, installing, and "Installed by helper, waiting for the TV to check in". Cancel stops a queued or waiting job. Retry makes a new job.
- New Settings card "ADB helper" (admins, web only): create, rotate or revoke the helper token (shown once, with Copy), helper status (connected, last seen, version), each TV's reachability and last adb success, how long a job may wait (1-72 h, default 24), and short setup steps.
- A job waits for the TV: it is queued and installs when the TV is reachable and idle before the deadline. Wake-on-LAN is sent best effort only; Wi-Fi TVs often ignore it. Fire TV sticks install only when idle and adb is released right after.

#### Improvements
- An update finishes as installed when the TV checks in with the new version (TV app 1.1.2 or newer does this by itself after an install). Without a check-in within 10 minutes it is accepted as installed by the helper and marked so.
- Helper updates never show "No response": they end at their deadline ("TV never came online"), and the row shows "Helper offline" when the helper stops checking in.

#### Security
- The helper token is stored only as a hash and works only on the four helper paths; everywhere else it is refused. TV tokens and web sessions cannot use the helper paths. Repeated bad tokens from one address are slowed down.
- The helper heartbeat accepts only a fixed set of fields: no addresses or hardware ids ever reach Zapp. TV addresses stay in the helper's own config file.
- The helper downloads the APK pinned to the job (size, sha256, zip check), refuses plain http and redirects off the Zapp host, runs as a non-root user on a read-only root file system with all capabilities dropped.

#### Notes and limits
- The helper needs adb network debugging on each TV and one "Always allow" confirmation per TV. It runs on a normal bridge network on your LAN, not behind the VPN.
- No database schema change. The TV app device API is unchanged.


### 1.1-dev8: Settings > Devices shows the true state of each TV

#### Improvements
- Each TV row shows the installed TV app version and "Last seen" as a relative time (just now, 5 min ago, 3 h ago, 2 d ago); hover for the exact date.
- When a newer TV app is stored or an update is open and the TV has not contacted Zapp for more than 10 minutes, the row says "Unconfirmed: version as of last contact. Open Zapp TV or wait for it to check in."
- A short hint under Paired devices explains that Zapp cannot reach a TV: each TV reports its version when Zapp TV runs, so after an install by adb, open Zapp TV once. Nothing in Zapp pings TVs.

#### Fixes
- Finished updates (installed, failed, cancelled) no longer show the steps and progress bar: only one result line with its time. The steps and bar appear only while an update is really under way.
- An update that was requested or waiting closes as installed as soon as the TV's reported version already meets the target: when the TV reports again (also with an unchanged version, e.g. after an adb install), when it asks for updates, and when Settings > Devices loads or refreshes.
- The "Updating TVs: n of m" line counts every finished update as done, also from older saved state, and drops TVs that were revoked or paired again (new device). Saved runs, history and request flags of devices that no longer exist are dropped on start and on revoke.
- The Devices list drops rows of TVs removed elsewhere and reloads once when a new (re-paired) TV appears while it refreshes.


### 1.1-dev7: approve TV app installs from Zapp, one TV at a time

#### Features
- Install approval (Settings > TV app, on by default): a TV with TV app 1.1.1 or newer downloads and checks the new app, then waits. Settings > Devices shows "Ready to install on <TV>" with Approve install and Cancel; Approve all appears when several TVs wait.
- You can still confirm on the TV itself (its own Install now button). Some TVs also show Android's own install screen.
- Every TV row now always shows its own control: Update to <version> when a newer app is stored, a greyed Up to date when not, or "No APK stored. Check GitHub or upload." Each row shows the installed TV app version. Updating one TV stays separate from Update all.
- Cancel on any running update ends it and clears the request; the TV drops a waiting download.
- New progress step Approve between Verifying and Confirm on TV.

#### Improvements
- Each Update or Retry starts a new numbered run the TV can see, so a TV can tell a fresh request from an old one (TV 1.1.1 uses it to end its pause after a failure).
- Update on a TV that stopped answering starts a fresh run instead of waiting on the silent one.
- Reports from the TV that arrive right after a Cancel are ignored.

#### Notes and limits
- TV app 1.1 does not know about approval: it installs as before, whatever the setting.
- With Install approval off, TVs install as soon as the download is checked.

### 1.1-dev6: live progress for TV app updates
### 1.1-dev6: live progress for TV app updates

#### Features
- Settings > Devices shows each TV's update as steps (Requested, Waiting for TV idle, Downloading, Verifying, Confirm on TV, Installing, Installed) with a progress bar: it fills with the download percentage when the TV sends one and moves on its own for the other steps.
- Success and failure show an icon and text, not colour only, with the failure reason and the step it stopped at. A Retry button appears after a failure.
- Each TV keeps its last 5 update results with their time (Last results).
- Update all shows "Updating TVs: n of m done", then a summary (all installed, or how many failed).

#### Improvements
- An update counts as installed when the TV comes back with the new version, even if the install closed the app before it could report.
- "Install permission needed" is shown as a step to do on the TV, not as a failure: the TV goes on once installs are allowed.
- A TV that stays silent (off or asleep) shows "No response from the TV yet" instead of a failure; it goes on when the TV is back.
- Update state and results are saved: a server restart no longer clears them.
- A failure now ends the request; Retry asks again.

#### Performance
- The page asks for progress every 2 seconds only while a TV is updating and the page is visible, every 30 seconds while only silent TVs wait, and not at all otherwise. The poll uses a small progress-only answer. The progress view is a separate small download, loaded only when a TV has an update to show.

#### Notes and limits
- TV app 1.1 reports download progress in quarters (0, 25, 50, 75 %) and does not report the wait for idle or the install itself; Zapp infers those steps.
- TV app 1.1 pauses for 6 hours after a failure: a Retry in that time starts when the pause ends. Update in the TV app's settings starts at once.

### 1.1-dev5: get the TV app from GitHub

#### Features
- Settings > TV app > Get new versions from GitHub (admins, web): Automatic Off (default), Download new versions (checks once a day and stores a newer APK) or Download and update TVs (also asks every TV with an older app to update; each TV installs when idle, with a confirm on the TV).
- Check now runs the same check at once and shows the result. The card shows the last check (time, version, or the error).
- The source repository is a setting (owner/name on github.com); the default is the public Zapp TV app repository.

#### Improvements
- Manual upload stays as a fallback. Per-TV Update and Update all are unchanged.

#### Notes and limits
- A release must ship `zapp-tv-<version>.apk`, `zapp-tv-<version>.apk.sha256` and `zapp-tv-<version>.json` with `{"versionName", "versionCode"}` (or a `versionCode: N` line in its notes). Without the version code or the checksum nothing is stored and the card says why. Drafts and pre-releases are skipped.
- Zapp only talks to GitHub over HTTPS (api.github.com and the release download hosts), without a login, and only when Automatic is on or Check now is pressed. First automatic check 5 minutes after start, then about every 24 hours.
- The download must match the release's sha256 and size, be a zip and stay under 80 MB. A version code at or below the stored one is skipped (never a downgrade). One check at a time, never during an upload.
- The last check result is kept in memory: a restart clears it.

### 1.1-dev4: update the TV app from Zapp

#### Features
- Settings > TV app (admins, web): upload a signed Zapp TV APK with its version name and code. Zapp shows the stored version, size and checksum, keeps the newest and the previous upload, and can remove them.
- Settings > Devices shows each TV's app version and the newer one available, an Update button per TV and Update all, and live status (downloading, verifying, waiting for confirm on the TV, installed, failed).
- TVs ask Zapp for a newer app, download it from Zapp (resumable) and report progress. The server never reaches into a TV.

#### Improvements
- The "TV app older" hint also compares against the uploaded APK.

#### Notes and limits
- Each TV needs "Install unknown apps" allowed once for Zapp TV, and Android asks for a confirm on the TV. The TV picks the moment (e.g. idle); nothing stops playback.
- Upload cap 80 MB. Zapp checks that the file is a zip and computes its sha256; the TV checks the signing certificate.
- Update requests and status are kept in memory: a server restart clears them.
- Needs a TV app build that supports server updates.

### 1.1-dev3: Settings layout fills the page

#### Improvements
- Playback is now 3 cards: Player (tiles, latency, skip step, autoplay, trailers), Intro and credits (skip buttons, auto-skip) and Audio and subtitles (languages, subtitle size and background). The two columns balance instead of one tall card with an empty right side.
- On the web each group uses 1 or 2 columns by the room there is, at any window width (2 once each column gets about 440 px, so mid-size windows get 2 too). A group with a single card spans the full width.
- Every card in a group has the same gap, also cards that load on demand. The page may grow a bit wider on large screens.

#### Notes and limits
- CSS only: no new scripts or scroll listeners. No setting changed, moved group or changed who can see it. TVs keep the single column; there the skip-button lines now come after the trailer lines.

### 1.1-dev2: Settings regrouped

#### Improvements
- Settings now has 6 groups, in this order: Playback, Home and content, Look and layout, Accounts and services, Profiles and access, System and data.
- Home and content holds TV launcher rows, hidden items, channel collections, smart rows and followed teams. Accounts and services holds Trakt, online subtitles, provider order, EPG time offset and the channel profile.
- A group with nothing to show for you (e.g. Accounts and services for a kid profile or a non-admin on a TV) is hidden with its index button, so the index never jumps to an empty group.
- Each group has a stable id (`set-play`, `set-content`, `set-look`, `set-services`, `set-people`, `set-system`). The index buttons still jump in place (the app uses hash routes, so these are not URL links).
- On narrow screens and phones the group pills stay on top while you scroll (one row, swipe sideways). Wide screens keep the left index column; TVs keep the plain row.

#### Notes and limits
- No setting moved in or out of what you can see: admin, kid, TV and web-only rules are unchanged. Cards still load on demand.

### 1.1-dev1: channel profile

#### Features
- Settings > Channel profile (admins, web): limit Zapp to one Dispatcharr channel profile, or keep all channels (the default). Live, the guide, favourites and reminders show only that profile's channels, on the web and on TVs.

#### Improvements
- A change of the profile's channels in Dispatcharr is picked up by the change watch, so lists reload on their own.
- Switching the profile reloads channels and the guide in the background; open browsers and TVs refetch.

#### Notes and limits
- Recordings of channels outside the profile stay visible and playable.
- Favourites, hidden marks, reminders and collections of channels outside the profile are kept, just not shown. They come back when you switch to all channels.
- A profile that is gone, empty or unreadable falls back to all channels (logged).

## 1.0 (2026-12-14)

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
- Request bodies are size-checked before they are read, on every route (sign-in included).
- Device tokens in media URLs (`?dt=`) are blanked in the access log.
- Signed external-player links read their query the same way the route does (no encoded second `mode`).
- Downloaded subtitles are cleaned in linear time (no slow regex on hostile files).
- Kid profiles: a "slot busy" message never names a recording that is not marked kid OK, a report can only name a channel the kid can see, and leaving a recording checks the kid rule too.
- A recording slot ask can be answered only by the viewer whose stream it would stop, or by the main profile / an admin.
- A "contains" series rule needs at least 4 characters (8 when it covers every channel).

### Performance
- Guide without per-cell sticky layers, lazy descriptions, smaller TV buffers, a windowed D-pad grid.
- Catalog builds and TMDB writes run in a worker thread, logos are warmed in the background, and the guide refresh pauses while the tab is hidden.

### Fixes
- Many fixes from audit rounds: sync never wipes favourites on a lost mirror, EPG times normalised to UTC, a stuck database lock heals itself, VOD seek start guards, CSP test coverage, and more.
- Kid profiles start the status poll again (sync status falls back to a read when the full sync is refused).
- A player away from the guide still sees a recording slot ask: the existing status poll carries a small signal, no new poll.
- The live player's REC dot turns on and off on time, and the Recordings page moves a card to In progress when it starts.
- Recordings cards without a poster: square picture area, the status chip is no longer cut off.
- Live now: two games on one channel no longer clash.
- Importing all profiles maps each file profile to one profile at most (a name clash makes "Name (2)"), so a replace import never wipes one with another.
- Report fixes: apply and undo run one at a time, so undo always restores the state before the fix.
- Unlinking Trakt while its token refreshes stays unlinked.
- Deleting a series rule never brings back a skipped duplicate, and a lost Dispatcharr answer no longer loses hand-made recordings.
- Out-of-range ISO dates are refused instead of a server error.
- The image now includes `LICENSE` and `THIRD_PARTY_NOTICES.md`; `npm test` works on Node 22.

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
