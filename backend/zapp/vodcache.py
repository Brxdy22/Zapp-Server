"""VOD disk cache, stage 1: the files on disk. One sparse file per (account, stream id) with the byte intervals it
holds; size cap, free-space floor, retention. Off unless VOD_CACHE=1 (from_env returns None then).

<dir>/<title folder>/<hash>.bin (sparse, mode 600) + <hash>.json. Files of different accounts are never spliced: each
has its own, in the folder of their title: "Name (year) [id]" or "Show S01E02 [e<id>]" (the id keeps same-named titles
apart), the id alone while the name is unknown (vodjobs.Downloads.name_folders renames it). Renames keep open
descriptors valid. A folder goes with its last file. Records an older version left in <dir> itself are moved in at load.
A file in use (refs) is never deleted; a pinned one (Download for later) only by age, by hand, or once watched.
Watched titles leave early (vodjobs.Downloads.drop_watched): `born` (when the record was made) is what tells a watch
of this copy from an older one, so a rewatch that fails or stops early keeps its file."""
import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
import unicodedata
from pathlib import Path

log = logging.getLogger("zapp.vodcache")

GB = 1 << 30
NAME_MAX = 150  # bytes of a title in a folder name (the file system allows 255, the id comes on top)


def title_of(m: dict) -> str:
    """The folder title of a metadata dict ("" unknown): m["folder"] (episodes), else name + year."""
    if "folder" in m:
        return m["folder"] or ""
    name, year = str(m.get("name") or "").strip(), m.get("year")
    if name and year and f"({year})" not in name:
        name = f"{name} ({year})"
    return name


def folder_name(title: str, mid) -> str:
    """One safe path component: no separators or control characters, no leading / trailing dots, capped."""
    t = "".join(" " if c in "/\\" or unicodedata.category(c).startswith("C") else c for c in str(title or ""))
    t = " ".join(t.split()).encode()[:NAME_MAX].decode(errors="ignore").strip(" .")
    if mid is None:
        return t or "unknown"
    return f"{t} [{mid}]" if t else str(mid)


# ---------- byte intervals: sorted, disjoint [start, end) lists ----------
def add(iv: list, a: int, b: int):
    """Merge [a, b) into iv (in place)."""
    if b <= a:
        return
    i = 0
    while i < len(iv) and iv[i][1] < a:
        i += 1
    j = i
    while j < len(iv) and iv[j][0] <= b:
        a, b = min(a, iv[j][0]), max(b, iv[j][1])
        j += 1
    iv[i:j] = [[a, b]]


def end_of(iv: list, p: int) -> int:
    """End of the present run holding byte p, else p (p is missing)."""
    for a, b in iv:
        if a <= p < b:
            return b
        if a > p:
            break
    return p


def gap_from(iv: list, p: int, total: int):
    """First missing byte at or after p, else the first one of the file; None when complete."""
    for q in (p, 0):
        q = end_of(iv, q) if q < total else total
        if q < total:
            return q
    return None


class Entry:
    def __init__(self, path: Path, account, stream_id, total: int, ext: str = "", mid=None, iv=None, used=None,
                 pinned: bool = False, born=None, title: str = ""):
        self.title = title  # "": not known yet, the folder is named by id
        self.path = path  # .bin
        self.account, self.stream_id, self.total, self.ext, self.mid = account, stream_id, total, ext, mid
        self.iv = iv or []
        self.used = used or time.time()
        self.born = born or time.time()  # a record without it (older version): from now
        self.pinned = pinned
        self.refs = 0  # readers + fetcher attached now
        self.dead = False
        self.fd = None
        self.fetcher = None  # set by vodfetch

    @property
    def key(self):
        return (self.account, self.stream_id)

    def present(self) -> int:
        return sum(b - a for a, b in self.iv)

    @property
    def complete(self) -> bool:
        return len(self.iv) == 1 and self.iv[0][0] == 0 and self.iv[0][1] >= self.total

    def end(self, p: int) -> int:
        return end_of(self.iv, p)

    def _open(self) -> int:
        if self.fd is None:
            self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        return self.fd

    def read(self, p: int, n: int) -> bytes:
        return os.pread(self._open(), n, p)

    def write(self, p: int, data: bytes):
        data = memoryview(data)[:max(0, self.total - p)]
        fd, done = self._open(), 0
        while done < len(data):
            done += os.pwrite(fd, data[done:], p + done)
        add(self.iv, p, p + len(data))

    def meta(self) -> dict:
        return {"account": self.account, "stream_id": self.stream_id, "total": self.total, "ext": self.ext,
                "mid": self.mid, "iv": self.iv, "used": self.used, "pinned": self.pinned,
                "born": self.born, "title": self.title}

    def save(self, sync: bool = False):
        """Atomic. sync: the data first (a power cut never leaves claimed bytes that were not written)."""
        if self.dead:
            return
        if sync and self.fd is not None:
            os.fdatasync(self.fd)
        write_json(self.path.with_suffix(".json"), self.meta())

    async def flush(self):
        """save(sync=True) without holding up the loop: the intervals as of now, the data synced, then written."""
        if self.dead or self.fd is None:
            return
        o = {**self.meta(), "iv": [list(x) for x in self.iv]}
        fd = os.dup(self.fd)  # the entry may be closed while the thread syncs
        try:
            await asyncio.to_thread(os.fdatasync, fd)
        finally:
            os.close(fd)
        if not self.dead:
            write_json(self.path.with_suffix(".json"), o)

    def close(self):
        fd, self.fd = self.fd, None
        if fd is not None:
            os.close(fd)

    def release(self):
        self.refs -= 1
        if self.refs <= 0:
            self.refs = 0
            self.close()


