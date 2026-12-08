"""Channel logos: fetched from Dispatcharr once, shrunk to guide size, cached
in memory and on disk. Source logos are often 100+ kB PNGs for a 34x24 px slot."""
import asyncio
import io
import logging
import time
from pathlib import Path

import httpx

from .body import Lru

log = logging.getLogger(__name__)

BOX = (128, 64)  # >= 2x the largest guide slot (44x24), aspect kept
DISK_TTL = 7 * 86400
MEM_MAX = 2000  # images kept in memory (LRU)
# "No image" (400/403/404) is asked again after MISS_STEPS[n] s, n = misses in a row (last step repeats).
# Short first: Dispatcharr answers 404 when it could not fetch a remote logo in time (read timeout 5 s; a
# thumbnail service that draws on first ask is often slower) and then holds that URL for 300 s, so the second
# try comes just after that. A logo gone for good costs one cheap 404 an hour.
MISS_STEPS = (60, 330, 900, 3600)
MISSING_TTL = MISS_STEPS[-1]  # longest "no image" hold (was 6 h before 0.6-dev71)
ERROR_TTL = 60  # other upstream errors (5xx, one timed out fetch): asked again after this
DOWN_RETRY = 10  # upstream unreachable (connect failed): misses answer "no image" at once for this long
UPSTREAM = 6  # logo fetches to Dispatcharr in flight at once (a burst of new thumbnails swamps the source)
# dev134 warming: after the channel list loads / changes, every channel logo not on disk (or near its DISK_TTL)
# is fetched in the background before anyone asks. Few at once (user fetches keep the other UPSTREAM slots).
WARM_CONC = 2
WARM_DELAY = 10  # s after the trigger (startup / a burst of channel refreshes settles first)
WARM_RETRY = (330, 900, 1800)  # s before the misses are tried again (first: just after Dispatcharr's 300 s hold)
WARM_AHEAD = 86400  # disk copies this close to DISK_TTL (or past it) are fetched again ahead of the user
WARM_EVERY = 3600  # same logo ids: a new pass (disk age check) at most this often
EXTS = ((".webp", "image/webp"), (".png", "image/png"), (".svg", "image/svg+xml"), (".img", None))

try:
    from PIL import Image
except Exception:  # Pillow missing: serve originals
    Image = None


def _shrink(data: bytes, ctype: str, box=BOX, quality=90):
    if Image is None or "svg" in ctype:
        return data, ctype
    try:
        with Image.open(io.BytesIO(data)) as im:
            if getattr(im, "is_animated", False):
                return data, ctype
            im.load()
            if im.width <= box[0] and im.height <= box[1] and len(data) < 8192:
                return data, ctype
            im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
            im.thumbnail(box, Image.LANCZOS)
            out = io.BytesIO()
            im.save(out, "WEBP", quality=quality, method=4)
            b = out.getvalue()
            return (b, "image/webp") if len(b) < len(data) else (data, ctype)
    except Exception:
        return data, ctype


