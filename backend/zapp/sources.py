"""Provider picker for movies and series episodes (0.5).

A title can sit at several M3U accounts (one Dispatcharr relation per account). Which one plays:
  1. the source picked for this title on its page or in the player (memory only: until restart or "Auto");
     an episode's pick is kept for its whole series (the next episode stays on that provider),
  2. else the Settings > Providers order (setting `providerOrder`, account ids, first = preferred),
  3. else auto-best: mp4 first (best chance of direct play), ties keep Dispatcharr's order (priority).
A source that fails (probe error, or the player reports an upstream refusal) is skipped for FAIL_TTL
and the next one in the same order plays (auto-best fallback).

Cost: with no order set and nothing picked, Vod's default path is unchanged (no extra request).
Movies reuse the relation list Vod already fetched. Episodes only look at another account's episode
list (/provider-info/?relation_id=...) when that account is preferred or picked, cached INFO_TTL.

Never copies account credentials or URLs: only id, name, extension and quality text leave this module.
"""
import asyncio
import json
import logging
import time
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from .reqbody import capped
from . import vod as zvod
from .vod import REFUSED_KEEP

log = logging.getLogger("zapp.sources")

EXT_RANK = {"mp4": 0, "m4v": 1, "mkv": 2}
ORDER_MAX = 50  # account ids kept in providerOrder
FAIL_TTL = 900  # a failed source is skipped this long for that title
SLOW_HOLD = 300  # account health: still "slow" this long after, though the stream goes on
SLOW_HOPS = 2  # mid-play slow moves per title inside SLOW_TTL (no ping-pong)
SLOW_TTL = 1800  # dev131: a source that was too slow for a title is played last for that title this long
LIST_TTL = 900
ACCT_TTL = 600  # account limits (max_streams) re-read in the background this often (dwatch off / idle)
FED_FRESH = 150  # s a change-watch account read answers the providers list
SRC_TTL = 60  # provider lists: short, so a provider that just got a title shows up soon
MAX_BODY = 256


def ok_order(v) -> bool:
    """Settings validator: a list of distinct positive account ids."""
    return (isinstance(v, list) and len(v) <= ORDER_MAX
            and all(type(x) is int and 0 < x < 1 << 31 for x in v) and len(set(v)) == len(v))


def _quality(r: dict) -> str:
    q = r.get("quality_info") or {}
    return str(q.get("quality") or q.get("resolution") or "")[:24] if isinstance(q, dict) else ""


def norm(r: dict) -> dict | None:
    """Dispatcharr movie relation -> the few fields Zapp uses (no credentials)."""
    a = r.get("m3u_account") or {}
    if not a.get("id"):
        return None
    return {"account": a["id"], "name": str(a.get("name") or f"#{a['id']}")[:80],
            "stream_id": r.get("stream_id"), "ext": (r.get("container_extension") or "").lower(),
            "quality": _quality(r)}


def distinct(lst: list) -> list:
    """One source per account (a provider can carry a title twice, e.g. in two categories): a pick names
    an account, so the menu and the play order need each account once. Keeps the best extension of an
    account at the place of its first entry."""
    best: dict = {}
    for i, s in enumerate(lst):
        a = s["account"]
        if a not in best or EXT_RANK.get(s.get("ext") or "", 9) < EXT_RANK.get(lst[best[a]].get("ext") or "", 9):
            best[a] = i
    first: dict = {}
    for i, s in enumerate(lst):
        first.setdefault(s["account"], i)
    return [lst[best[a]] for a in sorted(best, key=first.get)]


def rank(rels: list, order: list) -> list:
    """Sources in play order: Settings order first (unlisted accounts after), then mp4 > m4v > mkv,
    ties keep the given (Dispatcharr) order. Empty order = auto-best."""
    pos = {a: i for i, a in enumerate(order or ())}
    n = len(pos)
    idx = sorted(range(len(rels)), key=lambda i: (pos.get(rels[i]["account"], n),
                                                    EXT_RANK.get(rels[i].get("ext") or "", 9), i))
    return [rels[i] for i in idx]


