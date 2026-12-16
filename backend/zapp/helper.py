"""1.1-dev9 ADB helper: a pull-based helper container on the LAN (tools/adb-helper) installs the stored TV APK with
`adb install -r` when a TV is reachable and idle. Zapp never reaches into the LAN: the helper polls Zapp.

Token: one helper token (32 random bytes, shown once on create / rotate), stored only as sha256 in table meta
(key TOKEN_KEY with created / last_used / last_seen): no schema change. The middleware (main.py) treats it as a
third principal that may use only PRINCIPAL paths (jobs, apk, job status, hello); anything else = 403. Device tokens
and web sessions get 401/403 on those paths (devices.DENY, auth._ADMIN_ALL, handlers check state["helper"]).
Bad tokens on helper paths are counted per IP: BAD_PER_MIN per minute, then 429.

Jobs (key JOBS_KEY, one small JSON): one per admin "Update via helper". A job stays listed for the helper until the
helper reports a final state; cancel = true tells it to stop (admin cancel, device revoked, deadline passed, or the
run closed some other way, e.g. the TV reported the target version). The matching update run lives in devices.py
(state mapping there, via helper_start / helper_report).
Heartbeat: POST /api/helper/hello every ~30 s with a strict allow-list schema (no host / IP / MAC ever accepted).
1.1-dev12 keepalive: setting helperKeepalive goes to the helper as "config" on the jobs poll (with "busy": device ids
playing through Zapp right now; the helper never probes those). Its per-TV results (last_probe, detail, skip) come
back in the heartbeat and are kept in meta TVS_KEY, so the Settings card survives a Zapp restart.
"""
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
import time
from collections import deque

from starlette.responses import FileResponse, JSONResponse, Response

log = logging.getLogger("zapp.helper")

TOKEN_KEY = "helper.token"
JOBS_KEY = "helper.jobs"
TVS_KEY = "helper.tvs"  # 1.1-dev12: last per-TV heartbeat values
DETAILS = ("ok", "adb refused", "no route/timeout", "unauthorized", "offline")
SKIPS = ("quiet", "playing", "in use", "job")
TV_KEYS = frozenset({"device_id", "reachable", "last_adb_ok", "kind", "last_probe", "detail", "skip"})
STATES = ("queued", "waking", "waiting-for-tv", "installing", "installed", "failed", "cancelled")
FINAL = ("installed", "failed", "cancelled")
DETAIL_MAX = 120
BODY_MAX = 2048
HELLO_MAX = 16384
MAX_TVS = 50
CONNECTED = 60  # s since the last helper request = connected
POLL = 15  # s the helper waits between job polls
BAD_PER_MIN = 10
SAVE_EVERY = 300  # s between last_used / last_seen writes
KEEP_FINAL = 20  # finished jobs kept for the Settings card
CANCEL_KEEP = 86400  # s a cancelled job the helper never acknowledged stays listed
DEADLINE_DEFAULT = 24
_NS = {"Cache-Control": "no-store"}
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_PRINCIPAL = re.compile(r"/api/helper/(?:jobs|apk|hello|jobs/\d{1,12}/status)\Z")
_VER = re.compile(r"[A-Za-z0-9._+\-]{1,32}\Z")
APK_PATH = "/api/helper/apk"


def principal(path: str) -> bool:
    """The only paths the helper token may use."""
    return path.startswith("/api/helper/") and bool(_PRINCIPAL.match(path))


