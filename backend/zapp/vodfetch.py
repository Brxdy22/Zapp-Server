"""VOD disk cache, stage 2: read-ahead under Vod.proxy.

One Fetcher per cached file owns one Source (one Dispatcharr session, one upstream connection) and writes the file;
readers (browser direct play, ffmpeg / ffprobe, native TV) only read the disk. A reader just ahead of the fetcher
waits; far ahead (a seek, the MKV cues / MP4 moov at the end) the fetcher reopens there and fills the holes later.
It runs while a session of the title is open (release / idle stop it) and never longer. Sessions that only read
the disk are "riders": they do not count against an account's connection limit."""
import asyncio
import logging
import time

import httpx

from . import vod as zvod
from .vodcache import gap_from, title_of

log = logging.getLogger("zapp.vodfetch")

AHEAD = 4 << 20  # a reader this far ahead of the fetcher waits for it; farther: the fetcher jumps there
OVERLAP = 64 << 10  # re-read on resume and compared: other bytes = another file, the record goes
READ = 1 << 18
STARVE = 10  # s a far reader waits while another is being served before it gets its turn
JUMPS, JUMP_WIN, JUMP_PAUSE = 6, 30, 2.0  # more reopens than this in the window: slow down (stuck-slot risk)
BUF_OK = 60  # s of video on disk ahead of the player: a slow or failing source is never moved away from
BUF_BYTES = 64 << 20  # the same when the bitrate is not known
PAUSE_MAX = 1800  # s a connected player that pulls nothing (paused) keeps the read-ahead going
SAVE_S = 5


def key_of(rel: dict, mid):
    return rel.get("account"), str(rel.get("stream_id") or f"m{mid}")


def total_of(r, off: int):
    """Size of the whole file from an upstream answer to a request starting at `off`; None: not cacheable."""
    if r.status_code == 206:
        unit, _, rest = r.headers.get("content-range", "").partition(" ")
        span, _, total = rest.partition("/")
        return int(total) if unit == "bytes" and total.isdigit() and span.split("-")[0] == str(off) else None
    n = r.headers.get("content-length", "")
    return int(n) if r.status_code == 200 and off == 0 and n.isdigit() else None


def span(rng: str | None, total: int):
    """(start, end, status) of a request against a known size; None: not satisfiable. An odd range: everything."""
    if not rng:
        return 0, total, 200
    a, b = zvod.range_of(rng)
    if a is None:
        v = rng.strip().removeprefix("bytes=")
        if v.startswith("-") and v[1:].isdigit() and int(v[1:]) > 0:
            return max(0, total - int(v[1:])), total, 206
        return 0, total, 200
    end = min(int(b) + 1, total) if b else total
    return (a, end, 206) if a < end else None


class Reader:
    __slots__ = ("pos", "since", "pulled", "sk")

    def __init__(self, pos: int, sk):
        self.pos, self.sk = pos, sk
        self.since = None  # waiting for a missing byte since
        self.pulled = time.time()


