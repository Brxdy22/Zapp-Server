"""DVR slot guard core (stage S2, dry run): never take a provider slot from a viewer without asking.

A Dispatcharr recording is one TS-proxy client of /proxy/ts/stream/<channel uuid> (ffmpeg, UA
"Dispatcharr-DVR/recording-<id>"), so it shares the upstream of a channel that already plays (free) and needs a new
provider connection otherwise. Dispatcharr picks the first stream of the channel whose account has room by its own
max_streams, which for the main live account is 0 (unlimited) while the provider really allows ~2: Zapp keeps the
real numbers (setting dvrSlots) and predicts.

- predict(): pure verdict {ok, shared, account, used, limit, overlaps, reason, holders} for one window.
- Guard: channel -> accounts (one channel read with streams, cached), usage now (/proxy/ts/status, shared 3 s memo
  with srcinfo.py, + /proxy/vod/stats/ + Zapp's live jobs), and the T-90 s watchdog. S2 only LOGS what it would do
  ("would ask viewers on <channel>: allow/skip") and keeps the last 50 decisions. No writes to Dispatcharr, nothing
  stopped, no toast. Nothing here is on a hot path (guide body, playback poll): the watchdog sleeps >= 30 s while no
  start is near and reads only the recordings list (dvr.py) while nothing is scheduled.

Never copies account names, URLs or credentials: accounts are ids only."""
import asyncio
import collections
import logging
import time

log = logging.getLogger("zapp.dvrslots")

LEAD = 90  # s before a start the watchdog decides
IDLE = 30  # s: longest sleep, and the shortest poll while nothing is due
LIST_EVERY = 60  # s between recordings list reads while something is scheduled
LIST_IDLE = 120  # s between them while nothing is
CHAN_TTL = 600  # s a channel's stream accounts are kept
CHAN_MAX = 500
TIMEOUT = 5
KEEP = 50  # decisions kept in memory
HORIZON = 86400  # s of upcoming starts shown by the route
ACTIVE = ("scheduled", "recording")


def _id(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else None


def real_slots(raw) -> dict:
    """Settings dvrSlots {"5": 2} -> {5: 2} (bad entries dropped, clamped 0..SLOT_MAX, zeros = not set)."""
    from .settings import SLOT_MAX

    out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else ()):
        try:
            a, n = int(k), v
        except (TypeError, ValueError):
            continue
        if a > 0 and type(n) is int and n > 0:
            out[a] = min(SLOT_MAX, n)
    return out


def limit_of(account, real: dict, dlimits: dict):
    """Real slots of an account: the dvrSlots entry, else Dispatcharr's max_streams (>0), else None (no limit
    known: treated as free, logged)."""
    n = real.get(account)
    if n:
        return n
    n = dlimits.get(account)
    return n if isinstance(n, int) and n > 0 else None


def _overlap(a0, a1, b0, b1) -> bool:
    return a0 < b1 and b0 < a1