def _h(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _num(v) -> bool:
    return type(v) in (int, float)


class Helper:
    def __init__(self, conn, devices=None, settings=None):
        self.conn = conn
        self.devices = devices
        self.settings = settings
        self.th = None  # sha256 hex of the token
        self.created = self.last_used = self.last_seen = None
        self.version = None
        self.tvs = {}  # device id -> {"reachable", "last_adb_ok", "kind"} (memory only; resent every ~30 s)
        self.tvs_known = False  # the helper sent its TV list at least once
        self.jobs = {}  # id -> job
        self.next_id = 1
        self.bad = {}  # ip -> deque of bad-token times
        self._saved = 0.0
        self._tvs_saved = 0.0
        # one writer at a time on the shared connection: the devices update-state lock when there is one
        self._lock = devices._ulock if devices is not None else threading.Lock()
        self._blob = {}
        self._load()
        if devices is not None:
            devices.helper = self

    # ---------- storage ----------
    def _load(self):
        try:
            self.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")  # = db.py
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (TOKEN_KEY,)).fetchone()
            t = json.loads(row[0]) if row and row[0] else {}
            if isinstance(t.get("hash"), str) and re.fullmatch(r"[0-9a-f]{64}", t["hash"]):
                self.th = t["hash"]
                self.created, self.last_used, self.last_seen = (t.get(k) if _num(t.get(k)) else None
                                                                for k in ("created", "last_used", "last_seen"))
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (TVS_KEY,)).fetchone()
            tv = json.loads(row[0]) if row and row[0] else {}
            known = self.devices.meta if self.devices is not None else None
            for k, x in (tv if isinstance(tv, dict) else {}).items():
                c = _tv_ok(dict(x, device_id=int(k)), time.time()) if isinstance(x, dict) and k.isdigit() else None
                if c is not None and (known is None or int(k) in known):
                    self.tvs[int(k)] = c
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (JOBS_KEY,)).fetchone()
            j = json.loads(row[0]) if row and row[0] else {}
            self.next_id = int(j.get("next") or 1)
            known = self.devices.meta if self.devices is not None else None
            for k, x in (j.get("jobs") or {}).items():
                if isinstance(x, dict) and type(x.get("device_id")) is int and isinstance(x.get("target"), dict):
                    if known is not None and x["device_id"] not in known and not x.get("final"):
                        x["cancel"] = True  # orphan: device revoked while Zapp was down
                    x["id"] = int(k)
                    self.jobs[int(k)] = x
                    self.next_id = max(self.next_id, int(k) + 1)
        except Exception:
            log.warning("helper state unreadable: ignored", exc_info=True)

    def _bg(self, fn, *a):
        from .devices import Devices
        Devices._bg(fn, *a)

    def _save_token(self):
        self._blob[TOKEN_KEY] = json.dumps(None if self.th is None else {
            "hash": self.th, "created": self.created, "last_used": self.last_used, "last_seen": self.last_seen})
        self._bg(self._write, TOKEN_KEY)

    def _save_jobs(self):
        self._prune(time.time())
        self._blob[JOBS_KEY] = json.dumps({"next": self.next_id, "jobs": self.jobs}, separators=(",", ":"))
        self._bg(self._write, JOBS_KEY)

    def _save_tvs(self, now, force):
        """1.1-dev12: keep the last heartbeat values; on a change of reachable / detail / skip at once, else every
        SAVE_EVERY s (last_probe moves every few minutes)."""
        if not force and now - self._tvs_saved < SAVE_EVERY:
            return
        self._tvs_saved = now
        self._blob[TVS_KEY] = json.dumps({str(k): x for k, x in self.tvs.items()}, separators=(",", ":"))
        self._bg(self._write, TVS_KEY)

    def _write(self, key):
        with self._lock:
            blob = self._blob.get(key)
            if blob is None:
                return
            try:
                self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, blob))
                self.conn.commit()
            except Exception:
                log.warning("helper state write failed", exc_info=True)

    # ---------- token ----------
    def create(self, now=None) -> str:
        """New token (create or rotate: the old one stops at once). The secret is returned once, never stored."""
        secret = secrets.token_urlsafe(32)
        self.th = _h(secret)
        self.created = now or time.time()
        self.last_used = None
        self._save_token()
        log.info("helper token created")
        return secret

    def revoke(self) -> bool:
        had = self.th is not None
        self.th = None
        self.created = self.last_used = None
        self._save_token()
        if had:
            log.info("helper token revoked")
        return had

    def is_token(self, tok) -> bool:
        """Constant-time check of a bearer token against the one stored hash."""
        th = self.th
        if th is None or not tok or len(tok) > 128:
            return False
        return hmac.compare_digest(_h(tok), th)

    def used(self, now=None):
        now = now or time.time()
        self.last_used = self.last_seen = now
        if now - self._saved >= SAVE_EVERY:
            self._saved = now
            self._save_token()

    def connected(self, now=None) -> bool:
        return self.th is not None and self.last_seen is not None and (now or time.time()) - self.last_seen < CONNECTED

    # ---------- bad tokens per IP ----------
    def _q(self, ip, now):
        q = self.bad.get(ip)
        if q is None:
            if len(self.bad) > 5000:
                self.bad.clear()
            q = self.bad[ip] = deque()
        while q and q[0] <= now - 60:
            q.popleft()
        return q

    def blocked(self, ip, now=None) -> bool:
        if ip not in self.bad:
            return False
        return len(self._q(ip, now or time.time())) >= BAD_PER_MIN

    def bad_token(self, ip, now=None):
        now = now or time.time()
        self._q(ip, now).append(now)
        log.warning("bad helper token")

    # ---------- heartbeat ----------
    def hello(self, body, now=None) -> bool:
        """Strict schema: {"version": str, "tvs": [{device_id, reachable, last_adb_ok, kind?, last_probe?, detail?,
        skip?}]}; unknown keys = False."""
        if not isinstance(body, dict) or set(body) - {"version", "tvs"}:
            return False
        v, tvs = body.get("version"), body.get("tvs", [])
        if v is not None and not (isinstance(v, str) and _VER.fullmatch(v)):
            return False
        if not isinstance(tvs, list) or len(tvs) > MAX_TVS:
            return False
        now = now or time.time()
        out = {}
        for t in tvs:
            c = _tv_ok(t, now)
            if c is None:
                return False
            out[t["device_id"]] = c
        known = self.devices.meta if self.devices is not None else {}
        new = {k: x for k, x in out.items() if k in known}
        key = ("reachable", "detail", "skip")
        flip = {k: tuple(x.get(f) for f in key) for k, x in new.items()} != {
            k: tuple(x.get(f) for f in key) for k, x in self.tvs.items()}
        changed = new != self.tvs
        self.tvs = new
        self.tvs_known = True
        self.version = v
        self.used(now)
        if changed:
            self._save_tvs(now, flip)
        return True

    def config(self, now=None):
        """1.1-dev12 jobs-poll "config" for the helper, or None when keepalive is off (old helpers ignore it)."""
        s = self.settings
        ka = s.value("helperKeepalive") if s is not None else None
        if not isinstance(ka, dict) or ka.get("enabled") is not True:
            return None
        now = now or time.time()
        busy = self.devices.busy(now) if self.devices is not None else []
        return {"keepalive": {"enabled": True, "interval_min": ka.get("intervalMin", 15), "quiet": ka.get("quiet"),
                              "utc_offset_min": utc_offset_min(now)}, "busy": busy}

    def tv(self, did):
        x = self.tvs.get(did)
        return dict(x) if x is not None else None

    def summary(self, now=None) -> dict:
        now = now or time.time()
        return {"token": self.th is not None, "connected": self.connected(now), "last_seen": self.last_seen,
                "version": self.version}

    # ---------- jobs ----------
    def deadline_hours(self) -> int:
        s = self.settings
        v = s.value("helperDeadlineHours") if s is not None else None
        return v if type(v) is int and 1 <= v <= 72 else DEADLINE_DEFAULT

    def start(self, did, now=None):
        """Admin "Update via helper": (job, None) or (None, (status, error))."""
        d = self.devices
        if d is None or did not in d.meta:
            return None, (404, "no such device")
        if self.th is None:
            return None, (409, "no helper token: create one in Settings > TVs and updates > ADB helper")
        st = d.tvapp
        cur = st.current if st is not None else None
        if cur is None or d.available(did) is None:
            return None, (409, "no newer app")
        if d._active(d.ustat.get(did)):
            return None, (409, "an update is already running for this TV")
        if self.tvs_known and did not in self.tvs:
            return None, (409, "the helper does not know this TV (add it to tvs.json)")
        now = now or time.time()
        jid = self.next_id
        self.next_id += 1
        job = {"id": jid, "device_id": did, "device_name": d.meta[did]["name"],
               "target": {"version": cur["versionName"], "code": cur["versionCode"], "sha256": cur["sha256"],
                          "size": cur["size"]},
               "deadline": now + self.deadline_hours() * 3600, "created": now, "updated": now, "state": "queued",
               "detail": None, "pct": None, "final": None, "cancel": False, "cancelled_at": None}
        self.jobs[jid] = job
        d.helper_start(did, jid, job["deadline"], cur["versionName"], now)
        self._save_jobs()
        log.info("helper job %s queued for device %s (%s)", jid, did, cur["versionName"])
        return job, None

    def cancel_job(self, jid, now=None):
        """Tell the helper to stop this job (it acknowledges with a final report)."""
        j = self.jobs.get(jid)
        if j is None or j.get("final") or j.get("cancel"):
            return
        j["cancel"] = True
        j["cancelled_at"] = now or time.time()
        self._save_jobs()

    def run_closed(self, jid, now=None):
        """devices.py: the run of this job ended (admin cancel, deadline, TV version report)."""
        self.cancel_job(jid, now)

    def device_gone(self, did, now=None):
        for j in list(self.jobs.values()):
            if j["device_id"] == did and not j.get("final"):
                self.cancel_job(j["id"], now)
        self.tvs.pop(did, None)

    def open_job(self, did):
        for j in self.jobs.values():
            if j["device_id"] == did and not j.get("final") and not j.get("cancel"):
                return j
        return None

    def _prune(self, now):
        fin = sorted((j for j in self.jobs.values() if j.get("final")), key=lambda j: -j["updated"])
        for j in fin[KEEP_FINAL:]:
            self.jobs.pop(j["id"], None)
        for j in list(self.jobs.values()):
            if not j.get("final") and j.get("cancel") and now - (j.get("cancelled_at") or j["created"]) > CANCEL_KEEP:
                j["final"] = "cancelled"  # never acknowledged (helper gone): stop listing it

    def listed(self, now=None):
        """Jobs the helper still has to act on or acknowledge."""
        now = now or time.time()
        if self.devices is not None:
            self.devices.reconcile(now)  # deadline / helper-verified rules close runs (and set cancel)
        out = []
        for j in sorted(self.jobs.values(), key=lambda j: j["id"]):
            if j.get("final"):
                continue
            if j.get("cancel") and now - (j.get("cancelled_at") or j["created"]) > CANCEL_KEEP:
                continue
            out.append({"id": j["id"], "device_id": j["device_id"], "device_name": j["device_name"],
                        "target": dict(j["target"]), "deadline": j["deadline"], "state": j["state"],
                        "cancel": bool(j.get("cancel"))})
        return out

    def report(self, jid, state, detail=None, pct=None, now=None) -> int:
        """A helper status report -> HTTP status (204 ok, 404 unknown job, 409 other final state)."""
        j = self.jobs.get(jid)
        if j is None:
            return 404
        if j.get("final"):
            return 204 if j["final"] == state else 409
        now = now or time.time()
        prev = j["state"]
        j.update(state=state, detail=detail, pct=pct, updated=now)
        if state in FINAL:
            j["final"] = state
        d = self.devices
        if d is not None and j["device_id"] in d.meta:
            d.helper_report(j["device_id"], jid, state, detail, now)
        if state != prev or state in FINAL:
            self._save_jobs()
            log.info("helper job %s: %s", jid, state)
        return 204

    def view(self, now=None) -> dict:
        now = now or time.time()
        d = self.devices
        s = self.settings
        ka = s.value("helperKeepalive") if s is not None else None
        names = {i: m["name"] for i, m in d.meta.items()} if d is not None else {}
        return {"now": now,
                "token": {"exists": self.th is not None, "created": self.created, "last_used": self.last_used},
                "helper": {"last_seen": self.last_seen, "connected": self.connected(now), "version": self.version,
                           "tvs": [{"device_id": k, "name": names.get(k), **x} for k, x in sorted(self.tvs.items())]},
                "deadline_hours": self.deadline_hours(),
                "keepalive": ka if isinstance(ka, dict) else {"enabled": False, "intervalMin": 15, "quiet": None},
                "busy": d.busy(now) if d is not None and isinstance(ka, dict) and ka.get("enabled") else [],
                "jobs": [{k: j.get(k) for k in ("id", "device_id", "device_name", "state", "detail", "deadline",
                                                 "created", "final", "cancel")}
                         for j in sorted(self.jobs.values(), key=lambda j: -j["id"])]}


