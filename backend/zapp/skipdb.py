"""1.1.3: intro / recap / credits / post-credits marks for episodes from IntroDB (introdb.app, ODbL 1.0).

"Contains data from IntroDB (introdb.app), available under the ODbL."

Data: the IntroDB daily open-data dump (data.introdb.app/latest: manifest.json + segments.csv.gz +
segmentless.csv.gz), fetched once a day in the background, checked against the manifest (size + sha256), parsed
(exact header, row rules), and swapped into its own SQLite file (<data>/skipdb.db, not zapp.db: an import never
holds the main DB lock) in one transaction. Lookups are local indexed reads: no title, id or episode ever leaves
the network for a play. A failed or partial download / bad hash / bad header keeps the last good data (rollback).
No per-title read API calls, no submissions.

IDs: IntroDB is keyed by IMDb id + season + episode (TVDB aired order). Zapp knows the series TMDB id (+ the
provider's season / episode numbers, as osubs.query_of), so tmdb -> imdb comes from TMDB /tv/{id}/external_ids,
cached in ext_ids (hit 30 d, miss 1 d, error retried after 10 min, memory only). Provider numbering can differ from
TVDB (anime, specials, split seasons): such episodes get wrong or no marks; the sanity filter below catches the
grossest misses (length, place in the file).

marks(): never waits for the network. Unknown ext id -> the TMDB request starts in the background and the answer
says pending (the player asks once more a little later). Offline / no TMDB key / no dump: no DB marks, silently.
"""
import asyncio
import csv
import gzip
import hashlib
import io
import json
import logging
import re
import threading
import time
from pathlib import Path

import httpx

from . import db as dbm

log = logging.getLogger("zapp.skipdb")

CREDIT = "Contains data from IntroDB (introdb.app), available under the ODbL."
BASE = "https://data.introdb.app/latest/"
SEG_FILE, NONE_FILE = "segments.csv.gz", "segmentless.csv.gz"
SEG_HEAD = ["imdb_id", "is_movie", "season", "episode", "segment", "start_ms", "end_ms", "confidence",
            "submission_count", "updated_at"]
NONE_HEAD = ["imdb_id", "is_movie", "season", "episode", "segment", "updated_at"]
KIND = {"intro": "intro", "recap": "recap", "outro": "credits", "post-credits": "postcredits"}
# IntroDB's own accepted lengths (s)
LEN = {"intro": (5, 180), "recap": (5, 480), "credits": (5, 900), "postcredits": (5, 600)}
MIN_CONF = 0.5
MAX_GZ = 64 << 20  # a dump bigger than this is refused (today ~1.7 MB)
MAX_ROWS = 3_000_000
MIN_SHARE = 0.9  # parsed series rows / manifest rows below this (with movie rows counted) = partial: refused
IMDB = re.compile(r"^tt\d{5,10}$")
EVERY = 86400  # s between dump checks
RETRY = 3600  # s after a failed check
FIRST = 90  # s after start (empty table: 20 s)
EXT_TTL, EXT_MISS, EXT_ERR = 30 * 86400, 86400, 600
UA = "Zapp"  # generic client name (no version, no identity); the default python UAs are refused by the CDN

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS seg (imdb TEXT NOT NULL, s INTEGER NOT NULL, e INTEGER NOT NULL, type TEXT NOT NULL, "
    "start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, conf REAL, n INTEGER, PRIMARY KEY (imdb, s, e, type)) "
    "WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS absent (imdb TEXT NOT NULL, s INTEGER NOT NULL, e INTEGER NOT NULL, "
    "type TEXT NOT NULL, PRIMARY KEY (imdb, s, e, type)) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS ext_ids (tmdb INTEGER PRIMARY KEY, imdb TEXT, tvdb INTEGER, fetched REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)",
)


class DumpError(Exception):
    """A dump that must not replace the stored data (reason in args[0], no URLs)."""


def _int(v, lo, hi):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if lo <= n <= hi else None


