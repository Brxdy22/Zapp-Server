# Database migrations

Zapp keeps everything in one SQLite file (`/data/zapp.db`). Its schema version is SQLite's
`PRAGMA user_version`. On startup `db.connect()` calls `db.migrate()`, which runs every migration the
file has not had yet, in order.

- `MIGRATIONS` in `backend/zapp/db.py` is an ordered list of functions. Entry N (1-based) moves the DB
  from version N-1 to N. `db.VERSION = len(MIGRATIONS)`.
- Each step runs in its own transaction (`BEGIN IMMEDIATE`) together with its `PRAGMA user_version = N`.
  If it raises, that step rolls back, the error is logged and startup fails. The DB stays at N-1.
- A DB with a higher version than the code knows (a downgrade) is left alone, with a warning.
- **Version 1 (`_m1_baseline`)** is the whole schema as of 0.5. It is idempotent
  (`CREATE ... IF NOT EXISTS` plus add-column-if-missing), so it also upgrades every older DB, which
  starts at version 0 whatever columns it already has.

- **Version 2 (`_m2_profiles`, 0.5 profiles)** adds `profiles` with the Default profile (id 1) and a
  `profile_id` on `favourites`, `watchlater`, `liked`, `resume` (part of the primary key: these tables are
  rebuilt and every row copied into profile 1), `plays` and `devices` (new column, default 1), plus the indexes
  `resume_profile (profile_id, updated)` and `plays_profile_start (profile_id, start)`. Dashboard layouts of
  profile N (not 1) live in `meta` under `p<N>/dashboard.layout...`; profile 1 keeps the old keys. AerioTV
  progress (`aerio_progress`) has no profile: it counts for profile 1 only. The v2 table shapes are frozen inside
  `db.py` (`_V2_TABLES`), so later edits of the module schemas never change what v2 does.

- **Version 3 (`_m3_login`, 0.5 Dispatcharr login)** adds `sessions` (id, hash = SHA-256 of the cookie token,
  uid / username / level of the Dispatcharr user, remember, created, last_seen, agent) and deletes the PIN lock's
  `auth.pin` and `auth.secret` from `meta`. **One way:** an older Zapp (v2 code) on a v3 DB leaves it alone and
  runs with **no lock at all** (it finds no PIN). To roll back with the PIN, restore a DB backup taken before
  the upgrade, or set the PIN again in the old version.

- **Version 4 (`_m4_hidden`, 0.6 hidden channels)** adds the per-profile hidden channel / group tables and
  `chan_keys`. Additive: an older Zapp ignores them.

- **Version 5 (`_m5_clean_sname`, 0.6-dev41 name sort)** recomputes `movies.sname` / `series.sname` from the clean
  display title (`titles.clean`), so tags such as `NF - ` or `4K-NF - ` no longer decide the A-Z order. Data only:
  no new column or index (`sname` already backs every name / year / rating index); `name` and `fname` stay raw.
  Reversible: an older Zapp on a v5 DB leaves the version alone, sorts by the clean keys until its next index
  rebuild writes raw keys back. Going forward again after such a rollback, the keys come back clean at the next
  rebuild (daily) since v5 does not run twice.

- **Version 6 (`_m6_discovery`, 0.6-dev43 VOD discovery groundwork)** is additive only, one transaction:
  - `movies.q` / `series.q` (TEXT): the quality badge of the name (`titles.clean`, `"4K"` or NULL), filled for the
    rows that have one and written by every index build from then on. Index `<table>_q_added (q, added)`.
  - `movies.trend` / `series.trend` (INTEGER): TMDB trending rank (1 = top, NULL = not trending), for the Trending
    sort. Empty until the trending fetch ships (dev46). Index `<table>_trend (trend)`.
  - `tmdb_text.coll_id` (INTEGER): TMDB collection id, NULL for old rows, captured by the theme text fill going
    forward (no backfill). Index `tmdb_text_coll (kind, coll)`: collections are keyed by name.
  - Tables `collections` (key, name, n, y0, y1, art, pop, coll_id: TMDB collections with 2+ library titles, rebuilt
    by the theme sync when it differs), `vod_quality` (probe badges, later) and `history_hidden` (History remove
    tombstones, later). The table shapes are frozen in `db.py` (`V6_TABLES`, `V6_INDEXES`).

  Reversible: an older Zapp (dev41 / dev42) on a v6 DB leaves the version alone and ignores the new columns and
  tables; its writes name their columns, so the new ones keep their default (NULL). After such a rollback and an
  upgrade again, `q` may be stale for renamed titles until the next index rebuild (daily) rewrites it; `coll_id`
  is NULL for rows the old fill wrote.