def predict(ch, start, end, accts, rows, chacct: dict, uuids: dict, live: dict, zapp: set, vod: dict,
            real: dict, dlimits: dict, rec_id=None) -> dict:
    """Verdict for recording channel `ch` over [start, end).

    accts: the channel's stream accounts in Dispatcharr order; rows: dvr.Dvr rows; chacct {ch: [accounts]} and
    uuids {ch: uuid} of the other recordings' channels; live {uuid: account} = channels streaming in Dispatcharr now;
    zapp = uuids of Zapp's live jobs; vod {account: connections}; real = dvrSlots {account: n}; dlimits = Dispatcharr
    max_streams {account: n}. A channel already streaming is shared (no new slot). Other recordings overlapping the
    window on the same account count once per channel, unless that channel already streams (counted in live)."""
    uuid = uuids.get(ch)
    base = {"ok": True, "shared": False, "account": None, "used": 0, "limit": None, "overlaps": [], "holders": [],
            "reason": ""}
    if uuid and (uuid in live or uuid in zapp):
        a = live.get(uuid)
        return {**base, "shared": True, "account": a, "reason": "shared"}
    held: dict = {}  # account -> channel uuids streaming on it now
    for u, a in live.items():
        held.setdefault(a, []).append(u)
    by_uuid = None
    for u in zapp:  # a Zapp job Dispatcharr's (3 s old) status does not list yet: its channel's first account
        if u not in live:
            if by_uuid is None:
                by_uuid = {v: k for k, v in uuids.items()}
            c = by_uuid.get(u)
            a = (chacct.get(c) or [None])[0]
            if a is not None:
                held.setdefault(a, []).append(u)
    ov: dict = {}  # account -> {channel: [recording ids]}
    for r in rows:
        c = r.get("ch")
        if (r.get("id") == rec_id or c == ch or c is None or r.get("status") not in ACTIVE
                or r.get("start") is None or r.get("end") is None or not _overlap(start, end, r["start"], r["end"])):
            continue
        if uuids.get(c) in live:
            continue  # already streaming: its slot is in `held`
        a = (chacct.get(c) or [None])[0]
        if a is not None:
            ov.setdefault(a, {}).setdefault(c, []).append(r["id"])

    def used(a):
        return len(held.get(a, ())) + len(ov.get(a, ())) + int(vod.get(a) or 0)

    if not accts:
        return {**base, "reason": "unknown account"}
    pick = accts[0]
    for a in accts:  # Dispatcharr's own choice: the first account with room by its max_streams (0 = always)
        dl = dlimits.get(a)
        if not dl or used(a) < dl:
            pick = a
            break
    n, lim = used(pick), limit_of(pick, real, dlimits)
    ids = sorted(i for lst in ov.get(pick, {}).values() for i in lst)
    out = {**base, "account": pick, "used": n, "limit": lim, "overlaps": ids, "holders": list(held.get(pick, ()))}
    if lim is None:
        return {**out, "reason": "no limit known"}
    if n < lim:
        return {**out, "reason": "free slot"}
    return {**out, "ok": False, "reason": "account full"}