def _tv_ok(t, now):
    """One heartbeat TV entry -> the stored dict, or None when anything is off (unknown key, bad type / value)."""
    if not isinstance(t, dict) or set(t) - TV_KEYS:
        return None
    did, re_, ok, kind = t.get("device_id"), t.get("reachable"), t.get("last_adb_ok"), t.get("kind")
    lp, det, sk = t.get("last_probe"), t.get("detail"), t.get("skip")
    if type(did) is not int or type(re_) is not bool:
        return None
    for ts in (ok, lp):
        if ts is not None and not (_num(ts) and 0 <= ts <= now + 86400):
            return None
    if kind is not None and kind not in ("android", "fire"):
        return None
    if (det is not None and det not in DETAILS) or (sk is not None and sk not in SKIPS):
        return None
    return {"reachable": re_, "last_adb_ok": ok, "kind": kind, "last_probe": lp, "detail": det, "skip": sk}


def utc_offset_min(now) -> int:
    """Server local time offset from UTC in minutes (TZ like the scheduled update, tvsched.local_tz)."""
    from datetime import datetime
    from .tvsched import local_tz
    tz = local_tz()
    off = (datetime.fromtimestamp(now, tz) if tz is not None else datetime.fromtimestamp(now).astimezone()).utcoffset()
    return int(off.total_seconds() // 60) if off is not None else 0


# ---------- HTTP ----------
def _err(msg, status):
    return JSONResponse({"error": msg}, status_code=status, headers=_NS)


def _hp(request):
    return getattr(request.app.state, "helper", None)


def _is_helper(request) -> bool:
    return bool(request.scope.get("state", {}).get("helper"))


def _forbid():
    return _err("helper token needed", 403)


async def _body(request, limit):
    from .reqbody import capped
    raw = await capped(request, limit)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


async def jobs(request):
    """Helper: GET -> 204 (no jobs, keepalive off) | 304 (If-None-Match) | {"jobs": [...], "poll": 15, "config"?}
    + ETag (over the whole body: a changed config or busy list busts it)."""
    hp = _hp(request)
    if hp is None or not _is_helper(request):
        return _forbid()
    js = hp.listed()
    cfg = hp.config()
    if not js and cfg is None:
        return Response(status_code=204, headers=_NS)
    out = {"jobs": js, "poll": POLL}
    if cfg is not None:
        out["config"] = cfg
    body = json.dumps(out, separators=(",", ":")).encode()
    tag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={**_NS, "ETag": tag})
    return Response(body, media_type="application/json", headers={**_NS, "ETag": tag})


