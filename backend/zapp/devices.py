"""TV device pairing + device tokens (for the Android TV apps, 0.6+). See docs/DEVICE_API.md.

Flow: the TV calls POST /api/device/pair/start (open, rate-limited) and shows the 6-char code plus a QR of
approve_url. Someone signed in to the web app (Dispatcharr login, see auth.py) approves the code with a
device name. The TV polls GET /api/device/pair/poll and receives its token once; then it sends
`Authorization: Bearer <token>` (or `?dt=<token>` on stream/image URLs only, or cookie `zapp_dt` for WebView apps).

Storage: table `devices` holds only sha256(token) (tokens are 32 random bytes, so a plain hash is enough).
All hashes are loaded into a dict, so the per-request check is one sha256 + one dict lookup: no DB hit.
Lookups are keyed by the hash of the secret, so lookup timing tells nothing about the secret itself;
pairing codes (low entropy) are compared with hmac.compare_digest against every pending entry (<= MAX_PENDING).
last_seen is kept in memory and written at most once per SEEN_EVERY seconds per device, off the event loop.
App version (0.6-dev68): the TV app sends `X-Zapp-App: ZappTV/<versionName>` (its WebView user agent ends in
`ZappTV/<versionName>` too). The raw header is compared with the last one seen per device (bytes ==), so the
parse runs only when it changes; a new version is written once, off the loop.

Scope: a device token may browse, play, use favourites, resume/progress, watch later/liked and stats; it
may NOT touch settings, the login (/api/auth/*), approve pairings or manage devices (DENY below) -> 403.
"""
import asyncio
import hashlib
import hmac
import logging
import os
import re
import json
import secrets
import threading
import time
from collections import deque
from urllib.parse import parse_qsl

from starlette.responses import JSONResponse, Response

from . import TV_APP, edge
from .auth import Limiter, _ip, _json, _locked_out, admin_only
from .profiles import DEFAULT
from . import tvmetric  # 1.2.1-dev1 first-frame metric (memory only)

log = logging.getLogger("zapp.devices")

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
CODE_LEN = 6
CODE_TTL = 600  # s
COLLECT_GRACE = 120  # s an approved token waits for the TV's poll, at least
MAX_PENDING = 20
MAX_DEVICES = 50
START_PER_MIN = 10
POLL_PER_MIN = 120
SEEN_EVERY = 300  # s between last_seen writes per device
STALE_DAYS = 30  # dev92: Server tab hides paired devices not seen for this long (Settings > Devices lists them all)
NAME_MAX = 40

# 1.1-dev6 TV app update runs. One run per device: requested (admin asked, TV not heard yet) -> waiting (the TV
# fetched the request: it starts when nothing plays) -> permission (TV 1.1 sends failed "install permission
# needed" and then waits for the user: not final) -> downloading (pct) -> verifying -> awaiting-confirm
# (-> installing, future TV builds) -> installed | failed. installed is also set when the device later reports
# X-Zapp-App >= the target (TV 1.1 is killed by the install and reports only after it restarts).
# 1.1-dev7: TV 1.1.1+ may stop after verifying in awaiting-approval until the run is approved (POST
# /api/devices/<id>/approve, approve-all, Settings tvAppApprove "off", or the TV's own Install now button, seen as
# any later state). Cancel ends the run (result "cancelled") and clears the request. Each new run gets a run id
# (r["run"], +1 per Update / Retry) the TV sees in its offer, so it can tell a fresh request from an old one.
# A failure ends the request (upd cleared): Retry asks again. No report for STALE[state] s = "no response"
# (a flag for the UI, never a failure). State + last HIST_MAX results per device live in table meta (key UPD_KEY,
# one small JSON value, written off the loop on step changes only, never on pct ticks): no schema change.
UPD_KEY = "tvapp.updates"
HIST_MAX = 5
ACTIVE = ("requested", "waiting", "permission", "downloading", "verifying", "awaiting-approval", "awaiting-confirm",
          "installing", "helper-installed")  # 1.1-dev9: helper-installed = the ADB helper installed, TV not heard yet
STALE = {"requested": 600, "waiting": 900, "permission": 1800, "downloading": 300, "verifying": 300,
         "awaiting-approval": 1800, "awaiting-confirm": 1800, "installing": 600, "helper-installed": 600}
# 1.1-dev9 ADB helper runs (helper.py): r["via"] = "helper" while open and r["helper"] = {job, deadline, hstate, verified}.
# Never stale by timer: the deadline rules (reconcile) end them; the UI shows "helper offline" from the heartbeat.
HELPER_VERIFY = 600  # s after the helper's "installed" without a TV check-in -> final installed via helper-verified
HELPER_GRACE = 900  # s past the deadline an "installing" helper run may still report
HELPER_MAP = {"queued": "requested", "waking": "waiting", "waiting-for-tv": "waiting", "installing": "installing",
              "installed": "helper-installed"}
IMPLICIT = ("installing", "awaiting-confirm", "installed")  # 1.1-dev7: the TV went on: approved (TV button or admin)
PERM_DETAIL = "install permission needed"  # TV 1.1 SelfUpdate.kt: reported as failed, the flow goes on after it
BATCH_KEEP = 86400  # s an Update all summary stays visible
SCHEMA = """CREATE TABLE IF NOT EXISTS devices (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
hash TEXT NOT NULL UNIQUE, created REAL NOT NULL, last_seen REAL, profile_id INTEGER NOT NULL DEFAULT 1, app TEXT,
tvcfg TEXT)"""

# 1.1.4-dev1 server-pushed TV config (web Settings > TVs, admins). One all-TVs default (table meta, key TVCFG_KEY, JSON)
# plus a per-TV override (devices.tvcfg, JSON of only the keys that TV changes; DB v12). GET /api/device/me sends the
# merged result as "tv_config" (additive: TV app 1.3 ignores it, its own local settings stay in charge there).
# Values: first entry = built-in default. engine: native (the TV app's Media3 player; any native failure falls back
# to the web player for that title, and the app's 3-failures-in-24 h rule stays) or web (always the web player).
# passthrough / afr: the TV app's native audio passthrough and frame-rate match (applied by a later APK; today the
# app's local choice wins). ok_fullscreen: Phase 2 placeholder (OK on a channel opens full screen).
TVCFG_KEY = "tv.cfg"
TVCFG = {"engine": ("native", "web"), "passthrough": ("auto", "off"), "afr": ("vod", "off", "all"),
         "ok_fullscreen": (True, False)}
TVCFG_BUILTIN = {k: v[0] for k, v in TVCFG.items()}


def cfg_clean(v, strict=True):
    """A TV config object -> dict of its known keys with valid values. strict (writes): None on any unknown key, bad
    value or non-object; else (reads of stored JSON) bad parts are dropped. None / {} -> {}."""
    if v is None:
        return {}
    if not isinstance(v, dict):
        return None if strict else {}
    out = {}
    for k, x in v.items():
        ok = TVCFG.get(k)
        if ok is None or not any(type(x) is type(o) and x == o for o in ok):
            if strict:
                return None
            continue
        out[k] = x
    return out


