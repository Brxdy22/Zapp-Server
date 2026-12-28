"""VOD movies and series episodes: list, probe, play (direct / remux / transcode).

Keys: a movie is its Dispatcharr id (int), an episode is "e<id>" (str); the
same pipeline serves both (episodes resolve through shows.py).

Many titles play at once (one Source per viewer and title; a play never stops another one). Each
Source is ONE upstream connection: it wraps one Dispatcharr VOD session and closes its open response
before it opens another (a new Range request, a seek, an ffmpeg reconnect). Sessions: the first viewer
of a title owns key <mid>; another viewer (?v=) of the same title gets its own key (<mid>, v), so two
players never close each other's response or restart each other's ffmpeg. A full account (Zapp's own
open sessions >= its Dispatcharr max_streams) is skipped for a new play when the title has another
source; none left: "source busy" (503), nothing running is stopped. ffmpeg jobs are capped
(MAX_JOBS, MAX_TRANSCODE: 429), direct play is not. ffmpeg/ffprobe never talk to Dispatcharr themselves: they read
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

from .dispatcharr import ajson
from . import skipmarks
from .quality import video_extra
from .native import probe_extra, tonemap_src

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
# ffmpeg jobs at once over all viewers (a seek or track change of a running job never counts twice).
# Remux copies video (light, paused when ahead); transcode: NVENC sessions or libx264 cores.
MAX_JOBS = max(1, int(os.environ.get("VOD_MAX_JOBS", "6") or 6))
MAX_TRANSCODE = int(os.environ.get("VOD_MAX_TRANSCODE", "0") or 0)  # 0 = auto: 4 with NVENC, 2 with libx264


_TASKS: set = set()  # dev131: running slow-switch tasks (kept referenced)


def ok_viewer(v) -> str:
    """?v= viewer id of a player (short [a-z0-9]), else "" (old clients: shared per-title session)."""
    return v if isinstance(v, str) and 0 < len(v) <= 24 and v.isalnum() and v.isascii() else ""


class SourceMoved(Exception):
    """dev131: the title moved to a faster source under this viewer: the player re-sources at the same spot."""


class Overloaded(Exception):
    """No room for one more ffmpeg job right now (MAX_JOBS / MAX_TRANSCODE)."""


class SourceBusy(Exception):
    """No source with a free slot for this title."""

    def __init__(self, account, rec=None):
        super().__init__(f"source {account} busy")
        self.account = account
        self.rec = rec  # dev106: {rec, title} when the slot is held for a recording about to start


# Upstream 5xx (not a BUSY answer): the title's source is held for DOWN_STEPS[n] s after its n-th failure in a row;
# inside the hold nothing opens upstream (no ffmpeg restart, no probe): a fast 502 with Retry-After instead.
DOWN_STEPS = (2, 5, 15, 30)
DOWN_KEEP = 600  # a hold this old (past its end) is forgotten: the next failure starts the ladder again
# A 500 on open is often one-off (a provider's intermittent 404 reaches us as Dispatcharr's 500): tried again before
# it counts toward the hold. Only 500: never a refusal (403 / 458), never a busy answer. Short delay: the native
# player's read timeout is 8 s.
OPEN_RETRIES = 2
OPEN_RETRY_S = 2.0


# Provider slot still held (upstream 460 / 458: it counts a connection that is gone). Dispatcharr relays both as a
# plain 500, so a 500 is checked against m3u-failover's /__status for that account (stuck_slot_seconds, set after
# 20 s of 460 / 458). Such an account is left alone for STUCK_S s: no quick retry, not a title failure.
STUCK_CODES = (458, 460)
STUCK_S = 60
STUCK_ASK = "http://127.0.0.1:%d/__status"


def down_wait(fails: int) -> int:
    return DOWN_STEPS[min(max(fails, 1), len(DOWN_STEPS)) - 1]


class UpstreamDown(Exception):
    """The title's source answered 5xx recently: held, try again in `wait` s (or another source)."""

    def __init__(self, status: int, wait: float, fails: int):
        super().__init__(f"upstream {status}, held {wait:.0f} s")
        self.status, self.wait, self.fails = status, wait, fails


class SlotStuck(UpstreamDown):
    """The title's account has a stuck provider slot and no other source can take over."""

    def __init__(self, wait: float):
        super().__init__(460, wait, 1)


SEG_WAIT = 40  # max wait for one segment (cold start incl. upstream open)
FIRST_WAIT = 20  # dev78: a new job with no first segment this long, whose upstream sent nothing
FIRST_SILENT = 15  # for this long (wedged, not just slow: a slow one keeps its progress), is restarted once
STALL = 8  # dev78: an open upstream response silent this long is reopened at the byte it stopped on
STALL_REOPENS = 3  # ... this many times in a row, then the response ends (ffmpeg reconnects or the job fails)
STALL_OK = 1 << 20  # bytes after a reopen that count as flowing again (the reopen count starts over)
# dev131 slow-source failover (Auto only, another source with a free slot): SLOW_STALLS stalls within SLOW_STALL_WIN s,
# or upstream throughput under SLOW_FRAC of the file's average bitrate over SLOW_WIN s of time spent waiting on
# upstream (our own reader pausing never counts), or a BUSY answer mid-play -> the title moves to the next source
# at the same spot (sources.py slow(): the slow one is skipped for that title SLOW_TTL). Counters only.
SLOW_STALLS = 2
SLOW_STALL_WIN = 120
SLOW_WIN = 30
SLOW_FRAC = 0.6
# 1.3.3.3-dev3: the mid-play move is ON again (user decision, reverses 1.3.2.5): a slow playing VOD goes to
# another usable source at the same spot (sources.py slow(), SLOW_HOPS per title), and AutoSwitch hears of it only
# when no usable source is left. VOD_SLOW_SWITCH=0 turns the move off (slow sources then only remembered).
SLOW_SWITCH = os.environ.get("VOD_SLOW_SWITCH", "1") != "0"
# 1.3.3.3: a stalled / under-bitrate source is also told to Gluetun AutoSwitch (same network namespace, local only),
# which may change the VPN exit once. At most one report per title + source in SLOW_REPORT_S; failures ignored.
AUTOSWITCH_SLOW_URL = "http://127.0.0.1:9733/vod-slow"
SLOW_REPORT_S = 120
# 1.3.3.3-dev4: before moving a title, AutoSwitch is asked which accounts it knows are refusing / blocked here
# (short timeout, cached, fail-open), and an account that answered 500/502/503 is no switch target for PAUSE_5XX s.
AUTOSWITCH_ACCOUNTS_URL = "http://127.0.0.1:9733/vod-accounts"
ASK_TIMEOUT = 1.5
ASK_TTL = 30
PAUSE_5XX = 300
REFUSED = (403, 458, 520)  # upstream refusals AutoSwitch must know about (a new exit would not fix them)
REFUSED_KEEP = 1800
MOVED_KEEP = 120  # s a "your source moved" mark waits for that viewer's next request (409 -> player re-sources)
PROBE_TIMEOUT = 45
# dev135 quick start: a Matroska source is probed and remuxed / transcoded from the start as a plain stream
# (-seekable 0): the demuxer reads Info / Tracks / Chapters in order and never seeks to the SeekHead entries
# at the file end (Tags), each seek being a new upstream open (seconds on a slow provider; 20.8 -> 7.3 s
# measured). Short probe window too. A quick probe that misses anything needed (video, duration, audio
# channels) or fails is redone the full (old) way at once.
QUICK_EXTS = {"mkv", "webm"}
QUICK_PROBE = ["-probesize", "2000000", "-analyzeduration", "2000000"]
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
# 1.1.2: HDR (HDR10 / HLG / DV with an HDR base) -> SDR BT.709 tone-map on transcode, on the GPU (tonemap_opencl).
# gpu (default) | auto (same: no CPU fallback, by choice: a CPU tone-map costs ~4-5 cores per stream) | off.
# OpenCL missing / probe failed -> plain transcode (pale picture, hdr_warn washed), as before 1.1.2.
VOD_TONEMAP = (os.environ.get("VOD_TONEMAP", "gpu").strip().lower() or "gpu")
if VOD_TONEMAP not in ("gpu", "auto", "off"):
    VOD_TONEMAP = "gpu"
# scale first (4K -> 1080 on the CPU is cheap, a 4K tone-map is not: 1.2x vs 3.3x realtime), then the GPU:
# p010 up, tone-map (hable: closest to the SDR reference on a synthetic PQ clip, see wiki), nv12 down; nv12 goes to
# NVENC / libx264 as is (an extra format=yuv420p here cost ~2.5 CPU cores per stream: measured)
TM_FILTER = ("format=p010,hwupload,tonemap_opencl=tonemap=hable:desat=0:t=bt709:m=bt709:p=bt709:r=tv:format=nv12,"
             "hwdownload,format=nv12")
