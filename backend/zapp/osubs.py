"""dev114 (F6): online subtitle search for VOD (movies + episodes).

Key: set by an admin (Settings > Online subtitles), stored in the settings table under KEY_ROW (not a known
settings key, so GET /api/settings, state export and import never carry it; replace-import keeps it). The API
answers only {"set": bool}. Never logged. No key = the feature is off (info has no `osubs`, routes say 404).

Flow: the player asks search (provider by tmdb / imdb id, else name + year, + season / episode), the viewer picks
one, the server downloads it (fixed provider hosts, size cap, timeout), checks the zip (no path traversal, entry
and size caps, exactly one subtitle file used), decodes (BOM / utf-8 / cp1252 / latin-1), turns SRT or WebVTT into
a clean WebVTT (tags other than i/b/u and every {\\ass} override stripped, cue + size caps) off the event loop and
caches it under DATA_DIR/osubs/<id>.vtt (LRU: MAX_FILES / MAX_BYTES). The title's cached subs and this profile's
remembered pick ride on the VOD info body (one indexed read). Kid profiles: cached subs + pick only, no search,
no download.
"""
import asyncio
import hashlib
import io
import json
import logging
import re
import time
import zipfile
from pathlib import Path

import httpx

from . import subprov

log = logging.getLogger("zapp.osubs")

KEY_ROW = "osubs.key"
_KEY = re.compile(r"[A-Za-z0-9_\-]{8,128}")
_LANG = re.compile(r"[a-z]{2}(?:-[a-z]{2})?")
_ID = re.compile(r"[0-9a-f]{16}")
LANGS_MAX = 3
MAX_FILES = 400
MAX_BYTES = 40 * 1024 * 1024
FILE_MAX = 1024 * 1024  # one subtitle file, uncompressed
ENTRIES_MAX = 40
CUES_MAX = 6000
LIST_MAX = 6  # cached subs of one title shown in the menu
SEARCH_TTL = 600
SEARCH_KEEP = 100
SUB_EXT = (".srt", ".vtt")

SCHEMA = """
CREATE TABLE IF NOT EXISTS osubs (id TEXT PRIMARY KEY, title TEXT NOT NULL, lang TEXT, name TEXT, hi INTEGER,
  size INTEGER, used REAL);
CREATE INDEX IF NOT EXISTS osubs_title ON osubs (title, used);
CREATE TABLE IF NOT EXISTS osub_pick (pid INTEGER, title TEXT, id TEXT, PRIMARY KEY (pid, title));
"""


