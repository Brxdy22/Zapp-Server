"""Live playback: one upstream MPEG-TS connection per channel, piped into one
ffmpeg that copies video, converts audio to AAC (browsers cannot play AC3;
AAC sources are copied) and writes short HLS segments to a tmp dir (put it on
tmpfs). Shared by all clients.

Lifetime: clients register as viewers on playlist requests (?v=<id>) and
release on zap/close (POST .../release). With no viewers left the job stops
GRACE seconds later (timer, not the reaper tick): upstream closed first, then
ffmpeg. IDLE is the safety net: no segment requests for IDLE
seconds (paused tab, crashed client) stops it too. Upstream drops are
reconnected inside the same job; after data flowed each reconnect starts a new
ffmpeg run numbered on from the last segment, with an EXT-X-DISCONTINUITY in
the served playlist (a new stream's timestamps never enter the old run). A new
job starts numbering at epoch seconds so the sequence never goes backwards.
"""
import asyncio
import json
import logging
import math
import os
import shutil
import time
import uuid as uuidlib
from pathlib import Path

# Live window = rewind range of the seek bar (DVR). LIVE_DVR_SECONDS (default 600 = 10 min, 60..7200) of
# ~2 s segments behind the player's live point; + 20 s for the live sync (hls.js sits 8-18 s behind the newest
# segment) and the seek bar's pad from the oldest one. One copy per channel on the shared tmpfs, never an extra
# upstream connection. Disk/RAM: each channel is capped (Live.cap: tmpfs size minus a VOD reserve, split over
# the live slots + one leaving channel; LIVE_CHANNEL_MB overrides). A channel over its cap loses its oldest
# segments (the window shrinks to fit), so a runaway bitrate never fills the tmpfs.
def _env_int(name: str, dflt: int, lo: int, hi: int) -> int:
    try:
        v = int(os.environ.get(name, "") or dflt)
    except ValueError:
        v = dflt
    return min(hi, max(lo, v))


SEG_SECS = 2  # -hls_time
DVR_SECONDS = _env_int("LIVE_DVR_SECONDS", 600, 60, 7200)
LIVE_SEGS = math.ceil((DVR_SECONDS + 20) / SEG_SECS)  # segments served to clients
LIST_SIZE = LIVE_SEGS + 1  # segments ffmpeg keeps in its playlist (>= LIVE_SEGS)
SEG_CAP = 110 << 20  # per-channel cap when the tmp dir size is unknown (old default: 4 channels in 512 MB)
CAP_MIN = 64 << 20  # never cap a channel below this (~100 s at 5 Mbit/s)
VOD_RESERVE = 256 << 20  # tmpfs share kept for VOD remux segments (at most a quarter of the tmpfs)
IDLE = 20  # no segment requests this long = nobody is playing
GRACE = 1.5  # after the last viewer released (quick zap back / reload reuses the job)
VIEWER_TTL = 30  # viewer with no playlist request this long is dropped
WAIT = 15  # max playlist wait on cold start (under hls.js 20 s manifest timeout)
# stop waiting for real-time pace after this long (s since the job started). dev142: 12 -> 4 (LIVE_GIVE_UP, 2..30):
# a long upstream backlog burst no longer holds the first playlist; hls.js starts near the end of what is there
GIVE_UP = _env_int("LIVE_GIVE_UP", 4, 2, 30)
# newest segment idle this long = backlog burst over (real-time pace). dev143: 0.4 -> 0.25 s (measured burst
# gaps <= 0.1 s, paced gaps >= 0.5 s); LIVE_BURST_IDLE_MS (100..2000) sets it
BURST_IDLE = _env_int("LIVE_BURST_IDLE_MS", 250, 100, 2000) / 1000
START_POLL = 0.1  # cold-start playlist poll (stat/listdir only)
BUSY_HOLD = 5  # repeat a "busy" answer this long without asking upstream again
FAILS_KEEP = 5  # dev139 reports: last failures kept per channel (memory only)
FAILS_CHANS = 300  # channels with failures kept (oldest dropped past this)
# Upstream failover. Stall = silence (no bytes), never elapsed time. A dead read is closed and reopened on the
# same URL (Dispatcharr shares one provider connection per channel: never an extra provider slot); a 503 "channel
# is stopping" answer is retried too. Waits LADDER (s), floored by the answer's Retry-After (1-3 s).
LADDER = (1, 2, 4, 8)
RECONNECTS = len(LADDER)  # upstream reconnect tries inside one job (reset after 30 s of steady data)
SILENCE_FIRST = 8  # s without a byte on a fresh connection before any data (cold start, a switched stream)
SILENCE = 12  # s without a byte once data flowed
# Admin (Dispatcharr next_stream, IsAdmin): after NEXT_AFTER s of silence the channel's next stream is asked for,
# keeping our connection. Later than a typical external VPN/failover watcher window (30 s) so the two never act on
# the same stall at once; once per outage. LIVE_NEXT_STREAM=0 turns it off.
NEXT_AFTER = 35
NEXT_STREAM = os.environ.get("LIVE_NEXT_STREAM", "1") != "0"
# Cold-start race: no first byte after RACE_AFTER s -> ask Dispatcharr for the channel's next stream at once (same
# client connection, so no extra provider slot is held by Zapp; the dead first source is dropped by Dispatcharr).
# Admin only, once per job; LIVE_RACE=0 turns it off.
RACE_AFTER = 4
RACE = os.environ.get("LIVE_RACE", "1") != "0"
POLL = 1  # s between silence checks
PROBE_BYTES = 1 << 19  # bytes read to find the audio codec in the TS PMT
PROBE_SECS = 3
AUDIO_COPY = os.environ.get("LIVE_AUDIO_COPY", "0") == "1"
# Live slot guard: most upstream channels Zapp holds at once (the live provider's real cap; Dispatcharr's own
# max_streams stays 0 on purpose). A new channel past it gets a clear "limit" answer, nothing running is stopped.
# Audio-only channels count too; one channel in several tiles is one upstream. 0 = no cap.
try:
    MAX_LIVE = max(0, int(os.environ.get("LIVE_MAX_STREAMS", "2")))