def _cfg_load(raw):
    try:
        return cfg_clean(json.loads(raw), strict=False) if raw else {}
    except (TypeError, ValueError):
        return {}
_APP = re.compile(rb"ZappTV/(\d{1,4}(?:\.\d{1,4}){0,3}(?:-[A-Za-z0-9.]{1,16})?)")


def app_raw(scope):
    """Raw bytes that carry the TV app version: X-Zapp-App header, else User-Agent, else None."""
    ua = None
    for k, v in scope.get("headers") or ():
        if k == b"x-zapp-app":
            return v
        if k == b"user-agent":
            ua = v
    return ua


def app_of(raw) -> str | None:
    """"0.6.0" from b"ZappTV/0.6.0" (also inside a user agent), else None."""
    m = _APP.search(raw) if raw else None
    return m.group(1).decode() if m else None


def _ver(s):
    """"0.6.0" -> ((0, 6, 0), (1,)); "1.0-rc1" -> ((1, 0), (0, "rc", 1)): a pre-release sorts below its release.
    None if not a version."""
    try:
        base, _, pre = s.strip().partition("-")
        nums = tuple(int(x) for x in base.split("."))
    except (AttributeError, ValueError):
        return None
    if not pre:
        return nums, (1,)
    m = re.fullmatch(r"([A-Za-z.]*?)\.?(\d*)", pre)
    return nums, (0, m.group(1).lower(), int(m.group(2) or 0)) if m else (0, pre.lower(), 0)


def older(app, ref=TV_APP) -> bool:
    """True when the device's app version is lower than the one built with this server (missing: False).
    0.9.6 < 1.0-rc1 < 1.0-rc2 < 1.0 = 1.0.0."""
    a, b = _ver(app), _ver(ref)
    if a is None or b is None:
        return False
    n = max(len(a[0]), len(b[0]))
    return (a[0] + (0,) * (n - len(a[0])), a[1]) < (b[0] + (0,) * (n - len(b[0])), b[1])

# Paths a device token may never use (prefix match). Everything else under /api/ is allowed.
DENY = ("/api/settings", "/api/state/", "/api/auth/", "/api/device/pair/approve", "/api/devices",
        "/api/tvapp",  # 1.1-dev4: TV app store (admin web only)
        "/api/helper")  # 1.1-dev9: ADB helper (its own token; admin web)
# Stream / image URLs: the only ones that also take ?dt=<token> (players cannot always set headers).
MEDIA = ("/api/live/", "/api/logo/", "/api/vod/poster/", "/api/vod/image/", "/api/vod/still/")
MEDIA_VOD = ("/api/vod/movies/", "/api/vod/episodes/", "/api/dvr/")  # dvr: recordings play (dev99)


def is_media(path: str) -> bool:
    return path.startswith(MEDIA) or (path.startswith(MEDIA_VOD) and ("/play" in path or "/hls/" in path))


BUSY_FOR = 120  # s: a device that fetched a stream piece this recently counts as playing (1.1-dev12 helper keepalive)


def streaming(path: str) -> bool:
    """1.1-dev12: a playlist / segment / progress request = the device is playing through Zapp (never logos/posters)."""
    if path.startswith("/api/live/"):
        return path.endswith((".m3u8", ".ts"))
    return (path.startswith("/api/vod/src/") or path == "/api/playback"
            or (path.startswith(MEDIA_VOD) and ("/play" in path or "/hls/" in path)))


