"""VOD movies: list, probe, play (direct / remux / transcode).

One movie plays at a time and each movie has at most ONE upstream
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

log = logging.getLogger("zapp.vod")

SEG = 6  # HLS segment length (s)
IDLE = 60  # no client request this long: stop upstream + ffmpeg
AHEAD = 10  # segments (60 s) ffmpeg may run ahead of the player before it is paused (tmpfs size)
KEEP_BEHIND = 5  # segments kept behind the player (hls.js keeps its own back buffer)
NEAR = 4  # a request up to this many segments past ffmpeg's output waits instead of restarting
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

    def __init__(self, dc, movie: dict, rel: dict):
        self.dc = dc
        self.mid = movie["id"]
        self.name = movie.get("name") or str(self.mid)
        self.ext = rel.get("ext") or "mp4"
        q = {"m3u_account_id": rel["account"], "stream_id": rel["stream_id"]} if rel.get("account") else {}
        self.base = f"/proxy/vod/movie/{movie['uuid']}" + (f"?{urlencode(q)}" if q else "")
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
            except Exception:
                pass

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
                # /proxy/vod/movie/<uuid>/<session>[/<profile>]
                self.sid = parts[5] if len(parts) > 5 else None
                r = await self.dc.open_stream(self.path, hdr)
            if self.closed:
                await r.aclose()
                return None
            self.cur = r
            self.opens += 1
            log.debug("%s: open #%d %s -> %s in %.2f s", self.name, self.opens, rng, r.status_code, time.time() - t0)
            return r

    async def done(self, r):
        if self.cur is r:
            self.cur = None
        try:
            await r.aclose()
        except Exception:
            pass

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


class HlsJob:
    def __init__(self, vod, src: Source, mode: str, info: dict, start: int):
        self.vod = vod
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
        cmd += ["-i", url, "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn"]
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
        self.meta: dict[int, tuple[dict, dict]] = {}  # movie -> (movie, chosen relation)
        self.lists: dict[str, tuple[float, object]] = {}
        self.lock = asyncio.Lock()
        self.probing: dict[int, asyncio.Future] = {}
        self._enc = None
        self.spike_task = None
        self.reaper = asyncio.create_task(self._reap())

    # ---------- catalogue ----------
    async def movies(self, search: str, page: int):
        from .body import Body
        key = f"{search}\0{page}"
        hit = self.lists.get(key)
        if hit and time.time() - hit[0] < LIST_TTL:
            return hit[1]
        q = {"page": page, "page_size": PAGE_SIZE}
        if search:
            q["name"] = search
        else:
            q["ordering"] = "-year"
        r = await self.dc.get("/api/vod/movies/", params=q)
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
                "duration": m.get("duration_secs")}

    async def _meta(self, mid: int):
        hit = self.meta.get(mid)
        if hit:
            return hit
        m = await self.dc.get_json(f"/api/vod/movies/{mid}/")
        rels = await self.dc.get_json(f"/api/vod/movies/{mid}/providers/")
        rel = {}
        if rels:
            # mp4 first: the best chance of direct play; ties keep Dispatcharr's order
            best = min(rels, key=lambda r: EXT_RANK.get((r.get("container_extension") or "").lower(), 9))
            rel = {"account": (best.get("m3u_account") or {}).get("id"), "stream_id": best.get("stream_id"),
                   "ext": (best.get("container_extension") or "").lower(), "id": best.get("id"),
                   "exts": sorted({(r.get("container_extension") or "").lower() for r in rels})}
        if len(self.meta) > 2000:
            self.meta.clear()
        self.meta[mid] = (m, rel)
        return m, rel

    # ---------- sessions ----------
    def touch(self, mid: int):
        self.seen[mid] = time.time()

    async def source(self, mid: int, evict: bool = True) -> Source:
        async with self.lock:
            src = self.sources.get(mid)
            if src and not src.closed:
                return src
            if evict:  # one movie at a time: its connection goes first
                for other in list(self.sources):
                    if other != mid:
                        await self._stop(other, "another movie started")
            m, rel = await self._meta(mid)
            src = self.sources[mid] = Source(self.dc, m, rel)
            self.touch(mid)
            return src

    async def _stop(self, mid: int, why: str):
        src = self.sources.pop(mid, None)
        job = self.jobs.pop(mid, None)
        if src or job:
            log.info("%s: stopping (%s)", src.name if src else mid, why)
        if src:
            await src.stop()  # upstream first
        if job:
            await job.stop()

    async def release(self, mid: int):
        async with self.lock:
            await self._stop(mid, "released")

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
    async def proxy(self, mid: int, rng: str | None, viewer: bool):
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
    def _cached_info(self, mid: int):
        row = self.db.execute("SELECT value FROM cache WHERE key=?", (f"vodinfo:{mid}",)).fetchone()
        return json.loads(row[0]) if row else None

    async def info(self, mid: int, refresh: bool = False, evict: bool = True) -> dict:
        if evict:
            self.touch(mid)
        if not refresh:
            hit = self._cached_info(mid)
            if hit:
                return hit
        fut = self.probing.get(mid)
        if fut:
            return await asyncio.shield(fut)
        fut = self.probing[mid] = asyncio.get_running_loop().create_future()
        try:
            res = await self._probe(mid, evict)
            fut.set_result(res)
            return res
        except Exception as e:
            fut.set_exception(e)
            fut.exception()  # mark retrieved
            raise
        finally:
            self.probing.pop(mid, None)

    async def _probe(self, mid: int, evict: bool) -> dict:
        src = await self.source(mid, evict)
        m, rel = self.meta[mid]
        url = f"http://127.0.0.1:{self.port}/api/vod/src/{mid}?k={self.key}"
        t0 = time.time()
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", "-show_entries",
            "format=format_name,duration,bit_rate:stream=codec_type,codec_name,profile,pix_fmt,channels,width,height",
            "-of", "json", url, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise RuntimeError("probe timeout")
        finally:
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
                            "width": v.get("width"), "height": v.get("height")},
            "audio": a and {"codec": a.get("codec_name"), "profile": a.get("profile"), "channels": a.get("channels")},
            "probe_ms": int((time.time() - t0) * 1000), "probed": int(time.time()),
        }
        info["auto"] = pick_mode(info)
        self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                        (f"vodinfo:{mid}", json.dumps(info), time.time()))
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
    def playlist(info: dict, mode: str) -> bytes:
        dur = float(info.get("duration") or 0)
        n = max(1, math.ceil(dur / SEG))
        out = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{SEG + 4}",
               "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-MEDIA-SEQUENCE:0"]
        for k in range(n):
            d = min(SEG, dur - k * SEG) if dur else SEG
            out.append(f"#EXTINF:{max(d, 0.1):.3f},")
            out.append(f"hls/{mode}/{k}.ts")
        out.append("#EXT-X-ENDLIST")
        return ("\n".join(out) + "\n").encode()

    async def hls_start(self, mid: int, mode: str, info: dict, k: int = 0) -> HlsJob:
        """Job for mode at segment k: reuse the running one when k is close."""
        src = await self.source(mid)
        async with self.lock:
            job = self.jobs.get(mid)
            if job and job.mode == mode and (job.running or job.finished):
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
            job = HlsJob(self, src, mode, info, k)
            self.jobs[mid] = job
            await job.run()
            return job

    async def segment(self, mid: int, mode: str, k: int) -> Path | None:
        self.touch(mid)
        info = await self.info(mid)
        job = await self.hls_start(mid, mode, info, k)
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

    # ---------- spike list ----------
    def spike_cached(self):
        row = self.db.execute("SELECT value FROM cache WHERE key='vodspike'").fetchone()
        return json.loads(row[0]) if row else None

    def spike(self) -> dict:
        hit = self.spike_cached()
        if hit and hit.get("done"):
            return hit
        if self.spike_task is None or self.spike_task.done():
            self.spike_task = asyncio.create_task(self._spike_build())
        return hit or {"done": False, "items": []}

    async def _spike_build(self):
        """~20 movies across mp4/m4v/mkv and AAC/AC3/EAC3. Candidates come from
        the DB (no provider traffic); probes run one at a time, only while no
        movie is playing, each followed by stop_client."""
        want_ext = {"mp4": 9, "mkv": 9, "m4v": 3}
        cands: dict[str, list] = {e: [] for e in want_ext}
        try:
            for q in ({"year": 2021}, {"year": 2023}, {"year": 2019}, {"year": 2016}, {"year": 2024}):
                for page in (1, 2, 3, 4):
                    if all(len(cands[e]) >= want_ext[e] * 2 for e in want_ext):
                        break
                    d = await self.dc.get_json("/api/vod/movies/", params={**q, "page": page, "page_size": 100})
                    res = d.get("results") or []
                    allrels = []
                    for i in range(0, len(res), 10):  # DB-only lookups, 10 at a time
                        allrels += await asyncio.gather(*(
                            self.dc.get_json(f"/api/vod/movies/{m['id']}/providers/") for m in res[i:i + 10]))
                    for m, rels in zip(res, allrels):
                        exts = {(r.get("container_extension") or "").lower() for r in rels}
                        # bucket by the relation _meta will pick (mp4 > m4v > mkv)
                        top = min(exts, key=lambda e: EXT_RANK.get(e, 9)) if exts else None
                        if top in cands and len(cands[top]) < want_ext[top] * 2:
                            cands[top].append(self._item(m))
                    if not d.get("next"):
                        break
            log.info("spike: candidates %s", {e: len(v) for e, v in cands.items()})
            # Probe every candidate (one at a time), then pick: one of each
            # container/video/audio combo first, then fill up round-robin.
            order = []
            for i in range(max(len(v) for v in cands.values())):
                for e in ("mp4", "mkv", "m4v"):
                    if i < len(cands[e]):
                        order.append((e, cands[e][i]))
            pool = []
            for e, it in order:
                info = self._cached_info(it["id"])
                if not info:
                    if self.db.execute("SELECT 1 FROM cache WHERE key=?", (f"vodfail:{it['id']}",)).fetchone():
                        continue
                    while self.busy():  # never next to a playing movie
                        await asyncio.sleep(5)
                    try:
                        info = await self.info(it["id"], evict=False)
                    except Exception as ex:
                        log.info("spike: probe %s failed: %s", it["name"], ex)
                        self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, '1', ?)",
                                        (f"vodfail:{it['id']}", time.time()))
                        self.db.commit()
                        continue
                    finally:
                        async with self.lock:
                            if self.sources.get(it["id"]) and it["id"] not in self.jobs:
                                await self._stop(it["id"], "spike probe done")
                pool.append({**it, "info": {k: info.get(k) for k in ("format", "ext", "video", "audio", "auto", "duration")}})
            combo = lambda x: (x["info"]["ext"], (x["info"]["video"] or {}).get("codec"), (x["info"]["audio"] or {}).get("codec"))
            items, seen = [], set()
            for x in pool:
                if combo(x) not in seen:
                    seen.add(combo(x))
                    items.append(x)
            rest = [x for x in pool if x not in items]
            by_ext = {}
            for x in rest:
                by_ext.setdefault(x["info"]["ext"], []).append(x)
            while len(items) < 20 and any(by_ext.values()):
                for e in list(by_ext):
                    if by_ext[e] and len(items) < 20:
                        items.append(by_ext[e].pop(0))
            items = items[:20]
            self._save_spike({"done": True, "items": items, "built": int(time.time())})
            log.info("spike: %d movies", len(items))
        except Exception as ex:
            log.warning("spike build failed: %s", ex)

    def _save_spike(self, d):
        self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES ('vodspike', ?, ?)",
                        (json.dumps(d), time.time()))
        self.db.commit()

    async def close(self):
        self.reaper.cancel()
        if self.spike_task:
            self.spike_task.cancel()
        for mid in list(self.sources) + list(self.jobs):
            await self._stop(mid, "shutdown")
