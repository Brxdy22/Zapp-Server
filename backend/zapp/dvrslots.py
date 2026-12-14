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

S3 (dev97) acts (setting dvrGuard on; off = the S2 dry run, log only): at T-90 a conflict with a Zapp viewer on that
account publishes a slot ask (GET /api/dvr/asks) the viewers' players show; allow = Zapp stops that viewer's live
job and the slot is held for the recording; skip or no answer in ASK_TTL s = the start is moved DEFER_STEP s
forward (PATCH, only while still scheduled) and checked again each minute until a slot frees; once less than a
minute would be left the recording is tagged zapp.skipped (status stopped: Dispatcharr's run_recording skips it).
No Zapp viewer on the account (other recordings, outside viewers, VOD) = deferred without asking. A viewer is NEVER
stopped without an explicit allow. Reverse case (blocker): a cold live start on an account a recording fills is
refused with the recording named.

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
ASK_TTL = 60  # s a slot ask waits for an answer (then skip)
DEFER_STEP = 60  # s a start moves per defer
RETRY = 3  # s: dev105 re-try pace while a due start is undecided (check / list / defer failed); never a spin
WARN_EVERY = 60  # s: one warning per recording per minute while it is re-tried (no log spam)
DEFER_LEAD = 15  # s before a deferred start it is checked again
RESERVE = 180  # s after its start a slot freed by "allow" / found free at T-90 stays held for the recording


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


def dup_of(r, rows):
    """dev103: r is a series rule's row (rule flag) and another scheduled / recording row that is NOT a rule row (a
    hand recording: Zapp's or Dispatcharr's UI) covers the same channel and at least half of r's window (the same
    airing; a neighbour show touching it by a few minutes of padding is not) -> that row, else None. Hand rows are
    never skipped; two rule rows are left to Dispatcharr's own dedupe."""
    if not r.get("rule") or r.get("start") is None or r.get("end") is None:
        return None
    span = max(1, r["end"] - r["start"])
    need = max(min(60, span), span / 2)
    for x in rows:
        if (x.get("id") != r["id"] and not x.get("rule") and x.get("ch") == r.get("ch")
                and x.get("status") in ("scheduled", "recording") and x.get("start") is not None
                and x.get("end") is not None and min(x["end"], r["end"]) - max(x["start"], r["start"]) >= need):
            return x
    return None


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
        self.asks: dict = {}  # recording id -> pending slot ask (dev97)
        self.retry_defer: set = set()  # dev105: (id, start) decided "defer" whose move failed: moved again
        self.warned: dict = {}  # dev105: recording id -> last retry warning at
        self.deferring: set = set()  # recording ids deferred (skip / no answer / no Zapp viewer): no new ask
        # dev106: recording id -> (account, held until, title, channel): the slot an allow freed or a T-90 "ok" found
        # free, held until the row shows recording / goes, or start + RESERVE. Live cold starts and new VOD plays
        # on that account check it (blocker / vod_blocker): memory only, no Dispatcharr call while none is held.
        self.reserved: dict = {}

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

    async def check(self, ch, start: int, end: int, rec_id=None, rows=None, use=None, accts=None) -> dict:
        """The verdict for one window (S3's schedule dialog calls this through POST /api/dvr/guard/check).
        dev106: accts given (ch None) = one new stream on those accounts (a VOD play), no channel read."""
        if rows is None:
            rows = await self.dvr.list()
        if accts is None:
            accts, uuid, name = await self.chan(ch)
        else:
            uuid, name = None, ""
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
        hold = v.pop("holders")
        v["viewers"] = [use["names"].get(u) or u for u in hold]
        v["_holders"] = hold  # internal (uuids): routes drop "_" keys
        v["_zapp"] = [u for u in hold if u in use["zapp"]]
        if v["reason"] == "no limit known":
            log.info("dvr guard: account %s has no slot limit known (set dvrSlots)", v["account"])
        return v

    # ---------- watchdog ----------
    def _rows(self) -> list:
        return [r for r in (getattr(self.dvr, "rows", None) or []) if r.get("status") == "scheduled"
                and r.get("start") is not None and r.get("end") is not None]

    def _lead(self, r) -> int:
        return DEFER_LEAD if r["id"] in self.deferring else LEAD

    def _row(self, rid):
        for r in getattr(self.dvr, "rows", None) or ():
            if r.get("id") == rid:
                return r
        return None

    async def tick(self, now: float | None = None) -> float:
        """One watchdog pass: decide every start due within LEAD s (deferred ones DEFER_LEAD s), handle slot asks
        that ran out; return seconds to sleep."""
        now = self.clock() if now is None else now
        on = self.on()
        if not on:
            self.asks.clear()
        every = LIST_EVERY if self._rows() else LIST_IDLE
        retry = False  # dev105: a due start stayed undecided: sleep RETRY s, not IDLE
        if now - self.listed >= every:
            self.listed = now
            try:
                await self.dvr.list()
            except Exception as e:
                log.debug("recordings list: %s", type(e).__name__)
                if any(r["start"] - self._lead(r) <= now + RETRY and now <= r["start"] for r in self._rows()):
                    self.listed = now - every + RETRY  # stale list near a start: read it again soon
                    retry = True
        for rid, a in list(self.asks.items()):  # no answer in time = skip (never allow)
            if now >= a["expires"]:
                del self.asks[rid]
                r = self._row(rid)
                self._note(r or a, "defer", "no answer: start moved back", now)
                if r is not None and r.get("status") == "scheduled":
                    await self._defer(r, now)
        rows = self._rows()
        due = [r for r in rows if ((r["id"], r["start"]) in self.retry_defer or r["start"] - self._lead(r) <= now)
               and now <= r["start"] and (r["id"], r["start"]) not in self.done and r["id"] not in self.asks]
        use = None
        if due:
            try:
                use = await self.usage()
            except Exception as e:
                self._warn(due[0]["id"], "usage", e, now)
                due, retry = [], True
        if due:
            await self._disk_warn(due)
            allrows = getattr(self.dvr, "rows", None) or []
            for r in sorted(due, key=lambda r: r["start"]):
                dup = dup_of(r, allrows)
                if dup is not None:  # dev103: a series rule's copy of a show already recorded by hand
                    self.done[(r["id"], r["start"])] = now
                    await self._skip_dup(r, dup, now, on)
                    continue
                # only recordings that hold a slot by then count: running ones and those starting earlier (same
                # start: lower id). A later one yields, so three at once on a 2-slot account defer only the third.
                key = (r["id"], r["start"])
                if key in self.retry_defer:  # decided already (noted once): only the move is tried again
                    res = await self._defer(r, now)
                    if res == "failed":
                        retry = True
                    else:
                        self.retry_defer.discard(key)
                        self.done[key] = now
                    continue
                prior = [x for x in allrows if x.get("status") == "recording"
                         or (x.get("start") or 0, x.get("id") or 0) < (r["start"], r["id"])]
                try:
                    v = await self.check(r["ch"], r["start"], r["end"], r["id"], prior, use)
                except Exception as e:
                    self._warn(r["id"], "check", e, now)
                    retry = True
                    continue
                self.done[key] = now
                if await self._decide(r, v, now, on) == "failed":
                    del self.done[key]
                    self.retry_defer.add(key)
                    retry = True
        for k in [k for k, t in self.done.items() if now - t > HORIZON]:
            del self.done[k]
        self._holds(now)
        live = {(r["id"], r["start"]) for r in self._rows() if now <= r["start"]}
        self.retry_defer &= live  # start passed (or row gone): stop re-trying
        for k in [k for k, t in self.warned.items() if now - t > HORIZON]:
            del self.warned[k]
        rows = self._rows()
        nxt = [r["start"] - self._lead(r) for r in rows
               if r["start"] - self._lead(r) > now and (r["id"], r["start"]) not in self.done]
        nxt += [a["expires"] for a in self.asks.values()]
        wait = min(nxt) - now if nxt else IDLE
        if retry:
            wait = min(wait, RETRY)
        return max(1.0, min(IDLE, wait))

    def _warn(self, rid, what, e, now):
        """A retry failure: warning at most once per WARN_EVERY s per recording, debug otherwise."""
        if now - self.warned.get(rid, float("-inf")) >= WARN_EVERY:
            self.warned[rid] = now
            log.warning("dvr guard %s %s: %s (retrying every %d s)", what, rid, type(e).__name__, RETRY)
        else:
            log.debug("dvr guard %s %s: %s", what, rid, type(e).__name__)

    async def _disk_warn(self, due):
        """dev104 S8: a log warning per start due when the disk is below dvrWarnFreeGb (cached read, no action:
        Zapp never stops or deletes a recording for space)."""
        fn = getattr(self.dvr, "disk_facts", None)
        if fn is None:
            return
        try:
            f = await fn()
        except Exception:
            return
        if f.get("low"):
            for r in due:
                log.warning("dvr guard: recording %s starts with %s GB free (warning below %s GB, new ones refused "
                            "below %s GB)", r["id"], f["free_gb"], f["warn_gb"], f["min_gb"])

    def _note(self, r, act, text, now, v=None):
        v = v or {}
        d = {"at": int(now), "id": r.get("id") or r.get("rec"), "ch": r.get("ch"), "channel": v.get("channel") or r.get("channel") or "",
             "title": r.get("title"), "start": r.get("start"), "end": r.get("end"), "account": v.get("account", r.get("account")),
             "used": v.get("used"), "limit": v.get("limit"), "shared": v.get("shared", False), "ok": v.get("ok", False),
             "overlaps": v.get("overlaps", []), "viewers": v.get("viewers", []), "reason": v.get("reason", ""),
             "decision": act, "text": text}
        self.decisions.append(d)
        return d

    async def _decide(self, r, v, now, on=True):
        zh = v.get("_zapp") or []
        if v["ok"]:
            act, text = "allow", f"{v['reason']} -> allow"
            self.deferring.discard(r["id"])
            if on:  # dev106: hold the slot until the row shows recording (a cold start before that would take it)
                self.reserved[r["id"]] = (v.get("account"), r["start"] + RESERVE, r.get("title") or "", r["ch"])
        elif not on:  # S2 dry run
            who = ", ".join(v["viewers"]) or "?"
            act = "ask"
            text = f"would ask viewers on {who}: allow/skip (no answer = skip, start moved back)"
        elif r["id"] in self.deferring or not zh:
            act = "defer"
            text = "still no free slot: start moved back" if r["id"] in self.deferring else (
                "no Zapp viewer to ask (" + (", ".join(v["viewers"]) or "other recordings") + "): start moved back")
        else:
            act = "ask"
            by = {}
            for c, (_, _, u, n) in self.chans.items():
                if u:
                    by[u] = (c, n)
            for c, row in (getattr(self.channels, "by_id", None) or {}).items():
                u = row.get("uuid") if isinstance(row, dict) else None
                if u and u not in by:
                    by[u] = (c, str(row.get("name") or "")[:80])
            names = [v["viewers"][v["_holders"].index(u)] if u in v["_holders"] else u for u in zh]
            self.asks[r["id"]] = {"rec": r["id"], "title": r.get("title") or "", "channel": v.get("channel") or "",
                                  "ch": r["ch"], "start": r["start"], "end": r["end"], "account": v["account"],
                                  "victim_channel": ", ".join(names),
                                  "victims": [by[u][0] for u in zh if u in by], "_uuids": list(zh),
                                  "expires": int(now) + ASK_TTL}
            text = f"asking viewers on {', '.join(names)}: allow/skip ({ASK_TTL} s, no answer = skip)"
        d = self._note(r, act, text, now, v)
        log.info("dvr guard%s: recording %s on %s at %s, account %s %s/%s: %s", "" if on else " (dry run)", r["id"],
                 d["channel"] or r["ch"], time.strftime("%H:%M", time.localtime(r["start"])), v["account"], v["used"],
                 v["limit"] if v["limit"] is not None else "-", text)
        if on and act == "defer":
            return await self._defer(r, now)
        return None

    async def _skip_dup(self, r, dup, now, on=True):
        """dev103: the rule's row never records (status stopped + zapp.skipped "duplicate": Dispatcharr's
        run_recording skips stopped rows; the row stays so the rule's next evaluation sees the airing as booked, and
        Zapp's list hides it). The hand recording records as planned. dvrGuard off: logged only."""
        text = f"same show already recorded (recording {dup['id']}): series copy skipped"
        if on:
            try:
                ok = await self.dvr.tag(r["id"], {"status": "stopped"}, only_scheduled=True, skipped="duplicate")
            except Exception as e:
                log.warning("dvr guard duplicate %s: %s", r["id"], type(e).__name__)
                return "failed"
            if ok is False:
                return "recording"
            self.listed = float("-inf")
        else:
            text = "(dry run) " + text
        self._note(r, "duplicate", text, now)
        log.info("dvr guard: recording %s on channel %s: %s", r["id"], r.get("ch"), text)
        return "skipped"

    async def _defer(self, r, now) -> str:
        """Move the start DEFER_STEP s forward (only while scheduled); less than a minute left = skipped."""
        rid = r["id"]
        self.deferring.add(rid)
        new = max(int(r["start"]), int(now)) + DEFER_STEP
        try:
            if r.get("end") is not None and new >= r["end"] - DEFER_STEP:
                ok = await self.dvr.tag(rid, {"status": "stopped"}, only_scheduled=True, skipped=True)
                self.deferring.discard(rid)
                if ok is False:
                    return "recording"
                log.info("dvr guard: recording %s skipped (no free slot before its end)", rid)
                self._note(r, "skipped", "no free slot before the end: skipped", now)
                return "skipped"
            moved = await self.dvr.move_start(rid, new)
        except Exception as e:
            self._warn(rid, "defer", e, now)
            return "failed"
        if not moved:
            self.deferring.discard(rid)
            return "recording"
        log.info("dvr guard: recording %s start moved to %s (no free slot)", rid,
                 time.strftime("%H:%M:%S", time.localtime(new)))
        self.listed = float("-inf")
        return "moved"

    # ---------- slot asks (dev97) ----------
    def asks_list(self, now: float | None = None) -> list:
        now = self.clock() if now is None else now
        return [{k: v for k, v in a.items() if not k.startswith("_") and k not in ("start", "end", "ch")}
                | {"left": max(0, int(a["expires"] - now))} for a in self.asks.values() if a["expires"] > now]

    def ask_tag(self, now: float | None = None) -> int:
        """Newest open ask's expiry (Unix s), 0 = none: rides the status poll so a player away from the guide
        reads GET /api/dvr/asks only when an ask is up (memory, no call)."""
        now = self.clock() if now is None else now
        return max((int(a["expires"]) for a in self.asks.values() if a["expires"] > now), default=0)

    def may_answer(self, rid: int, vid) -> bool:
        """A viewer whose live job is one the ask would stop (vid among that job's viewers). The main profile /
        an admin is let through by the route without this check. No such ask: True (answer() says 404)."""
        a = self.asks.get(rid)
        if a is None:
            return True
        if not vid:
            return False
        jobs = getattr(self.live, "jobs", None) or {}
        return any(vid in (getattr(jobs.get(u), "viewers", None) or ()) for u in a.get("_uuids") or ())

    async def answer(self, rid: int, ans: str, ch=None):
        """A viewer's answer: allow = stop that viewer's live job (the existing live stop path), the slot is held
        for the recording; skip = defer. None = no such ask (answered elsewhere / ran out)."""
        a = self.asks.get(rid)
        now = self.clock()
        if a is None or a["expires"] <= now:
            return None
        del self.asks[rid]
        if ans == "allow":
            uuids = a["_uuids"]
            want = None
            if ch is not None:
                hit = self.chans.get(ch)
                row = (getattr(self.channels, "by_id", None) or {}).get(ch) or {}
                want = (hit[2] if hit else None) or row.get("uuid")
            u = want if want in uuids else (uuids[0] if uuids else None)
            jobs = getattr(self.live, "jobs", None) or {}
            job = jobs.get(u) if u else None
            name = ""
            if job is not None:
                name = str(getattr(job, "name", "") or "")
                drop = getattr(self.live, "_drop", None)
                if drop:
                    drop(job)  # upstream closed first (Remux.stop): the slot frees now
            self.deferring.discard(rid)
            self.reserved[rid] = (a["account"], a["start"] + RESERVE, a["title"], a["ch"])
            self._note(a, "allow", f"viewer allowed: stopped {name or '?'}", now)
            log.info("dvr guard: recording %s: viewer allowed, live %s stopped", rid, name or "?")
            return {"answer": "allow", "stopped": name}
        self.deferring.add(rid)
        self._note(a, "defer", "viewer skipped: start moved back", now)
        r = self._row(rid)
        res = await self._defer(r, now) if r is not None and r.get("status") == "scheduled" else "gone"
        return {"answer": "skip", "defer": res}

    async def blocker(self, ch: int, vid=None, now: float | None = None):
        """Reverse case: a cold live start of `ch` on an account a recording fills (or a slot an allow freed for
        one). {rec, title} or None. Cheap when no recording runs: a scan of the cached list, no calls."""
        rows = getattr(self.dvr, "rows", None) or ()
        recs = [r for r in rows if r.get("status") == "recording" and r.get("ch") and r["ch"] != ch]
        now = self.clock() if now is None else now
        res = {rid: x for rid, x in self._holds(now).items() if x[3] != ch}
        if not recs and not res:
            return None
        if not self.on():
            return None
        use = await self.usage()
        mine = {u for u, j in (getattr(self.live, "jobs", None) or {}).items()
                if vid and set(getattr(j, "viewers", None) or ()) <= {vid}}  # this tile's own job: it leaves on zap
        if mine:
            use = {**use, "zapp": use["zapp"] - mine, "live": {u: a for u, a in use["live"].items() if u not in mine}}
        v = await self.check(ch, int(now), int(now) + 120, rows=list(rows), use=use)
        if v["ok"]:
            return None
        hold = set(v.get("_holders") or ())
        for r in recs:
            _, u, _ = await self.chan(r["ch"])
            if u and u in hold:
                return {"rec": r["id"], "title": r.get("title") or ""}
        for rid, x in res.items():
            if x[0] is not None and x[0] == v["account"]:
                return {"rec": rid, "title": x[2]}
        return None

    def _holds(self, now) -> dict:
        """dev106: held slots still due (prunes in place): a hold goes at start + RESERVE, or once the cached list
        shows its row recording (the running recording counts itself from then on), finished / failed, or gone."""
        if not self.reserved:
            return self.reserved
        rows = getattr(self.dvr, "rows", None)
        by = {r.get("id"): r for r in rows} if isinstance(rows, list) else None
        for rid, x in list(self.reserved.items()):
            r = by.get(rid) if by is not None else None
            if x[1] < now or (by is not None and (r is None or r.get("status") != "scheduled")):
                del self.reserved[rid]
        return self.reserved

    async def vod_blocker(self, account, now: float | None = None):
        """dev106: a new VOD play on `account` while a slot there is held for a recording about to start: {rec,
        title} when that account has no room left for one more stream (the held recording counted), else None.
        No hold on the account = None at once (no call)."""
        now = self.clock() if now is None else now
        hs = [(rid, x) for rid, x in self._holds(now).items() if x[0] is not None and x[0] == account]
        if not hs or not self.on():
            return None
        rows = list(getattr(self.dvr, "rows", None) or ())
        v = await self.check(None, int(now), int(now) + 120, rows=rows, use=await self.usage(), accts=[account])
        if v["ok"]:
            return None
        return {"rec": hs[0][0], "title": hs[0][1][2]}

    async def vod_room(self, account, now: float | None = None) -> bool:
        """dev136 (VOD pre-warm): one more stream on `account` fits, counting other clients' live channels and VOD
        connections (Dispatcharr status, 3 s memo) and overlapping recordings. Guard off or no limit known for
        the account: True with no call."""
        if not self.on() or limit_of(account, self.real(), self.dlimits()) is None:
            return True
        now = self.clock() if now is None else now
        rows = list(getattr(self.dvr, "rows", None) or ())
        v = await self.check(None, int(now), int(now) + 120, rows=rows, use=await self.usage(), accts=[account])
        return bool(v["ok"])

    def forget(self, rid: int):
        """A recording stopped / deleted through Zapp: its ask and held slot go."""
        self.asks.pop(rid, None)
        self.deferring.discard(rid)
        self.reserved.pop(rid, None)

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
