"""VOD id remap (0.6-dev75, DB v10): Dispatcharr deletes VOD titles and makes them again under new ids (its VOD
cleanup after an M3U refresh). Zapp's user rows keep the old ids: Watch later, liked, Continue watching (resume),
History (plays, history_hidden, cw.hidden), probe badges (vod_quality), ep_keys. Without a remap they die.

run() runs inside the index build (catalog._build), after every page is stored and BEFORE the build deletes the
rows it did not see (seen < stamp): those stale rows are the only place their name / year / tmdb id are still kept.

Match (old stale row -> one row seen in this build, same kind), first tier that answers:
  1. tmdb_id: one candidate; several (copies of one title) -> same name key, then same quality badge; still
     several -> ambiguous (no remap, the name tier is not tried either).
  2. name key + year: unique (key, year); a candidate with another tmdb id is never the same title.
  3. provider stream id: not possible, Dispatcharr's list serializer has no relation stream ids (skipped).
Ambiguous or no match: nothing moves, nothing is deleted. A stale title that user rows still point at stays as a
"pending" vod_remap row (new NULL, its name / year / tmdb id kept), tried again at every later build.
Ids user rows point at that are in no index row (already orphaned) are remapped through a known vod_remap row;
once per kind after v10 (meta remap.rescued.<kind>) also by the names the rows were logged under (resume / plays
names, the movie info cache): name (+ year when known), unique only.

Writes: one short transaction (BEGIN IMMEDIATE) on the caller's connection; all reads (match work) happen before
it. Idempotent: a second run finds nothing to move. Episode ids: not in the list API; series id rows (resume /
plays sid, ep_keys) move with the series, the episode ids themselves move when that series' episode list loads
(shows.py relink(): ep_keys / names give season + episode).

AerioTV progress (aerio_progress) is never written here: read-side remap only (dev76).
"""
import json
import logging
import re
import sqlite3
import time

from . import db as dbm

log = logging.getLogger("zapp.remap")

WORD = re.compile(r"[\W_]+")
TAIL_YEAR = re.compile(r"^(.+) ((?:19|20)\d\d)$")
EP_SE = re.compile(dbm.EP_SE, re.I)
KEEP = 365 * 86400  # matched vod_remap rows kept this long (404 backstop, audit); pending ones while referenced
RESCUED = "remap.rescued."  # meta key prefix: the one-time name rescue of orphaned rows ran for this kind
TABLE = {"movie": "movies", "series": "series"}


def ensure(conn):
    """v10 tables on a bare connection (tests); no-op once migrated."""
    for st in dbm.V10_TABLES:
        conn.execute(st)


def nkey(sname, year=None) -> str:
    """Match key from a name-sort key (catalog._sname: clean title, no article, lower case, no accents): words
    only; a trailing year equal to `year` dropped ("doctor who the giggle 2023" == "Doctor Who: The Giggle")."""
    k = " ".join(WORD.sub(" ", sname or "").split())
    if year:
        m = TAIL_YEAR.match(k)
        if m and int(m.group(2)) == year:
            k = m.group(1)
    return k


def name_keys(name, year=None):
    """[(key, year)] to try for a logged name (resume / plays / info cache): with the year given, else the year at
    the end of the name ("Movie.Title.2023"), then the full name with no year."""
    from .catalog import _sname  # lazy: catalog imports remap

    k = nkey(_sname(name or "", year))
    if not k:
        return []
    if year:
        return [(k, year)]
    m = TAIL_YEAR.match(k)
    out = [(m.group(1), int(m.group(2)))] if m else []
    return out + [(k, None)]


