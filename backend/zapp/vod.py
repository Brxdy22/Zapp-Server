"""VOD movies and series episodes: list, probe, play (direct / remux / transcode).

Keys: a movie is its Dispatcharr id (int), an episode is "e<id>" (str); the
same pipeline serves both (episodes resolve through shows.py).

One title plays at a time and each title has at most ONE upstream
connection: a Source wraps one Dispatcharr VOD session and closes its open
response before it opens another (a new Range request, a seek, an ffmpeg
reconnect). ffmpeg/ffprobe never talk to Dispatcharr themselves: they read
/api/vod/src/<id> (secret key, local only), which goes through the Source.

Modes:
  direct    browser Range requests proxied to the source (mp4/m4v, H.264 + AAC)
  remux     ffmpeg video copy, audio to AAC, HLS VOD (full playlist up front)
  transcode ffmpeg H.264 (NVENC if the GPU works, else libx264), audio AAC
HLS seeking: the playlist lists fixed SEG-second segments; a request for a
segment far from what ffmpeg is producing restarts ffmpeg there (-ss). ffmpeg
is paused (SIGSTOP) when it runs AHEAD segments past the player.

Lifetime: any client request touches the movie; IDLE seconds without one
(closed tab, long pause) stops it: upstream first (close + stop_client), then
ffmpeg. The player also POSTs .../release on exit / page hide.
"""
import asyncio
import json
import logging
import math
import os
import secrets
import shutil
import signal
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

from .quality import video_extra

log = logging.getLogger("zapp.vod")

SEG = 6  # HLS segment length (s)
IDLE = 60  # no client request this long: stop upstream + ffmpeg
AHEAD = 10  # segments (60 s) ffmpeg may run ahead of the player before it is paused (tmpfs size)
KEEP_BEHIND = 5  # segments kept behind the player (hls.js keeps its own back buffer)
NEAR = 4  # a request up to this many segments past ffmpeg's output waits instead of restarting
# A provider holds its slot for a moment after a close: a new session on the same account (or another account
# on the same provider server) waits until GAP s after the last close, else it is refused (connection limit).
GAP = 2.0
BUSY = (429, 458, 503)  # upstream answers that mean "no free slot" (458: provider connection limit)


class SourceBusy(Exception):
    """The picked source has no free slot (an explicit pick: no silent fallback to another source)."""

    def __init__(self, account):
        super().__init__(f"source {account} busy")
        self.account = account


SEG_WAIT = 40  # max wait for one segment (cold start incl. upstream open)
PROBE_TIMEOUT = 45
PAGE_SIZE = 60
LIST_TTL = 900
CHUNK = 1 << 16

SAFE_VIDEO = {"h264"}
SAFE_PIX = {"yuv420p", "yuvj420p"}
DIRECT_AUDIO = {"aac", "mp3"}
EXT_RANK = {"mp4": 0, "m4v": 1, "mkv": 2}
MODES = ("direct", "remux", "transcode")
VIDEO_TYPES = {"mp4": "video/mp4", "m4v": "video/mp4", "mkv": "video/x-matroska", "webm": "video/webm"}
TRANSCODE_MAXRATE = os.environ.get("VOD_MAXRATE", "8M")
VOD_GPU = os.environ.get("VOD_GPU", "auto")  # auto | off
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
MAX_SUBS = 8  # text subtitle tracks written as WebVTT sidecars per job
MAX_AUDIO = 31  # highest audio index a client may ask for (?a=)


def _lang(s: dict) -> str:
    t = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
    lang = str(t.get("language") or "").strip().lower()
    return "" if lang == "und" else lang


def tracks_of(streams: list) -> dict:
    """ffprobe streams -> {"audio": [...], "subs": [...]}; "i" = index within its type (0:a:N / 0:s:N)."""
    audio, subs = [], []
    for s in streams:
        kind = s.get("codec_type")
        if kind not in ("audio", "subtitle"):
            continue
        d = s.get("disposition") or {}
        title = str({k.lower(): v for k, v in (s.get("tags") or {}).items()}.get("title") or "")
        codec = s.get("codec_name") or ""
        if kind == "audio":
            audio.append({"i": len(audio), "codec": codec, "channels": s.get("channels"), "lang": _lang(s),
                          "title": title, "default": bool(d.get("default"))})
        else:
            subs.append({"i": len(subs), "codec": codec, "lang": _lang(s), "title": title,
                         "default": bool(d.get("default")), "forced": bool(d.get("forced")),
                         "text": codec in TEXT_SUBS})
    return {"audio": audio, "subs": subs}