def write_json(path: Path, o):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", opener=lambda p, f: os.open(p, f, 0o600)) as fh:
        json.dump(o, fh)
    os.replace(tmp, path)


class Store:
    def __init__(self, root: Path, cap: int = 60 * GB, keep_free: int = 50 * GB, days: float = 3):
        self.root = Path(root)
        self.cap, self.keep_free, self.days = cap, keep_free, days
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)
        self.entries: dict = {}  # (account, stream_id) -> Entry
        self._load()

    def _folders(self) -> list:
        return [p for p in self.root.iterdir() if p.is_dir() and not p.is_symlink()]

    def _migrate(self):
        """Records directly in the root (the flat layout) move into their title folder: renames, nothing is read or
        fetched again. The data file first: a stop in between is finished at the next start."""
        for j in list(self.root.glob("*.json")):
            if j.name == "jobs.json":
                continue
            try:
                d = json.loads(j.read_text())
                to = self.root / folder_name(d.get("title"), d.get("mid"))
                to.mkdir(mode=0o700, exist_ok=True)
                b = j.with_suffix(".bin")
                if b.exists():
                    os.replace(b, to / b.name)
                os.replace(j, to / j.name)
            except (OSError, ValueError, AttributeError) as ex:
                log.warning("cache record not moved (%s)", type(ex).__name__)

    def _load(self):
        self._migrate()
        keep = set()
        for j in self.root.glob("*/*.json"):
            try:
                d = json.loads(j.read_text())
                b = j.with_suffix(".bin")
                size = b.stat().st_size
                iv = [[a, min(e, size)] for a, e in d["iv"] if a < min(e, size)]  # never claim past the file
                e = Entry(b, d["account"], d["stream_id"], int(d["total"]), d.get("ext") or "", d.get("mid"), iv,
                          d.get("used"), bool(d.get("pinned")), d.get("born"), d.get("title") or "")
            except (OSError, ValueError, KeyError, TypeError) as ex:
                log.warning("dropping a bad cache record (%s)", type(ex).__name__)
                continue
            self.entries[e.key] = e
            keep |= {j, b}
        for d in [self.root, *self._folders()]:
            for p in d.iterdir():
                if p not in keep and p != self.root / "jobs.json" and p.suffix in (".bin", ".json", ".tmp") \
                        and not p.is_dir():
                    p.unlink(missing_ok=True)
            if d != self.root:
                self._rmdir(d)

    def _rmdir(self, d: Path):
        if d != self.root:
            try:
                d.rmdir()  # only when empty
            except OSError:
                pass

    def _path(self, account, stream_id, total, title: str = "", mid=None) -> Path:
        h = hashlib.sha256(f"{account}\0{stream_id}\0{total}".encode()).hexdigest()[:32]
        return self.root / folder_name(title, mid) / f"{h}.bin"

    def name(self, e: Entry, title: str):
        """Move an entry into the folder of its title."""
        if e.dead or not title:
            return
        old, new = e.path, self.root / folder_name(title, e.mid) / e.path.name
        if new != old:
            new.parent.mkdir(mode=0o700, exist_ok=True)
            if old.exists():
                os.replace(old, new)
            if old.with_suffix(".json").exists():
                os.replace(old.with_suffix(".json"), new.with_suffix(".json"))
            e.path = new
            self._rmdir(old.parent)
        e.title = title
        e.save()

    def get(self, account, stream_id):
        return self.entries.get((account, stream_id))

    def complete_for(self, mid):
        """A complete file of this title, else None."""
        for e in self.entries.values():
            if e.mid == mid and e.complete:
                return e
        return None

    def open(self, account, stream_id, total: int, ext: str = "", mid=None, pinned: bool = False, title: str = ""):
        """The entry of this file, made if it fits; None: no room (play it without the cache). A record with
        another size is a different file: dropped."""
        e = self.entries.get((account, stream_id))
        if e is not None and e.total != total:
            self.drop(e)
            e = None
        missing = total - (e.present() if e else 0)
        if total <= 0 or not self.make_room(total, missing, e):
            return None
        if e is None:
            e = Entry(self._path(account, stream_id, total, title, mid), account, stream_id, total, ext, mid,
                      title=title)
            e.path.parent.mkdir(mode=0o700, exist_ok=True)
            e.path.unlink(missing_ok=True)
            self.entries[e.key] = e
        e.pinned = e.pinned or pinned
        e.used = time.time()
        e.save()
        return e

    def _claim(self, e: Entry) -> int:
        """Bytes an entry holds against the cap: a file being filled or pinned counts in full."""
        return e.total if e.refs or e.pinned else e.present()

    def disk_free(self) -> int:
        return shutil.disk_usage(self.root).free

    def make_room(self, total: int, missing: int, skip=None) -> bool:
        """Evict (unpinned, unused, oldest first) until a file of `total` bytes with `missing` still to write fits
        the cap and the free-space floor. Nothing is deleted when even everything evictable would not be enough."""
        others = [e for e in self.entries.values() if e is not skip]
        claimed = sum(self._claim(e) for e in others)
        pending = sum(e.total - e.present() for e in others if e.refs or e.pinned)
        free = self.disk_free() - pending
        old = sorted((e for e in others if not e.refs and not e.pinned), key=lambda e: e.used)
        gone = sum(e.present() for e in old)
        if claimed - gone + total > self.cap or free + gone - missing < self.keep_free:
            return False
        for e in old:
            if claimed + total <= self.cap and free - missing >= self.keep_free:
                break
            n = e.present()
            self.drop(e)
            claimed, free = claimed - n, free + n
        return True

    def drop(self, e: Entry):
        """Delete the files. An open descriptor stays valid for whoever still reads it (entry marked dead)."""
        e.dead = True
        if self.entries.get(e.key) is e:
            del self.entries[e.key]
        e.path.unlink(missing_ok=True)
        e.path.with_suffix(".json").unlink(missing_ok=True)
        e.path.with_suffix(".json.tmp").unlink(missing_ok=True)
        self._rmdir(e.path.parent)
        if not e.refs:
            e.close()

    def sweep(self, keep=(), now: float | None = None):
        """Retention: files not used for `days` go (pinned too). keep: keys with a download still to do."""
        now = time.time() if now is None else now
        for e in list(self.entries.values()):
            if not e.refs and e.key not in keep and now - e.used > self.days * 86400:
                log.info("cache: %s expired", e.mid)
                self.drop(e)

    def clear(self) -> int:
        n = 0
        for e in list(self.entries.values()):
            if not e.refs:
                self.drop(e)
                n += 1
        return n

    def stats(self) -> dict:
        return {"used_gb": round(sum(e.present() for e in self.entries.values()) / GB, 2), "files": len(self.entries),
                "cap_gb": round(self.cap / GB, 1), "free_gb": round(self.disk_free() / GB, 1),
                "keep_free_gb": round(self.keep_free / GB, 1), "days": self.days}


def _num(name: str, default: float) -> float:
    try:
        v = float(os.environ.get(name, "") or default)
        return v if v >= 0 else default
    except ValueError:
        return default


def from_env(data_dir: Path):
    """The Store when VOD_CACHE=1, else None. Never on a tmpfs: <data>/vod-cache."""
    if os.environ.get("VOD_CACHE", "0").strip().lower() not in ("1", "on", "true", "yes"):
        return None
    try:
        return Store(Path(data_dir) / "vod-cache", int(_num("VOD_CACHE_GB", 60) * GB),
                     int(_num("VOD_CACHE_FREE_GB", 50) * GB), _num("VOD_CACHE_DAYS", 3))
    except OSError as e:
        log.warning("VOD cache off: %s", type(e).__name__)
        return None
