"""Watch history (My Zapp > History, 0.6-dev48): GET /api/history?page=, POST /api/history/remove, /clear.

One row per movie / episode the active profile really watched, newest first. Sources, merged per
(kind, item) (the same title from several sources = one row, its latest time):
  - Zapp's play log (plays: >= HIST_MIN s in total, live left out),
  - AerioTV progress (aerio_progress, default profile only, like Continue watching),
  - Zapp resume rows still in progress (a title playing now, before its play row is logged).
Batch marks (mark watched / unwatched) write resume rows at 0 or at the end: those never add a row.
Episodes are one row each (per episode, not per series): Mark unwatched and Remove act on that episode.
The watched share comes from playback.merged() (the same state as the card marks).

Remove / Clear write tombstones (history_hidden, DB v6): the row stays hidden while the tombstone is newer
than its latest activity, so an AerioTV sync that still has the item never brings it back; playing it again
(a newer play / report) shows it again. playback._merged honours the same tombstones (Continue watching,
played marks). AerioTV's own data on the server is never touched.

Snappy: the key list is built once per profile (one grouped plays query + the merged rows, indexed) and
memoised (HIST_TTL, dropped on any progress change); a page resolves art for its 50 rows only, from the
local tables (Playback.art cache), never TMDB / Dispatcharr.
"""
import time

from .playback import RES_MAX, TINY_POS, _ep_label, _sname
from .profiles import DEFAULT
from .titles import disp

HIST_MIN = 60  # s of total play before a title is in the history (zapping through stays out)
PAGE = 50
HIST_TTL = 15.0  # s: plays are logged when a play ends; a later read picks them up
TOMB_KEEP = 400 * 86400  # tombstones older than the play log (365 days) do nothing any more
REMOVE_MAX = 500  # items per remove call

SCHEMA = ("CREATE TABLE IF NOT EXISTS history_hidden (profile_id INTEGER NOT NULL, kind TEXT NOT NULL, "
          "item INTEGER NOT NULL, at REAL, PRIMARY KEY (profile_id, kind, item)) WITHOUT ROWID")


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


def build(plays, aerio, local, tomb):
    """History keys, newest first: [(kind, item, at, sid, name, season, ep)].
    plays: (kind, item, last stop, total secs, sid, name) grouped play log rows; aerio: aerio_progress rows
    (kind, item, sid, season, ep, pos, dur, updated, done); local: resume rows (kind, item, sid, name, pos, dur,
    updated); tomb: {(kind, item): hidden at}. Pure."""
    best = {}

    def put(kind, item, at, sid=None, name=None, season=None, ep=None):
        if kind not in ("movie", "episode") or item is None or not at:
            return
        k = (kind, item)
        o = best.get(k)
        if o is None:
            best[k] = [kind, item, at, sid, name, season, ep]
            return
        if at > o[2]:
            o[2] = at
        o[3] = o[3] or sid
        o[4] = o[4] or name
        o[5] = o[5] if o[5] is not None else season
        o[6] = o[6] if o[6] is not None else ep

    for kind, item, stop, secs, sid, name in plays:
        if (secs or 0) >= HIST_MIN:
            put(kind, _int(item), stop, sid, name)
    for kind, item, sid, season, ep, pos, dur, upd, done in aerio:
        if done or pos:  # a "next episode" placeholder (no position, not finished) is no watch
            put(kind, item, upd, sid, None, season, ep)
    for kind, item, sid, name, pos, dur, upd in local:
        if dur and TINY_POS <= (pos or 0) < dur * RES_MAX:  # a real report, not a batch mark (0 / the end)
            put(kind, item, upd, sid, name)
    out = [tuple(r) for r in best.values() if tomb.get((r[0], r[1]), -1) < r[2]]
    out.sort(key=lambda r: -r[2])
    return out


def share(r):
    """Watched share of a merged() row (1 = finished), or 0 when it has none."""
    if r is None:
        return 0
    if r[7]:
        return 1
    return round(min(1.0, r[4] / r[5]), 3) if r[5] else 0