class Logos:
    """Also used for VOD posters: other subdir, source path and box."""

    def __init__(self, dc, data_dir: Path, sub="logos", path="/api/channels/logos/{}/cache/", box=BOX, quality=90,
                 fetch=None, ttl=DISK_TTL, mem_max=MEM_MAX, upstream=UPSTREAM):
        """fetch: optional async (key) -> (status, bytes, content type) instead of Dispatcharr."""
        self.dc = dc
        self.fetch = fetch
        self.ttl = ttl
        self.mem_max = mem_max
        self.dir = data_dir / sub
        self.path = path
        self.box = box
        self.quality = quality
        self.mem = Lru(mem_max)  # lid -> (bytes, content type)
        self.missing = {}  # lid -> time to ask upstream again
        self.misses = {}  # lid -> "no image" answers in a row (MISS_STEPS)
        self.down_until = 0.0  # Dispatcharr unreachable: no fetch before this
        self.inflight = {}  # lid -> task: one upstream fetch per poster, however many askers
        self.pre = None  # prefetch limiter (made on first use, needs the running loop)
        self.upstream = upstream
        self.up = None  # upstream fetch limiter (made on first use)
        self.warm_task = None  # dev134: one warming pass at a time (warm())
        self.warm_set = None  # logo ids of the last pass
        self.warm_at = 0.0  # monotonic start of the last pass

    def _missing(self, lid) -> bool:
        t = self.missing.get(lid)
        if t is None:
            return False
        if time.time() < t:
            return True
        self.missing.pop(lid, None)
        return False

    def _disk_get(self, lid):
        for ext, ct in EXTS:
            p = self.dir / f"{lid}{ext}"
            try:
                if time.time() - p.stat().st_mtime < self.ttl:
                    data = p.read_bytes()
                    if ct is None:
                        ct, _, data = data.partition(b"\n")
                        ct = ct.decode()
                    return data, ct
            except OSError:
                continue
        return None

    def _disk_age(self, lid):
        """Age in s of the newest disk copy (expired ones too), None when there is none."""
        ages = []
        for ext, _ in EXTS:
            try:
                ages.append(time.time() - (self.dir / f"{lid}{ext}").stat().st_mtime)
            except OSError:
                continue
        return min(ages) if ages else None

    def _disk_put(self, lid, data, ct):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            ext = {"image/webp": ".webp", "image/png": ".png", "image/svg+xml": ".svg"}.get(ct)
            tmp = self.dir / f"{lid}.tmp"
            tmp.write_bytes(data if ext else ct.encode() + b"\n" + data)
            tmp.replace(self.dir / f"{lid}{ext or '.img'}")
        except OSError as e:
            log.warning("logo cache write failed: %s", e)

    def clear(self) -> int:
        """Settings tab (worker thread): drop memory + disk copies; refetched on demand. Files removed."""
        self.mem.clear()
        self.warm_set = None  # next channel load warms again
        self.missing.clear()
        self.misses.clear()
        n = 0
        try:
            it = list(self.dir.iterdir())
        except OSError:
            return 0
        for p in it:
            try:
                if p.is_file():
                    p.unlink()
                    n += 1
            except OSError as e:
                log.debug("logo prune %s: %s", p.name, e)
        return n

    async def get(self, lid: int):
        """(bytes, content type) or None; same-poster calls share one fetch."""
        hit = self.mem.get(lid)
        if hit is not None:
            return hit
        t = self.inflight.get(lid)
        if t is None:
            t = self.inflight[lid] = asyncio.ensure_future(self._get(lid))
            t.add_done_callback(lambda _t, lid=lid: self.inflight.pop(lid, None))
        return await asyncio.shield(t)

    def prefetch(self, lids):
        """Warm the cache for a page of posters before the browser asks (it only runs 6 requests at a
        time; here 12 go at once). Fire and forget."""
        if self.pre is None:
            self.pre = asyncio.Semaphore(12)
        for lid in lids:
            if lid and lid not in self.mem and not self._missing(lid) and lid not in self.inflight:
                asyncio.ensure_future(self._pre(lid))

    async def _pre(self, lid):
        async with self.pre:
            try:
                await self.get(lid)
            except Exception as e:
                log.debug("logo prefetch %s: %s", lid, type(e).__name__)

    async def _get(self, lid: int):
        """(bytes, content type) or None when Dispatcharr has no logo."""
        hit = self.mem.get(lid)
        if hit is not None:
            return hit
        if self._missing(lid):
            return None
        hit = await asyncio.to_thread(self._disk_get, lid)
        if hit is None:
            hit = await self._upstream(lid)
            if hit is None:
                return None
        self.mem.put(lid, hit)
        return hit

    async def _upstream(self, lid, mark=True):
        """Fetch, shrink, write to disk: (bytes, content type) or None. mark=False (warming a copy that is still
        on disk): a miss sets no "no image" hold, so the old copy keeps being served."""
        if time.time() < self.down_until:
            return None
        if self.up is None:
            self.up = asyncio.Semaphore(self.upstream)
        try:
            async with self.up:
                if time.time() < self.down_until:
                    return None
                if self.fetch:
                    st, content, ct = await self.fetch(lid)
                else:
                    r = await self.dc.get(self.path.format(lid))
                    st, content, ct = r.status_code, r.content, r.headers.get("content-type", "image/png")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # unreachable / timeout: "no image" (204), never a 500; never str(e)
            log.debug("image %s: %s", lid, type(e).__name__)
            if not self.fetch:
                if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                    # Dispatcharr down: do not try every logo of the guide one by one
                    self.down_until = time.time() + DOWN_RETRY
                elif mark:  # one slow / odd answer: only this logo waits, the others still go
                    self.missing[lid] = time.time() + ERROR_TTL
            return None
        if st != 200:
            if not mark:
                return None
            if st in (400, 403, 404):
                n = self.misses.get(lid, 0)
                self.misses[lid] = n + 1
                self.missing[lid] = time.time() + MISS_STEPS[min(n, len(MISS_STEPS) - 1)]
                if len(self.misses) > 20000:  # bound: ids only grow
                    self.misses.clear()
            elif not self.fetch:  # Dispatcharr 5xx and the like (TMDB: retried on the next ask)
                self.missing[lid] = time.time() + ERROR_TTL
            return None
        self.misses.pop(lid, None)
        hit = await asyncio.to_thread(_shrink, content, ct, self.box, self.quality)
        await asyncio.to_thread(self._disk_put, lid, *hit)
        return hit

    def warm(self, lids):
        """dev134: channel list loaded / changed (channels.py): fetch the logos nobody asked for yet in the
        background (remote thumbnails render on first ask, slower than Dispatcharr waits). Fire and forget; one
        pass at a time; the same ids again start a pass at most every WARM_EVERY (disk age check only)."""
        lids = frozenset(i for i in lids if isinstance(i, int) and i > 0)
        t = self.warm_task
        if t is not None and not t.done():
            if lids == self.warm_set:
                return
            t.cancel()  # list changed mid-pass: the new pass skips what is on disk by now
        elif lids == self.warm_set and time.monotonic() - self.warm_at < WARM_EVERY:
            return
        self.warm_set, self.warm_at = lids, time.monotonic()
        self.warm_task = asyncio.ensure_future(self._warm(lids))

    async def _warm(self, lids):
        try:
            await asyncio.sleep(WARM_DELAY)
            ages = await asyncio.to_thread(lambda: {i: self._disk_age(i) for i in lids})
            todo = sorted(i for i, a in ages.items() if a is None or a >= self.ttl - WARM_AHEAD)
            if not todo:
                return
            sem = asyncio.Semaphore(WARM_CONC)
            n0, got = len(todo), 0
            for n in range(len(WARM_RETRY) + 1):
                ok = await asyncio.gather(*(self._warm1(i, ages[i], sem) for i in todo))
                got += sum(ok)
                todo = [i for i, k in zip(todo, ok) if not k]
                if not todo or n == len(WARM_RETRY):
                    break
                await asyncio.sleep(WARM_RETRY[n])
            log.info("logo warm: %d/%d fetched%s", got, n0, f", {len(todo)} not available now" if todo else "")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # never surfaces; the on-demand path still works
            log.warning("logo warm: %s", type(e).__name__)

    async def _warm1(self, lid, age, sem) -> bool:
        async with sem:
            try:
                if age is None:  # never fetched: the normal path (shares the fetch with a user asking now)
                    return await self.get(lid) is not None
                hit = await self._upstream(lid, mark=False)  # old copy: fetch anew, keep serving the old one
                if hit is None:
                    return False
                self.mem.put(lid, hit)
                return True
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.debug("logo warm %s: %s", lid, type(e).__name__)
                return False

    async def close(self):
        t = self.warm_task
        if t is not None and not t.done():
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