class Guard:
    def __init__(self, dc, dvr, live=None, sources=None, settings=None, channels=None, srcinfo=None,
                 clock=time.time):
        self.dc = dc
        self.dvr = dvr
        self.live = live
        self.sources = sources
        self.settings = settings
        self.channels = channels
        self.srcinfo = srcinfo
        self.clock = clock
        self.chans: dict = {}  # channel id -> (fetched, [accounts], uuid, name)
        self.vod = (0.0, {})
        self.decisions = collections.deque(maxlen=KEEP)
        self.done: dict = {}  # (recording id, start) -> decided at
        self.listed = float("-inf")  # clock of the guard's last recordings list read
        self.task = None
        self.wake = asyncio.Event()

    # ---------- inputs ----------
    def _s(self) -> dict:
        try:
            return self.settings.get()["settings"] if self.settings is not None else {}
        except Exception:
            return {}

    def on(self) -> bool:
        return self._s().get("dvrGuard", True) is not False

    def real(self) -> dict:
        from .settings import DEFAULTS

        return real_slots(self._s().get("dvrSlots", DEFAULTS["dvrSlots"]))

    def dlimits(self) -> dict:
        lim = getattr(self.sources, "limits", None)
        if self.sources is not None and hasattr(self.sources, "limit"):
            self.sources.limit(None)  # stale table: re-read in the background (never waited for)
        return dict(lim) if isinstance(lim, dict) else {}

    async def chan(self, cid: int):
        """(accounts in stream order, uuid, name) of a channel: one Dispatcharr read with its streams, cached."""
        now = time.monotonic()
        hit = self.chans.get(cid)
        if hit and now - hit[0] < CHAN_TTL:
            return hit[1], hit[2], hit[3]
        known = getattr(self.channels, "by_id", None) or {}
        row = known.get(cid) or {}
        try:
            d = await self.dc.get_json(f"/api/channels/channels/{cid}/", params={"include_streams": "true"},
                                       timeout=TIMEOUT)
        except Exception as e:  # never str(e)
            log.debug("channel %s streams: %s", cid, type(e).__name__)
            if hit:
                return hit[1], hit[2], hit[3]
            return [], row.get("uuid"), row.get("name") or ""
        accts = []
        for s in (d.get("streams") if isinstance(d, dict) else None) or ():
            a = s.get("m3u_account") if isinstance(s, dict) else None
            if isinstance(a, dict):
                a = a.get("id")
            if _id(a) and a not in accts:
                accts.append(a)
        uuid = (d.get("uuid") if isinstance(d, dict) else None) or row.get("uuid")
        name = str((isinstance(d, dict) and d.get("name")) or row.get("name") or "")[:80]
        if len(self.chans) > CHAN_MAX:
            self.chans.clear()
        self.chans[cid] = (now, accts, uuid, name)
        return accts, uuid, name

    async def _status(self):
        if self.srcinfo is not None:
            return await self.srcinfo._status()  # 3 s memo shared with the player's source note
        r = await self.dc.get("/proxy/ts/status", timeout=TIMEOUT)
        return r.json() if r.status_code == 200 else None

    async def _p2a(self) -> dict:
        m = getattr(self.sources, "p2a", None)
        if m == {} and self.sources is not None:
            try:
                await asyncio.wait_for(self.sources.accounts(), TIMEOUT)
            except Exception as e:
                log.debug("accounts read: %s", type(e).__name__)
        return dict(getattr(self.sources, "p2a", None) or {})

    async def _vod(self, p2a) -> dict:
        t, v = self.vod
        if time.monotonic() - t < 3:
            return v
        out: dict = {}
        try:
            vs = await self.dc.get_json("/proxy/vod/stats/", timeout=TIMEOUT)
        except Exception as e:
            log.debug("vod stats: %s", type(e).__name__)
            vs = None
        for v in (vs.get("vod_connections") if isinstance(vs, dict) else None) or ():
            for k in (v.get("connections") if isinstance(v, dict) else None) or ():
                prof = (k.get("m3u_profile") if isinstance(k, dict) else None) or {}
                a = prof.get("account_id") or p2a.get(prof.get("m3u_profile_id"))
                if _id(a):
                    out[a] = out.get(a, 0) + 1
        self.vod = (time.monotonic(), out)
        return out

    async def usage(self) -> dict:
        """{"live": {uuid: account}, "zapp": set of uuids, "vod": {account: n}, "names": {uuid: name}}."""
        p2a = await self._p2a()
        try:
            ts = await self._status()
        except Exception as e:
            log.debug("proxy status: %s", type(e).__name__)
            ts = None
        live, names = {}, {}
        for c in (ts.get("channels") if isinstance(ts, dict) else None) or ():
            if not isinstance(c, dict) or not c.get("channel_id"):
                continue
            u = str(c["channel_id"])
            a = p2a.get(c.get("m3u_profile_id"))
            live[u] = a  # None = account unknown (still a shared channel)
            names[u] = str(c.get("channel_name") or c.get("stream_name") or "")[:80]
        jobs = getattr(self.live, "jobs", None) or {}
        zapp = {u for u, j in list(jobs.items()) if getattr(j, "alive", True)}
        for u in zapp:
            names.setdefault(u, str(getattr(jobs[u], "name", "") or "")[:80])
        return {"live": live, "zapp": zapp, "vod": await self._vod(p2a), "names": names}

    async def check(self, ch: int, start: int, end: int, rec_id=None, rows=None, use=None) -> dict:
        """The verdict for one window (S3's schedule dialog calls this through POST /api/dvr/guard/check)."""
        if rows is None:
            rows = await self.dvr.list()
        accts, uuid, name = await self.chan(ch)
        chacct, uuids = {ch: accts}, {ch: uuid}
        for r in rows:  # only other recordings overlapping this window need their channel's account
            c = r.get("ch")
            if (c and c != ch and c not in chacct and r.get("status") in ACTIVE and r.get("start") is not None
                    and r.get("end") is not None and _overlap(start, end, r["start"], r["end"])):
                chacct[c], uuids[c], _ = await self.chan(c)
        if use is None:
            use = await self.usage()
        v = predict(ch, start, end, accts, rows, chacct, uuids, use["live"], use["zapp"], use["vod"],
                    self.real(), self.dlimits(), rec_id)
        v["channel"] = name
        v["viewers"] = [use["names"].get(u) or u for u in v.pop("holders")]
        if v["reason"] == "no limit known":
            log.info("dvr guard: account %s has no slot limit known (set dvrSlots)", v["account"])
        return v

    # ---------- watchdog ----------
    def _rows(self) -> list:
        return [r for r in (getattr(self.dvr, "rows", None) or []) if r.get("status") == "scheduled"
                and r.get("start") is not None and r.get("end") is not None]

    async def tick(self, now: float | None = None) -> float:
        """One watchdog pass: decide every start due within LEAD s; return seconds to sleep."""
        now = self.clock() if now is None else now
        if not self.on():
            return IDLE
        every = LIST_EVERY if self._rows() else LIST_IDLE
        if now - self.listed >= every:
            self.listed = now
            try:
                await self.dvr.list()
            except Exception as e:
                log.debug("recordings list: %s", type(e).__name__)
        rows = self._rows()
        due = [r for r in rows if r["start"] - LEAD <= now <= r["start"] and (r["id"], r["start"]) not in self.done]
        if due:
            use = await self.usage()
            allrows = getattr(self.dvr, "rows", None) or []
            for r in sorted(due, key=lambda r: r["start"]):
                try:
                    v = await self.check(r["ch"], r["start"], r["end"], r["id"], allrows, use)
                except Exception as e:
                    log.warning("dvr guard check %s: %s", r["id"], type(e).__name__)
                    continue
                self.done[(r["id"], r["start"])] = now
                self._decide(r, v, now)
        for k in [k for k, t in self.done.items() if now - t > HORIZON]:
            del self.done[k]
        nxt = [r["start"] - LEAD for r in rows if r["start"] - LEAD > now and (r["id"], r["start"]) not in self.done]
        wait = min(nxt) - now if nxt else IDLE
        return max(1.0, min(IDLE, wait))

    def _decide(self, r, v, now):
        if v["ok"]:
            act, text = "allow", f"{v['reason']} -> allow"
        else:
            who = ", ".join(v["viewers"]) or "?"
            act = "ask"
            text = f"would ask viewers on {who}: allow/skip (no answer = skip, start moved back)"
        d = {"at": int(now), "id": r["id"], "ch": r["ch"], "channel": v.get("channel") or "", "title": r.get("title"),
             "start": r["start"], "end": r["end"], "account": v["account"], "used": v["used"], "limit": v["limit"],
             "shared": v["shared"], "ok": v["ok"], "overlaps": v["overlaps"], "viewers": v["viewers"],
             "reason": v["reason"], "decision": act, "text": text}
        self.decisions.append(d)
        log.info("dvr guard (dry run): recording %s on %s at %s, account %s %s/%s: %s", r["id"],
                 d["channel"] or r["ch"], time.strftime("%H:%M", time.localtime(r["start"])), v["account"], v["used"],
                 v["limit"] if v["limit"] is not None else "-", text)

    def poke(self):
        """Re-plan now (S3 calls this after a Zapp write)."""
        self.listed = float("-inf")
        self.wake.set()

    async def _loop(self):
        while True:
            try:
                wait = await self.tick()
            except Exception as e:  # never die
                log.warning("dvr guard: %s", type(e).__name__)
                wait = IDLE
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), wait)
            except asyncio.TimeoutError:
                pass

    def start(self):
        self.task = asyncio.create_task(self._loop())

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass

    async def snapshot(self) -> dict:
        """GET /api/dvr/guard: slot map, usage now, upcoming starts, last decisions."""
        real, dl = self.real(), self.dlimits()
        try:
            use = await self.usage()
        except Exception as e:
            log.debug("guard usage: %s", type(e).__name__)
            use = None
        per: dict = {}
        if use:
            for u, a in use["live"].items():
                if a is not None:
                    per[a] = per.get(a, 0) + 1
            for a, n in use["vod"].items():
                per[a] = per.get(a, 0) + n
        accts = sorted(set(real) | set(dl) | set(per))
        now = self.clock()
        up = sorted(({"id": r["id"], "ch": r["ch"], "title": r.get("title"), "start": r["start"], "end": r["end"],
                      "decide_at": r["start"] - LEAD} for r in self._rows() if now < r["start"] <= now + HORIZON),
                    key=lambda x: x["start"])[:50]
        return {"on": self.on(), "lead": LEAD,
                "slots": [{"account": a, "real": real.get(a), "dispatcharr": dl.get(a) or 0,
                           "limit": limit_of(a, real, dl), "used": per.get(a, 0)} for a in accts],
                "usage": None if use is None else {"live": len(use["live"]), "zapp": len(use["zapp"]),
                                                   "vod": sum(use["vod"].values())},
                "upcoming": up, "decisions": list(self.decisions)[::-1]}