async def apk(request):
    """Helper: GET ?job=<id> -> the stored APK (Range, ETag sha256). 404 unknown / closed job, 410 cancelled,
    409 the stored APK changed since the job was created."""
    hp = _hp(request)
    if hp is None or not _is_helper(request):
        return _forbid()
    try:
        jid = int(request.query_params.get("job", ""))
    except ValueError:
        return _err("bad job", 400)
    j = hp.jobs.get(jid)
    if j is None or j.get("final"):
        return _err("no such job", 404)
    if j.get("cancel"):
        return _err("job cancelled", 410)
    st = getattr(hp.devices, "tvapp", None)
    cur = st.current if st is not None else None
    if cur is None or cur["sha256"] != j["target"]["sha256"]:
        return _err("stored APK changed since the job was created", 409)
    from .tvapp import APK_TYPE, apk_name
    return FileResponse(st.path(cur), media_type=APK_TYPE, filename=apk_name(cur["versionName"]),
                        headers={"etag": f'"{cur["sha256"]}"', "cache-control": "no-store"})


async def job_status(request):
    """Helper: POST {state, detail?, pct?} -> 204 / 400 / 404 / 409."""
    hp = _hp(request)
    if hp is None or not _is_helper(request):
        return _forbid()
    b = await _body(request, BODY_MAX)
    if not isinstance(b, dict) or set(b) - {"state", "detail", "pct"} or b.get("state") not in STATES:
        return _err("bad status", 400)
    det, pct = b.get("detail"), b.get("pct")
    if det is not None and not isinstance(det, str):
        return _err("bad detail", 400)
    if pct is not None and (type(pct) is not int):
        return _err("bad pct", 400)
    det = (_CTRL.sub(" ", det)[:DETAIL_MAX].strip() or None) if det else None
    code = hp.report(request.path_params["jid"], b["state"], det, max(0, min(100, pct)) if pct is not None else None)
    if code == 404:
        return _err("no such job", 404)
    if code == 409:
        return _err("job already finished", 409)
    return Response(status_code=204, headers=_NS)