class Index:
    """Candidates (rows seen in this build): (id, sname, year, tmdb_id, q)."""

    def __init__(self, rows):
        self.rows = rows
        self.by_tmdb = {}
        for r in rows:
            if r[3]:
                self.by_tmdb.setdefault(r[3], []).append(r)
        self._ky = None
        self._k = None

    def _keys(self):
        if self._ky is None:  # name keys only when some row needs the name tier
            self._ky, self._k, self.key = {}, {}, {}
            for r in self.rows:
                k = nkey(r[1], r[2])
                self.key[r[0]] = k
                self._ky.setdefault((k, r[2]), []).append(r)
                self._k.setdefault(k, []).append(r)

    def pick(self, cs, key=None, q=None):
        """The one candidate of cs, narrowed by name key then quality badge; None when 0 or still several."""
        if len(cs) > 1 and key is not None:
            self._keys()
            n = [c for c in cs if self.key[c[0]] == key]
            cs = n or cs
        if len(cs) > 1:
            n = [c for c in cs if c[4] == q]
            cs = n or cs
        return cs[0][0] if len(cs) == 1 else None

    def match(self, sname, year, tmdb, q):
        """(new id, how) for an old title; (None, "ambiguous") / (None, None)."""
        key = nkey(sname, year)
        cs = self.by_tmdb.get(tmdb) if tmdb else None
        if cs:
            new = self.pick(cs, key, q)
            return (new, "tmdb") if new else (None, "ambiguous")
        if not key:
            return None, None
        self._keys()
        cs = [c for c in self._ky.get((key, year), ()) if not (tmdb and c[3] and c[3] != tmdb)]
        if not cs:
            return None, None
        new = self.pick(cs, None, q)
        return (new, "name") if new else (None, "ambiguous")

    def by_names(self, names):
        """Rescue: one id for logged names [(name, year)], or None (no match, ambiguous, or names disagree)."""
        self._keys()
        found = set()
        for name, year in names:
            for k, y in name_keys(name, year):
                cs = self._ky.get((k, y), ()) if y else self._k.get(k, ())
                if cs:
                    if len({c[0] for c in cs}) == 1:
                        found.add(cs[0][0])
                    break  # the most precise key that has candidates decides for this name
        return found.pop() if len(found) == 1 else None


# ---------- user rows pointing at ids of a kind ----------
def _q(conn, sql, *a):
    try:
        return conn.execute(sql, a).fetchall()
    except sqlite3.OperationalError:  # table not there (bare test DBs)
        return []


def _hidden_keys(conn):
    return [k for (k,) in _q(conn, "SELECT key FROM meta WHERE key LIKE '%cw.hidden'")
            if k == "cw.hidden" or k.endswith("/cw.hidden")]


def refs(conn, kind) -> dict:
    """{id: [(logged name, year)]} of every user row pointing at a movie / series id (names: for the rescue)."""
    out = {}

    def add(i, name=None, year=None):
        try:
            i = int(i)
        except (TypeError, ValueError):
            return
        lst = out.setdefault(i, [])
        if name and (name, year) not in lst:
            lst.append((name, year))

    for t in ("watchlater", "liked"):
        for (i,) in _q(conn, f"SELECT id FROM {t} WHERE kind = ?", kind):
            add(i)
    vq = "movie" if kind == "movie" else "series"
    for (i,) in _q(conn, "SELECT id FROM vod_quality WHERE kind = ?", vq):
        add(i)
    pre = kind + ":"
    for k in _hidden_keys(conn):
        for (v,) in _q(conn, "SELECT value FROM meta WHERE key = ?", k):
            try:
                d = json.loads(v)
            except (TypeError, ValueError):
                continue
            for key in d if isinstance(d, dict) else ():
                if key.startswith(pre):
                    add(key[len(pre):])
    if kind == "movie":
        for i, n in _q(conn, "SELECT item, name FROM resume WHERE kind = 'movie'"):
            add(i, n)
        for i, n in _q(conn, "SELECT DISTINCT item, name FROM plays WHERE kind = 'movie'"):
            add(i, n)
        for (i,) in _q(conn, "SELECT item FROM history_hidden WHERE kind = 'movie'"):
            add(i)
    else:
        for t in ("resume", "plays"):
            for sid, n in _q(conn, f"SELECT DISTINCT sid, name FROM {t} WHERE kind = 'episode' AND sid IS NOT NULL"):
                add(sid, (n or "").split(" · ")[0].strip() or None)
        for (sid,) in _q(conn, "SELECT DISTINCT sid FROM ep_keys WHERE sid IS NOT NULL"):
            add(sid)
    return out


