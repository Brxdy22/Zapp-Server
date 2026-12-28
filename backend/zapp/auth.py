"""Web login with the Dispatcharr account (0.5). Replaces the old PIN lock.

Zapp has no accounts of its own. POST /api/auth/login {username, password, remember} hands the pair to
Dispatcharr's own login (POST /api/accounts/token/, see Dispatcharr.user_login) and, when Dispatcharr says
yes, opens a Zapp session. Dispatcharr's tokens are dropped at once; the password is never stored or logged.

Sessions: table `sessions` holds only sha256(token) (tokens are 32 random bytes). All rows sit in a dict, so the
per-request check is one sha256 + one dict lookup, no DB hit. Expiry slides: a session lives SESSION_TTL
(browser-session cookie, no Max-Age) or REMEMBER_TTL ("Remember me": persistent cookie, renewed by
/api/auth/status at every app start) after its last use. last_seen is written at most every SEEN_EVERY s
per session, off the event loop. Logout deletes the row; Settings > Account lists and revokes sessions.
Cookie: HttpOnly, SameSite=Lax, Secure when the request came over https (scheme from edge.Proxies, so a
trusted reverse proxy with X-Forwarded-Proto: https counts).

Brute force: Dispatcharr limits its login per client IP (Zapp passes the real client IP in X-Real-IP /
X-Forwarded-For; Dispatcharr trusts that from loopback/private peers by default) and Zapp adds its own:
per client IP and per username 5 free failures, then an escalating wait (2, 4, 8 ... 300 s), plus a global
limiter (20 free failures across all IPs) for setups where every request carries the proxy's IP. At most
LOGIN_CONCURRENCY upstream checks run at once.

Revocation follows Dispatcharr lazily: at app start (/api/auth/status) a session whose user was not looked up
for REVALIDATE_EVERY s is checked with Zapp's own service account; a deleted user loses every session.

LOGIN=off (env) turns the gate off (anyone who reaches Zapp can use it, like the old "PIN off"). Not advised.
"""
import asyncio
import hashlib
import json
import logging
import secrets
import time

from starlette.responses import JSONResponse, Response

from .dispatcharr import LoginError
from .reqbody import capped

log = logging.getLogger("zapp.auth")

COOKIE = "zapp_sid"
OLD_COOKIE = "zapp_s"  # the PIN-era cookie: cleared on login / logout
SESSION_TTL = 86400  # s idle, "Remember me" off (and the cookie dies with the browser)
REMEMBER_TTL = 90 * 86400  # s idle, "Remember me" on
SEEN_EVERY = 300  # s between last_seen writes per session
REVALIDATE_EVERY = 6 * 3600  # s between Dispatcharr user checks per user
MAX_SESSIONS = 500
LOGIN_CONCURRENCY = 4
USER_MAX, PASS_MAX, AGENT_MAX = 150, 1024, 120
ADMIN_LEVEL = 10  # Dispatcharr user_level of an admin

SCHEMA = """CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, hash TEXT NOT NULL UNIQUE,
uid INTEGER, username TEXT NOT NULL, level INTEGER, remember INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL,
last_seen REAL NOT NULL, agent TEXT NOT NULL DEFAULT '')"""