def pick_mode(info: dict) -> str:
    v = info.get("video") or {}
    a = info.get("audio") or {}
    v_ok = v.get("codec") in SAFE_VIDEO and (v.get("pix_fmt") or "yuv420p") in SAFE_PIX
    if not v_ok:
        return "transcode"
    fmt = info.get("format") or ""
    if ("mp4" in fmt or "mov" in fmt) and (not a or a.get("codec") in DIRECT_AUDIO):
        return "direct"
    return "remux"


class Source:
    """One Dispatcharr VOD session = at most one open upstream response."""

    def __init__(self, dc, key, movie: dict, rel: dict):
        self.dc = dc
        self.mid = key
        self.name = movie.get("name") or str(key)
        self.ext = rel.get("ext") or ("" if isinstance(key, str) else "mp4")
        q = {"m3u_account_id": rel["account"]} if rel.get("account") else {}
        if q and rel.get("stream_id"):
            q["stream_id"] = rel["stream_id"]
        kind = "episode" if isinstance(key, str) else "movie"
        self.base = f"/proxy/vod/{kind}/{movie['uuid']}" + (f"?{urlencode(q)}" if q else "")
        self.account = rel.get("account")  # the account Zapp asked for
        self.actual = None  # the account Dispatcharr really streams from (its VOD stats), once known
        self.status = None  # last upstream answer (BUSY: no free slot)
        self.path = None  # session URL after Dispatcharr's 301
        self.sid = None
        self.cur = None
        self.closed = False
        self.lock = asyncio.Lock()
        self.opens = 0

    async def _drop_cur(self):
        r, self.cur = self.cur, None
        if r is not None:
            try:
                await r.aclose()
            except Exception as e:  # upstream already closed
                log.debug("upstream close: %r", e)

    async def open(self, rng: str | None):
        """Open upstream (closing any open response first). Returns the
        response (caller hands it back via done()) or None when stopped."""
        async with self.lock:
            await self._drop_cur()
            if self.closed:
                return None
            hdr = {"Range": rng} if rng else {}
            t0 = time.time()
            r = await self.dc.open_stream(self.path or self.base, hdr)
            for _ in range(3):
                if r.status_code not in (301, 302, 307, 308) or "location" not in r.headers:
                    break
                loc = urlsplit(r.headers["location"])
                await r.aclose()
                self.path = loc.path + (f"?{loc.query}" if loc.query else "")
                parts = loc.path.rstrip("/").split("/")
                # /proxy/vod/<movie|episode>/<uuid>/<session>[/<profile>]
                self.sid = parts[5] if len(parts) > 5 else None
                r = await self.dc.open_stream(self.path, hdr)
            if self.closed:
                await r.aclose()
                return None
            self.cur = r
            self.opens += 1
            self.status = r.status_code
            if r.status_code in (200, 206) and self.sid and self.actual is None and self.opens == 1:
                asyncio.create_task(self._find_actual())
            log.debug("%s: open #%d %s -> %s in %.2f s", self.name, self.opens, rng, r.status_code, time.time() - t0)
            return r

    async def _find_actual(self):
        """Which account Dispatcharr really opened for our session (a plugin or its own fallback can move a pick):
        its VOD stats (admin) list the session with its M3U profile's account. Best effort, read once."""
        for wait in (1.5, 4):
            await asyncio.sleep(wait)
            if self.closed:
                return
            try:
                st = await self.dc.get_json("/proxy/vod/stats/", timeout=5)
            except Exception as e:
                log.debug("%s: vod stats skipped: %s", self.name, type(e).__name__)
                return
            a = actual_of(st, self.sid)
            if a is not None:
                self.actual = a
                if self.account is not None and a != self.account:
                    log.warning("%s: asked for source %s, Dispatcharr plays %s", self.name, self.account, a)
                return

    async def done(self, r):
        if self.cur is r:
            self.cur = None
        try:
            await r.aclose()
        except Exception as e:  # upstream already closed
            log.debug("upstream close: %r", e)

    async def stop(self):
        """Upstream off: close our response, then tell Dispatcharr to drop the
        session now (it notices a closed client only on its next write)."""
        self.closed = True
        await self._drop_cur()
        if self.sid:
            try:
                await self.dc.post("/proxy/vod/stop_client/", json={"client_id": self.sid}, timeout=3)
            except Exception as e:
                log.debug("%s: stop_client skipped: %s", self.name, type(e).__name__)