except ValueError:
    MAX_LIVE = 2
# Cold-start cool-down: a player start (viewer + start id) whose jobs twice in a row went idle without one segment
# fetched (a throttled background tab polling playlists only) gets 503 + Retry-After instead of a new Dispatcharr
# channel each minute. Hold COLD_BASE s, doubling per further miss, COLD_CAP max. A tab that plays never counts.
COLD_FAILS = 2
COLD_BASE = 30
COLD_CAP = 600
COLD_KEEP = 3600  # forget a start's record this long after its last job
from .health import COUNTERS, TRANSCODE_AFTER
log = logging.getLogger("zapp.live")

# PMT stream types / DVB descriptor tags
_AUDIO_TYPES = {0x03, 0x04, 0x0F, 0x11, 0x81, 0x87, 0x8A}
_AUDIO_DESC = {0x6A, 0x7A, 0x7B}  # AC3, EAC3, DTS inside stream_type 0x06
AAC_ADTS = 0x0F


# ISO 639-1 -> ISO 639-2 codes (T and B forms) for language matching
_ISO = {
    "en": ("eng",), "es": ("spa",), "de": ("deu", "ger"), "fr": ("fra", "fre"), "it": ("ita",),
    "pt": ("por",), "nl": ("nld", "dut"), "sv": ("swe",), "no": ("nor", "nob", "nno"), "da": ("dan",),
    "fi": ("fin",), "is": ("isl", "ice"), "pl": ("pol",), "cs": ("ces", "cze"), "sk": ("slk", "slo"),
    "hu": ("hun",), "ro": ("ron", "rum"), "bg": ("bul",), "el": ("ell", "gre"), "tr": ("tur",),
    "ru": ("rus",), "uk": ("ukr",), "sr": ("srp",), "hr": ("hrv",), "sl": ("slv",), "bs": ("bos",),
    "sq": ("sqi", "alb"), "mk": ("mkd", "mac"), "lt": ("lit",), "lv": ("lav",), "et": ("est",),
    "ar": ("ara",), "he": ("heb",), "fa": ("fas", "per"), "hi": ("hin",), "ur": ("urd",),
    "bn": ("ben",), "pa": ("pan",), "ta": ("tam",), "te": ("tel",), "zh": ("zho", "chi"),
    "ja": ("jpn",), "ko": ("kor",), "th": ("tha",), "vi": ("vie",), "id": ("ind",), "ms": ("msa", "may"),
    "tl": ("tgl",), "ca": ("cat",), "eu": ("eus", "baq"), "gl": ("glg",), "cy": ("cym", "wel"),
    "ga": ("gle",), "af": ("afr",), "sw": ("swa",),
}
_ISO_ALL = {}
for _k, _v in _ISO.items():
    _ISO_ALL[_k] = _ISO_ALL.get(_k, set()) | {_k, *_v}
    for _c in _v:
        _ISO_ALL[_c] = _ISO_ALL.get(_c, set()) | {_k, *_v}


def lang_match(a: str, b: str) -> bool:
    """Same language, 2- or 3-letter ISO 639 code ('en' == 'eng', 'de' == 'ger' == 'deu')."""
    a, b = (a or "").lower(), (b or "").lower()
    if not a or not b:
        return False
    return a == b or b in _ISO_ALL.get(a, ())


def ts_audio_type(buf: bytes) -> int | None:
    """Stream type of the first audio stream in the TS PMT, 0 if the PMT has
    no audio, None if not found (yet)."""
    tracks = ts_audio_tracks(buf)
    if tracks is None:
        return None
    return tracks[0]["type"] if tracks else 0


def ts_audio_tracks(buf: bytes) -> list[dict] | None:
    """Audio streams of the TS PMT in order: [{"type": stream_type, "lang": "eng" or ""}];
    [] if the PMT has no audio, None if not found (yet). Only single-packet
    PAT/PMT sections are parsed."""
    start = buf.find(b"\x47")
    while start >= 0 and start + 188 * 2 < len(buf) and buf[start + 188] != 0x47:
        start = buf.find(b"\x47", start + 1)
    if start < 0:
        return None
    pmt_pid = None
    for off in range(start, len(buf) - 187, 188):
        p = buf[off:off + 188]
        if p[0] != 0x47 or not p[1] & 0x40:  # need payload_unit_start
            continue
        pid = ((p[1] & 0x1F) << 8) | p[2]
        afc = (p[3] >> 4) & 3
        i = 4
        if afc in (2, 3):
            i += 1 + p[4]
        if afc == 2 or i >= 188:
            continue
        i += 1 + p[i]  # pointer field
        if i + 3 > 188:
            continue
        table, slen = p[i], ((p[i + 1] & 0x0F) << 8) | p[i + 2]
        end = i + 3 + slen - 4  # before CRC
        if end > 188:
            continue
        if pid == 0 and table == 0 and pmt_pid is None:
            for j in range(i + 8, end - 3, 4):
                if (p[j] << 8 | p[j + 1]) != 0:
                    pmt_pid = ((p[j + 2] & 0x1F) << 8) | p[j + 3]
                    break
        elif pmt_pid is not None and pid == pmt_pid and table == 2:
            j = i + 12 + (((p[i + 10] & 0x0F) << 8) | p[i + 11])
            out = []
            while j + 5 <= end:
                st = p[j]
                ilen = ((p[j + 3] & 0x0F) << 8) | p[j + 4]
                desc = p[j + 5:j + 5 + ilen]
                audio = st in _AUDIO_TYPES
                lang = ""
                k = 0
                while k + 2 <= len(desc):
                    tag, dlen = desc[k], desc[k + 1]
                    if st == 0x06 and tag in _AUDIO_DESC:
                        audio = True
                    elif tag == 0x0A and dlen >= 3 and k + 5 <= len(desc):
                        lang = bytes(desc[k + 2:k + 5]).decode("latin-1").strip().lower()
                    k += 2 + dlen
                if audio:
                    out.append({"type": st, "lang": "" if lang == "und" or not lang.isalpha() else lang})
                j += 5 + ilen
            return out  # PMT seen ([] = no audio)
    return None