def _h(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def ttl(m) -> int:
    return REMEMBER_TTL if m["remember"] else SESSION_TTL


class Limiter:
    """Failure counter with escalating lockout. free = failures allowed before waits start."""

    def __init__(self, free: int):
        self.free = free
        self.fails = {}  # key -> (count, blocked_until)

    def wait(self, key, now) -> float:
        n, until = self.fails.get(key, (0, 0.0))
        return max(0.0, until - now)

    def fail(self, key, now):
        n, _ = self.fails.get(key, (0, 0.0))
        n += 1
        until = now + min(300.0, 2.0 ** (n - self.free)) if n >= self.free else 0.0
        self.fails[key] = (n, until)
        if len(self.fails) > 10000:  # bound memory: drop the oldest keys
            for k in list(self.fails)[:5000]:
                del self.fails[k]

    def ok(self, key):
        self.fails.pop(key, None)


def _bg(fn, *a):
    """Run a small DB write off the event loop (inline when there is no loop: tests, scripts)."""
    try:
        asyncio.get_running_loop().run_in_executor(None, fn, *a)
    except RuntimeError:
        fn(*a)


class Auth:
    """verify(username, password, client_ip) -> {"uid", "username", "level"}, raises LoginError.
    lookup(uid) -> {"username", "level"} | None (user gone), raises on any other answer (kept as is)."""

    def __init__(self, conn, verify=None, lookup=None, required=True):
        self.conn = conn
        self.verify = verify
        self.lookup = lookup
        self.required = required
        conn.execute(SCHEMA)
        conn.commit()
        self.by_hash = {}  # sha256 hex -> session id (the hot-path dict)
        self.meta = {}  # id -> {"uid", "user", "level", "remember", "created", "seen", "agent"}
        self.saved = {}  # id -> last_seen value in the DB
        now = time.time()
        gone = []
        for i, h, uid, user, level, rem, created, seen, agent in conn.execute(
                "SELECT id, hash, uid, username, level, remember, created, last_seen, agent FROM sessions"):
            m = {"uid": uid, "user": user, "level": level, "remember": bool(rem), "created": created, "seen": seen,
                 "agent": agent or "", "hash": h}
            if now - seen > ttl(m):
                gone.append(i)
                continue
            self.by_hash[h] = i
            self.meta[i] = m
            self.saved[i] = seen
        if gone:
            conn.executemany("DELETE FROM sessions WHERE id=?", [(i,) for i in gone])
            conn.commit()
        self.per_ip = Limiter(5)
        self.per_user = Limiter(5)
        self.glob = Limiter(20)
        self.gate = asyncio.Semaphore(LOGIN_CONCURRENCY)
        self.checked = {}  # uid -> time of the last Dispatcharr lookup
        self._tasks = set()

    @property
    def enabled(self) -> bool:
        return self.required

    # ---------- sessions (hot path) ----------
    def session(self, tok, now=None):
        """Session id for a token, or None (unknown / expired). Slides the expiry."""
        if not tok or len(tok) > 128:
            return None
        sid = self.by_hash.get(_h(tok))
        if sid is None:
            return None
        m = self.meta[sid]
        now = now or time.time()
        if now - m["seen"] > ttl(m):
            self._forget(sid)
            _bg(self._delete, (sid,))
            return None
        m["seen"] = now
        if now - self.saved.get(sid, 0) >= SEEN_EVERY:
            self.saved[sid] = now
            _bg(self._write_seen, sid, now)
        return sid

    def is_admin(self, sid) -> bool:
        """Dispatcharr admin (user_level 10+) behind session sid. The level is refreshed by the lazy user check."""
        m = self.meta.get(sid)
        return m is not None and (m["level"] or 0) >= ADMIN_LEVEL

    def check(self, cookie_header: str) -> bool:
        """True if the gate is off or the Cookie header carries a live session."""
        if not self.required:
            return True
        return self.session(cookie_value(cookie_header)) is not None

    def _write_seen(self, sid, now):
        try:
            self.conn.execute("UPDATE sessions SET last_seen=? WHERE id=?", (now, sid))
            self.conn.commit()
        except Exception:
            log.warning("session last_seen write failed", exc_info=True)

    def _delete(self, ids):
        try:
            self.conn.executemany("DELETE FROM sessions WHERE id=?", [(i,) for i in ids])
            self.conn.commit()
        except Exception:
            log.warning("session delete failed", exc_info=True)

    def _forget(self, sid):
        m = self.meta.pop(sid, None)
        if m is not None:
            self.by_hash.pop(m["hash"], None)
        self.saved.pop(sid, None)

    # ---------- create / revoke ----------
    def create(self, user, remember, agent="", now=None) -> str:
        """New session for a Dispatcharr user; returns the token (only its hash is kept)."""
        now = now or time.time()
        tok = secrets.token_urlsafe(32)
        h = _h(tok)
        agent = (agent or "")[:AGENT_MAX]
        cur = self.conn.execute(
            "INSERT INTO sessions (hash, uid, username, level, remember, created, last_seen, agent) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (h, user.get("uid"), user["username"], user.get("level"), int(bool(remember)), now, now, agent))
        sid = cur.lastrowid
        self.by_hash[h] = sid
        self.meta[sid] = {"uid": user.get("uid"), "user": user["username"], "level": user.get("level"),
                          "remember": bool(remember), "created": now, "seen": now, "agent": agent, "hash": h}
        self.saved[sid] = now
        drop = [i for i, m in self.meta.items() if now - m["seen"] > ttl(m)]
        if len(self.meta) - len(drop) > MAX_SESSIONS:  # cap: the longest unused go first
            live = sorted((m["seen"], i) for i, m in self.meta.items() if i not in drop and i != sid)
            drop += [i for _, i in live[:len(self.meta) - len(drop) - MAX_SESSIONS]]
        for i in drop:
            self._forget(i)
        if drop:
            self.conn.executemany("DELETE FROM sessions WHERE id=?", [(i,) for i in drop])
        self.conn.commit()
        return tok

    def revoke(self, ids) -> int:
        ids = [i for i in ids if i in self.meta]
        for i in ids:
            self._forget(i)
        if ids:
            self._delete(ids)
        return len(ids)

    def mine(self, sid):
        """Session ids the owner of session sid may see / revoke: an admin sees all, others their own."""
        m = self.meta.get(sid)
        if m is None:
            return []
        if (m["level"] or 0) >= ADMIN_LEVEL:
            return list(self.meta)
        return [i for i, x in self.meta.items() if _same(x, m)]

    # ---------- login limits ----------
    def blocked(self, ip, user_key, now=None) -> float:
        now = now or time.time()
        return max(self.per_ip.wait(ip, now), self.per_user.wait(user_key, now), self.glob.wait("*", now))

    def failed(self, ip, user_key, now=None):
        now = now or time.time()
        self.per_ip.fail(ip, now)
        self.per_user.fail(user_key, now)
        self.glob.fail("*", now)

    def passed(self, ip, user_key):
        self.per_ip.ok(ip)
        self.per_user.ok(user_key)

    # ---------- follow Dispatcharr ----------
    def revalidate(self, sid, now=None):
        """Background check of a session's Dispatcharr user, at most every REVALIDATE_EVERY s per user."""
        m = self.meta.get(sid)
        now = now or time.time()
        if self.lookup is None or m is None or m["uid"] is None:
            return None
        uid = m["uid"]
        if now - self.checked.get(uid, 0) < REVALIDATE_EVERY:
            return None
        self.checked[uid] = now
        t = asyncio.get_running_loop().create_task(self._revalidate(uid))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t

    async def _revalidate(self, uid):
        try:
            u = await self.lookup(uid)
        except Exception:
            return  # Dispatcharr down, no permission: keep the sessions as they are
        ids = [i for i, m in self.meta.items() if m["uid"] == uid]
        if u is None:
            n = self.revoke(ids)
            log.info("Dispatcharr user %s is gone: %d Zapp session(s) ended", uid, n)
            return
        name, level = u.get("username"), u.get("level")
        ch = [i for i in ids if (name and self.meta[i]["user"] != name) or self.meta[i]["level"] != level]
        for i in ch:
            if name:
                self.meta[i]["user"] = name
            self.meta[i]["level"] = level
        if ch:
            await asyncio.to_thread(self._write_user, ch, name, level)

    def _write_user(self, ids, name, level):
        for i in ids:
            if name:
                self.conn.execute("UPDATE sessions SET username=?, level=? WHERE id=?", (name, level, i))
            else:
                self.conn.execute("UPDATE sessions SET level=? WHERE id=?", (level, i))
        self.conn.commit()


def _same(a, b) -> bool:
    if a["uid"] is not None and b["uid"] is not None:
        return a["uid"] == b["uid"]
    return a["user"].casefold() == b["user"].casefold()


def cookie_value(cookie_header: str, name: str = COOKIE):
    if not cookie_header or name not in cookie_header:
        return None
    for part in cookie_header.split(";"):
        k, _, v = part.strip().partition("=")
        if k == name:
            return v
    return None


# ---------- HTTP: /api/auth/* (always open; the middleware skips them, each handler checks) ----------
_NS = {"Cache-Control": "no-store"}


def _ip(request) -> str:
    return request.client.host if request.client else "?"


def _cookie(request, resp, tok, remember=True):
    """Set (tok) or clear (None) the session cookie. Secure follows the scheme edge.Proxies settled on."""
    secure = request.url.scheme == "https"
    if tok is None:
        resp.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax", secure=secure)
    else:
        resp.set_cookie(COOKIE, tok, max_age=REMEMBER_TTL if remember else None, path="/", httponly=True,
                        samesite="lax", secure=secure)
    if OLD_COOKIE in request.cookies:
        resp.delete_cookie(OLD_COOKIE, path="/", httponly=True, samesite="lax", secure=secure)
    return resp


async def _json(request, limit=512):
    raw = await capped(request, limit)  # cap checked before buffering (pre-login route)
    if raw is None:
        return None
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _err(msg, code, status, headers=None):
    return JSONResponse({"error": msg, "code": code}, status_code=status, headers={**_NS, **(headers or {})})


def _locked_out(wait):
    w = int(wait) + 1
    return JSONResponse({"error": "too many tries", "code": "too_many", "wait": w}, status_code=429,
                        headers={**_NS, "Retry-After": str(w)})


def _user(m):
    return {"name": m["user"], "level": m["level"], "admin": (m["level"] or 0) >= ADMIN_LEVEL}


def _current(request):
    """(Auth, session id | None) of this browser."""
    a = request.app.state.auth
    return a, a.session(request.cookies.get(COOKIE))


async def status(request):
    """GET -> {"enabled": login required, "ok": this browser may use the app, "user", "remember"}.
    Renews a remembered session's cookie (sliding expiry) and starts the lazy Dispatcharr user check."""
    a, sid = _current(request)
    if not a.required:
        return JSONResponse({"enabled": False, "ok": True, "user": None, "remember": False}, headers=_NS)
    if sid is None:
        resp = JSONResponse({"enabled": True, "ok": False, "user": None, "remember": False}, headers=_NS)
        if COOKIE in request.cookies or OLD_COOKIE in request.cookies:
            _cookie(request, resp, None)
        return resp
    m = a.meta[sid]
    a.revalidate(sid)
    resp = JSONResponse({"enabled": True, "ok": True, "user": _user(m), "remember": m["remember"]}, headers=_NS)
    if m["remember"]:
        _cookie(request, resp, request.cookies.get(COOKIE), True)
    return resp


def _profile_for(request, name):
    """Profile whose name matches the Dispatcharr username (case-insensitive), else None (plain picker)."""
    pr = getattr(request.app.state, "profiles", None)
    if pr is None:
        return None
    f = name.casefold()
    for i, r in pr.rows.items():
        if r["name"].casefold() == f:
            return i
    return None


async def login(request):
    """POST {"username", "password", "remember"} -> 200 + session cookie | 400 bad body | 401 wrong |
    403 Dispatcharr network policy | 429 wait | 503 Dispatcharr unreachable."""
    a = request.app.state.auth
    if not a.required:
        return JSONResponse({"enabled": False, "ok": True}, headers=_NS)
    if not request.headers.get("content-type", "").startswith("application/json"):
        # a cross-site HTML form cannot send this type without a CORS preflight: no login CSRF
        return _err("JSON body needed", "bad_body", 415)
    d = await _json(request, 4096)
    user = d.get("username") if d else None
    pw = d.get("password") if d else None
    if not isinstance(user, str) or not isinstance(pw, str) or not user.strip() or not pw or \
            len(user) > USER_MAX or len(pw) > PASS_MAX:
        return _err("username and password needed", "bad_body", 400)
    user = user.strip()
    remember = d.get("remember") is True
    ip = _ip(request)
    key = user.casefold()
    wait = a.blocked(ip, key)
    if wait:
        return _locked_out(wait)
    if a.verify is None:
        return _err("Dispatcharr not configured", "unreachable", 503)
    u = err = None
    async with a.gate:
        try:
            u = await a.verify(user, pw, ip)
        except LoginError as e:
            err = e
    del pw
    if u is None:
        err = err or LoginError(503)
        if err.status == 401:
            a.failed(ip, key)
            log.warning("failed login from %s", ip)  # never the password, not even the typed username
            wait = a.blocked(ip, key)
            return _locked_out(wait) if wait else _err("wrong username or password", "bad_credentials", 401)
        if err.status == 429:
            return _locked_out(err.retry or 60)
        if err.status == 403:
            return _err("Dispatcharr does not allow logins from this network", "forbidden", 403)
        return _err("Dispatcharr not reachable", "unreachable", 503)
    a.passed(ip, key)
    tok = a.create(u, remember, request.headers.get("user-agent", ""))  # one small INSERT, dicts stay on the loop
    log.info("login user=%s from %s%s", u["username"], ip, " (remember)" if remember else "")
    sid = a.by_hash[_h(tok)]
    body = {"enabled": True, "ok": True, "user": _user(a.meta[sid]), "remember": remember,
            "profile": _profile_for(request, u["username"])}
    return _cookie(request, JSONResponse(body, headers=_NS), tok, remember)


async def logout(request):
    """POST: end this browser's session (row deleted) and clear the cookie."""
    a, sid = _current(request)
    if sid is not None:
        a.revoke([sid])
    return _cookie(request, JSONResponse({"enabled": a.required, "ok": not a.required}, headers=_NS), None)


def _row(a, i, me):
    m = a.meta[i]
    return {"id": i, "user": m["user"], "remember": m["remember"], "created": m["created"], "last_seen": m["seen"],
            "agent": m["agent"], "current": i == me}


async def sessions(request):
    """GET -> {"sessions": [...]} (own; all for a Dispatcharr admin), newest use first.
    DELETE -> end every visible session except this one ({"revoked": n})."""
    a, sid = _current(request)
    if not a.required:
        return JSONResponse({"enabled": False, "sessions": []}, headers=_NS)
    if sid is None:
        return _err("login needed", "login", 401, {"x-zapp-locked": "1"})
    ids = a.mine(sid)
    if request.method == "DELETE":
        n = a.revoke([i for i in ids if i != sid])
        return JSONResponse({"revoked": n}, headers=_NS)
    rows = sorted((_row(a, i, sid) for i in ids), key=lambda r: -r["last_seen"])
    return JSONResponse({"enabled": True, "sessions": rows}, headers=_NS)


async def session_one(request):
    """DELETE /api/auth/sessions/<id>: end one visible session (this one too: then the cookie goes)."""
    a, sid = _current(request)
    if sid is None:
        return _err("login needed", "login", 401, {"x-zapp-locked": "1"})
    i = request.path_params["sid"]
    if i not in a.mine(sid):
        return _err("no such session", "not_found", 404)
    a.revoke([i])
    if i == sid:
        return _cookie(request, Response(status_code=204), None)
    return Response(status_code=204)


ROUTES = (("/api/auth/status", status, ["GET"]), ("/api/auth/login", login, ["POST"]),
          ("/api/auth/logout", logout, ["POST"]), ("/api/auth/sessions", sessions, ["GET", "DELETE"]),
          ("/api/auth/sessions/{sid:int}", session_one, ["DELETE"]))
OPEN = ("/api/auth/", "/api/health", "/api/vod/src/")  # vod/src: local ffmpeg link with its own secret key
# Admin only (Dispatcharr user_level 10+) while the login is on: Settings changes and Data/Server buttons,
# profile create / edit / delete, TV device list / revoke, backup export / import. Reads every signed-in
# user needs (GET /api/settings for player prefs, GET /api/profiles for the switcher) stay open; pairing
# approval (/api/device/pair/approve, the TV's QR link) stays open to any signed-in user. Clear continue
# watching / clear history stay open too: they only touch the caller's own active profile.
_ADMIN_ALL = ("/api/settings/action/", "/api/devices", "/api/state/", "/api/tvapp",  # tvapp: 1.1-dev4
              "/api/helper")  # 1.1-dev9 ADB helper (its own token paths skip this: main.py)
_OPEN_ACTIONS = ("/api/settings/action/clear-continue", "/api/settings/action/clear-history")


_OPEN_PROFILE = ("/api/profiles/switch", "/api/profiles/pin/check", "/api/profiles/prefs")  # every signed-in user (prefs: own profile)


def admin_only(path: str, method: str) -> bool:
    if path in _OPEN_ACTIONS or path in _OPEN_PROFILE:
        return False
    if path.startswith(_ADMIN_ALL):
        return True
    return method not in ("GET", "HEAD") and (path in ("/api/vod/cache", "/api/settings", "/api/sync/mode", "/api/sync/parts",
                                                        "/api/settings/osubs", "/api/settings/trakt") or path.startswith("/api/profiles"))


_FORBID = (b'{"error":"admin only","code":"admin"}', [(b"content-type", b"application/json"),
                                                      (b"cache-control", b"no-store"), (b"content-length", b"37")])


async def forbid(send):
    body, headers = _FORBID
    await send({"type": "http.response.start", "status": 403, "headers": headers})
    await send({"type": "http.response.body", "body": body})


_LOCKED = (b'{"error":"locked"}', [(b"content-type", b"application/json"), (b"cache-control", b"no-store"),
                                   (b"x-zapp-locked", b"1"), (b"content-length", b"18")])


async def deny(send):
    body, headers = _LOCKED
    await send({"type": "http.response.start", "status": 401, "headers": headers})
    await send({"type": "http.response.body", "body": body})


def cookie_of(scope) -> str:
    for k, v in scope.get("headers") or ():
        if k == b"cookie":
            return v.decode("latin-1")
    return ""