class Fetcher:
    def __init__(self, cache, vod, entry, src, mid, bg: bool = False):
        self.cache, self.vod, self.e, self.src, self.mid = cache, vod, entry, src, mid
        self.bg = bg  # a download: no session, no playback bookkeeping (holds, refusals, AutoSwitch)
        self.readers: list = []
        self.pos = 0  # next byte the upstream writes
        self.ev = asyncio.Event()  # replaced on every change: readers wait on it
        self.failing = False  # no upstream now: readers of missing bytes end at once
        self.done = False
        self.reason = ""  # why it ended: complete | closed | failed | mismatch
        self.got = 0  # bytes written
        self.jumps: list = []
        self.jumped = 0.0
        self.target = None  # where the last jump is to
        self.touched = 0.0
        e = entry
        e.fetcher = self
        e.refs += 1
        src.entry, src.rider = e, False
        self.task = None

    def start(self, r=None, off: int = 0, end: int = 0):
        """r: an answer already open at `off`; end: where it stops (a bounded request), 0 = the file's end."""
        self.task = asyncio.get_running_loop().create_task(self._run(r, off, end or self.e.total))

    def notify(self):
        ev, self.ev = self.ev, asyncio.Event()
        ev.set()

    # ---------- which byte next ----------
    def _waiting(self) -> list:
        return [x for x in self.readers if x.since is not None and self.e.end(x.pos) == x.pos]

    def _jump(self):
        """While reading: the offset to reopen at, else None (read on)."""
        e, w = self.e, self._waiting()
        if w:
            if any(self.pos <= x.pos < self.pos + AHEAD for x in w):
                now = time.time()
                old = [x for x in w if not self.pos <= x.pos < self.pos + AHEAD and now - x.since > STARVE]
                return min(old, key=lambda x: x.since).pos if old and now - self.jumped > STARVE else None
            return max(w, key=lambda x: x.since).pos
        if e.end(self.pos) - self.pos > AHEAD:  # a long stretch already on disk: skip it
            g = self._next()
            return g if g is not None and g != self.pos else None
        return None

    def _next(self):
        """Where to (re)open: the newest waiting reader, else the first hole after the player, else any."""
        t, self.target = self.target, None
        if t is not None and self.e.end(t) == t:
            return t
        w = self._waiting()
        if w:
            return max(w, key=lambda x: x.since).pos
        at = max(self.readers, key=lambda x: x.pulled).pos if self.readers else self.pos
        return gap_from(self.e.iv, at, self.e.total)

    def low(self) -> bool:
        """Little left on disk ahead of the player (only then is a slow source worth moving from)."""
        if self.e.complete:
            return False
        at = max(self.readers, key=lambda x: x.pulled).pos if self.readers else self.pos
        have = self.e.end(at)
        if have >= self.e.total:
            return False
        bps = self.vod.rates.get(self.mid, 0)
        return have - at < (bps * BUF_OK if bps else BUF_BYTES)

    # ---------- the session that feeds it ----------
    def _owner(self):
        s = self.src
        if s is not None and not s.closed:
            return s
        for s in self.vod.sources.values():  # the owner left: another player of this file takes over
            if not s.closed and s.entry is self.e and s.rider:
                s.rider, self.src = False, s
                return s
        return None

    def _touch(self):
        now = time.time()
        if now - self.touched < 1:
            return
        self.touched = now
        for x in self.readers:  # a connected player (paused too) keeps its session
            if x.sk is not None and now - x.pulled < PAUSE_MAX and x.sk in self.vod.sources:
                self.vod.seen[x.sk] = now

    async def _sleep(self, s: float) -> bool:
        """False: nobody left."""
        end = time.monotonic() + s
        while time.monotonic() < end:
            if self._owner() is None:
                return False
            self._touch()
            await asyncio.sleep(min(0.25, s))
        return True

    # ---------- the loop ----------
    async def _run(self, r, off, end):
        vod, e = self.vod, self.e
        fails = stalls = 0
        src = None
        try:
            while not e.dead:
                src = self._owner()
                if src is None:
                    self.reason = "closed"
                    break
                ov = 0
                if r is None:
                    end = e.total
                    off = self._next()
                    if off is None:
                        self.reason = "complete"
                        break
                    if not self.bg:
                        held = vod.held(self.mid, raw=True)
                        if held is not None:
                            self._fail_now()
                            await self._sleep(min(held.wait, 2))
                            continue
                        w = zvod.gap_wait(vod.closed_at, src.account, time.time(), vod.same)
                        if w > 0 and not await self._sleep(w):
                            continue
                    if off >= OVERLAP and e.end(off - OVERLAP) >= off:
                        ov = OVERLAP
                    rng = f"bytes={off - ov}-"
                    r = await (src.open(rng) if self.bg else vod._open_retry(src, rng))
                    if r is None:
                        if src.closed:
                            continue
                        self.reason = "closed"  # a direct request of this session opened meanwhile
                        break
                    if r.status_code not in (200, 206):
                        st = r.status_code
                        await src.done(r)
                        r = None
                        log.info("%s: upstream %s", src.name, st)
                        self._fail_now()
                        fails += 1
                        if self.bg or fails > len(zvod.DOWN_STEPS):
                            self.reason = "failed"
                            break
                        await self._refused(src, st)
                        await self._sleep(zvod.down_wait(fails))
                        continue
                    total = total_of(r, off - ov)
                    if total != e.total:
                        await src.done(r)
                        r = None
                        if total is None:  # no Range / length this time: nothing wrong with the file
                            self.reason = "failed"
                        else:
                            self.reason = "mismatch"
                            log.warning("%s: the file changed size, cache record dropped", src.name)
                            self.cache.store.drop(e)
                        break
                    if not self.bg:
                        vod._up_ok(src)
                self.failing = False
                before = self.got
                why = await self._pump(src, r, off, ov, end)
                await src.done(r)
                r = None
                if self.got - before > zvod.STALL_OK:
                    stalls = fails = 0
                if why == "mismatch":
                    self.reason = why
                    log.warning("%s: the file changed, cache record dropped", src.name)
                    self.cache.store.drop(e)
                    break
                if why == "stall":
                    stalls += 1
                    log.info("%s: upstream stalled or cut at byte %d (%d/%d)", src.name, self.pos, stalls,
                             zvod.STALL_REOPENS)
                    if not self.bg and vod.slowed is not None and not src.slow and vod._stall_slow(src, time.time()) \
                            and self.low():
                        vod._slow_hit(self.mid, src, f"{len(src.stalls)} stalls in {zvod.SLOW_STALL_WIN} s")
                    if stalls > zvod.STALL_REOPENS:
                        self._fail_now()
                        fails += 1
                        stalls = 0
                        if self.bg or fails > len(zvod.DOWN_STEPS):
                            self.reason = "failed"
                            break
                        await self._sleep(zvod.down_wait(fails))
                elif why == "jump":
                    now = self.jumped = time.time()
                    self.jumps = [t for t in self.jumps if now - t < JUMP_WIN] + [now]
                    if len(self.jumps) > JUMPS:
                        await self._sleep(JUMP_PAUSE)
        except asyncio.CancelledError:
            self.reason = "closed"
            raise
        except OSError as ex:  # disk full / unwritable: the record goes, playback reopens without the cache
            log.warning("cache write failed (%s)", type(ex).__name__)
            self.reason = "failed"
            self.cache.store.drop(e)
        except Exception as ex:
            log.warning("cache fetch failed (%s)", type(ex).__name__)
            self.reason = "failed"
        finally:
            self.done = True
            if e.fetcher is self:
                e.fetcher = None
            if r is not None:
                await self.src.done(r)
            e.used = time.time()
            self.notify()
            try:
                await e.flush()
            except OSError:
                pass
            e.release()
            if self.reason == "complete" and self.src is not None and not self.src.closed:
                self.src.rider = True  # the file is here: the provider slot goes back
                if self.src.account is not None:
                    vod.closed_at[self.src.account] = time.time()
                await self.src.park()

    def _fail_now(self):
        self.failing = True
        self.notify()

    async def _refused(self, src, st):
        """A refused (re)open of a watched title: the same bookkeeping as a direct one; a move only when the
        buffer is low."""
        vod = self.vod
        acct = src.actual or src.account
        if await vod._slot_stuck(acct, st):
            vod.note_stuck(self.mid, acct)
            if self.low():
                vod._stuck_hit(self.mid, src)
            return
        vod._note_refused(acct, st)
        if 500 <= st < 600 and st not in zvod.BUSY:
            vod.note_down(self.mid, src.account, st)
        elif st in zvod.BUSY and self.low():
            vod._slow_hit(self.mid, src, f"upstream {st}")

    async def _pump(self, src, r, off: int, ov: int, end: int) -> str:
        """Upstream bytes to disk until: end | jump | stall | closed | mismatch."""
        vod, e = self.vod, self.e
        it = r.aiter_raw(zvod.CHUNK)
        pos = off - ov
        self.pos = off
        up_t, up_b, got, saved = 0.0, 0, 0, time.monotonic()
        clock = time.monotonic
        while True:
            if src.closed or src.cur is not r or e.dead:
                return "closed"
            t0 = clock()
            try:
                async with asyncio.timeout(zvod.STALL):
                    chunk = await anext(it)
            except StopAsyncIteration:
                return "end" if pos >= end else "stall"
            except TimeoutError:
                return "stall"
            except (httpx.HTTPError, RuntimeError, OSError):
                return "closed" if src.closed else "stall"
            waited = clock() - t0
            if ov:
                k = min(ov, len(chunk))
                if await asyncio.to_thread(e.read, pos, k) != chunk[:k]:
                    return "mismatch"
                ov, pos, chunk = ov - k, pos + k, chunk[k:]
                if not chunk:
                    continue
            e.write(pos, chunk)
            pos += len(chunk)
            got += len(chunk)
            self.got += len(chunk)
            self.pos = pos
            src.rx += len(chunk)
            src.rx_at = time.time()
            self.notify()
            self._touch()
            bps = vod.rates.get(self.mid, 0) if not self.bg and vod.slowed is not None else 0
            if bps and got > zvod.STALL_OK and not src.slow:  # upstream rate vs bitrate, past the first buffer
                up_t += waited
                up_b += len(chunk)
                if up_t >= zvod.SLOW_WIN:
                    if up_b < zvod.SLOW_FRAC * bps * up_t and self.low():
                        vod._slow_hit(self.mid, src, "%.0f%% of the bitrate for %d s" % (
                            100 * up_b / (bps * up_t), zvod.SLOW_WIN))
                    up_t, up_b = 0.0, 0
            if clock() - saved > SAVE_S:
                saved = clock()
                await e.flush()
            if pos >= e.total:
                return "end"
            self.target = self._jump()
            if self.target is not None:
                return "jump"


