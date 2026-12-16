"""1.1-dev11 scheduled TV app update (Settings tvAppSchedule, admin web only).

Setting tvAppSchedule = {mode: off|daily|weekly, time: "HH:MM" (server local time), days: [0-6] (weekly, 0 = Mon),
via: auto|app|helper, approve: bool}. A small task (lifespan) wakes every TICK s and does only date math until a slot
is due. Each slot runs once: the last handled slot is kept in table meta (KEY), written before the run, so a restart
never repeats it. A slot missed while Zapp was down runs once on start when it passed less than CATCHUP s ago (after a
short boot delay so the ADB helper can send its heartbeat first); older missed slots are skipped. Saving the schedule
marks the newest past slot as handled (a new schedule never fires for a time that already passed).

A run picks every paired TV whose app is older than the stored APK (devices.available), skips TVs with an open
update run or helper job and TVs whose last run failed less than FAIL_COOL s ago, then per TV:
  auto   = TV checked in within RECENT s -> normal app request; else helper connected and its TV list has the TV ->
           helper job (deadline as usual); else a normal app request (the TV picks it up when it opens: "no path").
  app    = always a normal app request.  helper = always a helper job (no helper / offline / unknown TV: skipped).
approve = true marks the new runs approved (the same flag Approve install sets), so a TV waiting in awaiting-approval
installs at once; manual updates keep following tvAppApprove. Nothing here reaches a TV (pull only).
"""
import asyncio
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta

log = logging.getLogger("zapp.tvsched")

KEY = "tvapp.schedule"
MODES = ("off", "daily", "weekly")
VIAS = ("auto", "app", "helper")
DEFAULT = {"mode": "off", "time": "03:00", "days": [], "via": "auto", "approve": True}
FIELDS = frozenset(DEFAULT)
MAX_JSON = 256  # bytes of the stored value
TICK = 45  # s between due checks
BOOT_DELAY = 90  # s before the first check (helper heartbeat first)
CATCHUP = 6 * 3600  # a missed slot younger than this runs once on start
RECENT = 900  # s: a TV seen this recently gets a normal app request (it is on)
FAIL_COOL = 3600  # s: never touch a TV whose last run failed this recently
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)\Z")


def ok(v) -> bool:
    """Strict check of a PUT value: an object with known keys only, every one valid (missing keys = default)."""
    if not isinstance(v, dict) or not set(v) <= FIELDS:
        return False
    try:
        if len(json.dumps(v, separators=(",", ":"))) > MAX_JSON:
            return False
    except (TypeError, ValueError):
        return False
    if "mode" in v and v["mode"] not in MODES:
        return False
    if "time" in v and not (type(v["time"]) is str and _TIME.fullmatch(v["time"])):
        return False
    if "via" in v and v["via"] not in VIAS:
        return False
    if "approve" in v and type(v["approve"]) is not bool:
        return False
    if "days" in v:
        d = v["days"]
        if not isinstance(d, list) or len(d) > 7 or any(type(x) is not int or not 0 <= x <= 6 for x in d):
            return False
        if len(set(d)) != len(d):
            return False
    m = v.get("mode", DEFAULT["mode"])
    if m == "weekly" and not v.get("days"):
        return False  # weekly needs at least one day
    return True


def fix(v) -> dict:
    """Defaults filled, days sorted (weekly) or empty (other modes)."""
    out = {**DEFAULT, **v}
    out["days"] = sorted(out["days"]) if out["mode"] == "weekly" else []
    return out


def norm(v) -> dict:
    """A stored / default value -> a full valid schedule (bad -> DEFAULT)."""
    return fix(v) if ok(v) else dict(DEFAULT, days=[])


def local_tz():
    """Server local time zone: TZ (IANA name) when the zone database has it, else the C library's local zone (None)."""
    name = os.environ.get("TZ", "").lstrip(":")
    if name:
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:
            pass
    return None


def tz_name(tz) -> str:
    if tz is None:
        return os.environ.get("TZ", "").lstrip(":") or time.tzname[0] or "local"
    k = getattr(tz, "key", None)
    return k or tz.tzname(None) or str(tz)


