"""DVR playback (stage S4, dev99): recordings play in Zapp's VOD player, nothing reaches the provider.

Finished (completed / stopped / interrupted with a file): Dispatcharr's MKV at /api/channels/recordings/<id>/file/
(HTTP Range, a local file read) goes through Zapp's VOD pipeline (vod.py): ffprobe, then remux (video copy, audio
to AAC) or transcode as HLS VOD on the VOD tmpfs, -ss restart on a far seek, idle reaper, job caps shared with the
movie pipeline (Vod.peers). RecVod is a second Vod: its own sessions and jobs, so the play log, Server tab and
source limits of movies never see recordings. Keys "r<id>"; ffmpeg reads /api/vod/src/r<id> (RecVod's own key).

In progress (status recording): Dispatcharr's event playlist /hls/index.m3u8 is fetched server side (Zapp's JWT,
never the browser's) and its segment URLs are rewritten to /api/dvr/<id>/hls/live/<name>: the browser never sees
Dispatcharr's host, port or a token. Seekable from the start, the tail grows (hls.js live). Segments are passed
through when the recording's audio is AAC, else each one is remuxed on the fly (video copy, audio to AAC, same
timestamps) by one short ffmpeg (stdin -> stdout, 2 at once). A stopped / finished row's playlist gets ENDLIST.

Dispatcharr deletes the HLS dir after its MKV remux; a playlist then answers 404 here and the player asks /info again
(finished path, same spot)."""
import asyncio
import logging
import re
import time
from collections import OrderedDict

from .live import AAC_ADTS, ts_audio_type
from .vod import Source, Vod

log = logging.getLogger("zapp.dvrplay")

BASE = "/api/channels/recordings/"
FINISHED = ("completed", "stopped", "interrupted")
SEG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}\.ts$")
PL_TTL = 1.0  # s: one upstream playlist read serves every player of the recording (hls.js reloads every ~4 s)
SEG_CACHE = 8  # processed segments kept (two players / hls.js retries never remux twice)
FIX_AT_ONCE = 2
KEEP_IDS = 32  # dev105: recordings whose live locks / audio flags are kept before old ones are pruned
FIX_TIMEOUT = 20
PL_MAX = 4 << 20
SEG_MAX = 64 << 20


def key(rid: int) -> str:
    return f"r{int(rid)}"


def is_rec(k) -> bool:
    return isinstance(k, str) and k[:1] == "r" and k[1:].isdigit()


def title_of(row: dict) -> str:
    t = row.get("title") or "Recording"
    return f"{t} · {row['sub']}" if row.get("sub") else t


class RecSource(Source):
    """One read of a recording file: Dispatcharr's /file/ with Range. No provider, no VOD session: a redirect
    (no MKV yet: Dispatcharr points at the HLS dir) is answered as it is (the proxy calls it a failure), stop is a
    plain close."""

    def __init__(self, dc, k, movie: dict, rel: dict, v: str = ""):
        super().__init__(dc, k, {**movie, "uuid": ""}, {**rel, "account": None}, v)
        self.base = f"{BASE}{int(k[1:])}/file/"
        self.ext = "mkv"

    async def open(self, rng: str | None):
        async with self.lock:
            await self._drop_cur()
            if self.closed:
                return None
            r = await self.dc.open_stream(self.base, {"Range": rng} if rng else {})
            if self.closed:
                await r.aclose()
                return None
            self.cur = r
            self.opens += 1
            self.status = r.status_code
            return r

    async def stop(self):
        self.closed = True
        await self._drop_cur()


class RecVod(Vod):
    """The VOD pipeline for recordings. row: async rid -> normalized Dvr row (cached list) or None."""

    Src = RecSource
    persist = False

    def __init__(self, dc, db, tmp, port: int, row):
        super().__init__(dc, db, tmp, port)
        self.row = row
        self.mem: dict = {}  # key -> probe info (with the file size it was made for)
        self.sizes: dict = {}

    async def _meta(self, mid):
        r = await self.row(int(mid[1:]))
        if r is None:
            raise LookupError("recording not found")
        m = {"name": title_of(r), "duration_secs": max(0, (r.get("end") or 0) - (r.get("start") or 0)), "uuid": ""}
        rel = {"ext": "mkv"}
        self.sizes[mid] = r.get("size")
        if len(self.meta) > 500:
            self.meta.clear()
        self.meta[mid] = (m, rel)
        return m, rel

    def _cached_info(self, mid):
        hit = self.mem.get(mid)
        return hit if hit is not None and hit.get("rsize") == self.sizes.get(mid) else None

    async def info(self, mid, refresh: bool = False, v: str = "") -> dict:
        await self._meta(mid)  # the row's size before the cache check (the file can still change); cached list
        return await super().info(mid, refresh, v)

    async def _probe(self, mid, v: str = "") -> dict:
        info = await super()._probe(mid, v)
        info["rsize"] = self.sizes.get(mid)
        if len(self.mem) > 200:
            self.mem.clear()
        self.mem[mid] = info
        log.info("recording %s: probed %s %s/%s -> %s (%d ms)", mid, info.get("format"),
                 (info.get("video") or {}).get("codec"), (info.get("audio") or {}).get("codec"), info["auto"],
                 info["probe_ms"])
        return info

    async def forget(self, mid, account=None):
        self.mem.pop(mid, None)
        self.sizes.pop(mid, None)
        await super().forget(mid, account)