class History:
    def __init__(self, pb):
        self.pb = pb
        self.st = pb.st
        with self.st.dblock:
            self.st.conn.execute(SCHEMA)  # the v6 migration made it; a bare test DB has none
            self.st.conn.commit()

    # ---------- worker thread ----------
    def _keys(self, pid):
        """(built at, keys, merged state {(kind, item): row}) of profile pid, memoised (HIST_TTL)."""
        pb = self.pb
        hit = pb.hist_memo.get(pid)
        now = time.time()
        if hit and now - hit[0] < HIST_TTL:
            return hit
        q = pb._q
        with self.st.dblock:
            plays = q("SELECT kind, item, MAX(stop), SUM(secs), MAX(sid), MAX(name) FROM plays "
                      "WHERE profile_id = ? AND kind IN ('movie', 'episode') GROUP BY kind, item", pid)
            aerio = q("SELECT kind, item, sid, season, ep, pos, dur, updated, done FROM aerio_progress") \
                if pid == DEFAULT else []
            local = q("SELECT kind, item, sid, name, pos, dur, updated FROM resume WHERE profile_id = ? "
                      "AND kind IN ('movie', 'episode')", pid)  # dev99: recordings ('rec') are no history title
            tomb = pb._tomb(pid)
            state = {(r[0], r[1]): r for r in pb._merged(pid)}
        hit = pb.hist_memo[pid] = (now, build(plays, aerio, local, tomb), state)
        return hit

    def page(self, pid=DEFAULT, n=0) -> dict:
        """{"rows", "page", "pages", "total", "now"}: one page (PAGE rows) of profile pid's history."""
        _, keys, state = self._keys(pid)
        pages = max(1, -(-len(keys) // PAGE))
        n = max(0, min(n, pages - 1))
        pb = self.pb
        shows = getattr(pb.s, "shows", None)
        rows = []
        with self.st.dblock:
            for kind, item, at, sid, name, season, ep in keys[n * PAGE:(n + 1) * PAGE]:
                m = state.get((kind, item))
                sid = sid or (m and m[2])
                c = {"kind": kind, "id": item, "at": int(at), "f": share(m)}
                if kind == "episode":
                    e = shows.eps.get(item) if shows else None
                    sid = sid or (e and e.get("sid"))
                    c["sid"] = sid
                    if e:
                        c["sub"] = f"S{e['s']}E{e['n']}" + (f" · {e['name']}" if e.get("name") else "")
                    else:
                        c["sub"] = _ep_label(name or (m and m[3])) or (f"S{season}E{ep}" if season or ep else "")
                    if name:
                        c["name"] = _sname(name)
                    ak = ("series", sid) if sid else None
                else:
                    if name:
                        c["name"] = name
                    ak = ("movie", item)
                if ak:
                    a = pb.art.get(ak)
                    if a is None:
                        a = pb.art[ak] = pb._resolve(ak)
                    for f in ("name", "year", "poster", "backdrop"):
                        if a.get(f) and not c.get(f):
                            c[f] = a[f]
                    if ak[0] == "series" and a.get("name"):
                        c["name"] = a["name"]  # the series' index name beats the play label
                rows.append(disp(c))
        return {"rows": rows, "page": n, "pages": pages, "total": len(keys), "now": int(time.time())}

    def remove(self, items, pid=DEFAULT):
        """Hide [(kind, id)] from the history (and Continue watching / marks) until played again."""
        _, keys, _ = self._keys(pid)
        last = {(k[0], k[1]): k[2] for k in keys}
        self._tombs([(k, i, last.get((k, i), 0)) for k, i in items], pid)

    def clear(self, pid=DEFAULT):
        """Hide the whole history of profile pid (until each title is played again). Count hidden."""
        _, keys, _ = self._keys(pid)
        self._tombs([(k[0], k[1], k[2]) for k in keys], pid)
        return len(keys)

    def _tombs(self, rows, pid):
        now = time.time()
        # at least just after the latest activity: an AerioTV clock a little ahead must not beat the tombstone
        data = [(pid, k, i, max(now, (at or 0) + 0.001)) for k, i, at in rows]
        with self.st.dblock:
            c = self.st.conn
            c.executemany("INSERT OR REPLACE INTO history_hidden (profile_id, kind, item, at) VALUES (?, ?, ?, ?)",
                          data)
            c.execute("DELETE FROM history_hidden WHERE at < ?", (now - TOMB_KEEP,))
            c.commit()
        self.pb._changed()