def verify(blob: bytes, entry) -> None:
    """Manifest entry {name, bytes, sha256} vs the downloaded file: DumpError on any mismatch."""
    if not isinstance(entry, dict):
        raise DumpError("manifest")
    sha = entry.get("sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise DumpError("manifest")
    if isinstance(entry.get("bytes"), int) and entry["bytes"] != len(blob):
        raise DumpError("size")
    if hashlib.sha256(blob).hexdigest() != sha:
        raise DumpError("sha256")


def _rows(blob: bytes, head):
    if len(blob) > MAX_GZ:
        raise DumpError("too large")
    try:
        text = io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(blob)), encoding="utf-8", newline="")
        rd = csv.reader(text)
        if next(rd, None) != head:
            raise DumpError("header")
        for i, r in enumerate(rd):
            if i >= MAX_ROWS:
                raise DumpError("too many rows")
            yield r
    except (OSError, EOFError, UnicodeDecodeError, csv.Error) as e:
        raise DumpError(f"bad file ({type(e).__name__})") from None


def parse_segments(blob: bytes):
    """segments.csv.gz -> ([(imdb, s, e, type, start_ms, end_ms, conf, n)] series rows only, rows read in all).
    Movie rows and rows breaking a rule (id shape, numbers, unknown segment, start >= end, low confidence) are
    skipped; a wrong header or a broken gzip raises DumpError."""
    out, seen = [], 0
    for r in _rows(blob, SEG_HEAD):
        seen += 1
        if len(r) != len(SEG_HEAD) or r[1] != "f" or not IMDB.match(r[0]):
            continue
        k = KIND.get(r[4])
        s, e = _int(r[2], 0, 9999), _int(r[3], 0, 99999)
        a, b = _int(r[5], 0, 86_400_000), _int(r[6], 0, 86_400_000)
        if k is None or s is None or e is None or a is None or b is None or b <= a:
            continue
        try:
            conf = float(r[7]) if r[7] else 1.0
        except ValueError:
            continue
        if not conf >= MIN_CONF:
            continue
        out.append((r[0], s, e, k, a, b, round(conf, 3), _int(r[8], 0, 10**9)))
    return out, seen


def parse_absent(blob: bytes):
    """segmentless.csv.gz -> [(imdb, s, e, type)] (community says this part is not there), series only."""
    out = []
    for r in _rows(blob, NONE_HEAD):
        if len(r) != len(NONE_HEAD) or r[1] != "f" or not IMDB.match(r[0]):
            continue
        k = KIND.get(r[4])
        s, e = _int(r[2], 0, 9999), _int(r[3], 0, 99999)
        if k is not None and s is not None and e is not None:
            out.append((r[0], s, e, k))
    return out


def sane(kind, start, end, dur=0.0):
    """DB mark (s) vs the file: (start, end) kept / clamped, or None. Length within IntroDB's rules; with a known
    file duration: starts inside the file, end clamped to it, intro / recap start in the first half, credits /
    post-credits in the second half. Without one: intro / recap must start in the first 30 min."""
    lo, hi = LEN.get(kind, (0, 0))
    if not (0 <= start < end) or not (lo <= end - start <= hi):
        return None
    if dur and dur > 0:
        if start >= dur - 1:
            return None
        if end > dur + 5:  # well past the end: another cut of the episode
            return None
        end = min(end, dur)
        if end - start < lo:
            return None
        if kind in ("intro", "recap") and start > 0.5 * dur:
            return None
        if kind in ("credits", "postcredits") and start < 0.5 * dur:
            return None
    elif kind in ("intro", "recap") and start > 1800:
        return None
    return round(start, 1), round(end, 1)


def merge(chapters, db_marks):
    """Chapter marks win per type; DB marks fill the types the file does not mark. Each tagged src."""
    out, have = [], set()
    for m in chapters or []:
        if isinstance(m, dict) and m.get("type") in ("intro", "recap", "credits"):
            out.append({**m, "src": "chapter"})
            have.add(m["type"])
    for m in db_marks or []:
        if m["type"] not in have:
            out.append(m)
            have.add(m["type"])
    out.sort(key=lambda m: m["start"])
    return out