async def hello(request):
    """Helper heartbeat: POST {version, tvs:[{device_id, reachable, last_adb_ok, kind?, last_probe?, detail?, skip?}]}
    -> 204; 400 on any other key."""
    hp = _hp(request)
    if hp is None or not _is_helper(request):
        return _forbid()
    b = await _body(request, HELLO_MAX)
    if not hp.hello(b):
        return _err("bad hello", 400)
    return Response(status_code=204, headers=_NS)


async def admin(request):
    """Admin web: GET /api/helper -> token / helper / jobs view."""
    hp = _hp(request)
    if hp is None:
        return _err("not ready", 503)
    if _is_helper(request):
        return _forbid()
    return JSONResponse(hp.view(), headers=_NS)


async def token(request):
    """Admin web: POST -> {"token" (shown once), "created"}; DELETE -> 204."""
    hp = _hp(request)
    if hp is None:
        return _err("not ready", 503)
    if _is_helper(request):
        return _forbid()
    if request.method == "DELETE":
        hp.revoke()
        return Response(status_code=204, headers=_NS)
    secret = hp.create()
    return JSONResponse({"token": secret, "created": hp.created}, headers=_NS)


def _row(d, did):
    return JSONResponse({"device": next(x for x in d.list() if x["id"] == did)}, headers=_NS)


