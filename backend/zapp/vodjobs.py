"""Download for later (VOD disk cache): a queue of titles fetched into the cache while the provider slot is spare.

One download at a time, lowest priority: any new play or live start stops it at once (preempt), and it starts
again only when the account has room. Pinned files: deleted after the retention days or by hand. A download is a
Fetcher(bg=True) on a Source of its own, so its refusals never reach the playback bookkeeping or AutoSwitch.
Jobs are kept in <cache>/jobs.json and survive a restart."""
import asyncio
import json
import logging
import time

from . import dvrslots, vod as zvod
from .vodcache import gap_from, write_json
from .vodfetch import Fetcher, key_of, total_of

log = logging.getLogger("zapp.vodjobs")

TICK = 5
RECHECK = 30  # s between "may it still run" looks
HOLD_OFF = 30  # s after a preempt before anything starts again
LADDER = (60, 300, 900, 3600)  # s before the next try; after the last one: failed (retry button)
SWITCH_AT = 2  # failures in a row before another source is tried


class NoRoom(Exception):
    pass


class Downloads:
    def __init__(self, cache, vod):
        self.cache, self.store, self.vod = cache, cache.store, vod
        self.path = self.store.root / "jobs.json"
        self.jobs: dict = {}  # str(mid) -> job
        self.run = None  # the running Fetcher
        self.cur = None  # (job, Source) being started or running
        self.gen = 0  # bumped by preempt: a start in progress gives up
        self.after = 0.0  # nothing starts before this
        self.checked = 0.0
        self.swept = 0.0
        self.task = None
        self.tear = None  # the teardown under way: finishes even if its caller is cancelled
        try:
            for j in json.loads(self.path.read_text()):
                if j["state"] == "downloading":
                    j["state"] = "queued"
                self.jobs[str(j["mid"])] = j
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            log.warning("download list unreadable (%s)", type(e).__name__)

    def start(self):
        self.task = asyncio.create_task(self._loop())

    def save(self):
        try:
            write_json(self.path, list(self.jobs.values()))
        except OSError as e:
            log.warning("download list not saved (%s)", type(e).__name__)

    def _entry(self, job):
        k = job.get("key")
        return self.store.get(k[0], k[1]) if k else None

    # ---------- user actions ----------
    def add(self, mid, kind: str, i: int, name: str, sid=None, pid=None) -> dict:
        """Queue a title (again: a failed one is retried). NoRoom: the disk is at its floor."""
        if self.store.disk_free() <= self.store.keep_free:
            raise NoRoom()
        job = self.jobs.get(str(mid))
        if job is None:
            job = self.jobs[str(mid)] = {"mid": mid, "kind": kind, "id": i, "name": name, "sid": sid, "pid": pid,
                                         "added": time.time(), "state": "queued"}
        elif job["state"] != "failed":
            return job
        job.update(state="queued", tries=0, next=0, error="", avoid=[])
        e = self.store.complete_for(mid)
        if e is not None:
            self._ready(job, e)
        self.save()
        return job

    async def remove(self, mid) -> bool:
        job = self.jobs.pop(str(mid), None)
        if job is None:
            return False
        if self.cur and self.cur[0] is job:
            await self.preempt("removed")
        e = self._entry(job)
        if e is not None:
            e.pinned = False
            if not e.refs:
                self.store.drop(e)
            else:
                e.save()
        self.save()
        return True

    async def clear(self) -> int:
        await self.preempt("cache cleared")
        self.jobs.clear()
        self.save()
        return self.store.clear()

    def items(self, pid=None) -> list:
        out = []
        for job in sorted(self.jobs.values(), key=lambda j: j["added"]):
            e = self._entry(job)
            o = {"kind": job["kind"], "id": job["id"], "name": job["name"], "state": job["state"],
                 "pct": int(100 * e.present() / e.total) if e else 0, "mine": job.get("pid") == pid}
            if job.get("sid") is not None:
                o["sid"] = job["sid"]
            if job.get("error"):
                o["error"] = job["error"]
            out.append(o)
        return out

    # ---------- priority ----------
    async def preempt(self, why: str):
        """Stop the running (or starting) download at once; it goes back to the queue."""
        self.gen += 1
        self.after = time.monotonic() + HOLD_OFF
        cur, f = self.cur, self.run
        if cur is not None:
            self.cur = self.run = None
            log.info("download paused (%s): %s", why, cur[0]["name"])
            self.tear = asyncio.create_task(self._teardown(*cur, f, self.tear))
        await self._torn()  # a second preempt waits for the slot too

    async def _torn(self):
        if self.tear is not None and not self.tear.done():
            await asyncio.shield(self.tear)

    async def _teardown(self, job, src, f, before):
        if before is not None and not before.done():
            await before
        if f is not None and f.task is not None:
            f.task.cancel()
            await asyncio.gather(f.task, return_exceptions=True)
            if f.e.fetcher is f:  # cancelled before its first step
                f.e.fetcher = None
                f.e.release()
        await src.stop()
        if src.account is not None:
            self.vod.closed_at[src.account] = time.time()
        if job["state"] == "downloading":
            job["state"] = "queued"
            self.save()

    async def free(self, account, running: bool = False) -> bool:
        """One more stream on the account is harmless: nothing of ours plays on it, no recording holds it, and
        Dispatcharr shows room. Unknown limit: only while Zapp plays nothing at all. Unsure: False."""
        vod, g = self.vod, self.vod.guard
        if account is None or vod.opening or vod.used(account):
            return False
        lim = vod.limit(account) if vod.limit else None
        other = 0
        try:
            if g is not None:
                lim = dvrslots.limit_of(account, g.real(), g.dlimits()) or lim
                if await vod._rec_hold(account) is not None:
                    return False
                use = await asyncio.wait_for(g.usage(), 5)
                other = sum(1 for a in (use.get("live") or {}).values() if a == account)
                other += (use.get("vod") or {}).get(account, 0)
                other = max(0, other - (1 if running else 0))  # our own connection
        except Exception as e:
            log.debug("room check failed: %s", type(e).__name__)
            return False
        if lim:
            return other < lim
        quiet = not vod.jobs and not any(not s.closed and not s.rider for s in vod.sources.values())
        return other == 0 and quiet and (vod.idle is None or bool(vod.idle()))

    # ---------- the queue ----------
    async def _loop(self):
        while True:
            try:
                await self.tick()
            except Exception as e:
                log.warning("download queue: %s", type(e).__name__)
            await asyncio.sleep(TICK)

    def _sweep(self):
        keep = {tuple(j["key"]) for j in self.jobs.values() if j.get("key") and j["state"] in ("queued", "downloading")}
        self.store.sweep(keep)
        old = time.time() - self.store.days * 86400
        gone = [k for k, j in self.jobs.items()
                if (j["state"] == "ready" and self._entry(j) is None)
                or (j["state"] == "failed" and j["added"] < old)]
        for k in gone:
            del self.jobs[k]
        if gone:
            self.save()

    async def tick(self):
        now = time.monotonic()
        if now - self.swept > 600 or not self.swept:
            self.swept = now
            self._sweep()
        if self.run is not None:
            if self.run.done:
                await self._finish()
            elif now - self.checked > RECHECK:
                self.checked = now
                if not await self.free(self.cur[1].account, running=True):
                    await self.preempt("the slot is needed")
            elif self.vod.idle is not None and not self.vod.idle() and self.vod.limit is not None \
                    and not self.vod.limit(self.cur[1].account):
                await self.preempt("something plays")
            return
        if now < self.after:
            return
        for job in sorted(self.jobs.values(), key=lambda j: j["added"]):
            if job["state"] == "queued" and job.get("next", 0) <= time.time():
                if await self._begin(job):
                    return

    async def _begin(self, job) -> bool:
        vod, mid, gen = self.vod, job["mid"], self.gen
        src = r = None
        try:
            m, rel = await vod._meta(mid)
            if job.get("avoid") and vod.reroute is not None:
                rel = await vod.reroute(mid, set(job["avoid"])) or rel
            e = self.cache.entry(rel, mid) or self.store.complete_for(mid)
            if e is not None and e.complete:
                self._ready(job, e)
                self.save()
                return False
            account = rel.get("account")
            if not await self.free(account) or vod.held(mid, raw=True) is not None or gen != self.gen:
                return False
            if e is not None and e.fetcher is not None:
                return False  # somebody is watching it
            src = vod.Src(vod.dc, mid, m, rel, "dl")
            self.cur = (job, src)
            w = zvod.gap_wait(vod.closed_at, account, time.time(), vod.same)
            if w > 0:
                await asyncio.sleep(w)
            off = 0
            if e is None:  # the size is only known from an answer
                r = await src.open("bytes=0-")
                total = total_of(r, 0) if r is not None and r.status_code in (200, 206) else None
                if gen != self.gen:
                    return False
                if total is None:
                    await src.stop()
                    self.cur = None
                    self._failed(job, account, "the source refused" if r is None or r.status_code >= 400
                                 else "this source cannot be downloaded")
                    return False
                k = key_of(rel, mid)
                e = self.store.open(k[0], k[1], total, src.ext, mid, pinned=True)
            elif not self.store.make_room(e.total, e.total - e.present(), e):
                e = None
            if e is None:
                await src.stop()
                self.cur = None
                job.update(state="failed", error="not enough room on the disk")
                self.save()
                return False
            if gen != self.gen:
                return False
            old = self._entry(job)
            if old is not None and old is not e and not old.refs:
                self.store.drop(old)  # another source: the old part goes
            e.pinned = True
            job.update(state="downloading", key=list(e.key), error="")
            off = off if r is not None else (gap_from(e.iv, 0, e.total) or 0)
            f = Fetcher(self.cache, vod, e, src, mid, bg=True)
            self.run = f
            self.checked = time.monotonic()
            f.start(r, off)
            r = None
            self.save()
            log.info("download started: %s", job["name"])
            return True
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            log.warning("download start failed: %s", type(ex).__name__)
            if src is not None:
                await src.stop()
                self.cur = None
            self._failed(job, None, "could not start")
            return False
        finally:
            if gen != self.gen and src is not None and self.run is None:  # preempted while starting
                await src.stop()

    async def _finish(self):
        f, (job, src) = self.run, self.cur
        self.run = self.cur = None
        self.tear = asyncio.create_task(src.stop())
        await self._torn()
        if src.account is not None:
            self.vod.closed_at[src.account] = time.time()
        if f.reason == "complete" or f.e.complete:
            self._ready(job, f.e)
            log.info("download ready: %s", job["name"])
        elif f.reason == "closed":
            job["state"] = "queued"
        else:
            self._failed(job, src.account, "the source kept failing")
        self.save()

    def _ready(self, job, e):
        e.pinned = True
        e.used = time.time()
        e.save()
        job.update(state="ready", key=list(e.key), error="")

    def _failed(self, job, account, why: str):
        n = job.get("tries", 0) + 1
        job["tries"] = n
        if n >= SWITCH_AT and account is not None and account not in job.get("avoid", []):
            job.setdefault("avoid", []).append(account)
        if n > len(LADDER):
            job.update(state="failed", error=why)
        else:
            job.update(state="queued", next=time.time() + LADDER[n - 1], error=why)
        self.save()

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.preempt("shutdown")