class RecLive:
    """In-progress playback: Dispatcharr's HLS (event playlist + segments) through Zapp."""

    def __init__(self, dc):
        self.dc = dc
        self.pl: dict = {}  # rid -> (fetched monotonic, upstream playlist text) PL_TTL memo
        self.locks: dict = {}
        self.aac: dict = {}  # rid -> True: audio AAC (segments pass through), False: remux audio per segment
        self.segs: OrderedDict = OrderedDict()  # (rid, name) -> bytes, processed
        self.fixing = asyncio.Semaphore(FIX_AT_ONCE)

    async def _upstream(self, rid: int) -> str | None:
        """The upstream playlist text (memo PL_TTL), None when there is none (404 / redirect to the MKV)."""
        hit = self.pl.get(rid)
        if hit and time.monotonic() - hit[0] < PL_TTL:
            return hit[1]
        if rid not in self.locks and len(self.locks) >= KEEP_IDS:
            self.prune()
        lk = self.locks.setdefault(rid, asyncio.Lock())
        async with lk:
            hit = self.pl.get(rid)
            if hit and time.monotonic() - hit[0] < PL_TTL:
                return hit[1]
            r = await self.dc.get(f"{BASE}{int(rid)}/hls/index.m3u8", timeout=10)
            if r.status_code != 200:
                txt = None
                if r.status_code >= 500 or r.status_code in (401, 403):
                    raise RuntimeError(f"playlist {r.status_code}")
            else:
                txt = r.text if len(r.content) <= PL_MAX else None
            if len(self.pl) > 50:
                self.pl.clear()
            self.pl[rid] = (time.monotonic(), txt)
            return txt

    async def playlist(self, rid: int, ended: bool, q: str = "") -> bytes | None:
        """Zapp's playlist: segment lines -> hls/live/<name> (relative to /api/dvr/<id>/play), tags with a URI
        dropped (none expected; they would carry Dispatcharr's host), ENDLIST added when the recording ended."""
        txt = await self._upstream(rid)
        if txt is None:
            return None
        return rewrite(txt, ended, q)

    async def segment(self, rid: int, name: str) -> bytes | None:
        if not SEG_RE.match(name):
            return None
        k = (rid, name)
        hit = self.segs.get(k)
        if hit is not None:
            self.segs.move_to_end(k)
            return hit
        r = await self.dc.get(f"{BASE}{int(rid)}/hls/{name}", timeout=20)
        if r.status_code != 200:
            if r.status_code >= 500:
                raise RuntimeError(f"segment {r.status_code}")
            return None
        data = r.content
        if len(data) > SEG_MAX:
            return None
        aac = self.aac.get(rid)
        if aac is None:
            t = ts_audio_type(data[:188 * 4000])
            aac = t in (AAC_ADTS, 0, None)  # AAC or no audio: as it is (None: no PMT here, the next one decides)
            if t is not None:
                if len(self.aac) >= KEEP_IDS:
                    self.prune()
                self.aac[rid] = aac
            if not aac:
                log.info("recording %s: audio type 0x%02x, segments remuxed to AAC", rid, t)
        if not aac:
            data = await self._fix(data)
            if data is None:
                return None
        self.segs[k] = data
        while len(self.segs) > SEG_CACHE:
            self.segs.popitem(last=False)
        return data

    async def _fix(self, data: bytes) -> bytes | None:
        """One segment: video copy, audio to AAC stereo, timestamps kept (the playlist's timeline stays)."""
        async with self.fixing:
            p = await asyncio.create_subprocess_exec(
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "mpegts", "-i", "pipe:0",
                "-map", "0:v:0?", "-map", "0:a:0?", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                "-copyts", "-muxdelay", "0", "-muxpreload", "0", "-f", "mpegts", "pipe:1",
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(p.communicate(data), FIX_TIMEOUT)
            except asyncio.TimeoutError:
                p.kill()
                await p.wait()
                log.warning("recording segment remux timed out")
                return None
            if p.returncode or not out:
                log.warning("recording segment remux failed: %s", err.decode(errors="replace").strip()[-200:])
                return None
            return out

    def prune(self):
        """dev105: drop per-recording state of recordings no longer read (locks not held, audio flags without a
        playlist memo): the maps stay small however many recordings were watched."""
        live = set(self.pl)
        for rid in [r for r, lk in self.locks.items() if not lk.locked() and r not in live]:
            del self.locks[rid]
        for rid in [r for r in self.aac if r not in live]:
            del self.aac[rid]

    def forget(self, rid: int):
        """A recording ended (file playback took over) or was deleted: all its live state goes."""
        self.pl.pop(rid, None)
        self.aac.pop(rid, None)
        lk = self.locks.get(rid)
        if lk is not None and not lk.locked():
            del self.locks[rid]
        for k in [k for k in self.segs if k[0] == rid]:
            self.segs.pop(k, None)


def rewrite(txt: str, ended: bool, q: str = "") -> bytes:
    out = []
    has_end = False
    for line in txt.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("#"):
            if "URI=" in s:
                continue
            if s.startswith("#EXT-X-ENDLIST"):
                has_end = True
            out.append(s)
            continue
        name = s.split("?", 1)[0].rsplit("/hls/", 1)[-1].rsplit("/", 1)[-1]
        if not SEG_RE.match(name):
            while out and out[-1].startswith(("#EXTINF", "#EXT-X-PROGRAM-DATE-TIME", "#EXT-X-DISCONTINUITY")):
                out.pop()  # its tags go with the dropped line
            continue
        out.append(f"hls/live/{name}{q}")
    if ended and not has_end:
        out.append("#EXT-X-ENDLIST")
    return ("\n".join(out) + "\n").encode()