TM_DEV = ["-init_hw_device", "opencl=ocl", "-filter_hw_device", "ocl"]
# BT.709 tags: on the frames (setparams; ffmpeg 7 encoders take the frames' tags) AND as output options. Both
# together are needed: output options alone make ffmpeg 7.1 insert a real BT.2020 -> BT.709 matrix conversion on
# the CPU (~3 cores) and still leave PQ / BT.2020 tags; setparams alone keeps the source tags on some paths.
BT709 = ",setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
BT709_OPTS = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
SD_PRIMARIES = {"bt470bg", "smpte170m", "bt470m"}  # SD sources keep their own (BT.601) tags
_TM = {"ok": None, "task": None}  # OpenCL tone-map probe: once per process, shared by every Vod pipeline
# 1.2.1: Dolby Vision profile 5 / 10.0 (no base layer, IPTPQc2 colours): only libplacebo (Vulkan) can reshape it
# (apply_dolbyvision reads the RPU the HEVC decoder attaches). Scale to 1080 first (same as TM_FILTER), then the GPU.
# Probe passed -> tone-mapped (hdr_warn tonemapped); probe failed / Vulkan missing -> plain chain (dvcolors), as before.
PL_FILTER = ("hwupload,libplacebo=apply_dolbyvision=1:tonemapping=bt.2390:colorspace=bt709:color_primaries=bt709:"
             "color_trc=bt709:range=tv:format=yuv420p,hwdownload,format=yuv420p")
PL_DEV = ["-init_hw_device", "vulkan=vk", "-filter_hw_device", "vk"]
_PL = {"ok": None, "task": None}  # libplacebo (Vulkan) probe: once per process, only when a DV5 title transcodes