async def device_helper_update(request):
    """Admin web: POST /api/devices/<id>/helper-update -> queue a helper job for that TV."""
    hp = _hp(request)
    if hp is None:
        return _err("not ready", 503)
    did = request.path_params["did"]
    job, err = hp.start(did)
    if err:
        return _err(err[1], err[0])
    return _row(hp.devices, did)


async def device_helper_cancel(request):
    """Admin web: POST /api/devices/<id>/helper-cancel -> cancel the helper job (and its run)."""
    hp = _hp(request)
    if hp is None:
        return _err("not ready", 503)
    d = hp.devices
    did = request.path_params["did"]
    if did not in d.meta:
        return _err("no such device", 404)
    r = d.ustat.get(did)
    if d._active(r) and r.get("helper"):
        d.cancel_update(did)
        return _row(d, did)
    j = hp.open_job(did)
    if j is None:
        return _err("no helper update to cancel", 409)
    hp.cancel_job(j["id"])
    return _row(d, did)


ROUTES = (("/api/helper", admin, ["GET"]), ("/api/helper/token", token, ["POST", "DELETE"]),
          ("/api/helper/jobs", jobs, ["GET"]), ("/api/helper/apk", apk, ["GET", "HEAD"]),
          ("/api/helper/jobs/{jid:int}/status", job_status, ["POST"]), ("/api/helper/hello", hello, ["POST"]),
          ("/api/devices/{did:int}/helper-update", device_helper_update, ["POST"]),
          ("/api/devices/{did:int}/helper-cancel", device_helper_cancel, ["POST"]))

_TM = b'{"error":"too many requests","wait":60}'
_TOO_MANY = (_TM, [(b"content-type", b"application/json"), (b"cache-control", b"no-store"), (b"retry-after", b"60"),
                   (b"content-length", str(len(_TM)).encode())])


async def too_many(send):
    body, headers = _TOO_MANY
    await send({"type": "http.response.start", "status": 429, "headers": headers})
    await send({"type": "http.response.body", "body": body})