def retry_wait(tries: int, retry_after=None) -> float:
    """Seconds before reconnect try `tries` (1-based): LADDER, at least Retry-After clamped to 1-3 s."""
    w = LADDER[min(max(tries, 1), len(LADDER)) - 1]
    try:
        ra = float(retry_after)
    except (TypeError, ValueError):
        return w
    return max(w, min(3.0, max(1.0, ra)))


def silence_act(quiet: float, conn_quiet: float, fresh: bool, can_next: bool, switched: bool) -> str:
    """What a silent upstream read needs. quiet: s since the last byte of this job (or since the stall began);
    conn_quiet: s since this connection opened or last gave bytes; fresh: no byte yet since it opened (or since a
    stream switch). 'next': ask Dispatcharr for the channel's next stream (admin, once per outage, after the
    external watcher window); 'reconnect': close and reopen the same URL; 'wait'."""
    if can_next and not switched and quiet >= NEXT_AFTER:
        return "next"
    if conn_quiet >= (SILENCE_FIRST if fresh else SILENCE):
        return "reconnect"
    return "wait"


def _reason(status: int, body: bytes) -> dict:
    try:
        detail = str(json.loads(body).get("error", ""))[:200]
    except Exception:
        detail = ""
    if status == 429 or (status == 503 and "stopping" not in detail.lower()):
        return {"reason": "busy", "status": status, "detail": detail}
    return {"reason": "upstream", "status": status, "detail": detail}