class SubError(Exception):
    """code: off | kid | bad | big | pack | empty | key | down."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


# ---------- pure helpers ----------
def ok_key(v) -> bool:
    return isinstance(v, str) and bool(_KEY.fullmatch(v))


def clean_langs(raw) -> list:
    out = []
    for x in (raw or "").lower().split(","):
        x = x.strip()
        if _LANG.fullmatch(x) and x not in out:
            out.append(x)
    return out[:LANGS_MAX]


def title_key(mid) -> str:
    """Player key (movie id int or 'e<id>') -> 'm<id>' / 'e<id>'."""
    return mid if isinstance(mid, str) else f"m{mid}"


def sub_id(title: str, ref: str) -> str:
    return hashlib.blake2s(f"{title}\0{ref}".encode(), digest_size=8).hexdigest()


def _safe_name(n: str) -> bool:
    return not (n.startswith(("/", "\\")) or "\\" in n or ".." in n.split("/") or "\0" in n or re.match(r"[A-Za-z]:", n))


def _ep_match(n: str, season, episode) -> bool:
    m = re.search(r"(?i)s(\d{1,2})[ ._-]?e(\d{1,3})|(\d{1,2})x(\d{1,3})", n.rsplit("/", 1)[-1])
    if not m:
        return False
    s, e = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
    return (season is None or int(s) == season) and int(e) == episode


def extract(data: bytes, season=None, episode=None) -> tuple[str, bytes]:
    """(file name, bytes) of the one subtitle file in a provider zip. Raises SubError bad / big / pack / empty."""
    if len(data) > subprov.ZIP_MAX:
        raise SubError("big")
    if not data.startswith(b"PK"):
        raise SubError("bad")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, ValueError, OSError):
        raise SubError("bad") from None
    if len(infos) > ENTRIES_MAX:
        raise SubError("bad")
    for i in infos:
        if not _safe_name(i.filename):
            raise SubError("bad")  # path traversal / absolute names: the whole archive is refused
    subs = [i for i in infos if not i.is_dir() and i.filename.lower().endswith(SUB_EXT)]
    if not subs:
        raise SubError("empty")
    if len(subs) > 1:
        hit = [i for i in subs if episode is not None and _ep_match(i.filename, season, episode)]
        if len(hit) != 1:
            raise SubError("pack")
        subs = hit
    i = subs[0]
    if i.file_size > FILE_MAX or i.flag_bits & 0x1:
        raise SubError("big" if i.file_size > FILE_MAX else "bad")  # encrypted entries refused
    try:
        with z.open(i) as f:
            b = f.read(FILE_MAX + 1)
    except (zipfile.BadZipFile, RuntimeError, OSError, NotImplementedError, EOFError):
        raise SubError("bad") from None
    if len(b) > FILE_MAX:
        raise SubError("big")
    return i.filename, b


def decode(b: bytes) -> str:
    if b.startswith(b"\xef\xbb\xbf"):
        return b[3:].decode("utf-8", "replace")
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16", "replace")
    for enc in ("utf-8", "cp1252"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("latin-1")


_TS = re.compile(r"^\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})\s*-->\s*(?:(\d{1,2}):)?(\d{1,2}):(\d{1,2})[,.](\d{1,3})")
# Linear on hostile text: a tag / ASS run stops at the next opener, so many "<" or "{\\" with no closer cost one
# pass, not one scan to the end per opener (downloaded files are untrusted).
_TAG = re.compile(r"<[^<>]*>")
_KEEP = re.compile(r"^</?(i|b|u)>$", re.I)
_ASS = re.compile(r"\{\\[^{}]*\}")
_CODE = re.compile(r"(?i)<(script|style)\b")
_CODE_END = {"script": re.compile(r"(?i)</script\s*>"), "style": re.compile(r"(?i)</style\s*>")}
CUE_MAX = 4096  # chars of one cue's text looked at (6 lines x 300 shown)


def _secs(h, m, s, ms) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def _drop_code(t: str) -> str:
    """<script>/<style> blocks out, one forward pass (an unclosed one is left for the tag strip)."""
    out = []
    pos = 0
    while True:
        m = _CODE.search(t, pos)
        if not m:
            break
        c = _CODE_END[m.group(1).lower()].search(t, m.end())
        if not c:
            break
        out.append(t[pos:m.start()])
        pos = c.end()
    out.append(t[pos:])
    return "".join(out)


def _clean_text(t: str) -> str:
    t = _drop_code(t[:CUE_MAX])
    t = _ASS.sub("", t)
    out = []
    pos = 0
    for m in _TAG.finditer(t):
        out.append(_esc(t[pos:m.start()]))
        tag = m.group(0)
        if _KEEP.match(tag):
            out.append(tag.lower())
        pos = m.end()
    out.append(_esc(t[pos:]))
    s = "".join(out)
    s = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s)
    lines = [x.strip()[:300] for x in s.split("\n")]
    lines = [x for x in lines if x and "-->" not in x][:6]
    return "\n".join(lines)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _ts(v: float) -> str:
    ms = int(round(v * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def to_vtt(text: str) -> str:
    """SRT or WebVTT text -> clean WebVTT (cue times + i/b/u only). Raises SubError empty when no cue."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = block.split("\n")
        k = next((j for j, l in enumerate(lines[:3]) if "-->" in l), -1)
        if k < 0:
            continue
        m = _TS.match(lines[k])
        if not m:
            continue
        a, b = _secs(*m.group(1, 2, 3, 4)), _secs(*m.group(5, 6, 7, 8))
        if not b > a or a > 86400:
            continue
        body = _clean_text("\n".join(lines[k + 1:]))
        if not body:
            continue
        cues.append((a, b, body))
        if len(cues) >= CUES_MAX:
            break
    if not cues:
        raise SubError("empty")
    cues.sort(key=lambda c: c[0])
    return "WEBVTT\n\n" + "\n\n".join(f"{_ts(a)} --> {_ts(b)}\n{t}" for a, b, t in cues) + "\n"


def convert(data: bytes, season=None, episode=None) -> str:
    """Provider zip -> WebVTT text (runs in a worker thread)."""
    _, raw = extract(data, season, episode)
    return to_vtt(decode(raw))