def _ts(day: date, hh: int, mm: int, tz) -> float:
    if tz is None:
        return datetime(day.year, day.month, day.day, hh, mm).timestamp()  # naive = C library local time (DST ok)
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=tz).timestamp()


def _today(now: float, tz) -> date:
    return (datetime.fromtimestamp(now, tz) if tz is not None else datetime.fromtimestamp(now)).date()


def _slots(cfg, now, tz, back: bool):
    if cfg["mode"] not in ("daily", "weekly"):
        return
    hh, mm = (int(x) for x in cfg["time"].split(":"))
    d0 = _today(now, tz)
    for i in range(9):
        d = d0 - timedelta(days=i) if back else d0 + timedelta(days=i)
        if cfg["mode"] == "weekly" and d.weekday() not in cfg["days"]:
            continue
        yield _ts(d, hh, mm, tz)


def last_slot(cfg, now, tz=None):
    """Newest slot at or before now (epoch s), or None (off)."""
    return next((s for s in _slots(cfg, now, tz, True) if s <= now), None)


def next_slot(cfg, now, tz=None):
    """First slot after now (epoch s), or None (off)."""
    return next((s for s in _slots(cfg, now, tz, False) if s > now), None)


def iso(ts, tz=None) -> str:
    dt = datetime.fromtimestamp(ts, tz) if tz is not None else datetime.fromtimestamp(ts).astimezone()
    return dt.isoformat(timespec="minutes")