# ---------- rewrite ----------
def _upsert_move(conn, table, key, cols, newer, kind_val):
    """Move rows of `table` (kind = kind_val) whose `key` column is an old id in _rm to the new id: a row already
    at the new id is kept unless the moved one is newer (`newer` column; None = keep the existing row). -> rows."""
    pk = {"resume": "profile_id, kind, item", "history_hidden": "profile_id, kind, item", "vod_quality": "kind, id",
          "watchlater": "profile_id, kind, id", "liked": "profile_id, kind, id"}[table]
    sel = ", ".join(f"m.new" if c == key else f"t.{c}" for c in cols)
    others = [c for c in cols if c not in pk.replace(" ", "").split(",")]
    if newer and others:
        conflict = (f"ON CONFLICT({pk}) DO UPDATE SET " + ", ".join(f"{c}=excluded.{c}" for c in others)
                    + f" WHERE excluded.{newer} > {table}.{newer}")
    else:
        conflict = f"ON CONFLICT({pk}) DO NOTHING"
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) SELECT {sel} FROM {table} t JOIN _rm m ON t.{key} = m.old "
                 f"WHERE t.kind = ? ORDER BY {'t.' + newer if newer else 'm.old'} {conflict}", (kind_val,))
    return conn.execute(f"DELETE FROM {table} WHERE kind = ? AND {key} IN (SELECT old FROM _rm)", (kind_val,)).rowcount


def _hidden_move(conn, pre, mapping) -> int:
    n = 0
    for k in _hidden_keys(conn):
        for (v,) in _q(conn, "SELECT value FROM meta WHERE key = ?", k):
            try:
                d = json.loads(v)
            except (TypeError, ValueError):
                continue
            if not isinstance(d, dict):
                continue
            out, hit = {}, 0
            for key, at in d.items():
                new = None
                if key.startswith(pre):
                    try:
                        new = mapping.get(int(key[len(pre):]))
                    except ValueError:
                        new = None
                if new is not None:
                    hit += 1
                    nk = f"{pre}{new}"
                    out[nk] = max(at, out.get(nk, at)) if isinstance(at, (int, float)) else at
                else:
                    out[key] = max(at, out[key]) if key in out and isinstance(at, (int, float)) else at
            if hit:
                n += hit
                conn.execute("UPDATE meta SET value = ? WHERE key = ?", (json.dumps(out, separators=(",", ":")), k))
    return n


def apply(conn, kind, mapping) -> dict:
    """Rewrite user rows old id -> new id ({old: new}) of kind movie / series / episode, inside the caller's
    transaction. -> {table: rows moved}."""
    if not mapping:
        return {}
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _rm (old INTEGER PRIMARY KEY, new INTEGER NOT NULL)")
    conn.execute("DELETE FROM _rm")
    conn.executemany("INSERT OR REPLACE INTO _rm (old, new) VALUES (?, ?)", list(mapping.items()))
    have = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    out = {}

    def did(t, n):
        if n:
            out[t] = out.get(t, 0) + n

    new_of = "(SELECT new FROM _rm WHERE old = {})"
    if kind in ("movie", "series"):
        for t in ("watchlater", "liked"):
            if t in have:
                did(t, _upsert_move(conn, t, "id", ("profile_id", "kind", "id", "added"), None, kind))
        if "vod_quality" in have:
            did("vod_quality", _upsert_move(conn, "vod_quality", "id", ("kind", "id", "flags", "probed"), "probed", kind))
    if kind == "movie":
        if "resume" in have:
            did("resume", _upsert_move(conn, "resume", "item",
                                       ("profile_id", "kind", "item", "sid", "name", "pos", "dur", "updated"),
                                       "updated", "movie"))
        if "history_hidden" in have:
            did("history_hidden", _upsert_move(conn, "history_hidden", "item", ("profile_id", "kind", "item", "at"),
                                               "at", "movie"))
        if "plays" in have:
            did("plays", conn.execute(
                f"UPDATE plays SET item = CAST({new_of.format('CAST(plays.item AS INTEGER)')} AS TEXT) "
                "WHERE kind = 'movie' AND CAST(item AS INTEGER) IN (SELECT old FROM _rm)").rowcount)
    elif kind == "series":
        for t in ("resume", "plays"):
            if t in have:
                did(t, conn.execute(f"UPDATE {t} SET sid = {new_of.format(t + '.sid')} WHERE kind = 'episode' "
                                    "AND sid IN (SELECT old FROM _rm)").rowcount)
        if "ep_keys" in have:
            did("ep_keys", conn.execute(f"UPDATE ep_keys SET sid = {new_of.format('ep_keys.sid')} "
                                        "WHERE sid IN (SELECT old FROM _rm)").rowcount)
    else:  # episode
        if "resume" in have:
            did("resume", _upsert_move(conn, "resume", "item",
                                       ("profile_id", "kind", "item", "sid", "name", "pos", "dur", "updated"),
                                       "updated", "episode"))
        if "history_hidden" in have:
            did("history_hidden", _upsert_move(conn, "history_hidden", "item", ("profile_id", "kind", "item", "at"),
                                               "at", "episode"))
        if "vod_quality" in have:
            did("vod_quality", _upsert_move(conn, "vod_quality", "id", ("kind", "id", "flags", "probed"), "probed",
                                            "episode"))
        if "plays" in have:
            did("plays", conn.execute(
                f"UPDATE plays SET item = CAST({new_of.format('CAST(plays.item AS INTEGER)')} AS TEXT) "
                "WHERE kind = 'episode' AND CAST(item AS INTEGER) IN (SELECT old FROM _rm)").rowcount)
        if "ep_keys" in have:
            conn.execute("INSERT OR IGNORE INTO ep_keys (id, sid, season, ep, at) SELECT m.new, e.sid, e.season, e.ep, "
                         "e.at FROM ep_keys e JOIN _rm m ON e.id = m.old")
            did("ep_keys", conn.execute("DELETE FROM ep_keys WHERE id IN (SELECT old FROM _rm)").rowcount)
    if "meta" in have:
        did("cw.hidden", _hidden_move(conn, kind + ":", mapping))
    conn.execute("DELETE FROM _rm")
    return out