def _h(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def norm_code(code) -> str:
    if not isinstance(code, str) or len(code) > 32:
        return ""
    return re.sub(r"[\s-]", "", code).upper()


class Rate:
    """Sliding one-minute window per key."""

    def __init__(self, per_min: int):
        self.n = per_min
        self.hits = {}

    def hit(self, key, now) -> bool:
        q = self.hits.get(key)
        if q is None:
            if len(self.hits) > 5000:
                self.hits.clear()
            q = self.hits[key] = deque()
        while q and q[0] <= now - 60:
            q.popleft()
        if len(q) >= self.n:
            return False
        q.append(now)
        return True


class Devices:
    def __init__(self, conn, profiles=None):
        self.conn = conn
        self.profiles = profiles  # profiles.Profiles: valid() for approve / set_profile
        conn.execute(SCHEMA)
        if "tvcfg" not in {r[1] for r in conn.execute("PRAGMA table_info(devices)")}:
            conn.execute("ALTER TABLE devices ADD COLUMN tvcfg TEXT")  # = db v12 (bare test DBs)
        conn.commit()
        self.by_hash = {}  # sha256 hex -> device id (the hot-path set)
        self.meta = {}  # id -> {"name", "created", "last_seen", "profile"}
        self.saved = {}  # id -> last_seen value in the DB
        self.streamed = {}  # 1.1-dev12: id -> time of its last stream request (memory only; helper keepalive busy list)
        self.raw = {}  # id -> last raw X-Zapp-App / User-Agent bytes (skip the parse while unchanged)
        for i, name, h, created, seen, pid, app, cfg in conn.execute(
                "SELECT id, name, hash, created, last_seen, profile_id, app, tvcfg FROM devices"):
            self.by_hash[h] = i
            self.meta[i] = {"name": name, "created": created, "last_seen": seen, "profile": pid or DEFAULT,
                            "app": app, "tvcfg": _cfg_load(cfg)}
            self.saved[i] = seen or 0
        self.pending = {}  # poll hash -> {"code", "exp", "token", "id"}
        self.start_rate = Rate(START_PER_MIN)
        self.poll_rate = Rate(POLL_PER_MIN)
        self.per_ip = Limiter(5)  # wrong codes on approve
        self.glob = Limiter(20)
        self.tvapp = None  # 1.1-dev4 tvapp.Store (main.py lifespan): newest stored APK
        self.upd = {}  # id -> True: an admin asked this TV to update and that run has not ended yet
        self.ustat = {}  # id -> current / last update run (1.1-dev6: see _new_run); persisted in meta UPD_KEY
        self.uhist = {}  # id -> [finished results, newest first, <= HIST_MAX]
        self.batch = None  # last Update all: {"at", "ids"}
        self.settings = None  # 1.1-dev7 settings.Settings (main.py): tvAppApprove; None = "on"
        self.helper = None  # 1.1-dev9 helper.Helper (sets itself): ADB helper jobs
        self._ublob = None  # newest serialised update state, written off the loop
        self._ulock = threading.Lock()
        self._load_upd()
        self.cfg_default = self._cfg_default()  # 1.1.4-dev1 all-TVs default (partial; built-ins fill the rest)
        self.metric = tvmetric.Metrics()  # 1.2.1-dev1: last first-frame reports per TV (memory only)

    # ---------- tokens (hot path) ----------
    def check(self, token):
        """Device id for a token, or None. One sha256 + one dict lookup."""
        if not token or len(token) > 128:
            return None
        return self.by_hash.get(_h(token))

    def profile_of(self, did) -> int:
        """The profile a device token is tied to (one dict lookup)."""
        m = self.meta.get(did)
        return m["profile"] if m is not None else DEFAULT

    def valid_profile(self, pid) -> bool:
        return self.profiles.valid(pid) if self.profiles is not None else pid == DEFAULT

    def set_profile(self, did, pid) -> dict | None:
        m = self.meta.get(did)
        if m is None:
            return None
        self.conn.execute("UPDATE devices SET profile_id=? WHERE id=?", (pid, did))
        self.conn.commit()
        m["profile"] = pid
        log.info("device %s now on profile %s", did, pid)
        return {"id": did, **m}

    # ---------- 1.1.4-dev1 TV config ----------
    def _cfg_default(self):
        try:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (TVCFG_KEY,)).fetchone()
        except Exception:
            return {}
        return _cfg_load(row[0] if row else None)

    def default_cfg(self) -> dict:
        """The all-TVs default, built-ins filled in."""
        return {**TVCFG_BUILTIN, **self.cfg_default}

    def tv_config(self, did) -> dict:
        """Merged config of one TV: built-in < all-TVs default < this TV's override (three dict merges)."""
        m = self.meta.get(did) or {}
        return {**TVCFG_BUILTIN, **self.cfg_default, **(m.get("tvcfg") or {})}

    def set_default_cfg(self, cfg) -> dict | None:
        """Replace the all-TVs default with a full / partial object (missing keys = built-in). None if invalid."""
        c = cfg_clean(cfg)
        if c is None:
            return None
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                          (TVCFG_KEY, json.dumps(c, separators=(",", ":"))))
        self.conn.commit()
        self.cfg_default = c
        log.info("TV config default now %s", c or "built-in")
        return self.default_cfg()

    def set_cfg(self, did, cfg) -> dict | None | bool:
        """Replace one TV's override (None / {} = follow the default). False: no such device, None: invalid."""
        m = self.meta.get(did)
        if m is None:
            return False
        c = cfg_clean(cfg)
        if c is None:
            return None
        self.conn.execute("UPDATE devices SET tvcfg=? WHERE id=?",
                          (json.dumps(c, separators=(",", ":")) if c else None, did))
        self.conn.commit()
        m["tvcfg"] = c
        log.info("device %s TV config override %s", did, c or "none")
        return c

    def moved(self, old, new):
        """Profile `old` was deleted (its DB rows already moved): move the in-memory devices too."""
        for m in self.meta.values():
            if m["profile"] == old:
                m["profile"] = new

    def seen(self, did, now=None, raw=None):
        """Note a request from device did; persist last_seen at most every SEEN_EVERY s (off the loop).
        raw: app_raw() of the request; a changed app version is stored at once (off the loop)."""
        now = now or time.time()
        m = self.meta.get(did)
        if m is None:
            return
        if raw is not None and raw != self.raw.get(did):
            self.raw[did] = raw
            app = app_of(raw)
            if app is not None:
                if app != m.get("app"):
                    m["app"] = app
                    self._bg(self._write_app, did, app)
                self._version_seen(did, app, now)  # dev8: also an unchanged version (re-report after an adb install)
        m["last_seen"] = now
        if now - self.saved.get(did, 0) < SEEN_EVERY:
            return
        self.saved[did] = now
        self._bg(self._write_seen, did, now)

    def stream_seen(self, did, now=None):
        """1.1-dev12: device did fetched a stream piece (one dict write per request)."""
        if did in self.meta:
            self.streamed[did] = now or time.time()

    def busy(self, now=None) -> list:
        """1.1-dev12: device ids that played through Zapp in the last BUSY_FOR s (the helper never probes them)."""
        now = now or time.time()
        for k in [k for k, t in self.streamed.items() if now - t >= BUSY_FOR or k not in self.meta]:
            self.streamed.pop(k, None)
        return sorted(self.streamed)

    @staticmethod
    def _bg(fn, *a):
        try:
            asyncio.get_running_loop().run_in_executor(None, fn, *a)
        except RuntimeError:
            fn(*a)

    def _write_app(self, did, app):
        try:
            self.conn.execute("UPDATE devices SET app=? WHERE id=?", (app, did))
            self.conn.commit()
            log.info("device %s runs TV app %s", did, app)
        except Exception:
            log.warning("app version write failed", exc_info=True)

    def _write_seen(self, did, now):
        try:
            self.conn.execute("UPDATE devices SET last_seen=? WHERE id=?", (now, did))
            self.conn.commit()
        except Exception:
            log.warning("last_seen write failed", exc_info=True)

    # ---------- pairing ----------
    def _prune(self, now):
        for ph, e in list(self.pending.items()):
            if e["exp"] < now:
                del self.pending[ph]
                if e["id"] is not None:  # approved but never collected: the token is lost, drop the device
                    self.revoke(e["id"])

    def outstanding(self, now) -> int:
        self._prune(now)
        return len(self.pending)

    def start(self, now=None):
        """New pairing request -> (code, poll_id), or None if MAX_PENDING are outstanding."""
        now = now or time.time()
        if self.outstanding(now) >= MAX_PENDING:
            return None
        used = {e["code"] for e in self.pending.values()}
        while True:
            code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
            if code not in used:
                break
        poll_id = secrets.token_urlsafe(32)
        self.pending[_h(poll_id)] = {"code": code, "exp": now + CODE_TTL, "token": None, "id": None}
        return code, poll_id

    def poll(self, poll_id, now=None):
        """-> ("pending", None) | ("approved", token) once | ("expired", None)."""
        now = now or time.time()
        if not isinstance(poll_id, str) or len(poll_id) > 128:
            return "expired", None
        self._prune(now)
        ph = _h(poll_id)
        e = self.pending.get(ph)
        if e is None:
            return "expired", None
        if e["token"] is None:
            return "pending", None
        del self.pending[ph]  # single delivery: the token now exists only on the TV
        return "approved", e["token"]

    def approve(self, code, name, now=None, profile=DEFAULT):
        """Approve a pending code -> device dict, or None if no pending, unapproved code matches."""
        now = now or time.time()
        self._prune(now)
        code = norm_code(code)
        hit = None
        for e in self.pending.values():  # constant-time compare against every pending code
            if hmac.compare_digest(code.encode(), e["code"].encode()) and e["token"] is None:
                hit = e
        if hit is None or len(code) != CODE_LEN:
            return None
        token = secrets.token_urlsafe(32)
        h = _h(token)
        cur = self.conn.execute("INSERT INTO devices (name, hash, created, last_seen, profile_id) "
                                "VALUES (?, ?, ?, NULL, ?)", (name, h, now, profile))
        self.conn.commit()
        did = cur.lastrowid
        self.meta[did] = {"name": name, "created": now, "last_seen": None, "profile": profile, "app": None, "tvcfg": {}}
        self.saved[did] = 0
        self.by_hash[h] = did
        hit.update(token=token, id=did, code="", exp=max(hit["exp"], now + COLLECT_GRACE))  # code single-use
        log.info("device %s paired (%s, profile %s)", did, name, profile)
        return {"id": did, "name": name, "created": now, "profile": profile}

    # ---------- management ----------
    def stored(self):
        """versionName of the newest stored TV APK (tvapp.py), or None."""
        return self.tvapp.version() if self.tvapp is not None else None

    def available(self, did, stored=None):
        """The stored APK version when it is newer than this device's app, else None."""
        v = stored if stored is not None else self.stored()
        m = self.meta.get(did)
        return v if v and m is not None and older(m.get("app"), v) else None

    def list(self, now=None):
        """Newest first; app = TV app version (None until it reports one), old = older than TV_APP or the stored
        APK. 1.1-dev4: available (newer stored version or None), requested, status (update run, see view_run).
        1.1-dev6: hist (last results, newest first). 1.2.1-dev1: ff = first-frame p50 / p90 (tvmetric.summary)."""
        v = self.stored()
        now = now or time.time()
        self.reconcile(now)
        out = []
        for i, m in sorted(self.meta.items(), key=lambda kv: -kv[1]["created"]):
            av = self.available(i, v)
            out.append({"id": i, **m, "old": older(m.get("app")) or av is not None, "available": av,
                        "requested": bool(self.upd.get(i)), "status": self.view_run(i, now),
                        "hist": self.uhist.get(i, []), "helper_tv": self.helper_tv(i),
                        "ff": self.metric.summary(i)})
        return out

    # ---------- 1.1-dev6 update runs ----------
    def _new_run(self, did, now, target, requested_at=None):
        m = self.meta.get(did) or {}
        old = self.ustat.get(did) or {}
        n = old.get("run") if type(old.get("run")) is int else 0
        r = {"state": "requested", "detail": None, "pct": None, "target": target, "from": m.get("app"),
             "requested_at": requested_at, "started": None, "at": now, "heard": now, "finished": None,
             "result": None, "via": None, "last": None, "run": n + 1, "approved": False}
        self.ustat[did] = r
        return r

    @staticmethod
    def _active(r) -> bool:
        """dev8: a final state (installed / failed / cancelled, or anything unknown) is never active, even when a
        saved run lacks its finished time."""
        return bool(r) and r.get("finished") is None and r.get("state") in ACTIVE

    def reconcile(self, now=None) -> int:
        """1.1-dev8: close what the stored versions already answer, without any call to a TV (the server cannot reach
        TVs). A requested / waiting run whose device's last reported app is >= its target ends as installed (an adb
        install kills the app, so the TV may not report again until it is opened); a leftover request flag with no
        active run and nothing newer stored is dropped. Cheap: MAX_DEVICES dict checks. Returns runs closed."""
        now = now or time.time()
        n, dirty = 0, False
        v = None
        for did, r in list(self.ustat.items()):
            m = self.meta.get(did)
            if m is None:
                continue
            if self._active(r) and r.get("helper") and self._helper_due(did, r, m, now):
                n += 1
                continue
            if self._active(r) and r["state"] in ("requested", "waiting"):
                tgt = r.get("target") or (v := v or self.stored())
                if tgt and m.get("app") and not older(m["app"], tgt):
                    r["last"] = r["state"]
                    self._finish(did, r, "installed", now, None, "version")
                    n += 1
        for did in [k for k, x in self.upd.items() if x]:
            if did not in self.meta or (not self._active(self.ustat.get(did)) and self.available(did) is None):
                self.upd.pop(did, None)
                dirty = True
        if dirty and not n:
            self._persist()
        return n

    def view_run(self, did, now=None):
        """The run as the admin UI sees it (copy) with stale = no report for STALE[state] s, or None."""
        r = self.ustat.get(did)
        if r is None:
            return None
        now = now or time.time()
        out = dict(r)
        out["stale"] = self._active(r) and now - (r.get("heard") or r.get("at") or now) > STALE.get(r["state"], 600)
        if r.get("helper"):
            out["stale"] = False  # 1.1-dev9: deadline based; offline comes from the helper heartbeat
            out["helper"] = {**r["helper"], "offline": not (self.helper is not None and self.helper.connected(now))}
        return out

    def request_update(self, did, now=None):
        """Admin asks one TV to update: True, False (unknown device), None (nothing newer stored for it).
        Starts a new run (Retry after a failure is the same call); an active run for the same target is kept."""
        if did not in self.meta:
            return False
        av = self.available(did)
        if av is None:
            return None
        now = now or time.time()
        r = self.ustat.get(did)
        if self._active(r) and r.get("helper"):
            return ""  # 1.1-dev9: the ADB helper is on it (cancel that first); falsy for update_all / tvfetch
        self.upd[did] = True
        v = self.view_run(did, now)
        if not (self._active(r) and r.get("target") == av) or v["stale"]:
            self._new_run(did, now, av, requested_at=now)  # dev7: a silent (stale) run is asked afresh too
        elif r.get("requested_at") is None:
            r["requested_at"] = now  # the TV had started on its own: now it is asked too
        self._persist()
        return True

    def update_all(self, now=None) -> int:
        now = now or time.time()
        ids = [did for did in list(self.meta) if self.request_update(did, now) is True]
        self.mark_batch(ids, now)
        return len(ids)

    def mark_batch(self, ids, now=None):
        """Remember an Update all (also tvfetch's update mode) for the 'Updating n of m TVs' line."""
        if ids:
            self.batch = {"at": now or time.time(), "ids": list(ids)}
            self._persist()

    def batch_view(self, now=None):
        """{at, total, active, installed, failed, stale} of the last Update all (BATCH_KEEP s), or None."""
        b, now = self.batch, now or time.time()
        if not b or now - b["at"] > BATCH_KEEP:
            return None
        out = {"at": b["at"], "total": 0, "active": 0, "installed": 0, "failed": 0, "cancelled": 0, "stale": 0}
        for did in b["ids"]:
            r = self.view_run(did, now)
            if r is None or did not in self.meta:
                continue
            out["total"] += 1
            res = r.get("result") or r.get("state")
            if not self._active(r):  # dev8: any final state counts as done, never as "updating"
                out[res if res in ("installed", "failed") else "cancelled"] += 1
            elif r["stale"]:
                out["stale"] += 1
            else:
                out["active"] += 1
        return out if out["total"] else None

    def acked(self, did, req=True, now=None):
        """The TV fetched its offer (GET app-update or /me): heard (dev7: also the 5 s awaiting-approval poll);
        with requested = true it knows it was asked: it waits for idle."""
        r = self.ustat.get(did)
        if not self._active(r):
            return
        now = now or time.time()
        if self.reconcile(now) and not self._active(self.ustat.get(did)):
            return  # dev8: its stored version already met the target
        r["heard"] = now
        if req and r["state"] == "requested":
            r["state"], r["at"] = "waiting", now
            self._persist()

    # ---------- 1.1-dev7 approval ----------
    def approval_on(self) -> bool:
        """Settings tvAppApprove: True ("on", the default) = a TV that sends awaiting-approval waits for Approve."""
        s = self.settings
        return s is None or s.value("tvAppApprove") != "off"

    def run_id(self, did) -> int:
        r = self.ustat.get(did)
        return r.get("run") if r and type(r.get("run")) is int else 0

    def approved(self, did) -> bool:
        """The offer's approved flag: the current run was approved (admin or implicitly) or approval is off."""
        r = self.ustat.get(did)
        return bool(self._active(r) and r.get("approved")) or not self.approval_on()

    def approve_update(self, did, now=None):
        """Admin Approve install: True, False (unknown device), None (no run waiting for approval)."""
        if did not in self.meta:
            return False
        r = self.ustat.get(did)
        if not self._active(r) or r["state"] != "awaiting-approval":
            return None
        if not r.get("approved"):
            r["approved"] = True
            r["approved_at"] = now or time.time()
            self._persist()
        return True

    def pre_approve(self, did, now=None) -> bool:
        """1.1-dev11 scheduled update with approve = true: the run just started counts as approved (same flag as
        Approve install), so the TV installs as soon as it gets there. Only an open run; True when marked."""
        r = self.ustat.get(did)
        if did not in self.meta or not self._active(r):
            return False
        if not r.get("approved"):
            r["approved"] = True
            r["approved_at"] = now or time.time()
            r["approved_by"] = "schedule"
            self._persist()
        return True

    def approve_all(self, now=None) -> int:
        return sum(1 for did in list(self.meta) if self.approve_update(did, now))

    def cancel_update(self, did, now=None):
        """Admin Cancel: ends the run (result "cancelled") and clears requested + approved. True, False (unknown
        device), None (nothing to cancel). The TV sees requested = false on its next /me and drops its download."""
        if did not in self.meta:
            return False
        r = self.ustat.get(did)
        if not self._active(r):
            if self.upd.pop(did, None):
                self._persist()
                return True
            return None
        r["last"] = r["state"]
        r["approved"] = False
        self._finish(did, r, "cancelled", now or time.time(), None, "admin")
        return True

    def set_status(self, did, state, detail=None, pct=None, now=None):
        """A report from the TV (POST /api/device/app-update/status)."""
        if did not in self.meta:
            return
        now = now or time.time()
        r = self.ustat.get(did)
        if state == "failed" and detail == PERM_DETAIL:
            state = "permission"  # TV 1.1: not final, it goes on once the user allows installs
        if not self._active(r):
            if (r and r.get("result") == "cancelled" and state not in IMPLICIT
                    and now - (r["finished"] or 0) < 120):
                return  # dev7: a report that crossed the admin's Cancel (the TV drops it on its next /me)
            if state == "installed" and r and r.get("result") == "installed" and now - (r["finished"] or 0) < 86400:
                r["detail"] = r["detail"] or detail
                return  # already finished from the version report: the late 'installed' is a duplicate
            r = self._new_run(did, now, self.stored())  # started on the TV itself (its own Update button)
        prev = r["state"]
        r["heard"] = r["at"] = now
        r["started"] = r["started"] or now
        if state in IMPLICIT and not r.get("approved"):
            r["approved"] = True  # dev7: the TV went on (its own Install now, TV 1.1, or approval off)
        if state in ("installed", "failed"):
            r["last"] = prev  # the step it ended in (UI: where it failed)
            self._finish(did, r, state, now, detail, "report")
            return
        r["state"] = state
        r["detail"] = detail
        if state == "downloading":
            r["pct"] = pct if pct is not None else (r["pct"] if prev == "downloading" else None)
        else:
            r["pct"] = None
        if state != prev:
            self._persist()  # step changes only: pct ticks stay in memory

    def _finish(self, did, r, result, now, detail=None, via=None):
        r.update(state=result, result=result, finished=now, at=now, heard=now, via=via,
                 pct=100 if result == "installed" else None)
        if detail is not None or result == "failed":
            r["detail"] = detail
        if result == "installed" and r.get("target") is None:
            r["target"] = (self.meta.get(did) or {}).get("app")
        self.upd.pop(did, None)
        hj = r.get("helper")
        if hj and self.helper is not None:
            self.helper.run_closed(hj.get("job"), now)  # 1.1-dev9: the helper stops (no-op after its own final)
        h = self.uhist.setdefault(did, [])
        h.insert(0, {"result": result, "target": r.get("target"), "from": r.get("from"), "detail": r.get("detail"),
                     "requested_at": r.get("requested_at"), "finished": now, "via": via, "last": r.get("last")})
        del h[HIST_MAX:]
        self._persist()

    def _version_seen(self, did, app, now):
        """The device reports a new app version: an active run whose target it reached is installed."""
        r = self.ustat.get(did)
        if self._active(r):
            tgt = r.get("target") or self.stored()
            if tgt and not older(app, tgt):
                r["last"] = r["state"]
                self._finish(did, r, "installed", now, r.get("detail") if r["state"] != "permission" else None,
                             "version")
                return
        if self.upd.get(did) and self.available(did) is None:
            self.upd.pop(did, None)  # now on the stored version (or newer): request done
            self._persist()

    # ---------- 1.1-dev9 ADB helper runs ----------
    def helper_tv(self, did):
        return self.helper.tv(did) if self.helper is not None else None

    def helper_summary(self, now=None):
        if self.helper is None:
            return {"token": False, "connected": False, "last_seen": None, "version": None}
        return self.helper.summary(now)

    def helper_start(self, did, jid, deadline, target, now=None):
        """A helper job was queued (helper.py checked: device known, newer APK, no active run). No request flag:
        the TV itself is not asked (its offer keeps requested = false)."""
        now = now or time.time()
        r = self._new_run(did, now, target, requested_at=now)
        r.update(via="helper", detail="queued for helper",
                 helper={"job": jid, "deadline": deadline, "hstate": "queued", "verified": False})
        self.upd.pop(did, None)
        self._persist()
        return r

    def helper_report(self, did, jid, state, detail=None, now=None):
        """A helper status for job jid, mapped onto the run (helper.HELPER states)."""
        r = self.ustat.get(did)
        h = (r or {}).get("helper")
        if not self._active(r) or not h or h.get("job") != jid:
            return
        now = now or time.time()
        prev = r["state"]
        h["hstate"] = state
        r["heard"] = now
        if state in ("failed", "cancelled"):
            r["last"] = prev
            self._finish(did, r, state, now, (detail or "helper failed") if state == "failed" else detail, "helper")
            return
        new = HELPER_MAP.get(state)
        if new is None:
            return
        if new != "requested":
            r["started"] = r["started"] or now
        if new == "requested":
            r["detail"] = "queued for helper"
        elif new == "waiting":
            r["detail"] = detail or "waiting-for-tv"
        else:
            r["detail"] = detail
        r["pct"] = None
        if new != prev:
            r["state"], r["at"] = new, now
            if new == "helper-installed":
                h["installed_at"] = now
                m = self.meta.get(did) or {}
                if m.get("app") and not older(m["app"], r.get("target")):
                    r["last"] = new
                    self._finish(did, r, "installed", now, None, "version")  # the TV already checked in
                    return
            self._persist()

    def _helper_due(self, did, r, m, now) -> bool:
        """reconcile() for an open helper run: True when it closed it."""
        h, st = r["helper"], r["state"]
        if st == "helper-installed":
            if m.get("app") and not older(m["app"], r.get("target")):
                r["last"] = st
                self._finish(did, r, "installed", now, None, "version")
                return True
            if now - (h.get("installed_at") or r.get("at") or now) > HELPER_VERIFY:
                h["verified"] = True
                r["last"] = st
                self._finish(did, r, "installed", now, "installed by helper, TV has not checked in",
                             "helper-verified")
                return True
            return False
        dl = h.get("deadline") or 0
        if st == "installing":
            if now > dl + HELPER_GRACE:
                r["last"] = st
                self._finish(did, r, "failed", now, "no result from the helper", "helper")
                return True
            return False
        if now > dl:
            r["last"] = st
            self._finish(did, r, "failed", now, "TV never came online", "helper")
            return True
        return False

    def _load_upd(self):
        try:
            self.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")  # = db.py
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (UPD_KEY,)).fetchone()
            j = json.loads(row[0]) if row and row[0] else {}
            for k, r in (j.get("runs") or {}).items():
                if int(k) in self.meta and isinstance(r, dict) and r.get("state"):
                    self.ustat[int(k)] = r
            for k, h in (j.get("hist") or {}).items():
                if int(k) in self.meta and isinstance(h, list):
                    self.uhist[int(k)] = [x for x in h if isinstance(x, dict)][:HIST_MAX]
            for k in j.get("upd") or ():
                if int(k) in self.meta and self._active(self.ustat.get(int(k))):
                    self.upd[int(k)] = True
            b = j.get("batch")
            if isinstance(b, dict) and isinstance(b.get("ids"), list):
                ids = [int(x) for x in b["ids"] if int(x) in self.meta]  # dev8: drop revoked / re-paired ids
                self.batch = {"at": float(b.get("at") or 0), "ids": ids} if ids else None
        except Exception:
            log.warning("update state unreadable: ignored", exc_info=True)

    def _persist(self):
        """Serialise now (small, on the loop), write the newest copy off the loop."""
        self._ublob = json.dumps({"runs": self.ustat, "hist": self.uhist, "upd": [k for k, v in self.upd.items() if v],
                                  "batch": self.batch}, separators=(",", ":"))
        self._bg(self._write_upd)

    def _write_upd(self):
        with self._ulock:
            blob = self._ublob
            if blob is None:
                return
            try:
                self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (UPD_KEY, blob))
                self.conn.commit()
            except Exception:
                log.warning("update state write failed", exc_info=True)

    def updates(self, now=None) -> dict:
        """GET /api/devices/updates: just the update progress (fast poll while a run is active)."""
        now = now or time.time()
        self.reconcile(now)
        v = self.stored()
        devs, active, stale = [], 0, 0
        for i, m in self.meta.items():
            st = self.view_run(i, now)
            if st is not None and self._active(st):
                if st["stale"]:
                    stale += 1
                else:
                    active += 1
            devs.append({"id": i, "app": m.get("app"), "last_seen": m.get("last_seen"), "available": self.available(i, v),
                         "requested": bool(self.upd.get(i)), "status": st, "hist": self.uhist.get(i, []),
                         "helper_tv": self.helper_tv(i)})
        return {"now": now, "stored": v, "active": active, "stale": stale, "batch": self.batch_view(now),
                "approve": "on" if self.approval_on() else "off", "helper": self.helper_summary(now), "devices": devs}

    def apps(self, now=None):
        """Server tab: [{name, app, old}] per device, newest first (small: MAX_DEVICES). dev92: devices not seen for
        STALE_DAYS (last request, or pairing time if none) are left out and counted instead: (apps, stale count).
        Nothing is revoked: Settings > Devices still lists them, with Revoke."""
        cut = (now or time.time()) - STALE_DAYS * 86400
        out, stale = [], 0
        for d in self.list():
            if (d.get("last_seen") or d.get("created") or 0) < cut:
                stale += 1
            else:
                out.append({"name": d["name"], "app": d["app"], "old": d["old"]})
        return out, stale

    def revoke(self, did) -> bool:
        if did not in self.meta:
            return False
        self.conn.execute("DELETE FROM devices WHERE id=?", (did,))
        self.conn.commit()
        for h in [h for h, i in self.by_hash.items() if i == did]:
            del self.by_hash[h]
        self.meta.pop(did, None)
        self.saved.pop(did, None)
        self.raw.pop(did, None)
        self.upd.pop(did, None)
        self.metric.drop(did)  # 1.2.1-dev1
        if self.helper is not None:
            self.helper.device_gone(did)  # 1.1-dev9: no orphan helper job
        had = [self.ustat.pop(did, None), self.uhist.pop(did, None)]
        if self.batch and did in self.batch["ids"]:  # dev8: no orphan id in the Update all line
            self.batch["ids"] = [x for x in self.batch["ids"] if x != did]
            if not self.batch["ids"]:
                self.batch = None
            had.append(True)
        if any(x is not None for x in had):
            self._persist()
        log.info("device %s revoked", did)
        return True

    def revoke_all(self) -> int:
        n = len(self.meta)
        self.conn.execute("DELETE FROM devices")
        self.conn.commit()
        self.by_hash.clear()
        self.meta.clear()
        self.saved.clear()
        self.raw.clear()
        self.upd.clear()
        self.ustat.clear()
        self.uhist.clear()
        self.metric = tvmetric.Metrics()  # 1.2.1-dev1
        self.batch = None
        self._persist()
        for e in self.pending.values():  # approved-but-uncollected tokens die too
            e["token"] = None
            e["exp"] = 0
            e["id"] = None
        log.info("all %d devices revoked", n)
        return n