async def _tm_probe() -> bool:
    ok = False
    try:
        p = await asyncio.create_subprocess_exec(
            "ffmpeg", "-hide_banner", "-loglevel", "error", *TM_DEV, "-f", "lavfi", "-i", "color=s=256x144:d=0.1",
            "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,"
            + TM_FILTER, "-f", "null", "-",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        ok = await asyncio.wait_for(p.wait(), 20) == 0
    except Exception:
        ok = False
    _TM["ok"] = ok
    log.info("HDR tone-map (OpenCL): %s", "on" if ok else "not available (HDR transcodes stay pale)")
    return ok


async def tonemap_ok() -> bool:
    """True when HDR transcodes are tone-mapped (VOD_TONEMAP not off and the OpenCL probe passed; probed once)."""
    if VOD_TONEMAP == "off":
        return False
    if _TM["ok"] is not None:
        return _TM["ok"]
    if _TM["task"] is None or _TM["task"].done():
        _TM["task"] = asyncio.ensure_future(_tm_probe())
    return await asyncio.shield(_TM["task"])


def tonemap_known():
    """Probe result without waiting: True / False, None = not probed yet."""
    return False if VOD_TONEMAP == "off" else _TM["ok"]


async def _pl_probe() -> bool:
    ok = False
    try:
        p = await asyncio.create_subprocess_exec(
            "ffmpeg", "-hide_banner", "-loglevel", "error", *PL_DEV, "-f", "lavfi", "-i", "color=s=256x144:d=0.1",
            "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc,"
            + PL_FILTER, "-f", "null", "-",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        ok = await asyncio.wait_for(p.wait(), 20) == 0
    except Exception:
        ok = False
    _PL["ok"] = ok
    log.info("Dolby Vision 5 tone-map (libplacebo / Vulkan): %s", "on" if ok else "not available (DV5 colours wrong)")
    return ok


async def dv_tonemap_ok() -> bool:
    """1.2.1: True when DV5 / DV10.0 transcodes are reshaped + tone-mapped (VOD_TONEMAP not off and the libplacebo
    Vulkan probe passed; probed once, on the first DV5 title, never for other titles)."""
    if VOD_TONEMAP == "off":
        return False
    if _PL["ok"] is not None:
        return _PL["ok"]
    if _PL["task"] is None or _PL["task"].done():
        _PL["task"] = asyncio.ensure_future(_pl_probe())
    return await asyncio.shield(_PL["task"])
TEXT_SUBS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
MAX_SUBS = 8  # text subtitle tracks written as WebVTT sidecars per job
MAX_AUDIO = 31  # highest audio index a client may ask for (?a=)


def _lang(s: dict) -> str:
    t = {k.lower(): v for k, v in (s.get("tags") or {}).items()}
    lang = str(t.get("language") or "").strip().lower()
    return "" if lang == "und" else lang


def _probe_ok(d: dict) -> bool:
    """dev135: a quick probe answer holds all the play decision needs: a duration, a sized video stream, and a
    codec + channel count for every audio stream (else the full probe runs)."""
    try:
        if not float((d.get("format") or {}).get("duration") or 0) > 0:
            return False
    except (TypeError, ValueError):
        return False
    streams = d.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not v or not v.get("codec_name") or not v.get("width") or not v.get("pix_fmt"):
        return False
    return all(s.get("codec_name") and isinstance(s.get("channels"), int) and s["channels"] > 0
               for s in streams if s.get("codec_type") == "audio")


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

    def __init__(self, dc, key, movie: dict, rel: dict, v: str = ""):
        self.dc = dc
        self.mid = key  # the title
        self.v = v  # viewer id ("" = owner / old client)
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
        self.rx = 0  # dev78: bytes in from upstream (all responses), and when the last ones came
        self.rx_at = 0.0
        self.stalls: list = []  # dev131: recent stall times (slow-source failover)
        self.up_t = 0.0  # dev131: s spent waiting on upstream / bytes in, this measuring window
        self.up_b = 0
        self.slow = False  # dev131: a slow-source switch was asked for (once per session)
        self.entry = None  # VOD cache: the file this session reads
        self.rider = False  # ... from disk only: no upstream connection of its own

    async def _drop_cur(self):
        r, self.cur = self.cur, None
        if r is not None:
            try:
                await r.aclose()
            except Exception as e:  # upstream already closed
                log.debug("upstream close: %r", e)

    async def drop_upstream(self):
        """Before an ffmpeg restart. Never the VOD cache's read-ahead: ffmpeg does not read upstream then."""
        if self.entry is None or self.entry.fetcher is None:
            await self._drop_cur()

    async def open(self, rng: str | None):
        """Open upstream (closing any open response first). Returns the
        response (caller hands it back via done()) or None when stopped."""
        async with self.lock:
            await self._drop_cur()
            if self.closed:
                return None
            hdr = {"Range": rng} if rng else {}
            if self.v:  # a second player of one title: Dispatcharr tells viewers apart by IP + user agent and would
                # resume (wait for) the first player's session instead of opening one of its own
                ua = getattr(getattr(self.dc, "http", None), "headers", {}).get("user-agent") or "zapp"
                hdr["User-Agent"] = f"{ua} viewer/{self.v}"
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

    async def park(self):
        """VOD cache: the whole file is on disk, the provider slot goes back; the session stays."""
        async with self.lock:
            await self._drop_cur()
            sid, self.sid, self.path = self.sid, None, None
        if sid:
            try:
                await self.dc.post("/proxy/vod/stop_client/", json={"client_id": sid}, timeout=3)
            except Exception as e:
                log.debug("%s: stop_client skipped: %s", self.name, type(e).__name__)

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


def range_of(rng: str | None) -> tuple[int | None, str]:
    """'bytes=A-' / 'bytes=A-B' -> (A, 'B' or ''); no header -> (0, ''); a suffix or odd range -> (None, '')."""
    if not rng:
        return 0, ""
    a, _, b = rng.strip().removeprefix("bytes=").partition("-")
    if not a.isdigit() or (b and not b.isdigit()) or "," in rng:
        return None, ""
    return int(a), b


def gap_wait(closed: dict, account, now: float, same=None, gap: float = GAP) -> float:
    """Seconds to wait before a new session on `account`: GAP after the last close on it (or on an account of the
    same provider: same(a, b)). closed: {account: closed at}."""
    w = 0.0
    for b, t in closed.items():
        if account is not None and (b == account or (same and same(account, b))):
            w = max(w, gap - (now - t))
    return max(0.0, w)


class HlsJob:
    def __init__(self, vod, src: Source, mode: str, info: dict, start: int, audio: int = 0, sk=None, ac: str = "aac"):
        self.vod = vod
        self.ac = ac  # dev126: audio out: aac (stereo, every web player) | copy | eac3 (native players only)
        self.sk = src.mid if sk is None else sk  # session key in Vod.jobs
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
        self.rx0 = getattr(src, "rx", 0)  # dev78: upstream bytes at start (first segment log: how fast the source sends)
        self.err = b""
        self.stopping = False
        self.retried = False  # dev78: already restarted once for a missing first segment
        self.next = None  # dev78: the job that replaced this one on that restart
        self.tm = ""  # 1.1.2: hdr10 | hlg = tone-mapped on the GPU (set by run); 1.2.1: dv5 = libplacebo

    def _vf(self) -> tuple[list, str]:
        """1.1.2: transcode video filter -> (device args before -i, -vf). Scale to 1080 first, then the tone-map."""
        h = (self.info.get("video") or {}).get("height") or 0
        vf = "scale=-2:1080," if h > 1080 else ""
        if self.tm == "dv5":  # 1.2.1: DV without a base layer: libplacebo reshapes (RPU) + tone-maps on Vulkan
            return PL_DEV, vf + PL_FILTER + self._tags()
        if self.tm:
            return TM_DEV, vf + TM_FILTER + self._tags()
        return [], vf + "format=yuv420p" + self._tags()

    def _tags(self) -> str:
        """1.1.2: output colour tags. H.264 8-bit SDR out: BT.709 (the old command copied the source's BT.2020 /
        PQ tags onto 8-bit SDR). An SD source (BT.601 primaries, not HDR) keeps its own tags (no matrix change)."""
        v = self.info.get("video") or {}
        hdr = v.get("dovi") or str(v.get("transfer") or "").lower() in ("smpte2084", "arib-std-b67")
        if not hdr and str(v.get("primaries") or "").lower() in SD_PRIMARIES:
            return ""
        return BT709

    def _cmd(self, enc: str) -> list[str]:
        url = f"http://127.0.0.1:{self.vod.port}/api/vod/src/{self.mid}?k={self.vod.key}"
        if isinstance(self.sk, tuple):
            url += f"&v={self.sk[1]}"
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
               "-reconnect", "1", "-reconnect_on_network_error", "1", "-reconnect_delay_max", "4"]
        if enc == "h264_nvenc":
            cmd += ["-hwaccel", "cuda"]  # GPU decode too (frames come back to RAM; falls back to CPU)
        dev, vf = self._vf() if self.mode == "transcode" else ([], "")
        cmd += dev  # 1.1.2: OpenCL (1.2.1: Vulkan for dv5) device only for a tone-map job
        if self.start:
            # remux: snap to the keyframe before (copy cannot cut elsewhere);
            # transcode: exact start, so keyframes land on segment edges
            cmd += ["-ss", str(self.start * SEG)] + (["-noaccurate_seek"] if self.mode == "remux" else [])
        elif getattr(self.vod, "persist", False) and "matroska" in (self.info.get("format") or ""):
            cmd += ["-seekable", "0"]  # dev135: from the start, read in order (no header seeks = no extra upstream opens)
        if self.mode == "remux" and getattr(self.vod, "persist", False):
            cmd += QUICK_PROBE  # dev135: copy needs no long stream analysis (the probe already has every track)
        cmd += ["-i", url, "-map", "0:v:0", "-map", f"0:a:{self.audio}?", "-sn", "-dn"]
        if self.mode == "remux":
            cmd += ["-c:v", "copy"]
        else:
            cmd += ["-vf", vf, "-force_key_frames", f"expr:gte(t,n_forced*{SEG})"]  # t counts from the output start
            cmd += BT709_OPTS if vf.endswith(BT709) else []
            if enc == "h264_nvenc":
                cmd += ["-c:v", "h264_nvenc", "-preset", "p4", "-forced-idr", "1", "-rc", "vbr", "-cq", "23",
                        "-maxrate", TRANSCODE_MAXRATE, "-bufsize", "16M", "-profile:v", "high"]
            else:
                cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
                        "-maxrate", TRANSCODE_MAXRATE, "-bufsize", "16M", "-profile:v", "high"]
        cmd += self._audio_args() + [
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

    def _audio_args(self) -> list[str]:
        if self.ac == "copy":
            return ["-c:a", "copy"]
        if self.ac == "eac3":  # E-AC-3 takes at most 5.1: 7.1 (TrueHD / DTS-HD MA) folds down, 5.1 and less as is
            aud = (self.info.get("tracks") or {}).get("audio") or []
            ch = (aud[self.audio] if self.audio < len(aud) else self.info.get("audio") or {}).get("channels")
            return ["-c:a", "eac3", "-b:a", "640k"] + (["-ac", "6"] if not isinstance(ch, int) or ch > 6 else [])
        return ["-c:a", "aac", "-b:a", "192k", "-ac", "2"]

    def _audio_desc(self) -> str:
        """dev132 (audio check): which audio track goes out how, for the job start log line."""
        aud = (self.info.get("tracks") or {}).get("audio") or []
        a = (aud[self.audio] if self.audio < len(aud) else self.info.get("audio")) or {}
        return f"#{self.audio} {a.get('codec') or '?'} {a.get('channels') or '?'}ch -> {self.ac}"

    async def run(self):
        self.dir.mkdir(parents=True)
        enc = await self.vod.encoder() if self.mode == "transcode" else "copy"
        self.enc = enc
        if self.mode == "transcode":
            self.tm = await self.vod.tonemap(self.info, self.mid)
        self.proc = await asyncio.create_subprocess_exec(
            *self._cmd(enc), stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        log.info("%s: %s from seg %d (%s%s), audio %s", self.src.name, self.mode, self.start, enc,
                 f", tone-map {self.tm}" if self.tm else "", self._audio_desc())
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
            low = self.err.lower()
            hit = (b"vulkan" in low or b"placebo" in low) if self.tm == "dv5" else b"opencl" in low
            if self.tm and self.proc.returncode and not self.stopping and hit:
                self.vod.tm_failed(self.mid)  # 1.1.2: the next job of this title runs the plain chain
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
    slow_info = None  # set by sources.py: async (key, account) -> (account name, source count)
    Src = Source  # dev99: the recordings player (dvrplay.RecVod) plays its own source kind through this pipeline
    persist = True  # probe results go to the DB cache (recordings keep theirs in memory: the file can change)
    vcache = None  # set by main when VOD_CACHE=1: vodfetch.VodCache (never for recordings)

    def __init__(self, dc, db, tmp: Path, port: int):
        self.dc = dc
        self.db = db
        self.tmp = tmp
        self.port = port
        self.key = secrets.token_urlsafe(24)  # for the local ffmpeg -> /api/vod/src link
        self.tmp.mkdir(parents=True, exist_ok=True)
        for p in self.tmp.iterdir():
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        # session key: the title (first viewer) or (title, viewer id) for another viewer of it (_sk)
        self.sources: dict = {}
        self.jobs: dict = {}
        self.seen: dict = {}  # session -> last client request
        self.owner: dict = {}  # title -> viewer id of the session at key <title>
        self.opening: dict = {}  # session -> future while its Source is being set up (outside the lock)
        self.limit = None  # set by sources.py: account -> max sessions (None: no known limit)
        self.reroute = None  # set by sources.py: async (key, avoid accounts) -> relation (skips full accounts)
        self.meta: dict = {}  # key -> (movie/episode, chosen relation)
        self.episodes = None  # set by main: async eid -> (episode dict, relation)
        self.choose = None  # set by sources.py: async (key, movie relations | None, relation) -> relation
        self.fallback = None  # set by sources.py: async key -> True if another source is left
        self.quality = None  # set by main: quality.Quality (badges from the probes played titles get anyway)
        self.picked = None  # set by sources.py: async key -> the account picked by hand (None: auto / order)
        self.same = None  # set by sources.py: (account, account) -> True when both are on one provider server
        self.slowed = None  # dev131: set by sources.py: async (key, account, why) -> True when it moved the title
        self.slow_mark = None  # 1.3.2.5: set by sources.py: (key, account) -> played last at the next start (SLOW_TTL)
        self.slow_posted: dict = {}  # (title, account) -> last report to AutoSwitch
        self.refused: dict = {}  # account -> (status, at) of its last upstream refusal
        self.pause5: dict = {}  # account -> no switch target until (it answered 500/502/503)
        self.health: dict = {}  # account -> {"ok": at, "state": slow|refused, "error": short text, "at": at}
        self.rates: dict = {}  # dev131: key -> average bytes/s of the file that plays (from its probe)
        self.moved: dict = {}  # dev131: (key, viewer id) -> when its session moved to a faster source
        self.guard = None  # dev106: set by main: dvrslots.Guard (vod_blocker: a slot held for a starting recording)
        self.closed_at: dict = {}  # account -> last session close (GAP)
        self.stuck: dict = {}  # account -> slot stuck until
        self.slot_port = None  # account -> its m3u-failover port (sources.py)
        self.down: dict = {}  # (title, account) -> [5xx in a row, held until, last status]
        self.lists: dict[str, tuple[float, object]] = {}
        self.lock = asyncio.Lock()
        self.probing: dict = {}  # key -> [generation, future] of the probe running now
        self.gen: dict = {}  # key -> bumped per source change: an older probe is not shared and does not fall back
        self.procs: dict = {}  # key -> running ffprobe (killed on a source change)
        self._enc = None
        self.tm_bad: set = set()  # 1.1.2: titles whose OpenCL tone-map failed once (plain transcode after)
        self.peers: list = []  # dev99: other Vod pipelines (recordings): their ffmpeg jobs count toward MAX_JOBS too
        # dev136 pre-warm: {mid, task, claimed} of the one title page probe running now (None: none). claimed = a
        # play of that title joined it (the play owns the session from then on: never cancelled, never dropped).
        self.warming = None
        self.idle = None  # dev136: set by main: () -> True when no live job / recording runs (pre-warm gate)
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
            d = await ajson(r)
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
            rel = await self._on_disk(mid, rel)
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
        rel = await self._on_disk(mid, rel)
        if len(self.meta) > 2000:
            self.meta.clear()
        self.meta[mid] = (m, rel)
        return m, rel

    async def _on_disk(self, mid, rel: dict) -> dict:
        """A complete cached file of the title wins the source choice (unless another one is picked by hand)."""
        e = self.vcache.store.complete_for(mid) if self.vcache is not None else None
        if e is None or (self.picked is not None and await self.picked(mid) not in (None, e.account)):
            return rel
        return {**rel, "account": e.account, "stream_id": e.stream_id, "ext": e.ext, "exts": [e.ext] if e.ext else []}

    # ---------- sessions ----------
    def _sk(self, mid, v: str = ""):
        """Session key of viewer v on title mid: the title itself (its first viewer, or an old client without
        v), else (mid, v) while another viewer owns the title's session."""
        if v:
            k = (mid, v)
            if k in self.sources or k in self.jobs or k in self.opening:
                return k
            src = self.sources.get(mid)
            if ((src is not None and not src.closed) or mid in self.opening) and self.owner.get(mid, "") != v:
                return k
        return mid

    def session(self, mid, v: str = ""):
        """The open Source of viewer v on title mid, else None (never opens one)."""
        src = self.sources.get(self._sk(mid, v))
        return src if src is not None and not src.closed else None

    def touch(self, mid, v: str = ""):
        self.seen[self._sk(mid, v)] = time.time()

    def used(self, account, skip=None) -> int:
        """Open sessions on an account (the one Dispatcharr really plays from, once known)."""
        n = 0
        for k, s in self.sources.items():
            if k != skip and not s.closed and not s.rider and (s.actual if s.actual is not None else s.account) == account:
                n += 1
        return n

    def full(self, account, skip=None) -> bool:
        lim = self.limit(account) if self.limit and account is not None else None
        return bool(lim) and self.used(account, skip) >= lim

    async def room(self, mid, v: str = ""):
        """Before a new session: the title's account has a free slot, else move to a source that has one
        (this title only; nothing running stops; a hand pick too). None free: SourceBusy. In memory, no
        request unless the account is full."""
        if (self.limit is None and self.guard is None) or self.session(mid, v) is not None:
            return
        _, rel = await self._meta(mid)
        a = rel.get("account")
        if a is None or (self.vcache is not None and self.vcache.complete(rel, mid)):
            return
        rb = await self._rec_hold(a)  # dev106: a slot held for a recording about to start counts as full
        if rb is None and (self.limit is None or not self.full(a)):
            return
        if self.reroute is None:
            raise SourceBusy(a, rb)
        avoid = {b for b in {s.actual if s.actual is not None else s.account for s in self.sources.values()}
                 if b is not None and self.limit is not None and self.full(b)}
        if rb is not None:
            avoid.add(a)
        new = await self.reroute(mid, avoid)
        b = new.get("account") if new else None
        if b is None or b in avoid or (b != a and await self._rec_hold(b) is not None):
            log.info("%s: every source is busy (provider connection limit or a starting recording)", mid)
            raise SourceBusy(a, rb)
        log.info("%s: source %s full, playing %s", mid, a, new.get("account"))
        self.gen[mid] = self.gen.get(mid, 0) + 1  # a probe of the old source is not shared
        self.meta[mid] = (self.meta[mid][0], new)

    async def _rec_hold(self, account):
        """dev106: Guard.vod_blocker for this account (None: no hold / guard off / guard slow: unchanged)."""
        if self.guard is None:
            return None
        try:
            return await asyncio.wait_for(self.guard.vod_blocker(account), 2)
        except Exception:
            return None

    async def source(self, mid, v: str = "") -> Source:
        loop = asyncio.get_running_loop()
        while True:
            async with self.lock:
                k = self._sk(mid, v)
                src = self.sources.get(k)
                if src and not src.closed:
                    return src
                wait = self.opening.get(k)
                if wait is None:
                    fut = self.opening[k] = loop.create_future()
                    if k == mid:
                        self.owner[mid] = v  # owned from now on: this viewer's other requests find it
                    break
            await asyncio.shield(wait)  # the same session is being set up by another request: use it
        try:
            # no lock held here: a provider slot wait or a slow lookup never holds up another title
            m, rel = await self._meta(mid)
            if self.vcache is not None and not self.vcache.complete(rel, mid):
                await self.vcache.preempt("a title plays")  # downloads are the lowest priority
            w = gap_wait(self.closed_at, rel.get("account"), time.time(), self.same)
            if w > 0:
                log.info("%s: waiting %.1f s for the provider to free the last slot", m.get("name") or mid, w)
                await asyncio.sleep(w)
            async with self.lock:
                src = self.sources[k] = self.Src(self.dc, mid, m, rel, v if k != mid else "")
                self.seen[k] = time.time()
            if len(self.sources) > 1:
                log.info("%s: %d sessions open", src.name, len(self.sources))
            return src
        finally:
            if self.opening.get(k) is fut:
                del self.opening[k]
            if k == mid and mid not in self.sources and self.owner.get(mid) == v:
                self.owner.pop(mid, None)  # setup failed: no owner
            fut.set_result(None)

    async def _stop(self, mid, why: str, mark: bool = False):
        """Stop one session (key from _sk)."""
        src = self.sources.pop(mid, None)
        job = self.jobs.pop(mid, None)
        self.seen.pop(mid, None)
        if not isinstance(mid, tuple):
            self.owner.pop(mid, None)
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

    def _keys(self, mid) -> list:
        """Every session of a title."""
        return [k for k in {*self.sources, *self.jobs} if k == mid or (isinstance(k, tuple) and k[0] == mid)]

    async def release(self, mid, v: str = ""):
        async with self.lock:
            await self._stop(self._sk(mid, v), "released")  # another viewer's session of the title stays

    async def forget(self, mid, account=None):
        """Another source for this title: stop its stream (the sessions on `account`, else all of the title),
        its probe, and drop the chosen relation (next play re-picks)."""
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
            for k in self._keys(mid):
                s = self.sources.get(k)
                if account is None or s is None or s.account == account:
                    await self._stop(k, "source change", mark=True)
            self.meta.pop(mid, None)

    async def _reap(self):
        while True:
            await asyncio.sleep(5)
            now = time.time()
            for k in list(self.sources):
                if now - self.seen.get(k, 0) > IDLE:
                    async with self.lock:
                        if k in self.sources and now - self.seen.get(k, 0) > IDLE:
                            await self._stop(k, "idle")

    def busy(self) -> bool:
        return bool(self.sources or self.jobs)

    # ---------- dev136 pre-warm (title page) ----------
    def quiet(self) -> bool:
        """Nothing plays: no VOD / recording session, job or setup here or in a peer, no live job, no recording
        (main's idle hook). Memory only."""
        for p in (self, *self.peers):
            if p.jobs or p.opening or any(not s.closed for s in p.sources.values()):
                return False
        return self.idle is None or bool(self.idle())

    def _adopt(self, w):
        """The play that joined a pre-warm owns its session (key = title): its requests find it, no second one."""
        mid, v = w["mid"], w.get("v")
        if v and self.owner.get(mid) == "" and (mid in self.sources or mid in self.opening):
            self.owner[mid] = v

    def unwarm(self, why: str, mid=None) -> bool:
        """Cancel the running pre-warm (of `mid` only, when given) unless a play joined it. Sync, no await: the
        task's own cleanup kills ffprobe and drops the session (upstream) at once."""
        w = self.warming
        if w is None or w["claimed"] or (mid is not None and w["mid"] != mid):
            return False
        self.warming = None
        w["task"].cancel()
        log.info("%s: pre-warm cancelled (%s)", mid if mid is not None else w["mid"], why)
        return True

    async def warm(self, mid):
        """Title page pre-warm: the quick probe (info) of a title with no cached probe, so Play starts fast.
        A skip reason (str) or the task running it (its result: "ok" / "failed"). One at a time; a new title
        replaces the old one. Skips: cached, something plays, 5xx hold, account full (Zapp, a recording hold or
        other clients). Inside the provider GAP the probe's source() waits it out (cancellable) first. The probe drops its upstream at once and the session goes, unless a play
        of the title joined it meanwhile (info: claimed)."""
        w = self.warming
        if w is not None and w["mid"] == mid:
            return w["task"]  # the same title again (a second tab / a quick revisit): the running one
        if not self.persist:
            return "off"
        if self._probed_ok(mid):
            return "cached"  # one indexed read, nothing else
        if w is not None and self.unwarm("replaced", w["mid"]):
            await asyncio.wait({w["task"]})  # its session is gone before the quiet check
        if not self.quiet():
            return "busy"
        if self.held(mid) is not None:
            return "held"
        try:
            _, rel = await self._meta(mid)
        except Exception as e:
            log.debug("%s: pre-warm lookup failed (%s)", mid, type(e).__name__)
            return "failed"
        a = rel.get("account")
        if a is not None:
            if self.limit is not None and self.full(a):
                return "full"
            if await self._rec_hold(a) is not None:
                return "full"  # a slot held for a recording about to start
            room = getattr(self.guard, "vod_room", None)
            if room is not None:
                try:
                    if not await asyncio.wait_for(room(a), 3):
                        return "full"  # other clients fill the account (Dispatcharr's view)
                except Exception as e:
                    log.debug("%s: pre-warm room check failed (%s)", mid, type(e).__name__)
                    return "full"  # unknown: never open a connection on a maybe-full account
        if self.warming is not None or not self.quiet() or self._probed_ok(mid):
            return "busy"  # something started while we looked
        task = asyncio.get_running_loop().create_task(self._warm_run(mid))
        self.warming = {"mid": mid, "task": task, "claimed": False, "v": ""}
        return task

    def _probed_ok(self, mid) -> bool:
        row = self._cached_info(mid)
        return bool(row) and "tracks" in row

    async def _warm_run(self, mid) -> str:
        st = "failed"
        try:
            await self.info(mid, warm=True)
            st = "ok"
        except asyncio.CancelledError:
            st = "cancelled"
            raise
        except Exception as e:
            log.info("%s: pre-warm probe failed (%s)", mid, type(e).__name__)
        finally:
            w = self.warming
            mine = w is not None and w["task"] is asyncio.current_task()
            if mine:
                self.warming = None
                if w["claimed"]:
                    self._adopt(w)
            if not (mine and w["claimed"]):  # nothing stays open: the session (and any upstream) goes now
                await asyncio.shield(self._warm_drop(mid))
            if st != "cancelled":
                log.info("%s: pre-warm %s%s", mid, st, " (play joined)" if mine and w["claimed"] else "")
        return st

    async def _warm_drop(self, mid):
        async with self.lock:
            if self.owner.get(mid, "") == "" and mid not in self.jobs:  # only the warm's own (viewer-less) session
                await self._stop(mid, "pre-warm done", mark=True)  # mark: the next open waits GAP

    # ---------- upstream 5xx hold ----------
    def note_down(self, mid, account, status: int, now: float | None = None):
        """One more 5xx in a row from the title's source: hold it DOWN_STEPS (2, 5, 15, 30 s)."""
        now = time.time() if now is None else now
        k = (mid, account)
        e = self.down.get(k)
        n = 1 if e is None or now - e[1] > DOWN_KEEP else e[0] + 1
        w = down_wait(n)
        self.down[k] = [n, now + w, status]
        if len(self.down) > 200:
            self.down = {a: b for a, b in self.down.items() if now - b[1] <= DOWN_KEEP}
        log.warning("%s: upstream %s (%d in a row), next open in %d s", mid, status, n, w)

    def held(self, mid, now: float | None = None, raw: bool = False):
        """UpstreamDown while the title's current source is held, else None. A dict lookup (empty: nothing)."""
        if not self.down and not self.stuck:
            return None
        hit = self.meta.get(mid)
        if not raw and self.vcache is not None and hit and self.vcache.healthy(hit[1], mid):
            return None  # enough of it is on disk: play on, the read-ahead keeps its own backoff
        a = hit[1].get("account") if hit else None
        now = time.time() if now is None else now
        if self.stuck.get(a, 0) > now:
            return SlotStuck(self.stuck[a] - now)
        e = self.down.get((mid, a))
        if e is None or e[1] <= now:
            return None
        return UpstreamDown(e[2], e[1] - now, e[0])

    # ---------- stuck provider slot ----------
    def is_stuck(self, account) -> bool:
        return self.stuck.get(account, 0) > time.time()

    async def _slot_stuck(self, account, status: int) -> bool:
        if account is None:
            return False
        if status in STUCK_CODES or self.is_stuck(account):
            return True
        port = self.slot_port(account) if status == 500 and self.slot_port else None
        if not port:
            return False
        try:
            async with httpx.AsyncClient(timeout=1, trust_env=False) as c:
                return (await c.get(STUCK_ASK % port)).json()["stuck_slot_seconds"] > 0
        except Exception:
            return False

    def note_stuck(self, mid, account):
        if not self.is_stuck(account):
            log.warning("%s: source %s: provider slot stuck, left alone for %d s", mid, account, STUCK_S)
            self.note_health(account, "refused", "provider slot stuck")
        self.stuck[account] = time.time() + STUCK_S
        self.down.pop((mid, account), None)

    async def unstick(self, mid) -> bool:
        """The title's account is stuck: move it to another usable source. False: none (or nothing stuck)."""
        m = self.meta.get(mid)
        a = m[1].get("account") if m else None
        if not self.is_stuck(a) or self.reroute is None:
            return False
        if self.vcache is not None and self.vcache.healthy(m[1], mid):
            return False  # enough on disk: no reason to move
        now = time.time()
        avoid = {b for d in (self.stuck, self.pause5) for b, until in d.items() if until > now}
        try:
            new = await self.reroute(mid, avoid)
        except Exception as e:
            log.debug("%s: no other source: %r", mid, e)
            return False
        if self.meta.get(mid) is not m:
            return True  # moved meanwhile
        b = new.get("account") if new else None
        if b is None or b in avoid or self.full(b):
            self.meta[mid] = m
            return False
        log.info("%s: source %s slot stuck, switching to %s", mid, a, b)
        self.mark_moved(mid, a)
        await self.forget(mid, a)
        self.meta[mid] = (m[0], new)
        return True

    def note_health(self, account, state: str, error: str = ""):
        """Settings > account health (memory only). error: a short fixed text, never an exception or a URL."""
        if account is None:
            return
        h = self.health.setdefault(account, {})
        if state == "ok":
            h["ok"] = time.time()
        else:
            h.update(state=state, error=error, at=time.time())

    def _up_ok(self, src):
        self.note_health(src.actual or src.account, "ok")
        if self.down:
            self.down.pop((src.mid, src.account), None)

    async def _open_retry(self, src, rng):
        """src.open, a 500 tried again OPEN_RETRIES times. None: stopped, or a newer request of this session
        opened meanwhile (never cut that one off)."""
        r = await src.open(rng)
        for _ in range(OPEN_RETRIES):
            if r is None or r.status_code != 500 or await self._slot_stuck(src.actual or src.account, 500):
                break
            await src.done(r)
            opens = src.opens
            await asyncio.sleep(OPEN_RETRY_S)
            if src.closed or src.opens != opens:
                return None
            r = await src.open(rng)
        return r

    # ---------- dev131 slow-source failover ----------
    def _slow_hit(self, mid, src, why: str):
        """The session's source is too slow (or refused mid-play): ask sources.py to move the title, once per
        session, off the byte path (a task). Hand-picked / no other source with a free slot: nothing changes."""
        if src.slow or src.closed or self.slowed is None or src.account is None:
            return
        src.slow = True
        report = not why.startswith("upstream")  # a refusal is not slowness
        if report:
            self.note_health(getattr(src, "actual", None) or src.account, "slow", why)
        # still slow later: look again
        try:
            asyncio.get_running_loop().call_later(SLOW_REPORT_S, setattr, src, "slow", False)
        except RuntimeError:  # no loop (sync caller): the session keeps its one report
            pass
        if not SLOW_SWITCH:
            if report:
                self._report_slow(mid, src)
            log.info("%s: source %s slow (%s), staying on it (no mid-play switch)", mid, src.account, why)
            if self.slow_mark is not None:
                self.slow_mark(mid, src.account)  # the next start of this title tries another source first
            return
        t = asyncio.get_running_loop().create_task(self._slow_go(mid, src, why, report))
        _TASKS.add(t)
        t.add_done_callback(_TASKS.discard)

    def _stuck_hit(self, mid, src):
        """A play got a stuck slot: note it and move off the byte path (a task)."""
        self.note_stuck(mid, src.actual or src.account)
        t = asyncio.get_running_loop().create_task(self.unstick(mid))
        _TASKS.add(t)
        t.add_done_callback(_TASKS.discard)

    def _report_slow(self, mid, src):
        """Tell AutoSwitch (a task, never on the byte path), once per title + source in SLOW_REPORT_S."""
        if self.slow_info is None:
            return
        account = src.actual or src.account
        now = time.time()
        loop = asyncio.get_running_loop()
        if now - self.slow_posted.get((mid, account), 0) < SLOW_REPORT_S:
            return
        if len(self.slow_posted) > 200:
            self.slow_posted = {k: t for k, t in self.slow_posted.items() if now - t < SLOW_REPORT_S}
        self.slow_posted[(mid, account)] = now
        t = loop.create_task(self._post_slow(mid, account, src.name))
        _TASKS.add(t)
        t.add_done_callback(_TASKS.discard)

    async def _post_slow(self, mid, account, title):
        try:
            name, others = await self.slow_info(mid, account)
            body = {"account": name, "title": title, "vod": str(mid), "sources": 1 + len(others), "others": others}
            hit = self.refused.get(account)
            if hit and time.time() - hit[1] < REFUSED_KEEP:
                body["refused"] = hit[0]
            # AutoSwitch answers after its speed check and move: wait for it, off every playback path
            async with httpx.AsyncClient(timeout=45, trust_env=False) as c:
                await c.post(AUTOSWITCH_SLOW_URL, json=body)
        except Exception as e:  # no plugin / no listener: playback is unaffected
            log.debug("%s: slow report skipped: %r", mid, e)

    def _note_refused(self, account, status):
        if status in (500, 502, 503) and account is not None:
            self.pause5[account] = time.time() + PAUSE_5XX
        if status in REFUSED and account is not None:
            self.refused[account] = (status, time.time())
            self.note_health(account, "refused", f"upstream {status}")

    async def _slow_go(self, mid, src, why, report=False):
        """Another source first; only when none can take over does AutoSwitch hear of it."""
        moved = False
        try:
            moved = await self.slowed(mid, src.account, why)
        except Exception as e:
            log.debug("%s: slow switch skipped: %r", mid, e)
        if not moved and report:
            self._report_slow(mid, src)

    def mark_moved(self, mid, account):
        """Before a slow-source switch stops the title's sessions on `account`: each of their viewers gets one
        409 (moved) on its next play / segment request, so its player re-sources at the same spot."""
        now = time.time()
        for k in self._keys(mid):
            s = self.sources.get(k)
            if s is None or s.account == account:
                self.moved[(mid, k[1] if isinstance(k, tuple) else self.owner.get(mid, ""))] = now
        if len(self.moved) > 200:
            self.moved = {a: t for a, t in self.moved.items() if now - t < MOVED_KEEP}

    def was_moved(self, mid, v: str = "") -> bool:
        """True once after mark_moved for this viewer (a dict lookup; empty: nothing)."""
        if not self.moved:
            return False
        t = self.moved.pop((mid, v), None)
        return t is not None and time.time() - t < MOVED_KEEP

    def _stall_slow(self, src, now: float) -> bool:
        """One more stall of the session: SLOW_STALLS within SLOW_STALL_WIN s = slow."""
        st = src.stalls
        st.append(now)
        while st and now - st[0] > SLOW_STALL_WIN:
            st.pop(0)
        return len(st) >= SLOW_STALLS

    # ---------- byte proxy (direct play + the local ffmpeg/ffprobe link) ----------
    async def proxy(self, mid, rng: str | None, viewer: bool, v: str = ""):
        """_proxy, through the disk cache when it is on (not for a title page pre-warm: nothing is watched)."""
        w = self.warming
        if self.vcache is None or (w is not None and w["mid"] == mid and not w["claimed"]):
            return await self._proxy(mid, rng, viewer, v)
        if viewer and self.moved and self.was_moved(mid, v):
            return 409, {}, None
        if not viewer and self.session(mid, v) is None:
            return 410, {}, None
        _, rel = await self._meta(mid)
        async with self.vcache.lock(rel, mid):
            out = await self.vcache.serve(self, mid, rel, rng, viewer, v)
            if out is None:
                return await self._proxy(mid, rng, viewer, v, rel)
        if viewer:
            self.touch(mid, v)
        return out

    async def _proxy(self, mid, rng: str | None, viewer: bool, v: str = "", rel: dict | None = None):
        """(status, headers, body iterator) through the session's one upstream.
        viewer=True (browser direct play) counts as client activity."""
        if viewer and self.moved and self.was_moved(mid, v):
            return 409, {}, None  # dev131: moved to a faster source: the player re-sources at the same spot
        if (self.down or self.stuck) and self.held(mid) is not None:
            if viewer:
                self.touch(mid, v)
            return 502, {}, None  # held after a 5xx: never open the failing upstream again inside the hold
        if viewer:
            self.touch(mid, v)
            src = await self.source(mid, v)
        else:
            src = self.session(mid, v)
            if src is None:
                return 410, {}, None
        sk = self._sk(mid, v)
        src.rider = False  # its own upstream connection again (counts against the account)
        r = await self._open_retry(src, rng)
        if r is None:
            return 410, {}, None
        if r.status_code not in (200, 206):
            st = r.status_code
            await src.done(r)
            log.info("%s: upstream %s", src.name, st)
            if await self._slot_stuck(src.actual or src.account, st):
                self._stuck_hit(mid, src)
                return 502, {}, None
            if st not in (404, 416):
                self.note_health(src.actual or src.account, "refused", f"upstream {st}")
            self._note_refused(src.actual or src.account, st)
            if 500 <= st < 600 and st not in BUSY:
                self.note_down(mid, src.account, st)
            elif st in BUSY and src.rx:  # dev131: no free slot mid-play (not the first probe): the next source
                self._slow_hit(mid, src, f"upstream {st}")
            return (st if st in (404, 416) else 502), {}, None
        self._up_ok(src)
        if rel is not None:
            out = self.vcache.adopt(self, mid, rel, src, r, rng, viewer, v)
            if out is not None:
                return out
        h = {"Accept-Ranges": "bytes", "Cache-Control": "no-store"}
        for k in ("content-length", "content-range"):
            if k in r.headers:
                h[k.title()] = r.headers[k]
        h["Content-Type"] = VIDEO_TYPES.get(src.ext) or r.headers.get("content-type", "application/octet-stream")

        first, last = range_of(rng)

        async def body():
            # dev78 stall guard: an open upstream response that sends no byte for STALL s (Dispatcharr can wedge the
            # newest response of a quick range hop, e.g. ffmpeg's mkv header -> seek point) is reopened at the
            # byte it stopped on, up to STALL_REOPENS times in a row. Waiting on our own reader (ffmpeg paused,
            # browser not pulling) never counts: the timer only runs while we wait for upstream.
            # dev131: stalls and the time spent waiting on upstream feed the slow-source check (_slow_hit).
            cur, sent, n, again, mark = r, 0, 0, 0, 0
            wait = STALL if first is not None else None  # a suffix / odd range: no byte offset to reopen at
            it = cur.aiter_raw(CHUNK)
            bps = self.rates.get(mid, 0) if self.slowed is not None else 0
            clock = time.monotonic
            try:
                while True:
                    t0 = clock()
                    try:
                        async with asyncio.timeout(wait):
                            chunk = await anext(it)
                    except StopAsyncIteration:
                        break
                    except TimeoutError:
                        if bps and sent > STALL_OK:
                            src.up_t += clock() - t0
                        if self.slowed is not None and not src.slow and self._stall_slow(src, time.time()):
                            self._slow_hit(mid, src, f"{len(src.stalls)} stalls in {SLOW_STALL_WIN} s")
                        if again >= STALL_REOPENS or src.closed or src.cur is not cur:
                            log.warning("%s: upstream stalled %d s at byte %d, giving up", src.name, STALL, first + sent)
                            break
                        again += 1
                        log.info("%s: upstream stalled %d s at byte %d, reopening (%d/%d)", src.name, STALL,
                                 first + sent, again, STALL_REOPENS)
                        nr = await self._open_retry(src, f"bytes={first + sent}-{last}")
                        if nr is None:
                            break
                        if nr.status_code not in (200, 206):
                            await src.done(nr)
                            if await self._slot_stuck(src.actual or src.account, nr.status_code):
                                self._stuck_hit(mid, src)
                                break
                            self._note_refused(src.actual or src.account, nr.status_code)
                            if 500 <= nr.status_code < 600 and nr.status_code not in BUSY:
                                self.note_down(mid, src.account, nr.status_code)
                            elif nr.status_code in BUSY:  # dev131: the reopen hit the connection limit
                                log.info("%s: reopen got upstream %s", src.name, nr.status_code)
                                self._slow_hit(mid, src, f"upstream {nr.status_code}")
                            break
                        self._up_ok(src)
                        cur, mark = nr, sent
                        it = cur.aiter_raw(CHUNK)
                        continue
                    sent += len(chunk)
                    src.rx += len(chunk)
                    src.rx_at = time.time()
                    n += 1
                    if bps and sent > STALL_OK and not src.slow:  # past the first buffer: upstream rate vs bitrate
                        src.up_t += clock() - t0
                        src.up_b += len(chunk)
                        if src.up_t >= SLOW_WIN:
                            if src.up_b < SLOW_FRAC * bps * src.up_t:
                                self._slow_hit(mid, src, "%.0f%% of the bitrate for %d s" % (
                                    100 * src.up_b / (bps * src.up_t), SLOW_WIN))
                            src.up_t, src.up_b = 0.0, 0
                    if again and sent - mark > STALL_OK:
                        again = 0  # flowing again: a later stall gets fresh reopens
                    if viewer and not n & 15:
                        self.seen[sk] = time.time()
                    yield chunk
            except (httpx.HTTPError, RuntimeError):
                pass  # closed by a newer request or a stop
            finally:
                await src.done(cur)

        return r.status_code, h, body()

    def drop_moved(self, keys):
        """dev77: movie ids (int) / episode keys ('e<id>') Dispatcharr made again (remap): their source pick and
        probe cache rows go (info then asks Dispatcharr: 404 -> backstop follow). A title playing now keeps them."""
        live = set(self.owner) | set(self.probing) | {k[0] if isinstance(k, tuple) else k for k in self.sources}
        keys = [k for k in keys if k not in live]
        for k in keys:
            self.meta.pop(k, None)
        if not keys:
            return 0
        want = {f"vodinfo:{k}" for k in keys}  # probe rows are few (titles played): one index range read
        rows = [(k,) for (k,) in self.db.execute("SELECT key FROM cache WHERE key >= 'vodinfo:' AND key < 'vodinfo;'")
                if k.split("@", 1)[0] in want]
        if rows:
            self.db.executemany("DELETE FROM cache WHERE key = ?", rows)
            self.db.commit()
        return len(rows)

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

    async def info(self, mid, refresh: bool = False, v: str = "", warm: bool = False) -> dict:
        w = self.warming
        if w is not None and not warm:  # dev136: a play while a title page pre-warm runs (sync: before any await)
            if w["mid"] == mid:
                if not w["claimed"]:
                    w["claimed"], w["v"] = True, v  # the play reuses the running probe + session (one upstream)
                    self._adopt(w)
            else:
                self.unwarm("another title plays")
        self.touch(mid, v)
        if self.stuck:
            await self.unstick(mid)
        await self.room(mid, v)  # a full account: another source for this new play (or SourceBusy)
        if not refresh:
            hit = await self._hit(mid)
            if hit:
                self._note(hit)
                return hit
        held = self.held(mid)
        if held is not None:
            raise held  # the source failed 5xx just now: no probe against it inside the hold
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
                    res = await (self._probe(mid, v) if v else self._probe(mid))
                    break
                except Exception:
                    if self.gen.get(mid, 0) != run[0] and not self.is_stuck(acct):
                        raise  # stopped by a source change: not this source's fault, nothing to mark
                    src = self.sources.get(self._sk(mid, v))
                    wk = self.warming
                    if warm and (wk is None or wk["mid"] != mid or not wk["claimed"]):
                        raise  # dev136: a pre-warm alone never moves the title to another source (the play decides)
                    used = src.actual if src and src.actual is not None else acct
                    if self.is_stuck(used):  # no title failure: another source, else say so
                        await self.unstick(mid)
                        cur = self.meta.get(mid)
                        if i < 3 and cur and not self.is_stuck(cur[1].get("account")):
                            run[0] = self.gen.get(mid, 0)
                            continue
                        raise SlotStuck(self.stuck[used] - time.time())
                    self.note_health(acct, "refused", "would not start")
                    if i == 3 or not (self.fallback and await self.fallback(mid, acct)):
                        if (src and src.status in BUSY and acct is not None and self.picked
                                and await self.picked(mid) is not None):
                            raise SourceBusy(acct)
                        raise
                    run[0] = self.gen.get(mid, 0)  # our own fallback moved the generation
                    log.info("%s: probe failed, trying the next source", mid)
            self._note(res)
            fut.set_result(res)
            return res
        except asyncio.CancelledError:  # dev136: a cancelled pre-warm (never once a play joined it)
            fut.cancel()
            raise
        except Exception as e:
            fut.set_exception(e)
            fut.exception()  # mark retrieved
            raise
        finally:
            if self.probing.get(mid) is run:
                self.probing.pop(mid, None)

    def _note(self, info):
        """Badge flags of the source that plays now (no probe of its own; a dict compare when unchanged)."""
        try:  # dev131: average bitrate of the file that plays (slow-source check)
            bps = int(info.get("bitrate") or 0) // 8
            if bps > 0 and self.rates.get(info.get("id")) != bps:
                if len(self.rates) > 2000:
                    self.rates.clear()
                self.rates[info["id"]] = bps
        except (TypeError, ValueError, AttributeError):
            pass
        if self.quality is not None:
            try:
                self.quality.note(info)
            except Exception as e:
                log.debug("quality: %s", type(e).__name__)

    async def _fits(self, mid, hit) -> bool:
        """A cached probe is for the source that plays now (older entries: the auto-best one)."""
        _, rel = await self._meta(mid)
        return hit.get("acct", rel.get("auto", rel.get("account"))) == rel.get("account")

    def _quick(self, rel) -> bool:
        """dev135: probe this source the quick way (Matroska by its extension; DB-cached VOD only, not recordings)."""
        return self.persist and (rel.get("ext") or "") in QUICK_EXTS

    async def _probe(self, mid, v: str = "") -> dict:
        src = await self.source(mid, v)
        m, rel = await self._meta(mid)
        url = f"http://127.0.0.1:{self.port}/api/vod/src/{mid}?k={self.key}"
        t0 = time.time()
        quick = self._quick(rel)
        if quick:
            g = self.gen.get(mid, 0)
            try:
                d = await self._ffprobe(mid, src, url, ["-seekable", "0", *QUICK_PROBE])
                if not _probe_ok(d):
                    log.info("%s: quick probe incomplete, full probe", m.get("name"))
                    d = None
            except asyncio.TimeoutError:
                raise RuntimeError("probe timeout")
            except RuntimeError as e:
                if self.gen.get(mid, 0) != g or src.closed or src.status not in (None, 200, 206):
                    raise  # stopped (source change / stop) or the upstream refused: not a quick-probe matter
                log.info("%s: quick probe failed (%s), full probe", m.get("name"), str(e)[:80])
                d = None
            if d is None:
                quick = False
                src = await self.source(mid, v)
        if not quick:
            try:
                d = await self._ffprobe(mid, src, url, [])
            except asyncio.TimeoutError:
                raise RuntimeError("probe timeout")
        return self._probed(mid, m, rel, d, t0, quick)

    async def _ffprobe(self, mid, src, url, extra) -> dict:
        proc = await asyncio.create_subprocess_exec(
            "ffprobe", "-v", "error", *extra, "-show_entries",
            "format=format_name,duration,bit_rate:stream=index,codec_type,codec_name,profile,pix_fmt,channels,width,height"
            ",color_transfer,color_primaries,avg_frame_rate,r_frame_rate"  # dev118: fps (native.py)
            ":stream_side_data=side_data_type,dv_profile,dv_bl_signal_compatibility_id"  # badges + DV profile
            ":stream_tags=language,title:stream_disposition=default,forced"
            ":chapter=start_time,end_time:chapter_tags=title",  # dev112 skip marks (skipmarks.py), same run
            "-of", "json", url, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        self.procs[mid] = proc
        try:
            out, err = await asyncio.wait_for(proc.communicate(), PROBE_TIMEOUT)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise
        except asyncio.CancelledError:  # dev136: a cancelled pre-warm never leaves ffprobe (and its upstream) running
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            raise
        finally:
            if self.procs.get(mid) is proc:
                self.procs.pop(mid, None)
            await src._drop_cur()
        if proc.returncode:
            msg = err.decode(errors="replace").replace(url, "source").strip()[-200:]
            raise RuntimeError("probe failed: " + msg)
        return json.loads(out or b"{}")

    def _probed(self, mid, m, rel, d, t0, quick=False) -> dict:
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
                            "width": v.get("width"), "height": v.get("height"), **video_extra(v), **probe_extra(v)},
            "audio": a and {"codec": a.get("codec_name"), "profile": a.get("profile"), "channels": a.get("channels")},
            "tracks": tracks_of(streams),
            "probe_ms": int((time.time() - t0) * 1000), "probed": int(time.time()),
            "acct": rel.get("account"),
        }
        chs = d.get("chapters") or []
        info["marks"] = skipmarks.chapters(chs, dur)  # dev112: [] = none (the key says "probed with chapters")
        if m.get("sid"):  # episode: its series (quality badge of the series tile)
            info["sid"] = m["sid"]
        info["auto"] = pick_mode(info)
        if not self.persist:
            return info
        row, now = json.dumps(info), time.time()
        self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                        (f"vodinfo:{mid}", row, now))
        if rel.get("account") is not None:  # per source too: switching back needs no new probe
            self.db.execute("INSERT OR REPLACE INTO cache (key, value, fetched) VALUES (?, ?, ?)",
                            (f"vodinfo:{mid}@{rel['account']}", row, now))
        self.db.commit()
        log.info("%s: probed %s %s/%s -> %s (%d ms%s, chapters %d, marks %s)", m.get("name"), info["format"],
                 v and v.get("codec_name"), a and a.get("codec_name"), info["auto"], info["probe_ms"],
                 " quick" if quick else "", len(chs), ",".join(x["type"] for x in info["marks"]) or "-")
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

    async def tonemap(self, info: dict, mid=None) -> str:
        """1.1.2: tone-map for a transcode of this probe info: 'hdr10' | 'hlg' | '' (SDR, DV without an HDR base,
        VOD_TONEMAP=off, OpenCL missing, or an OpenCL failure on this title before).
        1.2.1: 'dv5' = Dolby Vision profile 5 / 10.0 reshaped + tone-mapped by libplacebo (Vulkan probe passed);
        probe failed -> '' (plain chain, dvcolors note, as before). Only a DV5 title ever waits for that probe."""
        v = (info or {}).get("video")
        src = tonemap_src(v)
        if not src:
            if tonemap_src(v, dv=True) != "dv" or mid in self.tm_bad or not await dv_tonemap_ok():
                return ""
            return "dv5"
        if mid in self.tm_bad or not await tonemap_ok():
            return ""
        return src

    def tm_failed(self, mid):
        if mid not in self.tm_bad:
            log.warning("%s: tone-map failed (OpenCL / Vulkan): plain transcode from now on for this title", mid)
            self.tm_bad.add(mid)

    # ---------- HLS ----------
    @staticmethod
    def playlist(info: dict, mode: str, audio: int = 0, v: str = "", ac: str = "aac") -> bytes:
        dur = float(info.get("duration") or 0)
        n = max(1, math.ceil(dur / SEG))
        q = "&".join(x for x in (f"a={audio}" if audio > 0 else "", f"v={v}" if v else "",
                                 f"ac={ac}" if ac != "aac" else "") if x)
        q = f"?{q}" if q else ""
        out = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{SEG + 4}",
               "#EXT-X-PLAYLIST-TYPE:VOD", "#EXT-X-MEDIA-SEQUENCE:0"]
        for k in range(n):
            d = min(SEG, dur - k * SEG) if dur else SEG
            out.append(f"#EXTINF:{max(d, 0.1):.3f},")
            out.append(f"hls/{mode}/{k}.ts{q}")
        out.append("#EXT-X-ENDLIST")
        return ("\n".join(out) + "\n").encode()

    def _room_for_job(self, sk, mode: str):
        """Overloaded when one more ffmpeg job (not replacing this session's own) is over the caps."""
        others = [j for k, j in self.jobs.items() if k != sk and not j.stopping and (j.running or j.proc is None)]
        others += [j for p in self.peers for j in p.jobs.values() if not j.stopping and (j.running or j.proc is None)]
        if len(others) >= MAX_JOBS:
            raise Overloaded(f"{len(others)} ffmpeg jobs running (max {MAX_JOBS})")
        if mode == "transcode":
            cap = MAX_TRANSCODE or (4 if self._enc == "h264_nvenc" else 2)
            n = sum(1 for j in others if j.mode == "transcode")
            if n >= cap:
                raise Overloaded(f"{n} transcodes running (max {cap})")

    async def hls_start(self, mid, mode: str, info: dict, k: int = 0, audio: int = 0, v: str = "",
                        ac: str = "aac") -> HlsJob:
        """Job for mode at segment k: reuse the running one when k is close."""
        if self.stuck:
            await self.unstick(mid)
        sk = self._sk(mid, v)
        if self.down or self.stuck:
            j = self.jobs.get(sk)
            held = None if j is not None and j.running else self.held(mid)
            if held is not None:
                raise held  # no ffmpeg (re)start against a source that just answered 5xx
        if sk not in self.jobs:
            if mode == "transcode":
                await self.encoder()  # cap depends on the encoder (probed once)
            self._room_for_job(sk, mode)  # before any upstream open: a full box never opens a slot
        src = await self.source(mid, v)
        sk = self._sk(mid, v)
        async with self.lock:
            job = self.jobs.get(sk)
            if job and job.mode == mode and job.audio == audio and job.ac == ac and (job.running or job.finished):
                p = job.produced()
                if job.start <= k <= p + NEAR or (job.finished and job.start <= k <= p):
                    job.wanted(k)
                    return job
            if job:
                log.info("%s: restarting ffmpeg at seg %d (was %s %s audio #%d %s from seg %d, at %d, %s)",
                         src.name, k, job.mode, "running" if job.running else "ended", job.audio, job.ac,
                         job.start, job.produced(), "same mode" if (job.mode, job.audio, job.ac) == (mode, audio, ac)
                         else f"now {mode} audio #{audio} {ac}")  # dev132 (audio check): every job restart
                self.jobs.pop(sk, None)
                await src.drop_upstream()  # upstream first
                await job.stop()
            else:
                self._room_for_job(sk, mode)  # again under the lock (two new plays at once)
            if src.closed:
                raise RuntimeError("stopped")
            job = HlsJob(self, src, mode, info, k, audio, sk, ac)
            self.jobs[sk] = job
            await job.run()
            return job

    async def segment(self, mid, mode: str, k: int, audio: int = 0, v: str = "", ac: str = "aac") -> Path | None:
        self.touch(mid, v)
        if self.moved and self.was_moved(mid, v):
            raise SourceMoved()  # dev131: moved to a faster source: the player re-sources at the same spot
        info = await self.info(mid, v=v)
        job = await self.hls_start(mid, mode, info, k, audio, v, ac)
        f = job.dir / f"{k}.ts"
        t0 = time.time()
        while time.time() - t0 < SEG_WAIT:
            if f.is_file():
                if job.started:
                    dt = time.time() - job.started
                    log.info("%s: first segment %d after %.1f s (upstream %.0f KB/s)", job.src.name, k, dt,
                             (job.src.rx - job.rx0) / 1024 / max(dt, 0.1))
                    job.started = 0
                return f
            if job.next is not None:  # restarted for a missing first segment (by this or another waiter)
                cur = self.jobs.get(job.sk)
                if cur is job.next:
                    job = cur  # follow it
                    f = job.dir / f"{k}.ts"
                    continue
                if cur is not job:
                    return None  # replaced by a newer seek meanwhile
                await asyncio.sleep(0.15)  # the restart is under way
                continue
            if not job.running:
                if f.is_file():
                    return f
                held = self.held(mid)
                if held is not None:
                    raise held  # ffmpeg died on an upstream 5xx: say so (Retry-After), not a bare 404
                return None
            if self.jobs.get(job.sk) is not job:
                return None  # replaced by a newer seek
            if (job.started and not job.retried and time.time() - job.started > FIRST_WAIT
                    and time.time() - max(job.started, job.src.rx_at) > FIRST_SILENT and job.produced() < job.start):
                await self._restart(job)
                continue
            await asyncio.sleep(0.15)
        if job.started and job.produced() < job.start:
            dt = time.time() - job.started
            log.warning("%s: no first segment %d in %.0f s%s, upstream %.0f KB in (%.0f KB/s)", job.src.name, job.start,
                        dt, " (after a restart)" if job.retried else "", (job.src.rx - job.rx0) / 1024,
                        (job.src.rx - job.rx0) / 1024 / max(dt, 1))
        return None

    async def _restart(self, job: HlsJob) -> HlsJob | None:
        """dev78: a fresh job whose first segment did not come in FIRST_WAIT s (ffmpeg running, upstream wedged):
        one new ffmpeg at the same spot over a fresh upstream open. None when it is not the current job any more."""
        async with self.lock:
            job.retried = True  # once per start, whatever happens here
            if self.jobs.get(job.sk) is not job or job.src.closed or not job.running:
                return None
            log.warning("%s: no first segment %d in %.0f s, restarting ffmpeg", job.src.name, job.start,
                        time.time() - job.started)
            new = HlsJob(self, job.src, job.mode, job.info, job.start, job.audio, job.sk, job.ac)
            new.retried = True
            new.req = job.req
            job.next = new  # other waiters follow it (they wait while the old one stops)
            await job.src.drop_upstream()  # upstream first
            await job.stop()
            self.jobs[job.sk] = new
            await new.run()
            return new

    async def subs(self, mid, i: int, offset: int = 0, jid: str = "", v: str = "") -> dict:
        """New complete WebVTT cue blocks of text subtitle i from the current job, read from byte
        offset (from 0 when jid is not the current job's id). Never touches upstream."""
        job = self.jobs.get(self._sk(mid, v))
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
        if self.vcache is not None:
            await self.vcache.close()


def _read_from(f: Path, offset: int) -> bytes:
    try:
        with open(f, "rb") as fh:
            fh.seek(offset)
            return fh.read()
    except OSError:
        return b""