class Sources:
    def __init__(self, dc, settings, shows, vod):
        self.dc = dc
        self.settings = settings
        self.shows = shows
        self.vod = vod
        self.pick: dict = {}  # movie key / "s<series id>" -> account id (picked on the title page or in the player)
        self.epsid: dict = {}  # episode key -> series id (pick lookups)
        self.failed: dict = {}  # player key -> {account: failed at}
        self.slowed: dict = {}  # dev131: player key -> {account: too slow at} (memory only, SLOW_TTL)
        self.hops: dict = {}  # player key -> [times of mid-play slow moves]
        self.asw = (0.0, frozenset())  # (asked at, account names AutoSwitch knows are refusing / blocked)
        self.lists: dict = {}  # player key -> (fetched, [sources])
        self.series: dict = {}  # series id -> (fetched, [{account, name, rel}])
        self.eplists: dict = {}  # (series id, account) -> (fetched, {episode id: ext} or None)
        self.ports: dict = {}  # account id -> local m3u-failover port
        vod.slot_port = self.ports.get
        vod.choose = self.choose
        vod.fallback = self.fallback
        vod.picked = self._pick
        vod.same = self.same_provider
        vod.limit = self.limit
        vod.reroute = self.reroute
        vod.slowed = self.slow
        vod.slow_mark = self.mark_slow
        vod.slow_info = self.slow_info
        self.hosts: dict = {}  # account id -> provider server host (from accounts())
        self.limits: dict = {}  # account id -> max streams (0 / missing: no limit known)
        self.p2a: dict = {}  # M3U profile id -> account id (dev96 DVR guard: /proxy/ts/status names profiles)
        self.acct_at = 0.0  # last accounts read (limits)
        self.acct_task = None
        self.provs = None  # providers list of the change watch's last account read
        self.fed_at = 0.0

    # ---------- state ----------
    def order(self) -> list:
        v = self.settings.stored().get("providerOrder")
        return v if ok_order(v) else []

    async def _pkey(self, key):
        """Where a pick is kept: the movie itself, or an episode's series ("s<id>")."""
        if not isinstance(key, str):
            return key
        sid = self.epsid.get(key)
        if sid is None:
            e = await self.shows.episode(int(key[1:]))
            sid = e and e.get("sid")
            if sid is None:
                return key
            if len(self.epsid) > 20000:
                self.epsid.clear()
            self.epsid[key] = sid
        return f"s{sid}"

    async def _pick(self, key):
        return self.pick.get(await self._pkey(key)) if self.pick else None

    def _failed(self, key) -> set:
        f = self.failed.get(key)
        if not f:
            return set()
        now = time.time()
        for a in [a for a, t in f.items() if now - t > FAIL_TTL]:
            del f[a]
        return set(f)

    def _slow(self, key) -> set:
        f = self.slowed.get(key)
        if not f:
            return set()
        now = time.time()
        for a in [a for a, t in f.items() if now - t > SLOW_TTL]:
            del f[a]
        return set(f)

    # ---------- lists ----------
    async def _series_rels(self, sid) -> list:
        hit = self.series.get(sid)
        if hit and time.time() - hit[0] < SRC_TTL:
            return hit[1]
        out = []
        try:
            rels = await self.dc.get_json(f"/api/vod/series/{sid}/providers/")
        except Exception:
            log.info("series %s: provider list failed", sid)
            rels = []
        for r in rels or []:
            a = r.get("m3u_account") or {}
            if a.get("id") and r.get("id") and all(x["account"] != a["id"] for x in out):  # first per account
                out.append({"account": a["id"], "name": str(a.get("name") or f"#{a['id']}")[:80], "rel": r["id"]})
        if len(self.series) > 500:
            self.series.clear()
        self.series[sid] = (time.time(), out)
        return out

    def seed(self, sid, acct, eps):
        """shows.py hands over an account's episode list it just read ({episode id: ext}): no second fetch."""
        if len(self.eplists) > 500:
            self.eplists.clear()
        self.eplists[(sid, acct)] = (time.time(), eps)

    async def _episode_ext(self, sid, acct, rel_id, eid):
        """Extension of episode eid at that account ('' if unknown), or None when that account lacks it."""
        k = (sid, acct)
        hit = self.eplists.get(k)
        if not (hit and time.time() - hit[0] < LIST_TTL):
            eps = None
            try:
                r = await self.dc.get(f"/api/vod/series/{sid}/provider-info/",
                                      params={"relation_id": rel_id, "refresh_interval": 168}, timeout=90)
                if r.status_code == 200:
                    eps = {}
                    for lst in (r.json().get("episodes") or {}).values():
                        for e in lst or []:
                            if e.get("id"):
                                eps[e["id"]] = (e.get("container_extension") or "").lower()
            except Exception:
                log.info("series %s: episode list of another source failed", sid)
            if len(self.eplists) > 500:
                self.eplists.clear()
            hit = self.eplists[k] = (time.time(), eps)
        eps = hit[1]
        return None if eps is None else eps.get(eid)

    async def list(self, key) -> list:
        """Sources of a title in Dispatcharr order: [{account, name, ext, quality, stream_id}]."""
        hit = self.lists.get(key)
        if hit and time.time() - hit[0] < SRC_TTL:
            return hit[1]
        if isinstance(key, str):  # episode
            e = await self.shows.episode(int(key[1:]))
            sid = e and e.get("sid")
            lst = [{"account": s["account"], "name": s["name"], "ext": "", "quality": "", "stream_id": None}
                   for s in (await self._series_rels(sid) if sid else [])]
            if e and e.get("ext"):
                for s in lst:
                    if s["account"] == e.get("account"):
                        s["ext"] = e["ext"]
        else:
            try:
                rels = await self.dc.get_json(f"/api/vod/movies/{key}/providers/")
            except Exception:
                rels = []
            lst = distinct([x for x in map(norm, rels or []) if x])
        self._keep(key, lst)
        return lst

    def _keep(self, key, lst):
        if len(self.lists) > 2000:
            self.lists.clear()
        self.lists[key] = (time.time(), lst)

    # ---------- choice (called by Vod._meta on a cache miss) ----------
    async def choose(self, key, rels, auto: dict, avoid=()) -> dict:
        """rels: the movie's raw Dispatcharr relations (None for an episode); auto: Vod's own choice.
        Returns the relation to play, with "auto" = the account auto-best would use.
        avoid: accounts with no free slot now (skipped like failed ones, not remembered)."""
        auto = {**auto, "auto": auto.get("auto", auto.get("account"))}
        if rels is not None:
            self._keep(key, distinct([x for x in map(norm, rels) if x]))
        order, pick, failed = self.order(), await self._pick(key), self._failed(key) | set(avoid)
        slow = self._slow(key) if self.slowed else set()
        if pick is None and not failed and not slow:
            if not order or order[0] == auto.get("account"):
                return auto  # the default path: nothing to look up
        lst = await self.list(key)
        if len(lst) < 2 and not (failed and lst and lst[0]["account"] in failed):
            return auto
        ranked = rank(lst, order)
        if pick is not None:  # picked first, then the usual order
            ranked = [s for s in ranked if s["account"] == pick] + [s for s in ranked if s["account"] != pick]
        cands = [s for s in ranked if s["account"] not in failed]
        # played last: slow for this title (a hand pick too); refused / held elsewhere (not the hand pick)
        late = slow | (self._bad(lst) - {pick})
        cands = [s for s in cands if s["account"] not in late] + [s for s in cands if s["account"] in late]
        if not cands:  # dev132: every source failed before: a fresh start at the top of the order (never a full
            cands = [s for s in ranked if s["account"] not in avoid]  # one); reroute() never moves to these
        for s in cands:
            if s["account"] == auto.get("account"):
                return auto
            if isinstance(key, str):  # episode: is it at that account at all?
                e = await self.shows.episode(int(key[1:]))
                sid = e and e.get("sid")
                srel = sid and next((x for x in await self._series_rels(sid) if x["account"] == s["account"]), None)
                ext = srel and await self._episode_ext(e["sid"], s["account"], srel["rel"], int(key[1:]))
                if ext is None:
                    continue
                return {**auto, "account": s["account"], "stream_id": None, "ext": ext,
                        "exts": [ext] if ext else []}
            return {**auto, "account": s["account"], "stream_id": s.get("stream_id"), "ext": s.get("ext") or "",
                    "id": None}
        return auto

    # ---------- connection limits (Vod.room) ----------
    def limit(self, account):
        """Max sessions of an account (Dispatcharr max_streams over its active profiles), None = unknown or
        no limit. In memory: a stale table is re-read in the background, never on the play path."""
        if time.time() - self.acct_at > ACCT_TTL and (self.acct_task is None or self.acct_task.done()):
            self.acct_at = time.time()
            try:
                self.acct_task = asyncio.get_running_loop().create_task(self.accounts())
            except RuntimeError:  # no loop (sync caller)
                pass
        return self.limits.get(account) or None

    async def reroute(self, key, avoid) -> dict | None:
        """The relation to play when the current one's account is full: the usual order, skipping `avoid`."""
        m = self.vod.meta.get(key)
        if m is None:
            return None
        new = await self.choose(key, None, m[1], avoid)
        a = new.get("account")  # dev132: never back to a source that failed for this title (no silent loop)
        return None if a in avoid or a in self._failed(key) else new

    async def fallback(self, key, account=None) -> bool:
        """Mark the source that plays key (or `account`) failed and forget the title's stream + choice.
        True if another source is left to try. Every other one known refusing (_bad): nothing changes. A report for a source that no longer plays (the player
        switched away meanwhile) only marks it: the stream and probe of the new source stay."""
        m = self.vod.meta.get(key)
        acct = account if account is not None else (m and m[1].get("account"))
        lst = await self.list(key)
        if acct is None or len(lst) < 2 or getattr(self.vod, "stuck", {}).get(acct, 0) > time.time():
            return False  # a stuck slot is no title failure (Vod.unstick moves it)
        await self._ask_autoswitch()
        others = {s["account"] for s in lst} - self._failed(key) - {acct}
        if others and others <= self._bad(lst) and m is not None and m[1].get("account") == acct:
            log.info("%s: source %s failed, no other source usable: staying", key, acct)
            return False
        self.failed.setdefault(key, {})[acct] = time.time()
        left = [s for s in lst if s["account"] not in self._failed(key)]
        log.info("%s: source %s failed, %d left", key, acct, len(left))
        if m is None or m[1].get("account") == acct:
            await self.vod.forget(key, acct)  # only sessions on that source (another viewer elsewhere plays on)
        return bool(left)

    async def _ask_autoswitch(self):
        """Refresh the accounts AutoSwitch knows are refusing (ASK_TTL cache, failures too). No AutoSwitch,
        slow or odd answer: none (fail-open)."""
        now = time.time()
        if now - self.asw[0] < zvod.ASK_TTL:
            return
        names = frozenset()
        self.asw = (now, self.asw[1])  # concurrent callers use the last answer
        try:
            async with zvod.httpx.AsyncClient(timeout=zvod.ASK_TIMEOUT, trust_env=False) as c:
                got = (await c.get(zvod.AUTOSWITCH_ACCOUNTS_URL)).json()["refused"]
            names = frozenset(str(n)[:80] for n in got)
        except Exception as e:
            log.debug("autoswitch accounts unknown: %r", e)
        self.asw = (now, names)

    def _bad(self, lst=()) -> set:
        """Accounts Zapp knows will not serve now: refused upstream lately, held or paused after a 5xx, or (of
        lst) refusing as far as AutoSwitch knows."""
        now = time.time()
        names = self.asw[1] if now - self.asw[0] < zvod.ASK_TTL else ()
        return ({a for a, hit in getattr(self.vod, "refused", {}).items() if now - hit[1] < REFUSED_KEEP}
                | {k[1] for k, e in getattr(self.vod, "down", {}).items() if e[1] > now}
                | {a for a, until in getattr(self.vod, "pause5", {}).items() if until > now}
                | {a for a, until in getattr(self.vod, "stuck", {}).items() if until > now}
                | {s["account"] for s in lst if s["name"] in names})

    async def _busy_accounts(self, lst) -> set:
        """No free slot: connection limit, or held for a recording about to start."""
        full, hold = getattr(self.vod, "full", None), getattr(self.vod, "_rec_hold", None)
        out = set()
        for s in lst:
            a = s["account"]
            if (full is not None and full(a)) or (hold is not None and await hold(a) is not None):
                out.add(a)
        return out

    async def slow_info(self, key, account):
        """(account name, names of the other accounts that could serve this title now) for Vod's slow report to
        AutoSwitch. Failed or slow for the title, refused, held or full ones are no alternative."""
        lst = await self.list(key)
        name = next((s["name"] for s in lst if s["account"] == account), None)
        await self._ask_autoswitch()
        bad = self._failed(key) | self._slow(key) | self._bad(lst) | await self._busy_accounts(lst)
        return name, list(dict.fromkeys(s["name"] for s in lst
                                        if s["account"] != account and s["account"] not in bad))

    async def fell_back(self, key):
        """Name of the hand-picked source when another one plays instead (the player says so), else None."""
        pick, m = await self._pick(key), self.vod.meta.get(key)
        if pick is None or m is None or m[1].get("account") == pick:
            return None
        return next((s["name"] for s in await self.list(key) if s["account"] == pick), None)

    def mark_slow(self, key, account):
        """1.3.2.5 (Vod._slow_hit, mid-play move off): remember the slow source for this title only: the next
        start (choose) plays it last, a hand pick still first. Nothing that plays changes; expires after SLOW_TTL.
        A dict write, no I/O."""
        if account is None:
            return
        now = time.time()
        if len(self.slowed) > 2000:
            self.slowed = {k: f for k, f in self.slowed.items() if any(now - t <= SLOW_TTL for t in f.values())}
        self.slowed.setdefault(key, {})[account] = now

    async def slow(self, key, account, why="") -> bool:
        """Vod._slow_hit: the source that plays key is too slow, or refused mid-play (a hand pick too). Mark it slow
        for this title (SLOW_TTL), move the title to the next usable source (not failed, slow, refused, held or full),
        and stop the sessions on the slow one; their players re-source at the same spot (Vod.mark_moved -> 409).
        At most SLOW_HOPS moves per title in SLOW_TTL. False: nothing moved."""
        m = self.vod.meta.get(key)
        if account is None or m is None or m[1].get("account") != account:
            return False  # not what plays now (moved meanwhile)
        lst = await self.list(key)
        if len(lst) < 2:
            return False
        await self._ask_autoswitch()
        now = time.time()
        hops = [t for t in self.hops.get(key, ()) if now - t <= SLOW_TTL]
        if len(hops) >= SLOW_HOPS:
            log.info("%s: source %s slow (%s), switch limit reached", key, account, why)
            return False
        if len(self.slowed) > 2000:
            self.slowed = {k: f for k, f in self.slowed.items() if any(now - t <= SLOW_TTL for t in f.values())}
        tried = self._slow(key)
        mark = self.slowed.setdefault(key, {})
        had = mark.get(account)
        mark[account] = now
        avoid = {account} | tried | self._failed(key) | self._bad(lst) | await self._busy_accounts(lst)
        new = await self.reroute(key, avoid)
        b = new.get("account") if new else None
        if b is None or b in avoid:
            if had is None:
                mark.pop(account, None)  # no faster source to go to: not a penalty
            else:
                mark[account] = had
            log.info("%s: source %s slow (%s), no other source free", key, account, why)
            return False
        if self.vod.meta.get(key) is not m:
            return False  # moved meanwhile (a pick, a fallback)
        log.info("%s: source %s slow (%s), switching to %s", key, account, why, b)
        if len(self.hops) > 2000:
            self.hops.clear()
        self.hops[key] = hops + [now]
        self.vod.mark_moved(key, account)
        await self.vod.forget(key, account)
        self.vod.meta[key] = (m[0], new)  # the one checked for a free slot just now
        return True

    async def again(self, key):
        """Player retry loop (vodretry.js, past its quick tries): a new round over every source, so the title's
        failed marks go. With no open session of the title its chosen relation is dropped too (the round starts
        at the top of the order); another viewer's session of it keeps its source and plays on."""
        self.failed.pop(key, None)
        keys = getattr(self.vod, "_keys", None)
        if keys is None or not keys(key):
            await self.vod.forget(key)
        log.info("%s: retry round, every source again", key)

    async def set_pick(self, key, account):
        """Title page / player choice: an account id, or None = back to the Settings order / auto-best.
        An episode's choice counts for its series: the other episodes' cached choices are dropped
        (not one that plays: the player switches that one itself)."""
        pk = await self._pkey(key)
        if account is None:
            self.pick.pop(pk, None)
        else:
            self.pick[pk] = account
        self.failed.pop(key, None)  # a manual choice retries everything
        self.slowed.pop(key, None)
        self.hops.pop(key, None)
        if not self.hosts:  # same-provider slot hold (Vod GAP): one accounts read, never in the way
            try:
                await asyncio.wait_for(self.accounts(), 3)
            except Exception as e:  # slot hold is best effort; the pick is stored either way
                log.debug("accounts read for slot hold failed: %r", e)
        if isinstance(pk, str) and pk != key:
            playing = getattr(self.vod, "sources", {})
            for k in [k for k in self.vod.meta if isinstance(k, str) and k != key]:
                if await self._pkey(k) == pk:
                    self.failed.pop(k, None)
                    if k not in playing:
                        self.vod.meta.pop(k, None)
        await self.vod.forget(key)

    async def state(self, key) -> dict:
        lst = await self.list(key)
        m = self.vod.meta.get(key)
        cur = m[1].get("account") if m else None
        failed = self._failed(key)
        order = rank(lst, self.order())
        exts = {}
        if isinstance(key, str):  # episode: extensions already looked up for other sources (no new request)
            sid, eid = self.epsid.get(key), int(key[1:])
            for s in order:
                hit = sid is not None and self.eplists.get((sid, s["account"]))
                if hit and hit[1]:
                    exts[s["account"]] = hit[1].get(eid) or ""
        return {"sources": [{"account": s["account"], "name": s["name"], "ext": s["ext"] or exts.get(s["account"], ""),
                             "quality": s["quality"], "failed": s["account"] in failed} for s in order],
                "current": cur, "stuck": getattr(self.vod, "stuck", {}).get(cur, 0) > time.time(),
                "pick": await self._pick(key), "actual": self._actual(key, cur)}

    def _actual(self, key, cur):
        """The account Dispatcharr really streams this title from, when it is not the one Zapp asked for."""
        s = getattr(self.vod, "sources", {}).get(key)
        a = getattr(s, "actual", None)
        return a if a is not None and a != cur else None

    def same_provider(self, a, b) -> bool:
        """Two accounts on one provider server (same host): its slot hold after a close counts for both."""
        ha, hb = self.hosts.get(a), self.hosts.get(b)
        return bool(ha) and ha == hb

    async def accounts(self) -> list:
        """Active M3U accounts for Settings > Providers: [{id, name}] (Dispatcharr priority order).
        Answered from the change watch's last account read (dwatch.py) while that is fresh."""
        if self.provs is not None and time.time() - self.fed_at < FED_FRESH:
            return self.provs
        try:
            accts = await asyncio.wait_for(self.dc.get_json("/api/m3u/accounts/"), 15)
        except Exception:
            self.acct_at = time.time() - ACCT_TTL + 30  # limits: try again soon (startup before login)
            return []
        return self.take(accts, fed=False)

    def take(self, accts, fed=True) -> list:
        """Limits, hosts and the providers list from an /api/m3u/accounts/ answer. fed: the change watch's read
        (every minute while Zapp is in use), so limit() needs no own read then."""
        self.acct_at = time.time()
        out = []
        for a in accts if isinstance(accts, list) else ():
            if not isinstance(a, dict):
                continue
            # VOD comes from Xtream Codes accounts only (Dispatcharr imports no VOD from plain M3U)
            if a.get("id") and a.get("server_url"):
                u = urlsplit(str(a["server_url"]))
                self.hosts[a["id"]] = (u.hostname or "").lower()
                try:
                    local = u.port if self.hosts[a["id"]] in ("127.0.0.1", "localhost") else None
                except ValueError:
                    local = None
                if local:
                    self.ports[a["id"]] = local
                else:
                    self.ports.pop(a["id"], None)
            if a.get("id"):
                self.limits[a["id"]] = _slots(a)
                for p in a.get("profiles") or ():
                    if isinstance(p, dict) and p.get("id"):
                        self.p2a[p["id"]] = a["id"]
            if a.get("id") and a.get("is_active", True) and a.get("account_type", "XC") == "XC":
                out.append({"id": a["id"], "name": str(a.get("name") or f"#{a['id']}")[:80],
                            "priority": a.get("priority") or 0})
        out.sort(key=lambda a: -a["priority"])
        provs = [{"id": a["id"], "name": a["name"]} for a in out]
        if fed:
            self.provs, self.fed_at = provs, time.time()
        return provs


