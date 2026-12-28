"""VOD disk cache, stage 1: the files on disk. One sparse file per (account, stream id) with the byte intervals it
holds; size cap, free-space floor, retention. Off unless VOD_CACHE=1 (from_env returns None then).

<dir>/<hash>.bin (sparse, mode 600) + <hash>.json. Files of different accounts are never spliced: each has its own.
A file in use (refs) is never deleted; a pinned one (Download for later) only by age or by hand."""
import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger("zapp.vodcache")

GB = 1 << 30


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
                 pinned: bool = False):
        self.path = path  # .bin
        self.account, self.stream_id, self.total, self.ext, self.mid = account, stream_id, total, ext, mid
        self.iv = iv or []
        self.used = used or time.time()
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
                "mid": self.mid, "iv": self.iv, "used": self.used, "pinned": self.pinned}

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

    def _load(self):
        keep = set()
        for j in self.root.glob("*.json"):
            if j.name == "jobs.json":
                continue
            try:
                d = json.loads(j.read_text())
                b = j.with_suffix(".bin")
                size = b.stat().st_size
                iv = [[a, min(e, size)] for a, e in d["iv"] if a < min(e, size)]  # never claim past the file
                e = Entry(b, d["account"], d["stream_id"], int(d["total"]), d.get("ext") or "", d.get("mid"), iv,
                          d.get("used"), bool(d.get("pinned")))
            except (OSError, ValueError, KeyError, TypeError) as ex:
                log.warning("dropping a bad cache record (%s)", type(ex).__name__)
                continue
            self.entries[e.key] = e
            keep |= {j.name, b.name}
        for p in self.root.iterdir():
            if p.name not in keep and p.name != "jobs.json" and p.suffix in (".bin", ".json", ".tmp"):
                p.unlink(missing_ok=True)

    def _path(self, account, stream_id, total) -> Path:
        h = hashlib.sha256(f"{account}\0{stream_id}\0{total}".encode()).hexdigest()[:32]
        return self.root / f"{h}.bin"

    def get(self, account, stream_id):
        return self.entries.get((account, stream_id))

    def complete_for(self, mid):
        """A complete file of this title, else None."""
        for e in self.entries.values():
            if e.mid == mid and e.complete:
                return e
        return None

    def open(self, account, stream_id, total: int, ext: str = "", mid=None, pinned: bool = False):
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
            e = Entry(self._path(account, stream_id, total), account, stream_id, total, ext, mid)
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