# ---------- middleware helpers ----------
COOKIE = "zapp_dt"  # WebView apps: the token as a cookie (img/video requests cannot carry a header)


def token_src(scope, path):
    """(token, from_cookie). Bearer header first, else ?dt= on media URLs, else cookie zapp_dt on any /api/ path.
    token None = none sent."""
    ck = None
    for k, v in scope.get("headers") or ():
        if k == b"authorization":
            s = v.decode("latin-1")
            return (s[7:].strip() if s[:7].lower() == "bearer " else ""), False
        if k == b"cookie" and ck is None:
            ck = v
    qs = scope.get("query_string") or b""
    if b"dt=" in qs and is_media(path):
        for k, v in parse_qsl(qs.decode("latin-1")):
            if k == "dt":
                return v, False
    if ck is not None and b"zapp_dt=" in ck:
        for part in ck.decode("latin-1").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return (v or None), True
    return None, False


def token_of(scope, path):
    """Device token sent with the request (header, ?dt= on media URLs, cookie zapp_dt). None = none sent."""
    return token_src(scope, path)[0]


_CLEAR = (b"set-cookie", b"zapp_dt=; Max-Age=0; Path=/")


def clearing_send(send):
    """Wrap send: drop a bad zapp_dt cookie on the response (unknown / revoked token, web path goes on)."""
    async def s(msg):
        if msg["type"] == "http.response.start":
            msg = {**msg, "headers": [*msg.get("headers", ()), _CLEAR]}
        await send(msg)
    return s


