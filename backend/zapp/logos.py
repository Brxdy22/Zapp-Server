"""Channel logos: fetched from Dispatcharr once, shrunk to guide size, cached
in memory and on disk. Source logos are often 100+ kB PNGs for a 34x24 px slot."""
import asyncio
import io
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)

BOX = (128, 64)  # >= 2x the largest guide slot (44x24), aspect kept
DISK_TTL = 7 * 86400
MEM_MAX = 2000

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
                 fetch=None, ttl=DISK_TTL, mem_max=MEM_MAX):
        """fetch: optional async (key) -> (status, bytes, content type) instead of Dispatcharr."""
        self.dc = dc
        self.fetch = fetch
        self.ttl = ttl
        self.mem_max = mem_max
        self.dir = data_dir / sub
        self.path = path
        self.box = box
        self.quality = quality
        self.mem = {}  # lid -> (bytes, content type)
        self.missing = set()
        self.inflight = {}  # lid -> task: one upstream fetch per poster, however many askers
        self.pre = None  # prefetch limiter (made on first use, needs the running loop)

    def _disk_get(self, lid):
        for ext, ct in ((".webp", "image/webp"), (".png", "image/png"), (".svg", "image/svg+xml"), (".img", None)):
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
        self.missing.clear()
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
            except OSError:
                pass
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
            if lid and lid not in self.mem and lid not in self.missing and lid not in self.inflight:
                asyncio.ensure_future(self._pre(lid))

    async def _pre(self, lid):
        async with self.pre:
            try:
                await self.get(lid)
            except Exception:
                pass

    async def _get(self, lid: int):
        """(bytes, content type) or None when Dispatcharr has no logo."""
        hit = self.mem.get(lid)
        if hit is not None:
            return hit
        if lid in self.missing:
            return None
        hit = await asyncio.to_thread(self._disk_get, lid)
        if hit is None:
            if self.fetch:
                st, content, ct = await self.fetch(lid)
            else:
                r = await self.dc.get(self.path.format(lid))
                st, content, ct = r.status_code, r.content, r.headers.get("content-type", "image/png")
            if st != 200:
                if st in (400, 403, 404) or not self.fetch:  # TMDB: retry other errors later
                    self.missing.add(lid)
                return None
            hit = await asyncio.to_thread(_shrink, content, ct, self.box, self.quality)
            await asyncio.to_thread(self._disk_put, lid, *hit)
        if len(self.mem) >= self.mem_max:
            self.mem.clear()
        self.mem[lid] = hit
        return hit