def record(conn, kind, rows, now=None):
    """vod_remap rows [(old, new, how, name, year, tmdb_id)] (new None = pending); earlier rows pointing at an old
    id now follow it to its new id (chains stay one hop)."""
    now = now or time.time()
    done = [r for r in rows if r[1] is not None]
    conn.executemany("INSERT OR REPLACE INTO vod_remap (kind, old, new, how, at, name, year, tmdb_id) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(kind, o, n, h, now, nm, y, t) for o, n, h, nm, y, t in done])
    conn.executemany("INSERT OR IGNORE INTO vod_remap (kind, old, new, how, at, name, year, tmdb_id) "
                     "VALUES (?, ?, NULL, 'pending', ?, ?, ?, ?)",
                     [(kind, o, now, nm, y, t) for o, n, h, nm, y, t in rows if n is None])
    if done:  # one statement through a temp map (a per-row UPDATE is ~1 ms each on 10k rows)
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS _rc (old INTEGER PRIMARY KEY, new INTEGER NOT NULL)")
        conn.execute("DELETE FROM _rc")
        conn.executemany("INSERT OR REPLACE INTO _rc (old, new) VALUES (?, ?)", [(o, n) for o, n, *_ in done])
        conn.execute("UPDATE vod_remap SET new = (SELECT new FROM _rc WHERE old = vod_remap.new) "
                     "WHERE kind = ? AND new IN (SELECT old FROM _rc)", (kind,))
        conn.execute("DELETE FROM _rc")


def run(conn, kind, stamp, rescue=None) -> dict:
    """The build's remap for movie / series: stale rows (seen < stamp), pending rows, orphaned user rows -> rows
    seen in this build. rescue: also the one-time name rescue of orphaned rows (None: when not done yet for this
    kind). Reads first, then one write transaction. -> stats dict."""
    t0 = time.perf_counter()
    t = TABLE[kind]
    ensure(conn)
    if conn.in_transaction:
        conn.commit()
    if rescue is None:
        rescue = not _q(conn, "SELECT 1 FROM meta WHERE key = ?", RESCUED + kind)
    stale = conn.execute(f"SELECT id, name, sname, year, tmdb_id, q FROM {t} WHERE seen < ?", (stamp,)).fetchall()
    pend = conn.execute("SELECT old, name, year, tmdb_id FROM vod_remap WHERE kind = ? AND new IS NULL",
                        (kind,)).fetchall()
    known = dict(conn.execute("SELECT old, new FROM vod_remap WHERE kind = ? AND new IS NOT NULL", (kind,)).fetchall())
    ref = refs(conn, kind)
    st = {"kind": kind, "stale": len(stale), "tmdb": 0, "name": 0, "ambiguous": 0, "nomatch": 0, "pending": 0,
          "known": 0, "rescued": 0, "orphans": 0, "rows": {}}
    seen_ids = set()
    if stale or pend or ref:
        cands = conn.execute(f"SELECT id, sname, year, tmdb_id, q FROM {t} WHERE seen >= ?", (stamp,)).fetchall()
        seen_ids = {r[0] for r in cands}
    else:
        cands = []
    idx = Index(cands)
    found = []  # (old, new, how, name, year, tmdb_id)
    stale_ids = set()
    for i, name, sname, year, tmdb, q in stale:
        stale_ids.add(i)
        new, how = idx.match(sname, year, tmdb, q)
        if new is not None:
            st[how] += 1
            found.append((i, new, how, name, year, tmdb))
        else:
            st["ambiguous" if how == "ambiguous" else "nomatch"] += 1
            if i in ref:
                found.append((i, None, None, name, year, tmdb))  # pending: user rows still point at it
    from .catalog import _sname  # lazy: catalog imports remap

    drop_pend = []
    for old, name, year, tmdb in pend:
        if old in seen_ids:
            drop_pend.append(old)  # back in the index under its old id: nothing to move
            continue
        if old in stale_ids:
            continue  # its own stale row decides (and keeps it pending if unmatched)
        if old not in ref:
            drop_pend.append(old)  # nobody points at it any more
            continue
        new, how = idx.match(_sname(name or "", year), year, tmdb, None)
        if new is not None:
            st[how] += 1
            found.append((old, new, how, name, year, tmdb))
    done = {r[0] for r in found} | {o for o, *_ in pend}
    orphans = [i for i in ref if i not in seen_ids and i not in stale_ids and i not in done]
    st["orphans"] = len(orphans)
    names = None
    for i in orphans:
        nk = known.get(i)
        if nk is not None and nk in seen_ids:
            st["known"] += 1
            found.append((i, nk, "known", None, None, None))
            continue
        if not rescue:
            continue
        if names is None:
            names = _info_names(conn, orphans) if kind == "movie" else {}
        nm = ref[i] + names.get(i, [])
        new = idx.by_names(nm) if nm else None
        if new is not None:
            st["rescued"] += 1
            found.append((i, new, "rescue", nm[0][0], nm[0][1], None))
    mapping = {o: n for o, n, *_ in found if n is not None}
    st["pending"] = sum(1 for r in found if r[1] is None)
    t1 = time.perf_counter()
    conn.execute("BEGIN IMMEDIATE")
    try:
        st["rows"] = apply(conn, kind, mapping)
        record(conn, kind, found)
        if drop_pend:
            conn.executemany("DELETE FROM vod_remap WHERE kind = ? AND old = ? AND new IS NULL",
                             [(kind, o) for o in drop_pend])
        conn.execute("DELETE FROM vod_remap WHERE kind = ? AND new IS NOT NULL AND at < ?", (kind, time.time() - KEEP))
        if rescue:
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (RESCUED + kind, str(time.time())))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    st["mapped"] = len(mapping)
    st["ids"] = list(mapping)  # old ids that moved (main.py drops their cached answers; not shown anywhere)
    st["at"] = time.time()
    st["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    st["tx_ms"] = round((time.perf_counter() - t1) * 1000, 1)
    return st


def _info_names(conn, ids) -> dict:
    """{movie id: [(name, year)]} from the movie info cache (vod.py `vodinfo:<id>`), for orphaned ids only."""
    out = {}
    keys = [f"vodinfo:{i}" for i in ids]
    for n in range(0, len(keys), 500):
        part = keys[n:n + 500]
        for k, v in _q(conn, f"SELECT key, value FROM cache WHERE key IN ({','.join('?' * len(part))})", *part):
            try:
                d = json.loads(v)
                out[int(k.split(":", 1)[1])] = [(d["name"], d.get("year") if isinstance(d.get("year"), int) else None)]
            except (TypeError, ValueError, KeyError):
                pass
    return out


def run_path(path, kind, stamp, rescue=None) -> dict:
    """run() on a short connection of its own (worker thread): the shared write connection is never held."""
    c = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        c.execute(f"PRAGMA busy_timeout = {dbm.STATS_BUSY_MS}")
        return run(c, kind, stamp, rescue)
    finally:
        c.close()


def episodes(conn, sid, eps) -> dict:
    """shows.py: the episode list of series sid just loaded ([{"id", "s", "n"}]). Episode rows of this series whose
    episode id is not in it (the series was made again: new episode ids) move to the episode with the same season
    + episode number (ep_keys, then the "S1 E2" of resume / plays names). No match: left alone. -> {old: new}."""
    ids = {e["id"] for e in eps}
    have = {r[0] for r in _q(conn, "SELECT item FROM resume WHERE kind = 'episode' AND sid = ?", sid)}
    have |= {int(r[0]) for r in _q(conn, "SELECT DISTINCT item FROM plays WHERE kind = 'episode' AND sid = ?", sid)
             if str(r[0]).isdigit()}
    gone = have - ids
    if not gone:
        return {}
    byse = {}
    for e in eps:
        byse.setdefault((e["s"], e["n"]), e["id"])
    se = {}
    for i, s, n in _q(conn, "SELECT id, season, ep FROM ep_keys WHERE sid = ?", sid):
        if i in gone and s is not None and n is not None:
            se[i] = (s, n)
    for t in ("resume", "plays"):
        for item, name in _q(conn, f"SELECT item, name FROM {t} WHERE kind = 'episode' AND sid = ?", sid):
            m = EP_SE.search(name or "")
            if m and str(item).isdigit() and int(item) in gone:
                se.setdefault(int(item), (int(m.group(1)), int(m.group(2))))
    mapping = {o: byse[k] for o, k in se.items() if k in byse and byse[k] != o}
    if not mapping:
        return {}
    in_tx = conn.in_transaction
    try:
        rows = apply(conn, "episode", mapping)
        record(conn, "episode", [(o, n, "eplist", None, None, None) for o, n in mapping.items()])
        if not in_tx:
            conn.commit()
    except sqlite3.Error:
        if not in_tx:
            conn.rollback()
        raise
    log.info("series %s: %d episode ids moved to the new episode list (%s)", sid, len(mapping), rows)
    return mapping


# ---------- read side (0.6-dev76): the 404 backstop and AerioTV progress ----------
HOPS = 8  # chains stay one hop (record()); a longer walk is cut here, a cycle never loops


def resolve(conn, kind, old):
    """Current id of a title Dispatcharr made again: vod_remap old -> new (walked, cycle safe), or None. Movies /
    series: the last id of the walk that is in the index now (a later hop not built yet is skipped). Episodes have
    no index: the end of the walk. A few primary key reads; only on a 404 path."""
    path, cur = [], old
    for _ in range(HOPS):
        r = _q(conn, "SELECT new FROM vod_remap WHERE kind = ? AND old = ? AND new IS NOT NULL", kind, cur)
        if not r or r[0][0] == cur or r[0][0] == old or r[0][0] in path:
            break
        cur = r[0][0]
        path.append(cur)
    t = TABLE.get(kind)
    if not t:
        return path[-1] if path else None
    for i in reversed(path):
        if _q(conn, f"SELECT 1 FROM {t} WHERE id = ?", i):
            return i
    return None


def _walk(m, i):
    seen = {i}
    for _ in range(HOPS):
        n = m.get(i)
        if n is None or n in seen:
            break
        seen.add(n)
        i = n
    return i


def aerio(conn, rows, eps=None):
    """AerioTV progress rows (kind, item, sid, season, ep, pos, dur, updated, done) with the ids Zapp knows now:
    vod_remap for movies, series (sid) and episodes; an episode id still unknown follows its season + episode in
    the series' episode list when eps(sid) has one in memory ({(season, ep): id}, never a request). Only Zapp's
    local copy (aerio_progress) gets these ids: AerioTV's App Data is never written. Newer rows win a clash."""
    if not rows:
        return rows
    m = {k: dict(_q(conn, "SELECT old, new FROM vod_remap WHERE kind = ? AND new IS NOT NULL", k))
         for k in ("movie", "series", "episode")}
    if not any(m.values()) and eps is None:
        return rows
    out, lists = [], {}
    for r in rows:
        kind, item, sid, season, ep = r[:5]
        if kind == "movie":
            item = _walk(m["movie"], item)
        elif kind == "episode":
            sid = _walk(m["series"], sid) if sid is not None else sid
            ni = _walk(m["episode"], item)
            if ni == item and eps is not None and sid is not None and season is not None and ep is not None:
                if sid not in lists:
                    b = eps(sid)
                    lists[sid] = (b, set(b.values())) if b else None
                hit = lists[sid]
                if hit and item not in hit[1]:
                    ni = hit[0].get((season, ep), item)
            item = ni
        out.append((kind, item, sid, season, ep, *r[5:]))
    out.sort(key=lambda r: r[7] or 0)  # INSERT OR REPLACE: the newest row of a clash lands last
    return out