_STATUS = (b'{"enabled":false,"ok":true,"user":null,"remember":false,"device":true}',
           [(b"content-type", b"application/json"), (b"cache-control", b"no-store"), (b"content-length", b"70")])


async def device_status(send):
    """GET /api/auth/status for a device token: no login page, the token is the login."""
    body, headers = _STATUS
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    await send({"type": "http.response.body", "body": body})


# 1.1.4-dev1: the two Data buttons every signed-in web user has (auth._OPEN_ACTIONS: they only touch the caller's own
# active profile = the TV's profile) work for a TV too; a kid profile is still refused (kids.DENY).
DEVICE_OPEN = ("/api/settings/action/clear-continue", "/api/settings/action/clear-history")


def denied(path, method="GET") -> bool:
    """A device token may not use this path: DENY prefixes, and (1.1.4-dev1) every admin-only write of the web login
    rule (auth.admin_only: sync mode / Sync now, profile edits, ...), so a TV never has more than a non-admin user."""
    if path in DEVICE_OPEN:
        return method != "POST"
    return path.startswith(DENY) or admin_only(path, method)


_BAD = (b'{"error":"bad device token"}', [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                                         (b"www-authenticate", b'Bearer error="invalid_token"'),
                                         (b"content-length", b"28")])
_SCOPE = (b'{"error":"not allowed for devices"}', [(b"content-type", b"application/json"),
                                                  (b"cache-control", b"no-store"), (b"content-length", b"35")])