def _slots(a: dict) -> int:
    """Connections an account allows: the sum over its active profiles (0 on any = unlimited), else its own
    max_streams. 0 = no limit known (Dispatcharr / the provider still refuse a full one: BUSY fallback)."""
    try:
        profs = [p for p in a.get("profiles") or () if isinstance(p, dict) and p.get("is_active", True)]
        if profs:
            caps = [int(p.get("max_streams") or 0) for p in profs]
            return 0 if 0 in caps else sum(caps)
        return max(0, int(a.get("max_streams") or 0))
    except (TypeError, ValueError):
        return 0


# ---------- routes ----------
def _key(request):
    pp = request.path_params
    return pp["mid"] if "mid" in pp else f"e{pp['eid']}"


async def sources_route(request):
    """GET -> {"sources": [...in play order], "current", "pick"}. POST {"account": id|null} picks a source
    (null = Auto); POST {"failed": id} reports one that would not play (next one is chosen)."""
    src = request.app.state.sources
    key = _key(request)
    if request.method == "POST":
        raw = await capped(request, MAX_BODY)
        if raw is None:
            raise HTTPException(413)
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400)
        try:
            if body.get("again") is True:
                await src.again(key)
                return JSONResponse(await src.state(key), headers={"Cache-Control": "no-store"})
            if "failed" in body:
                a = body["failed"]  # null = the source that plays now
                if a is not None and type(a) is not int:
                    raise HTTPException(400)
                left = await src.fallback(key, a)
                out = await src.state(key)
                return JSONResponse({**out, "left": left}, headers={"Cache-Control": "no-store"})
            a = body.get("account")
            if a is not None and type(a) is not int:
                raise HTTPException(400)
            await src.set_pick(key, a)
        except HTTPException:
            raise
        except Exception:
            log.warning("sources %s failed", key, exc_info=True)
            return JSONResponse({"error": "upstream error"}, status_code=502)
    try:
        out = await src.state(key)
    except Exception:
        log.warning("sources %s failed", key, exc_info=True)
        return JSONResponse({"error": "upstream error"}, status_code=502)
    return JSONResponse(out, headers={"Cache-Control": "no-store"})