class SkipDb:
    def __init__(self, data_dir, tmdb=None, client=None):
        self.path = Path(data_dir) / "skipdb.db"
        self.tmdb = tmdb
        self.lock = threading.Lock()  # one writer at a time (import thread, ext id writes)
        self.conn = self._open()
        self.rd = self._open()  # reads only (WAL: never waits for the import)
        self.client = client
        self.inflight: dict[int, asyncio.Task] = {}
        self.err_until: dict[int, float] = {}
        self.task = None
        self.busy = False
        self.st = self._load_status()

    def _open(self):
        c = dbm.open_file(self.path, check_same_thread=False, timeout=10)  # synchronous=NORMAL
        c.execute("PRAGMA journal_mode=WAL")
        for st in SCHEMA:
            c.execute(st)
        c.commit()
        return c

    def _load_status(self):
        row = self.rd.execute("SELECT value FROM meta WHERE key='status'").fetchone()
        try:
            st = json.loads(row[0]) if row else {}
        except ValueError:
            st = {}
        return st if isinstance(st, dict) else {}

    def status(self) -> dict:
        """Server tab: {rows, date (dump time), ok (last good check), at (last try), err (reason or null)}."""
        s = self.st
        return {"rows": s.get("rows", 0), "date": s.get("date"), "ok": s.get("ok"), "at": s.get("at"),
                "err": s.get("err"), "busy": self.busy}

    def _save_status(self, conn, **kw):
        self.st = {**self.st, **kw}
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('status', ?)", (json.dumps(self.st),))

    # ---------- dump import ----------
    def start(self):
        if self.task is None:
            self.task = asyncio.ensure_future(self._loop())

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except BaseException:
                pass
        for t in list(self.inflight.values()):
            t.cancel()
        if self.client is not None:
            await self.client.aclose()
        self.conn.close()
        self.rd.close()

    async def _loop(self):
        await asyncio.sleep(FIRST if self.st.get("rows") else 20)
        while True:
            ok = await self.refresh()
            await asyncio.sleep(EVERY if ok else RETRY)

    def _http(self):
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10), headers={"User-Agent": UA},
                                            follow_redirects=True)
        return self.client

    async def refresh(self) -> bool:
        """One dump check. True: data up to date (new import or unchanged). Never raises."""
        if self.busy:
            return False
        self.busy = True
        now = time.time()
        try:
            c = self._http()
            r = await c.get(BASE + "manifest.json", headers={"User-Agent": UA})
            if r.status_code != 200:
                raise DumpError(f"manifest HTTP {r.status_code}")
            try:
                man = r.json()
            except ValueError:
                raise DumpError("manifest") from None
            files = {f.get("name"): f for f in (man.get("files") or []) if isinstance(f, dict)} \
                if isinstance(man, dict) else {}
            if SEG_FILE not in files:
                raise DumpError("manifest")
            sha = files[SEG_FILE].get("sha256"), (files.get(NONE_FILE) or {}).get("sha256")
            date = str(man.get("generated_at") or "")[:25] or None
            if list(sha) == self.st.get("sha") and self.st.get("rows"):
                await asyncio.to_thread(self._mark_ok, now)
                return True
            blobs = {}
            for name in (SEG_FILE, NONE_FILE):
                if name not in files:
                    continue
                f = await c.get(BASE + name, headers={"User-Agent": UA})
                if f.status_code != 200:
                    raise DumpError(f"{name} HTTP {f.status_code}")
                verify(f.content, files[name])
                blobs[name] = f.content
            n = await asyncio.to_thread(self.import_blobs, blobs, files[SEG_FILE].get("rows"), date, list(sha), now)
            log.info("IntroDB dump %s imported: %d episode marks", date or "?", n)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never str(e) of an httpx error (holds the URL); DumpError text is ours
            why = e.args[0] if isinstance(e, DumpError) and e.args else type(e).__name__
            log.warning("IntroDB dump: %s (last good data kept)", why)
            try:
                await asyncio.to_thread(self._mark_err, now, str(why)[:80])
            except Exception:
                pass
            return False
        finally:
            self.busy = False

    def _mark_ok(self, now):
        with self.lock:
            self._save_status(self.conn, ok=now, at=now, err=None)
            self.conn.commit()

    def _mark_err(self, now, why):
        with self.lock:
            self._save_status(self.conn, at=now, err=why)
            self.conn.commit()

    def import_blobs(self, blobs, rows_hint=None, date=None, sha=None, now=None) -> int:
        """Parse + swap in one transaction (thread). DumpError / any failure: rollback, old data stays."""
        segs, seen = parse_segments(blobs[SEG_FILE])
        if isinstance(rows_hint, int) and rows_hint > 0 and seen < MIN_SHARE * rows_hint:
            raise DumpError("partial file")
        if not segs:
            raise DumpError("no rows")
        absent = parse_absent(blobs[NONE_FILE]) if NONE_FILE in blobs else []
        now = now or time.time()
        with self.lock:
            c = self.conn
            try:
                c.execute("BEGIN IMMEDIATE")
                c.execute("DELETE FROM seg")
                c.execute("DELETE FROM absent")
                c.executemany("INSERT OR REPLACE INTO seg VALUES (?, ?, ?, ?, ?, ?, ?, ?)", segs)
                c.executemany("INSERT OR REPLACE INTO absent VALUES (?, ?, ?, ?)", absent)
                self._save_status(c, rows=len(segs), date=date, sha=sha, ok=now, at=now, err=None)
                c.commit()
            except BaseException:
                c.rollback()
                self.st = self._load_status()
                raise
        return len(segs)

    # ---------- lookups ----------
    def lookup(self, imdb, s, e) -> tuple[list, list]:
        """([{type, start, end (s), conf, n}], [absent types]) for one episode (local read)."""
        if not imdb:
            return [], []
        rows = self.rd.execute("SELECT type, start_ms, end_ms, conf, n FROM seg WHERE imdb=? AND s=? AND e=?",
                               (imdb, s, e)).fetchall()
        none = [r[0] for r in self.rd.execute("SELECT type FROM absent WHERE imdb=? AND s=? AND e=?",
                                              (imdb, s, e))]
        return [{"type": t, "start": a / 1000, "end": b / 1000, "conf": c, "n": n} for t, a, b, c, n in rows], none

    def ext_cached(self, tmdb_id):
        """(imdb or None, known): known False = not cached / expired (a fetch is due)."""
        row = self.rd.execute("SELECT imdb, fetched FROM ext_ids WHERE tmdb=?", (tmdb_id,)).fetchone()
        if not row:
            return None, False
        ttl = EXT_TTL if row[0] else EXT_MISS
        return row[0], time.time() - row[1] < ttl

    def _ext_put(self, tmdb_id, imdb, tvdb):
        with self.lock:
            self.conn.execute("INSERT OR REPLACE INTO ext_ids (tmdb, imdb, tvdb, fetched) VALUES (?, ?, ?, ?)",
                              (tmdb_id, imdb, tvdb, time.time()))
            self.conn.commit()

    async def _ext_fetch(self, tmdb_id):
        tm = self.tmdb
        try:
            r = await tm.api.get(f"/tv/{tmdb_id}/external_ids")
            if r.status_code == 200:
                d = r.json()
                d = d if isinstance(d, dict) else {}
                imdb = d.get("imdb_id") if isinstance(d.get("imdb_id"), str) and IMDB.match(d["imdb_id"]) else None
                tvdb = d.get("tvdb_id") if isinstance(d.get("tvdb_id"), int) else None
                await asyncio.to_thread(self._ext_put, tmdb_id, imdb, tvdb)
            elif r.status_code == 404:
                await asyncio.to_thread(self._ext_put, tmdb_id, None, None)
            else:
                if r.status_code == 429:
                    tm.backoff(10)
                self.err_until[tmdb_id] = time.time() + EXT_ERR
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never str(e): the request URL can hold the TMDB key
            log.warning("TMDB external ids: %s", type(e).__name__)
            self.err_until[tmdb_id] = time.time() + EXT_ERR
        finally:
            self.inflight.pop(tmdb_id, None)

    def imdb_of(self, tmdb_id):
        """(imdb or None, pending). Starts the TMDB request in the background when due; never waits."""
        if not tmdb_id:
            return None, False
        imdb, fresh = self.ext_cached(tmdb_id)
        if fresh:
            return imdb, False
        tm = self.tmdb
        if tm is None or not getattr(tm, "on", False) or time.time() < self.err_until.get(tmdb_id, 0):
            return imdb, False  # stale value (or none) is still used
        if len(self.err_until) > 2000:
            self.err_until.clear()
        if tmdb_id not in self.inflight:
            self.inflight[tmdb_id] = asyncio.ensure_future(self._ext_fetch(tmdb_id))
        return imdb, imdb is None

    def marks(self, tmdb_id, s, e, dur=0.0) -> dict:
        """{marks: [{type, start, end, src: introdb}], none: [types], pending: bool} for an episode."""
        imdb, pending = self.imdb_of(tmdb_id)
        if imdb is None or s is None or e is None:
            return {"marks": [], "none": [], "pending": pending}
        rows, none = self.lookup(imdb, s, e)
        out = []
        for m in rows:
            se = sane(m["type"], m["start"], m["end"], dur)
            if se:
                out.append({"type": m["type"], "start": se[0], "end": se[1], "src": "introdb"})
        out.sort(key=lambda m: m["start"])
        have = {m["type"] for m in out}
        return {"marks": out, "none": sorted(t for t in set(none) if t not in have), "pending": pending}