async def reject(send, scope_err=False):
    body, headers = _SCOPE if scope_err else _BAD
    await send({"type": "http.response.start", "status": 403 if scope_err else 401, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def tag_playlist(body: bytes, dt: str) -> bytes:
    """Carry ?dt= into every URI line of an HLS playlist (players drop the query on relative segment URLs)."""
    out = []
    for ln in body.decode().split("\n"):
        if ln and not ln.startswith("#"):
            ln += ("&" if "?" in ln else "?") + "dt=" + dt
        out.append(ln)
    return "\n".join(out).encode()


def dt_of(request):
    """The ?dt= of a request that the middleware accepted (it 401s bad ones), else None."""
    dt = request.query_params.get("dt")
    return dt if dt and request.scope.get("state", {}).get("device") is not None else None


# ---------- HTTP ----------
_NS = {"Cache-Control": "no-store"}
_HOST = re.compile(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:.]+\](:\d{1,5})?$")


def base_url(request) -> str:
    """Public base for approve_url: ZAPP_PUBLIC_URL env, else X-Forwarded-Proto/-Host (trusted proxy only),
    else the Host header + scheme."""
    env = os.environ.get("ZAPP_PUBLIC_URL", "").strip().rstrip("/")
    if env:
        return env
    h = request.headers
    fwd = edge.proxied(request)
    proto = ((fwd and h.get("x-forwarded-proto")) or request.url.scheme or "http").split(",")[0].strip().lower()
    host = ((fwd and h.get("x-forwarded-host")) or h.get("host") or "").split(",")[0].strip()
    if proto not in ("http", "https"):
        proto = "http"
    if not _HOST.match(host):
        host = f"{request.url.hostname or 'localhost'}:{request.url.port or 80}"
    return f"{proto}://{host}"


def _err(msg, status):
    return JSONResponse({"error": msg}, status_code=status, headers=_NS)


async def pair_start(request):
    """POST -> {code, poll_id, approve_url, expires_in, interval}. Open; 10/min per IP; 20 outstanding max."""
    d = request.app.state.devices
    now = time.time()
    if not d.start_rate.hit(_ip(request), now):
        return JSONResponse({"error": "too many requests", "wait": 60}, status_code=429,
                            headers={**_NS, "Retry-After": "60"})
    r = d.start(now)
    if r is None:
        return JSONResponse({"error": "too many pending pairings", "wait": 60}, status_code=429,
                            headers={**_NS, "Retry-After": "60"})
    code, poll_id = r
    return JSONResponse({"code": code, "poll_id": poll_id, "approve_url": f"{base_url(request)}/#/pair?code={code}",
                         "expires_in": CODE_TTL, "interval": 3}, headers=_NS)


async def pair_poll(request):
    """GET ?poll_id= -> {"status": "pending"} | {"status": "approved", "token"} (once) | {"status": "expired"}."""
    d = request.app.state.devices
    if not d.poll_rate.hit(_ip(request), time.time()):
        return JSONResponse({"error": "too many requests", "wait": 10}, status_code=429,
                            headers={**_NS, "Retry-After": "10"})
    st, tok = d.poll(request.query_params.get("poll_id"))
    body = {"status": st}
    if tok:
        body["token"] = tok
    return JSONResponse(body, headers=_NS)


async def pair_approve(request):
    """POST {code, name} -> {"device": {...}}. Needs a login session (middleware + here);
    never a device token (middleware 403). Wrong codes back off like wrong logins."""
    a = request.app.state.auth
    if a.enabled and not a.check(request.headers.get("cookie", "")):
        return _err("locked", 401)
    d = request.app.state.devices
    ip = _ip(request)
    now = time.time()
    wait = max(d.per_ip.wait(ip, now), d.glob.wait("*", now))
    if wait:
        return _locked_out(wait)
    body = await _json(request)
    if body is None:
        return _err("bad body", 400)
    name = body.get("name")
    name = " ".join(name.split())[:NAME_MAX] if isinstance(name, str) else ""
    if not name:
        name = "TV"
    profile = body.get("profile", DEFAULT)
    if type(profile) is not int or not d.valid_profile(profile):
        return _err("unknown profile", 400)
    if len(d.meta) >= MAX_DEVICES:
        return _err(f"device limit ({MAX_DEVICES}) reached: revoke one first", 409)
    dev = d.approve(body.get("code"), name, now, profile)
    if dev is None:
        d.per_ip.fail(ip, now)
        d.glob.fail("*", now)
        log.warning("wrong pairing code from %s", ip)
        wait = max(d.per_ip.wait(ip, now), d.glob.wait("*", now))
        return _locked_out(wait) if wait else _err("unknown or expired code", 404)
    d.per_ip.ok(ip)
    return JSONResponse({"device": dev}, headers=_NS)


async def devices_list(request):
    """GET -> {"devices": [...]}; DELETE -> revoke all."""
    d = request.app.state.devices
    if request.method == "DELETE":
        return JSONResponse({"revoked": d.revoke_all()}, headers=_NS)
    now = time.time()
    return JSONResponse({"devices": d.list(now), "tv_app": TV_APP, "stored": d.stored(), "batch": d.batch_view(now),
                         "tv_config": _cfg_view(d),  # 1.1.4-dev1
                         "approve": "on" if d.approval_on() else "off", "helper": d.helper_summary(now), "now": now,
                         **_sched(request, now)}, headers=_NS)


def _sched(request, now):
    """1.1-dev11: {"schedule": {mode, next_run}} for the Settings > TVs and updates status line (additive)."""
    sc = getattr(request.app.state, "tvsched", None)
    if sc is None:
        return {}
    v = sc.view(now)
    return {"schedule": {"mode": v["schedule"]["mode"], "next_run": v["next_run"]}}


async def device_update(request):
    """POST /api/devices/<id>/update: ask that TV to update to the stored APK (it pulls when idle)."""
    d = request.app.state.devices
    did = request.path_params["did"]
    r = d.request_update(did)
    if r is False:
        return _err("no such device", 404)
    if r == "":
        return _err("the ADB helper is updating this TV: cancel that first", 409)
    if r is None:
        return _err("no newer app", 409)
    return JSONResponse({"device": next(x for x in d.list() if x["id"] == did)}, headers=_NS)


def _one(d, did):
    return JSONResponse({"device": next(x for x in d.list() if x["id"] == did)}, headers=_NS)


async def device_approve(request):
    """POST /api/devices/<id>/approve (1.1-dev7, admin web only): the TV waiting in awaiting-approval may install."""
    d = request.app.state.devices
    did = request.path_params["did"]
    r = d.approve_update(did)
    if r is False:
        return _err("no such device", 404)
    if r is None:
        return _err("not waiting for approval", 409)
    return _one(d, did)


async def device_cancel(request):
    """POST /api/devices/<id>/cancel (1.1-dev7, admin web only): end the update run, clear requested + approved."""
    d = request.app.state.devices
    did = request.path_params["did"]
    r = d.cancel_update(did)
    if r is False:
        return _err("no such device", 404)
    if r is None:
        return _err("no update to cancel", 409)
    return _one(d, did)


async def devices_approve_all(request):
    """POST /api/devices/approve-all (1.1-dev7): approve every TV waiting in awaiting-approval."""
    return JSONResponse({"approved": request.app.state.devices.approve_all()}, headers=_NS)


async def devices_updates(request):
    """GET /api/devices/updates (1.1-dev6, admin web only like all /api/devices): update progress only, for the
    2 s poll Settings > Devices runs while a TV update is under way."""
    return JSONResponse(request.app.state.devices.updates(), headers=_NS)


async def devices_update_all(request):
    """POST /api/devices/update-all: ask every TV older than the stored APK to update."""
    return JSONResponse({"requested": request.app.state.devices.update_all()}, headers=_NS)


async def device_one(request):
    """DELETE /api/devices/<id>: revoke one. PUT {"profile": id}: tie it to another profile. 1.1.4-dev1: PUT
    {"config": {...} | null}: this TV's config override (null / {} = follow the all-TVs default); both may come."""
    d = request.app.state.devices
    did = request.path_params["did"]
    if request.method == "PUT":
        body = await _json(request, 2048)
        if not isinstance(body, dict) or not ("profile" in body or "config" in body):
            return _err("profile or config needed", 400)
        if did not in d.meta:
            return _err("no such device", 404)
        pid = body.get("profile")
        if "profile" in body and (type(pid) is not int or not d.valid_profile(pid)):
            return _err("unknown profile", 400)
        if "config" in body and cfg_clean(body["config"]) is None:
            return _err("bad config", 400)
        if "config" in body:
            d.set_cfg(did, body["config"])
        dev = d.set_profile(did, pid) if "profile" in body else {"id": did, **d.meta[did]}
        return JSONResponse({"device": dev, "tv_config": d.tv_config(did)}, headers=_NS)
    if not d.revoke(did):
        return _err("no such device", 404)
    return Response(status_code=204)


async def devices_config(request):
    """GET / PUT /api/devices/config (1.1.4-dev1, admin web only like all /api/devices): the all-TVs default TV config.
    PUT a full or partial object (missing keys = built-in). -> {"default", "builtin", "fields"}."""
    d = request.app.state.devices
    if request.method == "PUT":
        if d.set_default_cfg(await _json(request, 2048)) is None:
            return _err("bad config", 400)
    return JSONResponse(_cfg_view(d), headers=_NS)


def _cfg_view(d):
    return {"default": d.default_cfg(), "builtin": TVCFG_BUILTIN, "fields": {k: list(v) for k, v in TVCFG.items()}}


async def device_me(request):
    """Device token only. GET -> {id, name, created}; DELETE -> unpair this device (its own token only)."""
    did = request.scope.get("state", {}).get("device")
    d = request.app.state.devices
    if did is None or did not in d.meta:
        return _err("device token needed", 401)
    if request.method == "DELETE":
        d.revoke(did)
        return Response(status_code=204)
    m = d.meta[did]
    pr = d.profiles.rows.get(m["profile"]) if d.profiles is not None else None
    out = {"id": did, "name": m["name"], "created": m["created"], "profile": m["profile"],
           "profile_name": pr["name"] if pr else None, "tv_config": d.tv_config(did)}  # 1.1.4-dev1 (additive)
    from .tvapp import offer  # 1.1-dev4: newer TV app stored -> app_update (additive)
    o = offer(d, did, app_raw(request.scope))
    if o is not None:
        out["app_update"] = {k: o[k] for k in ("version", "code", "sha256", "size", "requested", "approved", "run")}
    return JSONResponse(out, headers=_NS)


ROUTES = (("/api/device/pair/start", pair_start, ["POST"]), ("/api/device/pair/poll", pair_poll, ["GET"]),
          ("/api/device/pair/approve", pair_approve, ["POST"]), ("/api/device/me", device_me, ["GET", "DELETE"]),
          ("/api/devices", devices_list, ["GET", "DELETE"]), ("/api/devices/{did:int}", device_one, ["PUT", "DELETE"]),
          ("/api/devices/config", devices_config, ["GET", "PUT"]),  # 1.1.4-dev1
          ("/api/devices/{did:int}/update", device_update, ["POST"]),
          ("/api/devices/update-all", devices_update_all, ["POST"]),
          ("/api/devices/updates", devices_updates, ["GET"]),
          ("/api/devices/{did:int}/approve", device_approve, ["POST"]),  # 1.1-dev7
          ("/api/devices/{did:int}/cancel", device_cancel, ["POST"]),
          ("/api/devices/approve-all", devices_approve_all, ["POST"]),
          *tvmetric.ROUTES)  # 1.2.1-dev1 POST /api/device/metric (device token only; not under DENY /api/devices)
OPEN = ("/api/device/pair/start", "/api/device/pair/poll", "/api/device/me")  # no login session needed