def actual_of(stats, sid):
    """Account id of VOD session `sid` in Dispatcharr's /proxy/vod/stats/ answer, else None."""
    if not sid or not isinstance(stats, dict):
        return None
    for c in stats.get("vod_connections") or ():
        for x in (c.get("connections") or ()) if isinstance(c, dict) else ():
            if isinstance(x, dict) and x.get("client_id") == sid:
                a = (x.get("m3u_profile") or {}).get("account_id")
                return a if type(a) is int else None
    return None


def gap_wait(closed: dict, account, now: float, same=None, gap: float = GAP) -> float:
    """Seconds to wait before a new session on `account`: GAP after the last close on it (or on an account of the
    same provider: same(a, b)). closed: {account: closed at}."""
    w = 0.0
    for b, t in closed.items():
        if account is not None and (b == account or (same and same(account, b))):
            w = max(w, gap - (now - t))
    return max(0.0, w)


class HlsJob:
    def __init__(self, vod, src: Source, mode: str, info: dict, start: int, audio: int = 0):
        self.vod = vod
        self.audio = audio
        self.src = src
        self.mid = src.mid
        self.mode = mode
        self.info = info
        self.start = start
        self.req = start
        self.dir = vod.tmp / f"{self.mid}-{mode}-{time.time_ns()}"
        self.proc = None
        self.paused = False
        self.task = None
        self.started = time.time()
        self.err = b""
        self.stopping = False

    def _cmd(self, enc: str) -> list[str]:
        url = f"http://127.0.0.1:{self.vod.port}/api/vod/src/{self.mid}?k={self.vod.key}"
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
               "-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "4"]
        if enc == "h264_nvenc":
            cmd += ["-hwaccel", "cuda"]  # GPU decode too (frames come back to RAM; falls back to CPU)
        if self.start:
            # remux: snap to the keyframe before (copy cannot cut elsewhere);
            # transcode: exact start, so keyframes land on segment edges
            cmd += ["-ss", str(self.start * SEG)] + (["-noaccurate_seek"] if self.mode == "remux" else [])
        cmd += ["-i", url, "-map", "0:v:0", "-map", f"0:a:{self.audio}?", "-sn", "-dn"]
        if self.mode == "remux":
            cmd += ["-c:v", "copy"]
        else:
            h = (self.info.get("video") or {}).get("height") or 0
            vf = "scale=-2:1080," if h > 1080 else ""
            cmd += ["-vf", vf + "format=yuv420p", "-force_key_frames", f"expr:gte(t,n_forced*{SEG})"]  # t counts from the output start
            if enc == "h264_nvenc":
                cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-forced-idr", "1", "-rc", "vbr", "-cq", "23",
                        "-maxrate", TRANSCODE_MAXRATE, "-bufsize", "16M", "-profile:v", "high"]
            else:
                cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                        "-maxrate", TRANSCODE_MAXRATE, "-bufsize", "16M", "-profile:v", "high"]
        cmd += ["-c:a", "aac", "-b:a", "192k", "-ac", "2",
                # keep source timestamps so restarted segments line up with the playlist
                "-copyts", "-start_at_zero", "-avoid_negative_ts", "disabled",
                "-muxdelay", "0", "-muxpreload", "0",
                "-f", "hls", "-hls_time", str(SEG), "-hls_list_size", "0",
                "-start_number", str(self.start), "-hls_flags", "temp_file",
                "-hls_segment_type", "mpegts",
                "-hls_segment_filename", str(self.dir / "%d.ts"), str(self.dir / "out.m3u8")]
        # text subtitles: WebVTT sidecars from the same job (one upstream); cue times follow -copyts
        subs = [t for t in ((self.info.get("tracks") or {}).get("subs") or []) if t.get("text")][:MAX_SUBS]
        for t in subs:
            cmd += ["-map", f"0:s:{t['i']}", "-c:s", "webvtt", "-flush_packets", "1",
                    "-f", "webvtt", str(self.dir / f"s{t['i']}.vtt")]
        return cmd

    async def run(self):
        self.dir.mkdir(parents=True)
        enc = await self.vod.encoder() if self.mode == "transcode" else "copy"
        self.enc = enc
        self.proc = await asyncio.create_subprocess_exec(
            *self._cmd(enc), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        log.info("%s: %s from seg %d (%s)", self.src.name, self.mode, self.start, enc)
        self.task = asyncio.create_task(self._watch())

    async def _watch(self):
        err = asyncio.create_task(self.proc.stderr.read())
        try:
            while self.proc.returncode is None:
                await asyncio.sleep(0.5)
                self._throttle()
        finally:
            try:
                self.err = (await asyncio.wait_for(err, 1))[-600:]
            except Exception:
                err.cancel()
            if self.proc.returncode and not self.stopping:
                log.warning("%s: ffmpeg exit %s: %s", self.src.name, self.proc.returncode,
                            self.err.decode(errors="replace").replace(self.vod.key, "***").strip()[-300:])

    def produced(self) -> int:
        """Newest finished segment number (start - 1 when none yet)."""
        best = self.start - 1
        try:
            for p in os.scandir(self.dir):
                n = p.name
                if n.endswith(".ts"):
                    try:
                        best = max(best, int(n[:-3]))
                    except ValueError:
                        pass
        except OSError:
            pass
        return best

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    @property
    def finished(self) -> bool:
        return self.proc is not None and self.proc.returncode == 0

    def _signal(self, sig):
        try:
            self.proc.send_signal(sig)
        except ProcessLookupError:
            pass

    def _throttle(self):
        p = self.produced()
        ahead = p - self.req
        if not self.paused and ahead > AHEAD:
            self._signal(signal.SIGSTOP)
            self.paused = True
        elif self.paused and ahead <= AHEAD - 4:
            self._signal(signal.SIGCONT)
            self.paused = False
        lo = self.req - KEEP_BEHIND
        if lo > self.start:
            try:
                for e in os.scandir(self.dir):
                    if e.name.endswith(".ts"):
                        try:
                            if int(e.name[:-3]) < lo:
                                os.unlink(e.path)
                        except (ValueError, OSError):
                            pass
            except OSError:
                pass
            self.start = lo

    def wanted(self, k: int):
        self.req = k
        if self.paused and self.produced() - k <= AHEAD - 4:
            self._signal(signal.SIGCONT)
            self.paused = False

    async def stop(self):
        self.stopping = True
        if self.proc and self.proc.returncode is None:
            if self.paused:
                self._signal(signal.SIGCONT)
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 2)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        if self.task:
            await asyncio.wait({self.task}, timeout=2)
        await asyncio.to_thread(shutil.rmtree, self.dir, True)