class Scheduler:
    def __init__(self, conn, devices, settings=None, helper=None, tz=None):
        self.conn, self.devices, self.settings, self.helper = conn, devices, settings, helper
        self.tz = tz
        self.slot = None  # newest handled slot (epoch s)
        self.last = None  # last run summary
        self.cfg = norm(settings.value("tvAppSchedule")) if settings is not None else norm(None)
        self.task = None
        self._load()

    # ---------- storage (meta KEY) ----------
    def _load(self):
        try:
            self.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")  # = db.py
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (KEY,)).fetchone()
            j = json.loads(row[0]) if row and row[0] else {}
            s = j.get("slot")
            self.slot = float(s) if isinstance(s, (int, float)) and not isinstance(s, bool) else None
            self.last = j.get("last") if isinstance(j.get("last"), dict) else None
        except Exception:
            log.warning("schedule state unreadable: ignored", exc_info=True)

    def _save(self):
        blob = json.dumps({"slot": self.slot, "last": self.last}, separators=(",", ":"))
        lock = getattr(self.devices, "_ulock", None)

        def w():
            try:
                if lock is not None:
                    with lock:
                        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (KEY, blob))
                        self.conn.commit()
                else:
                    self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (KEY, blob))
                    self.conn.commit()
            except Exception:
                log.warning("schedule state write failed", exc_info=True)
        w()  # tiny row, once per slot / save: written at once so a restart right after never repeats the slot

    # ---------- settings ----------
    def changed(self, now=None):
        """tvAppSchedule was saved: re-read it; the newest past slot of the new schedule counts as handled."""
        now = now or time.time()
        self.cfg = norm(self.settings.value("tvAppSchedule")) if self.settings is not None else self.cfg
        ls = last_slot(self.cfg, now, self.tz)
        if ls is not None and (self.slot is None or ls > self.slot):
            self.slot = ls
        self._save()

    def view(self, now=None) -> dict:
        now = now or time.time()
        nx = next_slot(self.cfg, now, self.tz)
        return {"schedule": dict(self.cfg),
                "next_run": {"at": iso(nx, self.tz), "ts": nx, "tz": tz_name(self.tz)} if nx is not None else None,
                "last_run": self.last}

    # ---------- due ----------
    def due(self, now=None):
        """The slot to run now (epoch s) or None. A slot older than CATCHUP is marked handled without a run."""
        now = now or time.time()
        ls = last_slot(self.cfg, now, self.tz)
        if ls is None:
            return None
        if self.slot is None:
            self.slot = ls  # first sight of this schedule (no saved state): start from the next slot
            self._save()
            return None
        if ls <= self.slot:
            return None
        if now - ls > CATCHUP:
            log.info("TV app schedule: slot %s missed by more than %d h, skipped", iso(ls, self.tz), CATCHUP // 3600)
            self.slot = ls
            self._save()
            return None
        return ls

    def tick(self, now=None):
        """One check; runs the due slot (once). Returns the run summary or None."""
        now = now or time.time()
        s = self.due(now)
        if s is None:
            return None
        self.slot = s
        self._save()  # before the run: a crash mid-run never repeats the slot
        return self.run(now, "schedule")

    # ---------- the run ----------
    def run(self, now=None, trigger="manual") -> dict:
        now = now or time.time()
        d, hp, cfg = self.devices, self.helper, self.cfg
        via_cfg, approve = cfg["via"], cfg["approve"]
        res = {"at": now, "trigger": trigger, "requested": 0, "via": {"app": 0, "helper": 0, "queued": 0},
               "skipped": {}, "note": None}
        skip = res["skipped"]

        def sk(why):
            skip[why] = skip.get(why, 0) + 1

        stored = d.stored()
        if not stored:
            res["note"] = "no stored app"
        else:
            d.reconcile(now)
            ids = []
            for did, m in list(d.meta.items()):
                if d.available(did, stored) is None:
                    if not m.get("app"):
                        sk("app version unknown")
                    continue  # up to date
                r = d.ustat.get(did)
                if d._active(r) or (hp is not None and hp.open_job(did) is not None):
                    sk("update already running")
                    continue
                if r and r.get("result") == "failed" and now - (r.get("finished") or 0) < FAIL_COOL:
                    sk("failed less than 1 h ago")
                    continue
                way = via_cfg
                hok = (hp is not None and hp.th is not None and hp.connected(now) and hp.tvs_known
                       and did in hp.tvs)
                if way == "auto":
                    if now - (m.get("last_seen") or 0) <= RECENT:
                        way = "app"
                    elif hok:
                        way = "helper"
                    else:
                        way = "queued"
                if way == "helper":
                    if hp is None or hp.th is None:
                        sk("helper not set up")
                        continue
                    if not hp.connected(now):
                        sk("helper offline")
                        continue
                    job, err = hp.start(did, now)
                    if err:
                        sk("helper: " + err[1][:60])
                        continue
                else:
                    if d.request_update(did, now) is not True:
                        sk("could not request")
                        continue
                if approve:
                    d.pre_approve(did, now)
                res["via"][way] += 1
                res["requested"] += 1
                ids.append(did)
            if res["via"]["queued"]:
                skip["no path (waits for the TV to open)"] = res["via"]["queued"]
            if ids:
                d.mark_batch(ids, now)
            if not res["requested"]:
                res["note"] = "nothing to do"
        self.last = res
        self._save()
        log.info("TV app %s update: %d TV(s) asked (app %d, helper %d, queued %d), skipped %s", trigger,
                 res["requested"], res["via"]["app"], res["via"]["helper"], res["via"]["queued"], skip or "none")
        return res

    # ---------- background ----------
    def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self._loop())

    async def _loop(self):
        await asyncio.sleep(BOOT_DELAY)
        while True:
            try:
                self.tick()
            except Exception:
                log.warning("TV app schedule tick failed", exc_info=True)
            await asyncio.sleep(TICK)

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
            self.task = None


# ---------- HTTP ----------
async def run_now(request):
    """Admin web only (/api/tvapp prefix: devices.DENY, auth admin, kids refuse): POST /api/tvapp/schedule/run ->
    the same selection as a scheduled slot, now. Answers {"result": summary, ...view}."""
    from starlette.responses import JSONResponse
    sc = getattr(request.app.state, "tvsched", None)
    if sc is None:
        return JSONResponse({"error": "not ready"}, status_code=503, headers={"Cache-Control": "no-store"})
    res = sc.run(trigger="manual")
    return JSONResponse({"result": res, **sc.view()}, headers={"Cache-Control": "no-store"})


ROUTES = (("/api/tvapp/schedule/run", run_now, ["POST"]),)