class VodCache:
    def __init__(self, store):
        self.store = store
        self.locks: dict = {}
        self.fetchers: set = set()
        self.downloads = None  # vodjobs.Downloads (set by main)

    def lock(self, rel: dict, mid) -> asyncio.Lock:
        """One first open per file at a time (a second player then rides the first one's fetcher)."""
        if len(self.locks) > 500:
            self.locks = {k: x for k, x in self.locks.items() if x.locked()}
        return self.locks.setdefault(key_of(rel, mid), asyncio.Lock())

    def entry(self, rel: dict, mid):
        return self.store.get(*key_of(rel, mid)) if rel.get("account") is not None else None

    def complete(self, rel: dict, mid) -> bool:
        e = self.entry(rel, mid)
        return e is not None and e.complete

    def no_slot(self, rel: dict, mid) -> bool:
        """A new player needs no provider connection: the file is here, or a playing session is fetching it."""
        e = self.entry(rel, mid)
        if e is None:
            return False
        f = e.fetcher
        return e.complete or (f is not None and not f.bg and not f.done and not f.failing)

    def healthy(self, rel: dict, mid) -> bool:
        """The whole file, or a read-ahead with plenty on disk ahead of the player."""
        e = self.entry(rel, mid)
        return e is not None and (e.complete or (e.fetcher is not None and not e.fetcher.low()))

    def _fetch(self, vod, e, src, mid, r=None, off: int = 0, end: int = 0) -> Fetcher:
        f = Fetcher(self, vod, e, src, mid)
        self.fetchers.add(f)
        f.start(r, off, end)
        f.task.add_done_callback(lambda _: self.fetchers.discard(f))
        return f

    async def serve(self, vod, mid, rel, rng, viewer: bool, v: str):
        """The answer from disk (with the fetcher filling it), or None: go to the upstream."""
        e = self.entry(rel, mid)
        d = self.downloads
        if d is not None and d.cur is not None and d.cur[1].account == rel.get("account") \
                and not (e is not None and e.complete):
            await d.preempt("a title plays")  # also for a session that was already open
        if e is None:
            return None
        sp = span(rng, e.total)
        if sp is None:
            return 416, {}, None
        a = sp[0]
        src = await vod.source(mid, v) if viewer else vod.session(mid, v)
        if src is None:
            return 410, {}, None
        if e.dead:
            return None
        f = e.fetcher  # after the await: opening a session may have stopped a download's
        missing = e.end(a) == a
        if missing and f is None:
            return None  # opened there as usual, then adopted
        if missing and f.failing:
            return 502, {}, None
        src.entry = e
        e.used = time.time()
        if f is not None:
            src.rider = f.src is not src
        elif e.complete:
            src.rider = True
        else:
            f = self._fetch(vod, e, src, mid)
        return self._answer(vod, mid, e, src, sp, viewer, vod._sk(mid, v))

    def adopt(self, vod, mid, rel, src, r, rng, viewer: bool, v: str):
        """A first upstream answer: cache it and read ahead. None: pass it through as before."""
        first = zvod.range_of(rng)[0]
        if first is None or rel.get("account") is None:
            return None
        total = total_of(r, first)
        if total is None:
            return None
        k = key_of(rel, mid)
        old = self.store.get(*k)
        if old is not None and old.fetcher is not None:
            if old.total == total:
                return None
            old.fetcher.task.cancel()
        e = self.store.open(k[0], k[1], total, src.ext, mid, title=title_of(vod.meta.get(mid, ({},))[0]))
        if e is None:
            log.info("%s: no room in the VOD cache, playing without it", src.name)
            return None
        sp = span(rng, total)
        if sp is None:
            return None
        last = zvod.range_of(rng)[1]
        self._fetch(vod, e, src, mid, r, first, min(int(last) + 1, total) if last else total)
        return self._answer(vod, mid, e, src, sp, viewer, vod._sk(mid, v))

    def _answer(self, vod, mid, e, src, sp, viewer, sk):
        a, end, status = sp
        h = {"Accept-Ranges": "bytes", "Cache-Control": "no-store", "Content-Length": str(end - a),
             "Content-Type": zvod.VIDEO_TYPES.get(e.ext) or "application/octet-stream"}
        if status == 206:
            h["Content-Range"] = f"bytes {a}-{end - 1}/{e.total}"
        return status, h, self._body(vod, e, src, a, end, sk if viewer else None)

    async def _body(self, vod, e, src, a: int, end: int, sk):
        rd = Reader(a, sk)
        p = a
        f = None
        e.refs += 1
        try:
            while p < end and not src.closed and not e.dead:
                have = e.end(p)
                if f is None or f.done:
                    f = e.fetcher
                    if f is not None:
                        f.readers.append(rd)
                if have > p:
                    data = await asyncio.to_thread(e.read, p, min(have - p, end - p, READ))
                    if not data:
                        break
                    p += len(data)
                    rd.pos, rd.since, rd.pulled = p, None, time.time()
                    if src.rider:
                        src.rx += len(data)
                        src.rx_at = rd.pulled
                    if sk is not None:
                        vod.seen[sk] = rd.pulled
                    yield data
                    continue
                if f is None or f.done or f.failing:
                    break  # the player / ffmpeg asks again: a normal open (or the hold's 502)
                if rd.since is None:
                    rd.since = time.time()
                try:
                    async with asyncio.timeout(1):
                        await f.ev.wait()
                except TimeoutError:
                    pass
        finally:
            if f is not None and rd in f.readers:
                f.readers.remove(rd)
            e.release()

    async def preempt(self, why: str):
        if self.downloads is not None:
            await self.downloads.preempt(why)

    async def close(self):
        for f in list(self.fetchers):
            f.task.cancel()
        await asyncio.gather(*[f.task for f in self.fetchers], return_exceptions=True)