class Remux:
    def __init__(self, dc, uuid: str, root: Path, name: str = "", audio: int | None = None, lang: str = ""):
        self.dc = dc
        self.want_audio = audio  # requested audio index (None: pick by lang, else first)
        self.lang = lang
        self.audio = None  # audio index in use, set after the probe
        self.tracks = None  # PMT audio tracks, set after the probe
        self.uuid = uuid
        self.name = name or uuid
        self.dir = root / f"{uuid}-{time.time_ns()}-{uuidlib.uuid4().hex[:6]}"
        self.started = self.last = time.time()
        self.start_seq = int(self.started)
        self.caught_up = False
        self.min_seq = None  # oldest segment left after a cap prune
        self.proc = None
        self.pump = None
        self.fail = None  # {"reason": ...} once the job died for a known reason
        self.viewers: dict[str, float] = {}
        self.anon = 0.0  # last playlist request without a viewer id
        self.released = None  # time the last viewer released
        # Tagged User-Agent: finds our client in Dispatcharr's status on stop
        self.ua = f"{dc.http.headers.get('user-agent', 'zapp')} zapp-job/{uuidlib.uuid4().hex[:12]}"
        self.connected = False  # upstream was opened at least once
        self.last_byte = 0.0  # time of the last upstream byte
        self.quiet_since = None  # start of the current upstream silence (outage clock across reconnects)
        self.switched = False  # next_stream already asked in this outage
        self.can_next = True  # until Dispatcharr says we are no admin
        self.reconnecting = False  # between a lost upstream and its next byte (clients show "Reconnecting")
        self.vtrans = False  # dev149: video re-encoded (channel flagged after repeated client decode errors)
        self.acopy = None  # audio passed through (AAC) or encoded to AAC, set at spawn
        # Each upstream reconnect after data starts a new ffmpeg run (its own playlist file) numbered on from the
        # last segment: the new stream's timestamps never enter the old run, the served playlist gets an
        # EXT-X-DISCONTINUITY there, media sequence keeps counting up.
        self.next_seq = self.start_seq  # -start_number of the next run
        self.plist = self.dir / "index.m3u8"  # playlist of the current run
        self.discs = [self.start_seq]  # first segment of each run (discont_start: the job's first one too)
        self.past = []  # [(seq, lines)] segments of earlier runs, oldest first
        self.head = []  # playlist header of the last finished run (served while the next run has none yet)
        self.pl_memo = None  # (inputs, served playlist bytes): composed()
        self.served = 0  # segments served (0 = nobody plays it)
        self.seen: set[str] = set()  # cold-start keys (viewer + start id) that asked for this job

    async def start(self):
        self.dir.mkdir(parents=True)
        self.pump = asyncio.create_task(self._pump())

    async def _spawn(self, copy_audio: bool):
        self.acopy = copy_audio
        audio = ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "160k", "-ac", "2"]
        self.proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            # small probe: start output ~1 s after data instead of ~5 s (all
            # streams are known by then; checked with AAC and AC3 sources)
            "-probesize", "1M", "-analyzeduration", "1M",
            "-fflags", "+genpts", "-i", "pipe:0",
            "-map", "0:v:0", "-map", f"0:a:{self.audio or 0}?",
            *(["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "23", "-g", "50",
               "-sc_threshold", "0", "-pix_fmt", "yuv420p"] if self.vtrans else ["-c:v", "copy"]), *audio,
            "-f", "hls", "-hls_time", "2", "-hls_list_size", str(LIST_SIZE),
            "-start_number", str(self.next_seq),
            "-hls_flags", "delete_segments+omit_endlist+program_date_time+discont_start",
            "-hls_segment_filename", str(self.dir / "%d.ts"),
            str(self.plist),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
        )

    async def _open(self):
        """Open upstream; returns (response, None) or (None, reason)."""
        r = await self.dc.open_stream(f"/proxy/ts/stream/{self.uuid}?output_format=mpegts", {"User-Agent": self.ua})
        if r.status_code == 200:
            self.connected = True
            return r, None
        try:
            body = await r.aread()
        except Exception:
            body = b""
        await r.aclose()
        why = _reason(r.status_code, body)
        why["retry_after"] = r.headers.get("retry-after")
        return None, why

    async def _write(self, chunk: bytes):
        self.proc.stdin.write(chunk)
        await self.proc.stdin.drain()

    async def _read(self, it, had_data, stable) -> bool:
        """Copy upstream bytes into ffmpeg until the connection ends or goes silent (silence_act). A reader task
        feeds a queue so a silent wait never cancels the read itself (the connection stays usable while
        Dispatcharr switches the stream). True when steady data flowed (stable()) on this connection."""
        q: asyncio.Queue = asyncio.Queue(maxsize=64)

        async def feed():
            try:
                async for chunk in it:
                    await q.put(chunk)
            finally:
                try:
                    q.put_nowait(None)
                except asyncio.QueueFull:
                    pass  # cancelled while full: nobody reads any more

        reader = asyncio.create_task(feed())
        steady = False
        fresh = not had_data
        opened = time.time()
        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(q.get(), timeout=POLL)
                except asyncio.TimeoutError:
                    now = time.time()
                    quiet = now - (self.quiet_since or now)
                    act = silence_act(quiet, now - max(opened, self.last_byte), fresh and self.last_byte < opened,
                                      NEXT_STREAM and self.can_next, self.switched)
                    if act == "next":
                        self.switched = True
                        opened = time.time()  # the new stream gets a cold start's time
                        fresh = True
                        await self._next_stream(quiet)
                    elif act == "reconnect":
                        log.warning("%s: upstream silent %.0f s, reconnecting", self.name, now - max(opened, self.last_byte))
                        COUNTERS.inc("stalls")
                        self.quiet_since = self.quiet_since or max(opened, self.last_byte)
                        # our silent client never gets a write that would end it; but when it is the channel's only
                        # client, stopping it tears the Dispatcharr channel down (next open = fresh channel, often
                        # another stream + a new provider connection): keep it, the reopen joins the same channel
                        await self._kick(keep_alone=True)
                        return steady
                    elif self.quiet_since is None and now - max(opened, self.last_byte) >= 3 * POLL:
                        self.quiet_since = max(opened, self.last_byte)  # outage clock (next stream)
                    continue
                if chunk is None:
                    log.info("%s: upstream ended", self.name)
                    return steady
                await self._write(chunk)
                self.last_byte = time.time()
                self.quiet_since = None
                self.switched = False
                self.reconnecting = False
                fresh = False
                if not steady and stable():
                    steady = True
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def _next_stream(self, quiet: float):
        """Admin: Dispatcharr moves the channel to its next stream (same client connection). 403: not an admin,
        never asked again for this job; 404: no other stream."""
        COUNTERS.inc("failovers")
        try:
            r = await self.dc.post(f"/proxy/ts/next_stream/{self.uuid}", timeout=10)
            if r.status_code in (401, 403):
                self.can_next = False
            log.warning("%s: silent %.0f s, next stream: %s", self.name, quiet, r.status_code)
        except Exception as e:
            log.warning("%s: next stream failed: %s", self.name, type(e).__name__)

    async def _pump(self):
        tries = 0
        got_data = False
        try:
            while True:
                r = None
                why = None
                try:
                    r, why = await self._open()
                    if r is None:
                        stopping = why["status"] == 503 and "stopping" in why["detail"].lower()
                        retry = got_data or stopping  # else: busy, 404, ... fail fast
                        if not retry or tries >= RECONNECTS:
                            self.fail = why
                            log.warning("%s: upstream %s (%s) %s", self.name, why["status"], why["reason"], why["detail"])
                            return
                    else:
                        it = r.aiter_bytes()
                        if self.proc is not None:
                            await self._retire()  # reconnect: new run, discontinuity, re-probed audio
                        if self.proc is None:
                            buf = bytearray()
                            t0 = time.time()
                            tracks = None
                            raced = not (RACE and NEXT_STREAM and self.can_next and not self.switched and RACE_AFTER < SILENCE_FIRST)
                            while True:  # a silent first ingest is a stall too (reconnect, never hang)
                                nxt = asyncio.ensure_future(it.__anext__())
                                try:
                                    if not raced and not buf:
                                        try:
                                            chunk = await asyncio.wait_for(asyncio.shield(nxt), RACE_AFTER)
                                        except asyncio.TimeoutError:
                                            raced = self.switched = True
                                            log.warning("%s: no first byte in %d s, trying next source", self.name, RACE_AFTER)
                                            await self._next_stream(RACE_AFTER)
                                            chunk = await asyncio.wait_for(asyncio.shield(nxt), max(0.1, SILENCE_FIRST - RACE_AFTER))
                                    else:
                                        chunk = await asyncio.wait_for(asyncio.shield(nxt), SILENCE_FIRST)
                                except StopAsyncIteration:
                                    break
                                except asyncio.TimeoutError:
                                    nxt.cancel()
                                    log.warning("%s: no first byte in %d s", self.name, SILENCE_FIRST)
                                    break
                                buf += chunk
                                tracks = ts_audio_tracks(bytes(buf))
                                if tracks is not None or len(buf) >= PROBE_BYTES or time.time() - t0 > PROBE_SECS:
                                    break
                            if not buf:
                                raise EOFError
                            self.tracks = tracks
                            self.audio = self._pick(tracks or [])
                            kind = tracks[self.audio]["type"] if tracks else (None if tracks is None else 0)
                            copy = AUDIO_COPY and kind == AAC_ADTS
                            await self._spawn(copy)
                            log.info("%s: started (audio %s)", self.name, ("copy" if copy else f"aac from 0x{kind or 0:02x}") + f" #{self.audio}")
                            await self._write(bytes(buf))
                            got_data = True
                            COUNTERS.start_time(time.time() - self.started)
                        t_ok = time.time()
                        if await self._read(it, got_data, lambda: tries and time.time() - t_ok > 30):
                            tries = 0  # data flowed: the ladder starts over next time
                        got_data = True
                except (asyncio.CancelledError, BrokenPipeError, ConnectionResetError):
                    raise
                except Exception as e:
                    log.warning("%s: upstream error: %s", self.name, type(e).__name__)
                finally:
                    if r is not None:
                        await r.aclose()
                if self.proc is not None and self.proc.returncode is not None:
                    log.warning("%s: ffmpeg exited (%s)", self.name, self.proc.returncode)
                    return
                if tries >= RECONNECTS:
                    self.fail = self.fail or {"reason": "upstream", "status": 0, "detail": "upstream ended"}
                    log.warning("%s: giving up after %d reconnects", self.name, tries)
                    return
                tries += 1
                self.reconnecting = True
                await asyncio.sleep(retry_wait(tries, why.get("retry_after") if (r is None and why) else None))
                log.info("%s: reconnecting upstream (%d/%d)", self.name, tries, RECONNECTS)
        except (asyncio.CancelledError, BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if self.proc is not None:
                try:
                    self.proc.stdin.close()
                except Exception as e:  # ffmpeg already gone
                    log.debug("%s: ffmpeg stdin close: %r", self.name, e)

    async def _retire(self):
        """End the current ffmpeg run before a reconnected upstream is fed (its timestamps belong to a new
        stream): stdin closed so the last segment and playlist are written, its segments kept as `past`, the next
        run numbered on after its last segment with a discontinuity there."""
        p, self.proc = self.proc, None
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            await asyncio.wait_for(p.wait(), 3)
        except asyncio.TimeoutError:
            p.kill()
            await p.wait()
        except asyncio.CancelledError:
            if p.returncode is None:
                p.kill()
            raise
        try:
            text = self.plist.read_text()
        except OSError:
            text = ""
        head, segs = _parse(text)
        if head:
            self.head = head
        self.past = (self.past + segs)[-LIST_SIZE:]
        nxt = (self.past[-1][0] + 1) if self.past else self.next_seq
        self.next_seq = max(nxt, self.next_seq)
        if self.discs[-1] != self.next_seq:
            self.discs.append(self.next_seq)
        self.plist = self.dir / f"r{self.next_seq}.m3u8"
        self.caught_up = True  # live already: no backlog wait for the new run
        log.info("%s: new ffmpeg run from segment %d (discontinuity)", self.name, self.next_seq)

    def _pick(self, tracks: list) -> int:
        a = self.want_audio
        if a is not None and 0 <= a < len(tracks):
            return a
        if self.lang:
            for n, t in enumerate(tracks):
                if lang_match(self.lang, t["lang"]):
                    return n
        return 0

    @property
    def alive(self) -> bool:
        if self.pump is None or self.pump.done():
            return False
        return self.proc is None or self.proc.returncode is None

    def touch_viewer(self, vid: str | None):
        now = time.time()
        if vid:
            self.viewers[vid] = now
            self.released = None
        else:
            self.anon = now
        for k, t in list(self.viewers.items()):
            if now - t > VIEWER_TTL:
                del self.viewers[k]

    def release(self, vid: str) -> bool:
        """True if that was the last viewer."""
        if self.viewers.pop(vid, None) is not None and not self.viewers:
            self.released = time.time()
            return True
        return False

    def should_stop(self, now: float) -> bool:
        if not self.alive or now - self.last > IDLE:
            return True
        return (
            self.released is not None and not self.viewers
            and now - self.released > GRACE and now - self.anon > IDLE
        )

    async def stop(self):
        # Upstream first: cancelling the pump closes the Dispatcharr connection
        # in its finally, so the provider slot frees before ffmpeg is touched.
        if self.pump:
            self.pump.cancel()
            await asyncio.wait({self.pump}, timeout=1)
        kick = asyncio.create_task(self._kick()) if self.connected else None
        try:
            if self.proc and self.proc.returncode is None:
                self.proc.terminate()
                try:
                    await asyncio.wait_for(self.proc.wait(), 1)
                except asyncio.TimeoutError:
                    self.proc.kill()
                    await self.proc.wait()
        finally:
            # segments always go with the job (tmpfs = RAM), even if ffmpeg teardown failed
            await asyncio.to_thread(shutil.rmtree, self.dir, True)
        if kick:
            await kick

    async def _kick(self, keep_alone: bool = False):
        """Dispatcharr notices a closed client only on its next write to it
        (measured 0.1-5 s). Stop our client by id so its teardown starts now.
        keep_alone (reconnect): skip when only our clients are on the channel, so Dispatcharr keeps the channel
        (and its provider connection) for the reopen instead of tearing it down."""
        try:
            info = await self.dc.get_json(f"/proxy/ts/status/{self.uuid}", timeout=2)
            clients = info.get("clients") or []
            if keep_alone and clients and all(c.get("user_agent") == self.ua for c in clients):
                log.info("%s: only client of the channel: kept for the reconnect", self.name)
                return
            for c in clients:
                if c.get("user_agent") == self.ua and c.get("client_id"):
                    await self.dc.post(f"/proxy/ts/stop_client/{self.uuid}", json={"client_id": c["client_id"]}, timeout=2)
        except Exception as e:  # channel already gone (404), no admin rights, ...
            log.debug("%s: stop_client skipped: %s", self.name, type(e).__name__)


STATS = ("stream_name", "m3u_profile_name", "video_codec", "resolution", "source_fps", "source_bitrate",
         "audio_codec", "audio_channels", "avg_bitrate", "ffmpeg_speed")


def pick_stats(raw) -> dict:
    """Only known, plain fields of a Dispatcharr channel status (its url / clients / ids stay server side)."""
    if not isinstance(raw, dict):
        return {}
    return {k: raw[k] for k in STATS if isinstance(raw.get(k), (str, int, float)) and not isinstance(raw.get(k), bool)}


def _seq(seg: list[str]) -> int:
    try:
        return int(seg[-1].rsplit("/", 1)[-1].split(".", 1)[0])
    except ValueError:
        return -1


def _parse(text: str) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """ffmpeg playlist -> (header lines, [(seq, segment lines)]). DISCONTINUITY tags are dropped: _compose puts
    them back from the job's run starts."""
    head, segs, cur = [], [], []
    for ln in text.splitlines():
        if not ln or ln == "#EXT-X-DISCONTINUITY" or ln.startswith("#EXT-X-DISCONTINUITY-SEQUENCE"):
            continue
        if ln.startswith("#") and not segs and not cur and not ln.startswith(("#EXTINF", "#EXT-X-PROGRAM-DATE-TIME")):
            head.append(ln)
        elif ln.startswith("#"):
            cur.append(ln)
        else:
            segs.append((_seq([ln]), cur + [ln]))
            cur = []
    return head, segs


def _compose(text: str, keep: int, discs=(), past=(), head=None, min_seq: int | None = None) -> str:
    """Served playlist: segments of earlier runs (`past`) + the current run (`text`), newest `keep` only.
    MEDIA-SEQUENCE = first listed segment; EXT-X-DISCONTINUITY before each run start in `discs`;
    DISCONTINUITY-SEQUENCE = run starts already dropped off the head, so both only ever count up."""
    h, segs = _parse(text)
    h = h or list(head or ())
    if past:
        segs = list(past) + [s for s in segs if s[0] > past[-1][0]]
    drop = max(0, len(segs) - keep)
    if min_seq is not None:  # pruned for size: never list deleted files
        while drop < len(segs) - 1 and segs[drop][0] < min_seq:
            drop += 1
    segs = segs[drop:]
    first = segs[0][0] if segs else None
    out = []
    for ln in h:
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            if first is not None:
                ln = f"#EXT-X-MEDIA-SEQUENCE:{first}"
            out.append(ln)
            disc = sum(1 for d in discs if first is not None and d < first)
            if disc:
                out.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{disc}")
            continue
        out.append(ln)
    starts = set(discs)
    for seq, lines in segs:
        if seq in starts:
            out.append("#EXT-X-DISCONTINUITY")
        out.extend(lines)
    return "\n".join(out) + "\n"


def _ready(job, why: str, segs: int) -> None:
    """dev142: one INFO line per cold start: how long the first playlist waited and why it was served."""
    log.info("%s: live ready %.2f s after start (%s, %d segments)", getattr(job, "name", ""),
             time.time() - job.started, why, segs)


def composed(job, text: str, keep: int = LIVE_SEGS) -> bytes:
    """_compose(...).encode() of job's state, memoised on the job (dev108): every tile / viewer of a channel polls
    the playlist every ~2 s and the answer only changes when a segment lands, a run starts, or a prune moves
    min_seq. The key holds every input by value: the ffmpeg playlist text itself (a new segment = new text), the
    run starts, the earlier runs' segments (only ever appended at the end or dropped at the head, and a seq's
    lines never change, so length + first + last seq name them), the kept header, min_seq and keep."""
    past = job.past
    key = (text, keep, tuple(job.discs), len(past), past[0][0] if past else None, past[-1][0] if past else None,
           tuple(job.head or ()), job.min_seq)
    m = getattr(job, "pl_memo", None)
    if m is not None and m[0] == key:
        return m[1]
    b = _compose(text, keep, job.discs, past, job.head, job.min_seq).encode()
    job.pl_memo = (key, b)
    return b


def channel_cap(total: int | None, max_live: int, env_mb: str | None = None) -> int:
    """Per-channel segment bytes: LIVE_CHANNEL_MB if set, else the tmp dir size (total) minus the VOD reserve,
    split over the live slots + one channel on its way out (a zap overlaps them); no live cap (0) counts 4."""
    try:
        mb = int(env_mb or 0)
    except ValueError:
        mb = 0
    if mb > 0:
        return mb << 20
    if not total:
        return SEG_CAP
    budget = total - min(VOD_RESERVE, total // 4)
    return max(CAP_MIN, budget // ((max_live or 4) + 1))


def _prune(job, cap: int = SEG_CAP) -> None:
    """Free the oldest segments once a channel holds more than cap. Files
    are emptied, not deleted: ffmpeg still deletes them itself later (no
    "failed to delete" noise); min_seq hides them from playlists/requests."""
    try:
        segs = []
        for p in job.dir.glob("*.ts"):
            try:
                segs.append((int(p.stem), p.stat().st_size, p))
            except (ValueError, OSError):
                pass
        past = getattr(job, "past", None)
        if past:  # earlier runs: their ffmpeg is gone, so their old segments go here once out of the window
            cur = sum(1 for x in segs if x[0] >= job.discs[-1])
            extra = len(past) + cur - LIST_SIZE
            if extra > 0:
                gone = {seq for seq, _ in past[:extra]}
                del past[:extra]
                for x in [x for x in segs if x[0] in gone]:
                    segs.remove(x)
                    x[2].unlink(missing_ok=True)
        if sum(x[1] for x in segs) <= cap:
            return
        segs.sort(reverse=True)
        total = 0
        for k, (_, size, _) in enumerate(segs):
            total += size
            if total > cap and k:
                job.min_seq = segs[k - 1][0]
                for _, sz, q in segs[k:]:
                    if sz:
                        os.truncate(q, 0)
                return
    except OSError:
        pass


def _nsegs(text: str) -> int:
    return sum(1 for ln in text.splitlines() if ln and not ln.startswith("#"))


class Live:
    def __init__(self, dc, root: Path):
        self.dc = dc
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        for p in self.root.iterdir():  # leftovers from a previous run (may be a tmpfs mount)
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        self.jobs: dict[str, Remux] = {}
        self.busy: dict[str, tuple[float, dict]] = {}
        # dev139 reports (facts at report time, memory only): channel uuid -> last FAILS_KEEP job failures
        # [{"at", "reason", "status", "detail", "sid", "name"}], newest last. Written when a failed job is dropped.
        self.fails: dict[str, list] = {}
        self.src_of = None  # main: uuid -> (stream id, stream name) Dispatcharr plays, from memory, or None
        self.cold: dict[tuple[str, str], tuple[int, float, float]] = {}  # (uuid, start key) -> (misses, held until, at)
        self.tasks: set[asyncio.Task] = set()
        self.lock = asyncio.Lock()
        self.trans = set()  # dev149: channels whose video is re-encoded (decode-error fallback), memory only
        self.decerr = {}  # uuid -> decode errors reported
        try:
            total = shutil.disk_usage(self.root).total
        except OSError:
            total = 0
        self.cap = channel_cap(total, MAX_LIVE, os.environ.get("LIVE_CHANNEL_MB"))
        self.budget = total - min(VOD_RESERVE, total // 4) if total else 0
        log.info("live window %d s (%d segments), cap %d MB per channel (tmp %d MB, %d live slots)",
                 DVR_SECONDS, LIVE_SEGS, self.cap >> 20, total >> 20, MAX_LIVE)
        self.reaper = asyncio.create_task(self._reap())

    def cap_now(self) -> int:
        """Per-channel cap; more running jobs than the slots planned for (no live cap): split the budget."""
        n = len(self.jobs)
        if self.budget and n * self.cap > self.budget:
            return max(CAP_MIN, self.budget // n)
        return self.cap

    def _drop(self, job: Remux, idle: bool = False) -> asyncio.Task:
        """Remove job from the table if it is still the current one; stop it
        in the background (never under the lock, never a newer job)."""
        if self.jobs.get(job.uuid) is job:
            del self.jobs[job.uuid]
        if job.fail and job.fail["reason"] == "busy":
            self.busy[job.uuid] = (time.time(), job.fail)
        if job.fail and not getattr(job, "noted", False):
            job.noted = True
            self.note_fail(job.uuid, job.fail)
        self._note_cold(job, idle)
        t = asyncio.create_task(job.stop())
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)
        return t

    def note_fail(self, uuid: str, fail: dict):
        """dev139: remember a channel's job failure for problem reports (no I/O; once per failed job)."""
        sid = name = None
        if self.src_of is not None:
            try:
                sid, name = self.src_of(uuid) or (None, None)
            except Exception:
                sid = name = None
        lst = self.fails.pop(uuid, None) or []  # re-insert: dict order = oldest channel first
        lst.append({"at": int(time.time()), "reason": fail.get("reason"), "status": fail.get("status"),
                    "detail": str(fail.get("detail") or "")[:200], "sid": sid, "name": name})
        self.fails[uuid] = lst[-FAILS_KEEP:]
        while len(self.fails) > FAILS_CHANS:
            self.fails.pop(next(iter(self.fails)))

    def _note_cold(self, job: Remux, idle: bool):
        """A job that served segments clears its starts' miss count; one that went idle with none served counts a
        miss; from COLD_FAILS in a row that start is held (COLD_BASE s, doubling, COLD_CAP max)."""
        if not job.seen:
            return
        now = time.time()
        for k in job.seen:
            key = (job.uuid, k)
            if job.served:
                self.cold.pop(key, None)
            elif idle:
                n = self.cold.get(key, (0, 0.0, 0.0))[0] + 1
                hold = min(COLD_CAP, COLD_BASE * 2 ** (n - COLD_FAILS)) if n >= COLD_FAILS else 0
                self.cold[key] = (n, now + hold, now)
                if hold:
                    log.warning("%s: idle start %d times without a segment: held %d s", job.name, n, hold)

    def cooldown(self, uuid: str, key: str) -> float:
        """Seconds this start is still held (0 = may start)."""
        c = self.cold.get((uuid, key))
        return max(0.0, c[1] - time.time()) if c else 0.0

    async def _reap(self):
        n = 0
        while True:
            await asyncio.sleep(2)
            now = time.time()
            cap = self.cap_now()
            for job in list(self.jobs.values()):
                if job.should_stop(now):
                    idle = job.alive and now - job.last > IDLE
                    if job.alive:
                        log.info("%s: stopping (%s)", job.name, "idle, no segment requests" if idle else "no viewers")
                    self._drop(job, idle)
                else:
                    _prune(job, cap)
            n += 1
            if n % 30 == 0 and self.cold:
                for k, c in list(self.cold.items()):
                    if now - c[2] > COLD_KEEP:
                        del self.cold[k]

    def _leaving(self, j: Remux, now: float) -> bool:
        """Released by its last viewer, inside GRACE: on its way out."""
        return j.released is not None and not j.viewers and now - j.anon > IDLE

    async def _room(self, uuid: str) -> dict | None:
        """Live slot guard (under the lock, only when a new channel would start): None = room, else the "limit"
        answer. Jobs inside their release grace are stopped now (upstream first) to make room."""
        if not MAX_LIVE:
            return None
        now = time.time()
        others = [j for j in self.jobs.values() if j.uuid != uuid and j.alive]
        held = [j for j in others if not self._leaving(j, now)]
        if len(held) >= MAX_LIVE:
            log.warning("live limit %d reached: %s refused (%s)", MAX_LIVE, uuid, ", ".join(j.name for j in held))
            COUNTERS.inc("limit_refused")
            # dev149: say which channels hold the slots (idle ones first) so the player can ask which to drop
            hold = sorted(held, key=lambda j: (len(j.viewers), getattr(j, "last_byte", 0)))
            return {"reason": "limit", "max": MAX_LIVE, "detail": "",
                    "holders": [{"uuid": j.uuid, "name": j.name, "viewers": len(j.viewers)} for j in hold]}
        leaving = [j for j in others if self._leaving(j, now)]
        if leaving and len(held) + len(leaving) >= MAX_LIVE:
            await asyncio.wait({self._drop(j) for j in leaving}, timeout=2)
        return None

    def _move(self, uuid: str, vid: str):
        """A viewer id is one player tile: asking for this channel means it left any other one."""
        for j in list(self.jobs.values()):
            if j.uuid != uuid and vid in j.viewers:
                self.release(j.uuid, vid)

    async def decode_error(self, uuid: str) -> dict:
        """dev149: a player reports a decode error on this channel. After LIVE_TRANSCODE_AFTER (0 = off, default)
        of them the channel's video is re-encoded from the next start; the running job restarts once."""
        COUNTERS.inc("decode_errors")
        if not TRANSCODE_AFTER or uuid in self.trans:
            return {"transcode": uuid in self.trans, "after": TRANSCODE_AFTER}
        n = self.decerr[uuid] = self.decerr.get(uuid, 0) + 1
        if len(self.decerr) > 300:
            self.decerr.pop(next(iter(self.decerr)))
        if n < TRANSCODE_AFTER:
            return {"transcode": False, "errors": n, "after": TRANSCODE_AFTER}
        self.trans.add(uuid)
        COUNTERS.inc("transcodes")
        log.warning("%s: %d decode errors, video transcode on", uuid, n)
        async with self.lock:
            job = self.jobs.pop(uuid, None)
        if job:
            await job.stop()
        return {"transcode": True, "restart": True, "after": TRANSCODE_AFTER}

    async def job(self, uuid: str, name: str = "", audio: int | None = None, lang: str = "",
                  guard: bool = False) -> Remux | dict:
        """The channel's job (started when none runs). guard: a new one must pass the live slot guard, else its
        "limit" answer (dict) comes back instead."""
        async with self.lock:
            job = self.jobs.get(uuid)
            if job and not job.alive:
                self._drop(job)
                job = None
            if (job and audio is not None and job.tracks and audio != job.audio
                    and 0 <= audio < len(job.tracks)):
                # audio switch: the one shared job restarts (upstream closed before the new one opens)
                log.info("%s: audio track %s -> %s", job.name, job.audio, audio)
                del self.jobs[uuid]
                await job.stop()
                job = None
            if not job:
                if guard:
                    why = await self._room(uuid)
                    if why:
                        return why
                job = Remux(self.dc, uuid, self.root, name, audio, lang)
                job.vtrans = uuid in self.trans
                await job.start()
                self.jobs[uuid] = job
            return job

    def _caught_up(self, job, text: str) -> bool:
        """A fresh start first gets the upstream backlog in a burst. Serve the
        playlist only once segments arrive at real-time pace (newest segment
        file idle > BURST_IDLE s (0.25 s), or a > 1 s gap between the last two), else players
        would start on old backlog segments and stay far behind live. Past GIVE_UP s
        the first segment is served at once (dev142: hls.js starts 2 s into the short
        first playlist; a remaining burst leaves it ~10-15 s behind, under the 20 s jump)."""
        if job.caught_up:
            return True
        n = _nsegs(text)
        if n < 1:
            return False  # nothing to play yet (give-up too: never an empty first playlist)
        now = time.time()
        if now - job.started > GIVE_UP:
            why = "give-up"
        else:
            mt = sorted((p.stat().st_mtime for p in job.dir.glob("*.ts")), reverse=True)
            if not (mt and (now - mt[0] > BURST_IDLE or (len(mt) >= 2 and mt[0] - mt[1] > 1.0))):
                return False
            why = "paced"
        job.caught_up = True
        _ready(job, why, n)
        return True

    async def playlist(self, uuid: str, vid: str | None = None, name: str = "", audio: int | None = None,
                       lang: str = "", start: str = "") -> tuple[bytes | None, dict | None]:
        """(playlist, None) or (None, {"reason": busy|upstream|no data|limit|cooldown, ...}).
        start: the player's start id (new per user start, same over its retries/rebuilds), for the cool-down."""
        old = self.jobs.get(uuid)
        if old and not old.alive:
            self._drop(old)  # records a busy failure
            old = None
        hit = self.busy.get(uuid)
        if hit and time.time() - hit[0] < BUSY_HOLD and uuid not in self.jobs:
            return None, hit[1]
        key = f"{vid or ''}|{start}"
        if old is None:  # a cold start: joining a running job costs no upstream
            wait = self.cooldown(uuid, key) if self.cold else 0
            if wait:
                return None, {"reason": "cooldown", "retry": int(wait) + 1, "detail": ""}
        if vid and (old is None or vid not in old.viewers):
            self._move(uuid, vid)
        job = await self.job(uuid, name, audio, lang, guard=True)
        if isinstance(job, dict):
            return None, job
        job.seen.add(key)
        job.touch_viewer(vid)
        t0 = time.time()
        while time.time() - t0 < WAIT:
            f = job.plist
            try:
                text = f.read_text()
                mtime = f.stat().st_mtime
            except FileNotFoundError:
                text, mtime = "", 0.0  # between two runs (upstream reconnect): earlier runs' segments
            if (text or job.past) and self._caught_up(job, text):
                if time.time() - mtime > 4:  # upstream stall: keep the job, it may recover
                    job.last = time.time()
                return composed(job, text), None
            if not job.alive:
                return None, job.fail or {"reason": "no data"}
            await asyncio.sleep(START_POLL)
        return None, {"reason": "no data"}

    def tracks(self, uuid: str) -> dict:
        job = self.jobs.get(uuid)
        if not job or job.tracks is None:
            return {"audio": None, "tracks": None}
        return {"audio": job.audio, "tracks": job.tracks}

    async def stats(self, uuid: str) -> dict:
        """Stream info for the player's info panel: Dispatcharr's channel status (whitelisted: never the
        upstream URL) plus what our job does with the audio. Asked only while the panel is open."""
        job = self.jobs.get(uuid)
        try:
            raw = await self.dc.get_json(f"/proxy/ts/status/{uuid}", timeout=2)
        except Exception:
            raw = None
        out = pick_stats(raw)
        out["audio_out"] = None if not job or job.acopy is None else ("copy" if job.acopy else "aac")
        out["reconnecting"] = bool(job and job.reconnecting)
        return out

    def release(self, uuid: str, vid: str):
        job = self.jobs.get(uuid)
        if job and job.release(vid):
            asyncio.get_running_loop().call_later(GRACE + 0.05, self._grace_over, job)

    def _grace_over(self, job: Remux):
        if self.jobs.get(job.uuid) is job and job.should_stop(time.time()):
            log.info("%s: stopping (released)", job.name)
            self._drop(job)

    def segment(self, uuid: str, seq: int) -> Path | None:
        job = self.jobs.get(uuid)
        if not job:
            return None
        job.last = time.time()
        if job.min_seq is not None and seq < job.min_seq:
            return None
        f = job.dir / f"{seq}.ts"
        if not f.is_file():
            return None
        job.served += 1
        return f

    async def close(self):
        self.reaper.cancel()
        await asyncio.gather(*(job.stop() for job in list(self.jobs.values())), *self.tasks, return_exceptions=True)
        self.jobs.clear()