- **Version 7 (`_m7_certs`, 0.6-dev50 kid VOD cap)** adds table `vod_cert` (US age ratings per TMDB id). Additive.
- **Version 8 (`_m8_chancolls`, 0.6-dev59 channel collections)** adds `chan_colls (profile_id, coll_id, name,
  pos)` and `chan_coll_items (profile_id, coll_id, uuid, pos)` (keyed by the Dispatcharr channel uuid; a uuid
  Dispatcharr no longer lists is kept). CREATE IF NOT EXISTS only, shapes frozen in `db.py` (`V8_TABLES`).
  Reversible: dev58 (v7 code) on a v8 DB logs "newer than this Zapp", leaves the version alone and ignores the
  tables; the collections are back when dev59+ runs again.

- **Version 9 (`_m9_device_app`, 0.6-dev68 TV app version)** adds the column `devices.app` (TEXT, NULL until
  the TV reports a version through `X-Zapp-App` or its `ZappTV/<v>` user agent). Additive: dev67 (v8 code) on
  a v9 DB logs "newer than this Zapp" and ignores the column (its INSERTs name their columns).
- **Version 10 (`_m10_remap`, 0.6-dev75 VOD id remap)** adds `vod_remap (kind, old, new, how, at, name, year,
  tmdb_id)` and `ep_keys (id, sid, season, ep, at)` plus index `plays_sid`; `ep_keys` is seeded from AerioTV
  progress and the "S1 E2" in resume / plays names. Shapes frozen in `db.py` (`V10_TABLES`). The migration itself
  is additive, but from dev75 on every index build rewrites user rows (Watch later, liked, resume, plays, History
  hide marks, Continue watching hide marks, probe badges) from old Dispatcharr VOD ids to new ones (`remap.py`).
  Rollback to dev74: the tables are ignored and the rewritten rows stay valid (new ids), but the rewrite is one
  way; to get the exact old rows back, restore the DB backup taken before the first dev75 start.
- **Version 11 (`_m11_reports`, 0.6-dev139 Report a problem)** adds table `reports` (id, pid, src, cid, ch_uuid, kind,
  note, facts JSON, n, kid, status, action, undo JSON, created, updated, by) and indexes `reports_key (cid, kind,
  status, updated)` (merge lookup) and `reports_updated (updated)` (list order, 90-day prune on start). Shape frozen
  in `db.py` (`V11_TABLES`). Additive: dev138 (v10 code) on a v11 DB logs "newer than this Zapp" and ignores it.

- **Version 12 (`_m12_device_cfg`, 1.1.4-dev1 server-pushed TV config)** adds the column `devices.tvcfg` (TEXT, JSON
  of one TV's config override; NULL = follow the all-TVs default kept in `meta` key `tv.cfg`). Additive: 1.1.3 (v11
  code) on a v12 DB logs "newer than this Zapp" and ignores the column.

## Add a migration

1. Write a function at the end of the migrations block in `db.py`:

   ```python
   def _m3_example(conn):
       """0.6: an example column."""
       conn.execute("ALTER TABLE resume ADD COLUMN extra INTEGER NOT NULL DEFAULT 0")
   ```

2. Append it to `MIGRATIONS`. Never edit, reorder or remove an entry that has shipped in an image.
   Fix a mistake with a new migration.
3. Use `conn.execute()` only: no `executescript()` (it commits first and breaks the transaction) and no
   `conn.commit()` inside the function. For a multi-statement script, loop over `_stmts(script)`.
4. Keep it fast. It runs before the server answers. Backfill a large table in one `UPDATE`, or move the
   slow part to a background job.
5. Also update the matching `CREATE TABLE IF NOT EXISTS` in the module that owns the table (catalog,
   stats, playback, devices, settings). Modules still run their own schema for unit tests on bare
   connections, and a fresh DB must end up with the same shape either way.
6. Add a test in `backend/tests/test_migrations.py` that builds a DB at the old version, migrates it,
   and checks the data.

## Check a live DB

```sh
sqlite3 /data/zapp.db 'PRAGMA user_version'
```

Before a release with a migration, test it on a copy of the live DB: start a temporary container on
another port with the copy mounted as `/data`.