# ---------- service ----------
class OSubs:
    def __init__(self, conn, data_dir, provider: str = "subdl", transport=None):
        self.conn = conn
        self.dir = Path(data_dir) / "osubs"
        self.prov = subprov.PROVIDERS[provider]()
        self._transport = transport  # tests: httpx.MockTransport (no network)
        self._client = None
        self.found = {}  # (title, langs) -> (time, items)
        self.refs = {}  # title -> {ref: item} from its searches (download takes only these)
        self.busy = {}  # sub id -> running download future
        for s in SCHEMA.split(";"):
            if s.strip():
                conn.execute(s)
        conn.commit()
        self._key = self._read_key()
        for n in ("httpx", "httpcore"):  # their request lines carry the URL (the key is a query param): never below WARNING
            lg = logging.getLogger(n)
            if lg.level < logging.WARNING:  # NOTSET too: never inherit a lower root level
                lg.setLevel(logging.WARNING)

    # key (settings table row; never returned, never logged)
    def _read_key(self) -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (KEY_ROW,)).fetchone()
        try:
            v = json.loads(row[0]) if row else ""
        except ValueError:
            v = ""
        return v if ok_key(v) else ""

    @property
    def on(self) -> bool:
        return bool(self._key)

    def set_key(self, v: str):
        if v:
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (KEY_ROW, json.dumps(v)))
        else:
            self.conn.execute("DELETE FROM settings WHERE key=?", (KEY_ROW,))
        self.conn.commit()
        self._key = v
        self.found.clear()

    def status(self) -> dict:
        return {"set": self.on, "provider": self.prov.name}

    def client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=subprov.TIMEOUT, follow_redirects=False, trust_env=False,
                                             transport=self._transport, headers={"User-Agent": "Zapp"})
        return self._client

    async def close(self):
        if self._client is not None:
            await self._client.aclose()

    # cached subs of a title
    def listed(self, title: str) -> list:
        rows = self.conn.execute("SELECT id, lang, name, hi FROM osubs WHERE title=? ORDER BY used DESC LIMIT ?",
                                 (title, LIST_MAX)).fetchall()
        return [{"id": r[0], "lang": r[1] or "", "name": r[2] or "", "hi": bool(r[3])} for r in rows]

    def info_of(self, mid, pid, kid: bool):
        """The VOD info `osubs` field, or None (feature off and nothing cached: info unchanged)."""
        title = title_key(mid)
        lst = self.listed(title)
        if not self.on and not lst:
            return None
        row = self.conn.execute("SELECT id FROM osub_pick WHERE pid=? AND title=?", (pid, title)).fetchone()
        pick = row[0] if row and any(x["id"] == row[0] for x in lst) else None
        return {"search": self.on and not kid, "list": lst, "pick": pick}

    def set_pick(self, mid, pid, sid):
        title = title_key(mid)
        if sid is None:
            self.conn.execute("DELETE FROM osub_pick WHERE pid=? AND title=?", (pid, title))
        else:
            if not (isinstance(sid, str) and _ID.fullmatch(sid)) or self.conn.execute(
                    "SELECT 1 FROM osubs WHERE id=? AND title=?", (sid, title)).fetchone() is None:
                raise SubError("bad")
            self.conn.execute("INSERT OR REPLACE INTO osub_pick (pid, title, id) VALUES (?, ?, ?)", (pid, title, sid))
        self.conn.commit()

    def path_of(self, mid, sid):
        """Cached file of sub sid of this title (touches its LRU time), else None."""
        if not (isinstance(sid, str) and _ID.fullmatch(sid)):
            return None
        title = title_key(mid)
        if self.conn.execute("SELECT 1 FROM osubs WHERE id=? AND title=?", (sid, title)).fetchone() is None:
            return None
        self.conn.execute("UPDATE osubs SET used=? WHERE id=?", (time.time(), sid))
        self.conn.commit()
        return self.dir / f"{sid}.vtt"

    # search + download
    async def search(self, mid, q: dict, langs) -> list:
        if not self.on:
            raise SubError("off")
        title = title_key(mid)
        k = (title, ",".join(langs))
        hit = self.found.get(k)
        if hit and time.time() - hit[0] < SEARCH_TTL:
            return hit[1]
        try:
            items = await self.prov.search(self.client(), self._key, q, langs)
        except subprov.ProviderError as e:
            raise SubError("key" if e.code == "key" else "down") from None
        except (httpx.HTTPError, OSError) as e:
            log.warning("subtitle search: %s", type(e).__name__)
            raise SubError("down") from None
        if len(self.found) >= SEARCH_KEEP:
            self.found.pop(next(iter(self.found)))
        self.found[k] = (time.time(), items)
        refs = self.refs.setdefault(title, {})
        refs.update({x["ref"]: x for x in items})
        if len(refs) > 300:
            for r in list(refs)[:-300]:
                refs.pop(r, None)
        if len(self.refs) > SEARCH_KEEP:
            self.refs.pop(next(iter(self.refs)))
        return items

    async def get(self, mid, ref, q: dict) -> dict:
        """Download + convert + cache one search result of this title -> {id, lang, name, hi}."""
        if not self.on:
            raise SubError("off")
        title = title_key(mid)
        item = self.refs.get(title, {}).get(ref)
        if item is None or self.prov.dl_url(ref) is None:
            raise SubError("bad")  # only refs this title's own search returned
        sid = sub_id(title, ref)
        run = self.busy.get(sid)
        if run is not None:
            return await asyncio.shield(run)
        fut = asyncio.get_running_loop().create_future()
        self.busy[sid] = fut
        try:
            res = await self._get(title, sid, ref, item, q)
            fut.set_result(res)
            return res
        except Exception as e:
            fut.set_exception(e)
            fut.exception()
            raise
        finally:
            self.busy.pop(sid, None)

    async def _get(self, title, sid, ref, item, q):
        f = self.dir / f"{sid}.vtt"
        if self.conn.execute("SELECT 1 FROM osubs WHERE id=?", (sid,)).fetchone() and f.exists():
            self.conn.execute("UPDATE osubs SET used=? WHERE id=?", (time.time(), sid))
            self.conn.commit()
            return {"id": sid, "lang": item["lang"], "name": item["name"], "hi": item["hi"]}
        try:
            data = await asyncio.wait_for(self.prov.download(self.client(), ref), 30)
        except subprov.ProviderError as e:
            raise SubError("big" if e.code == "big" else "down") from None
        except (httpx.HTTPError, OSError, asyncio.TimeoutError) as e:
            log.warning("subtitle download: %s", type(e).__name__)
            raise SubError("down") from None
        vtt = await asyncio.to_thread(convert, data, q.get("season"), q.get("episode"))
        body = vtt.encode()
        await asyncio.to_thread(self._write, f, body)
        self.conn.execute("INSERT OR REPLACE INTO osubs (id, title, lang, name, hi, size, used) VALUES (?,?,?,?,?,?,?)",
                          (sid, title, item["lang"], item["name"], int(item["hi"]), len(body), time.time()))
        self.conn.commit()
        await asyncio.to_thread(self.trim)
        return {"id": sid, "lang": item["lang"], "name": item["name"], "hi": item["hi"]}

    def _write(self, f: Path, body: bytes):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(body)
        tmp.replace(f)

    def trim(self):
        """LRU: oldest used first out until <= MAX_FILES and <= MAX_BYTES (files + rows + picks)."""
        rows = self.conn.execute("SELECT id, size FROM osubs ORDER BY used DESC").fetchall()
        total, drop = 0, []
        for n, (sid, size) in enumerate(rows):
            total += size or 0
            if n >= MAX_FILES or total > MAX_BYTES:
                drop.append(sid)
        for sid in drop:
            try:
                (self.dir / f"{sid}.vtt").unlink(missing_ok=True)
            except OSError:
                pass
        if drop:
            ph = ",".join("?" * len(drop))
            self.conn.execute(f"DELETE FROM osubs WHERE id IN ({ph})", drop)
            self.conn.execute(f"DELETE FROM osub_pick WHERE id IN ({ph})", drop)
            self.conn.commit()
        return len(drop)


async def query_of(state, mid) -> dict:
    """Search query of a title: {kind, name, year, tmdb, imdb, season, episode} (ids when known)."""
    if isinstance(mid, str):
        e = await state.shows.episode(int(mid[1:]))
        if e is None:
            raise SubError("bad")
        tid = None
        info = state.shows.infos.get(e.get("sid")) if e.get("sid") else None
        if info:
            tid = info[1].get("tmdb_id")
        if not tid and e.get("sid"):
            row = state.db.execute("SELECT tmdb_id FROM series WHERE id=?", (e["sid"],)).fetchone()
            tid = row and row[0]
        return {"kind": "episode", "name": e.get("sname") or "", "year": e.get("year"), "tmdb": _num(tid),
                "imdb": None, "season": _num(e.get("s")), "episode": _num(e.get("n"))}
    m = (await state.vod._meta(mid))[0] or {}
    imdb = m.get("imdb_id")
    return {"kind": "movie", "name": m.get("name") or "", "year": _num(m.get("year")), "tmdb": _num(m.get("tmdb_id")),
            "imdb": imdb if isinstance(imdb, str) and re.fullmatch(r"tt\d{5,10}", imdb) else None}


def _num(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None
