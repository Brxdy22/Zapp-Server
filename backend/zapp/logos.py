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


def _shrink(data: bytes, ctype: str):
    if Image is None or "svg" in ctype:
        return data, ctype
    try:
        with Image.open(io.BytesIO(data)) as im:
            if getattr(im, "is_animated", False):
                return data, ctype
            im.load()
            if im.width <= BOX[0] and im.height <= BOX[1] and len(data) < 8192:
                return data, ctype
            im = im.convert("RGBA")
            im.thumbnail(BOX, Image.LANCZOS)
            out = io.BytesIO()
            im.save(out, "WEBP", quality=90, method=4)
            b = out.getvalue()
            return (b, "image/webp") if len(b) < len(data) else (data, ctype)
    except Exception:
        return data, ctype


class Logos:
    def __init__(self, dc, data_dir: Path):
        self.dc = dc
        self.dir = data_dir / "logos"
        self.mem = {}  # lid -> (bytes, content type)
        self.missing = set()

    def _disk_get(self, lid):
        for ext, ct in ((".webp", "image/webp"), (".png", "image/png"), (".svg", "image/svg+xml"), (".img", None)):
            p = self.dir / f"{lid}{ext}"
            try:
                if time.time() - p.stat().st_mtime < DISK_TTL:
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

    async def get(self, lid: int):
        """(bytes, content type) or None when Dispatcharr has no logo."""
        hit = self.mem.get(lid)
        if hit is not None:
            return hit
        if lid in self.missing:
            return None
        hit = await asyncio.to_thread(self._disk_get, lid)
        if hit is None:
            r = await self.dc.get(f"/api/channels/logos/{lid}/cache/")
            if r.status_code != 200:
                self.missing.add(lid)
                return None
            hit = await asyncio.to_thread(_shrink, r.content, r.headers.get("content-type", "image/png"))
            await asyncio.to_thread(self._disk_put, lid, *hit)
        if len(self.mem) >= MEM_MAX:
            self.mem.clear()
        self.mem[lid] = hit
        return hit