async def accounts_route(request):
    return JSONResponse({"providers": await request.app.state.sources.accounts()},
                        headers={"Cache-Control": "no-store"})


def health_rows(provs, vod, now=None) -> list:
    """Settings > account health: [{name, state ok|slow|refused|unknown, error, errorAt, okAt}]. Memory only."""
    now = time.time() if now is None else now
    seen = {}  # account -> last byte of an open session
    for s in getattr(vod, "sources", {}).values():
        a = s.actual if getattr(s, "actual", None) is not None else s.account
        seen[a] = max(seen.get(a, 0), getattr(s, "rx_at", 0) or 0)
    rows = []
    for p in provs:
        h = vod.health.get(p["id"], {})
        ok, at = max(h.get("ok", 0), seen.get(p["id"], 0)), h.get("at", 0)
        if at and now - at < REFUSED_KEEP and (at >= ok or h.get("state") == "slow" and now - at < SLOW_HOLD):
            state = h["state"]
        else:
            state = "ok" if ok else "unknown"
        rows.append({"name": p["name"], "state": state, "error": h.get("error", ""), "errorAt": int(at),
                     "okAt": int(ok)})
    return rows


async def health_route(request):
    from .reports import admin  # late: reports is a route module of its own
    if not admin(request):
        return JSONResponse({"error": "admin only"}, status_code=403)
    src = request.app.state.sources
    return JSONResponse({"accounts": health_rows(await src.accounts(), src.vod), "now": int(time.time())},
                        headers={"Cache-Control": "no-store"})


ROUTES = (("/api/vod/providers", accounts_route, ["GET"]),
          ("/api/vod/health", health_route, ["GET"]),
          ("/api/vod/movies/{mid:int}/sources", sources_route, ["GET", "POST"]),
          ("/api/vod/episodes/{eid:int}/sources", sources_route, ["GET", "POST"]))