class Vod:
    def __init__(self, dc, db, tmp: Path, port: int):
        self.dc = dc
        self.db = db
        self.tmp = tmp
        self.port = port
        self.key = secrets.token_urlsafe(24)  # for the local ffmpeg -> /api/vod/src link
        self.tmp.mkdir(parents=True, exist_ok=True)
        for p in self.tmp.iterdir():
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        self.sources: dict[int, Source] = {}
        self.jobs: dict[int, HlsJob] = {}
        self.seen: dict[int, float] = {}  # movie -> last client request
        self.meta: dict = {}  # key -> (movie/episode, chosen relation)
        self.episodes = None  # set by main: async eid -> (episode dict, relation)
        self.choose = None  # set by sources.py: async (key, movie relations | None, relation) -> relation
        self.fallback = None  # set by sources.py: async key -> True if another source is left
        self.quality = None  # set by main: quality.Quality (badges from the probes played titles get anyway)
        self.picked = None  # set by sources.py: async key -> the account picked by hand (None: auto / order)
        self.same = None  # set by sources.py: (account, account) -> True when both are on one provider server
        self.closed_at: dict = {}  # account -> last session close (GAP)
        self.lists: dict[str, tuple[float, object]] = {}
        self.lock = asyncio.Lock()
        self.probing: dict = {}  # key -> [generation, future] of the probe running now
        self.gen: dict = {}  # key -> bumped per source change: an older probe is not shared and does not fall back
        self.procs: dict = {}  # key -> running ffprobe (killed on a source change)
        self._enc = None
        self.reaper = asyncio.create_task(self._reap())

    # ---------- catalogue ----------
    async def movies(self, search: str, page: int, path: str = "/api/vod/movies/"):
        from .body import Body
        key = f"{path}\0{search}\0{page}"
        hit = self.lists.get(key)
        if hit and time.time() - hit[0] < LIST_TTL:
            return hit[1]
        q = {"page": page, "page_size": PAGE_SIZE}
        if search:
            q["name"] = search
        else:
            q["ordering"] = "-year"
        r = await self.dc.get(path, params=q)
        if r.status_code == 404:  # past the last page
            d = {"count": 0, "results": [], "next": None}
        else:
            r.raise_for_status()
            d = r.json()
        out = {"count": d.get("count", 0), "page": page, "more": bool(d.get("next")),
               "items": [self._item(m) for m in d.get("results") or []]}
        body = Body(out)
        if len(self.lists) > 300:
            self.lists.clear()
        self.lists[key] = (time.time(), body)
        return body

    @staticmethod
    def _item(m: dict) -> dict:
        try:
            rating = round(float(m.get("rating") or 0), 1) or None
        except ValueError:
            rating = None
        logo = m.get("logo") or {}
        return {"id": m["id"], "uuid": m.get("uuid"), "name": m.get("name"), "year": m.get("year"),
                "rating": rating, "tmdb_id": m.get("tmdb_id"), "poster": logo.get("id"),
                "duration": m.get("duration_secs"), "episodes": m.get("episode_count")}

    async def _meta(self, mid):
        hit = self.meta.get(mid)
        if hit:
            return hit
        if isinstance(mid, str):  # episode
            m, rel = await self.episodes(int(mid[1:]))
            if self.choose:
                rel = await self.choose(mid, None, rel)
            self.meta[mid] = (m, rel)
            return m, rel
        m = await self.dc.get_json(f"/api/vod/movies/{mid}/")
        rels = await self.dc.get_json(f"/api/vod/movies/{mid}/providers/")
        rel = {}
        if rels:
            # mp4 first: the best chance of direct play; ties keep Dispatcharr's order
            best = min(rels, key=lambda r: EXT_RANK.get((r.get("container_extension") or "").lower(), 9))
            rel = {"account": (best.get("m3u_account") or {}).get("id"), "stream_id": best.get("stream_id"),
                   "ext": (best.get("container_extension") or "").lower(), "id": best.get("id"),
                   "exts": sorted({(r.get("container_extension") or "").lower() for r in rels})}
        if self.choose:
            rel = await self.choose(mid, rels or [], rel)
        if len(self.meta) > 2000:
            self.meta.clear()
        self.meta[mid] = (m, rel)
        return m, rel

    # ---------- sessions ----------
    def touch(self, mid):
        self.seen[mid] = time.time()

    async def source(self, mid) -> Source:
        async with self.lock:
            src = self.sources.get(mid)
            if src and not src.closed:
                return src
            # one movie at a time: its connection goes first
            for other in list(self.sources):
                if other != mid:
                    await self._stop(other, "another movie started")
            m, rel = await self._meta(mid)
            w = gap_wait(self.closed_at, rel.get("account"), time.time(), self.same)
            if w > 0:
                log.info("%s: waiting %.1f s for the provider to free the last slot", m.get("name") or mid, w)
                await asyncio.sleep(w)
            src = self.sources[mid] = Source(self.dc, mid, m, rel)
            self.touch(mid)
            return src

    async def _stop(self, mid, why: str, mark: bool = False):
        src = self.sources.pop(mid, None)
        job = self.jobs.pop(mid, None)
        if src or job:
            log.info("%s: stopping (%s)", src.name if src else mid, why)
        if src:
            await src.stop()  # upstream first
            if mark and src.opens and src.account is not None:  # a source switch: the next open may be the same provider
                self.closed_at[src.account] = time.time()
                if len(self.closed_at) > 50:
                    self.closed_at = {src.account: self.closed_at[src.account]}
        if job:
            await job.stop()

    async def release(self, mid):
        async with self.lock:
            await self._stop(mid, "released")

    async def forget(self, mid):
        """Another source for this title: stop its stream, its probe, and drop the chosen relation
        (next play re-picks)."""
        self.gen[mid] = self.gen.get(mid, 0) + 1
        if len(self.gen) > 5000:
            self.gen = {mid: self.gen[mid]}
        p = self.procs.pop(mid, None)
        if p is not None and p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
        async with self.lock:
            await self._stop(mid, "source change", mark=True)
            self.meta.pop(mid, None)

    async def _reap(self):
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for mid in list(self.sources):
                if now - self.seen.get(mid, 0) > IDLE:
                    async with self.lock:
                        if now - self.seen.get(mid, 0) > IDLE:
                            await self._stop(mid, "idle")

    def busy(self) -> bool:
        return bool(self.sources or self.jobs)

    # ---------- byte proxy (direct play + the local ffmpeg/ffprobe link) ----------
    async def proxy(self, mid, rng: str | None, viewer: bool):
        """(status, headers, body iterator) through the movie's one upstream.
        viewer=True (browser direct play) counts as client activity."""
        if viewer:
            self.touch(mid)
            src = await self.source(mid)
        else:
            src = self.sources.get(mid)
            if src is None or src.closed:
                return 410, {}, None
        r = await src.open(rng)
        if r is None:
            return 410, {}, None
        if r.status_code not in (200, 206):
            st = r.status_code
            await src.done(r)
            log.info("%s: upstream %s", src.name, st)
            return (st if st in (404, 416) else 502), {}, None
        h = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
        for k in ("content-length", "content-range"):
            if k in r.headers:
                h[k.title()] = r.headers[k]
        h["Content-Type"] = VIDEO_TYPES.get(src.ext) or r.headers.get("content-type", "application/octet-stream")

        async def body():
            n = 0
            try:
                async for chunk in r.aiter_raw(CHUNK):
                    n += 1
                    if viewer and not n & 15:
                        self.seen[mid] = time.time()
                    yield chunk
            except (httpx.HTTPError, RuntimeError):
                pass  # closed by a newer request or a stop
            finally:
                await src.done(r)

        return r.status_code, h, body()

    # ---------- probe ----------
    def _cached_info(self, mid):
        row = self.db.execute("SELECT value FROM cache WHERE key=?", (f"vodinfo:{mid}",)).fetchone()
        return json.loads(row[0]) if row else None

    async def _hit(self, mid):
        """The cached probe of the source that plays now: the title's last probe, else (after a switch
        back) that source's own row. Rows without tracks probe again once."""
        hit = self._cached_info(mid)
        hit = hit if hit and "tracks" in hit else None
        if self.choose is None:
            return hit
        if hit and await self._fits(mid, hit):
            return hit
        a = (await self._meta(mid))[1].get("account")
        if a is None:
            return None
        alt = self._cached_info(f"{mid}@{a}")
        return alt if alt and "tracks" in alt and alt.get("acct") == a else None

    async def info(self, mid, refresh: bool = False) -> dict:
        self.touch(mid)
        if not refresh:
            hit = await self._hit(mid)
            if hit:
                self._note(hit)
                return hit
        g = self.gen.get(mid, 0)
        run = self.probing.get(mid)
        if run and run[0] == g:  # same source: share the running probe (an older one is for another source)
            return await asyncio.shield(run[1])
        fut = asyncio.get_running_loop().create_future()
        run = self.probing[mid] = [g, fut]
        try:
            for i in range(4):  # a source that will not probe: the next one (sources.py order)
                acct = None
                try:
                    acct = (await self._meta(mid))[1].get("account")
                    res = await self._probe(mid)
                    break
                except Exception:
                    if self.gen.get(mid, 0) != run[0]:
                        raise  # stopped by a source change: not this source's fault, nothing to mark
                    src = self.sources.get(mid)
                    if src and src.status in BUSY and acct is not None and self.picked and await self.picked(mid) == acct:
                        raise SourceBusy(acct)  # picked by hand: say so, never move on silently
                    if i == 3 or not (self.fallback and await self.fallback(mid, acct)):
                        raise
                    run[0] = self.gen.get(mid, 0)  # our own fallback moved the generation
                    log.info("%s: probe failed, trying the next source", mid)
            self._note(res)
            fut.set_result(res)
            return res
        except Exception as e:
            fut.set_exception(e)
            fut.exception()  # mark retrieved
            raise
        finally:
            if self.probing.get(mid) is run:
                self.probing.pop(mid, None)

    def _note(self, info):
        """Badge flags of the source that plays now (no probe of its own; a dict compare when unchanged)."""
        if self.quality is not None:
            try:
                self.quality.note(info)
            except Exception as e:
                log.debug("quality: %s", type(e).__name__)

    async def _fits(self, mid, hit) -> bool:
        """A cached probe is for the source that plays now (older entries: the auto-best one)."""
        _, rel = await self._meta(mid)
        return hit.get("acct", rel.get("auto", rel.get("account"))) == rel.get("account")

    async def _probe(self, mid) -> dict:
        src = await self.source(mid)
        m, rel = await self._meta(mid)
        url = f"http://127.0.0.1:{self.port}/api/vod/src/{mid}?k={self.key}"
        t0 = time.time()
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries",
            "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,profile,pix_fmt,channels,width,height"
            ",color_transfer,color_primaries:stream_side_data=side_data_type"  # quality badges (quality.py)
            ":stream_tags=language,title:stream_disposition=default,forced",
            "-of", "json", url, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.procs[mid] = proc
        try:
            out, err = await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("probe timeout")
        finally:
            if self.procs.get(mid) is proc:
                self.procs.pop(mid, None)
            await src._drop_cur()
        if proc.returncode:
            msg = err.decode(errors="replace").replace(url, "source").strip()[-200:]
            raise RuntimeError("probe failed: " + msg)
        d = json.loads(out or b"{}")
        streams = d.get("streams") or []
        v = next((s for s in streams if s.get("codec_type") == "video"), None)
        a = next((s for s in streams if s.get("codec_type") == "audio"), None)
        fmt = (d.get("format") or {})
        try:
            dur = float(fmt.get("duration") or 0) or float(m.get("duration_secs") or 0)
        except ValueError:
            dur = float(m.get("duration_secs") or 0)
        info = {
            "id": mid, "name": m.get("name"), "year": m.get("year"), "duration": round(dur, 2),
            "ext": rel.get("ext"), "exts": rel.get("exts"), "format": fmt.get("format_name"),
            "bitrate": int(fmt.get("bit_rate") or 0) or None,
            "video": v and {"codec": v.get("codec_name"), "profile": v.get("profile"), "pix_fmt": v.get("pix_fmt"),
                            "width": v.get("width"), "height": v.get("height"), **video_extra(v)},
            "audio": a and {"codec": a.get("codec_name"), "profile": a.get("profile"), "channels": a.get("channels")},
            "tracks": tracks_of(streams),
            "probe_ms": int((time.time() - t0) * 1000), "probed": int(time.time()),
            "acct": rel.get("account"),
        }
        if m.get("sid"):  # episode: its series (quality badge of the series tile)
            info["sid"] = m["sid"]
        info["auto"] = pick_mode(info)
        row, now = json.dumps(info), time.time()
        self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                        (f"vodinfo:{mid}", row, now))
        if rel.get("account") is not None:  # per source too: switching back needs no new probe
            self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                            (f"vodinfo:{mid}@{rel['account']}", row, now))
        self.db.commit()
        log.info("%s: probed %s %s/%s -> %s (%d ms)", m.get("name"), info["format"],
                 v and v.get("codec_name"), a and a.get("codec_name"), info["auto"], info["probe_ms"])
        return info

    async def encoder(self) -> str:
        if self._enc is None:
            self._enc = "libx264"
            if VOD_GPU != "off":
                p = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=s=256x144:d=0.2",
                    "-c:v", "h264_nvenc", "-f", "null", "-",
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
                if await p.wait() == 0:
                    self._enc = "h264_nvenc"
            log.info("transcode encoder: %s", self._enc)
        return self._enc

    # ---------- HLS ----------
    @staticmethod
    def playlist(info: dict, mode: str, audio: int = 0) -> bytes:
        dur = float(info.get("duration") or 0)
        n = max(1, math.ceil(dur / SEG))
        q = f"?a={audio}" if audio > 0 else ""
        out = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{SEG + 4}",
               "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-MEDIA-SEQUENCE:0"]
        for k in range(n):
            d = min(SEG, dur - k * SEG) if dur else SEG
            out.append(f"#EXTINF:{max(d, 0.1):.3f},")
            out.append(f"hls/{mode}/{k}.ts{q}")
        out.append("#EXT-X-ENDLIST")
        return ("\n".join(out) + "\n").encode()

    async def hls_start(self, mid, mode: str, info: dict, k: int = 0, audio: int = 0) -> HlsJob:
        """Job for mode at segment k: reuse the running one when k is close."""
        src = await self.source(mid)
        async with self.lock:
            job = self.jobs.get(mid)
            if job and job.mode == mode and job.audio == audio and (job.running or job.finished):
                p = job.produced()
                if job.start <= k <= p + NEAR or (job.finished and job.start <= k <= p):
                    job.wanted(k)
                    return job
            if job:
                self.jobs.pop(mid, None)
                await src._drop_cur()  # upstream first
                await job.stop()
            if src.closed:
                raise RuntimeError("stopped")
            job = HlsJob(self, src, mode, info, k, audio)
            self.jobs[mid] = job
            await job.run()
            return job

    async def segment(self, mid, mode: str, k: int, audio: int = 0) -> Path | None:
        self.touch(mid)
        info = await self.info(mid)
        job = await self.hls_start(mid, mode, info, k, audio)
        f = job.dir / f"{k}.ts"
        t0 = time.time()
        while time.time() - t0 < SEG_WAIT:
            if f.is_file():
                if job.started and k == job.start:
                    log.info("%s: first segment %d after %.1f s", job.src.name, k, time.time() - job.started)
                    job.started = 0
                return f
            if not job.running:
                return f if f.is_file() else None
            if self.jobs.get(mid) is not job:
                return None  # replaced by a newer seek
            await asyncio.sleep(0.15)
        return None

    async def subs(self, mid, i: int, offset: int = 0, jid: str = "") -> dict:
        """New complete WebVTT cue blocks of text subtitle i from the current job, read from byte
        offset (from 0 when jid is not the current job's id). Never touches upstream."""
        job = self.jobs.get(mid)
        cur = job.dir.name if job else ""
        if jid != cur:
            offset = 0
        offset = max(0, offset)
        done = bool(job and job.finished)
        if not job:
            return {"job": "", "text": "", "next": offset, "done": False}
        data = await asyncio.to_thread(_read_from, job.dir / f"s{i}.vtt", offset)
        if not done:
            cut = data.rfind(b"\n\n")
            data = data[:cut + 2] if cut >= 0 else b""
        return {"job": cur, "text": data.decode("utf-8", "replace"), "next": offset + len(data), "done": done}

    async def close(self):
        self.reaper.cancel()
        for mid in list(self.sources) + list(self.jobs):
            await self._stop(mid, "shutdown")


def _read_from(f: Path, offset: int) -> bytes:
    try:
        with open(f, "rb") as fh:
            fh.seek(offset)
            return fh.read()
    except OSError:
        return b""
