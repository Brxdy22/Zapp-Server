"""Optional PIN lock. Off by default.

Stored in the `meta` table: `auth.pin` (scrypt salt + hash, JSON) and `auth.secret` (random HMAC key).
Both are loaded once into memory, so the per-request check (check()) is a dict-free O(1) HMAC compare:
no DB hit, no hashing of the PIN. Session cookie = "<exp>.<hmac(secret, exp)>", HttpOnly, SameSite=Lax.
Changing or disabling the PIN rotates the secret, which logs out every other browser.

Brute force: per client IP, 5 free failures, then an escalating wait (2, 4, 8 ... 300 s). Behind a
reverse proxy / shared network namespace every request can carry the same IP (the proxy's), so a
global limiter backs it up: 20 free failures across all IPs, then the same escalation. A locked-out
attacker therefore also locks out the owner for a while; that is the accepted trade-off.
"""
import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time

from starlette.responses import JSONResponse

log = logging.getLogger("zapp.auth")

COOKIE = "zapp_s"
MAX_AGE = 30 * 86400
PIN_KEY, SECRET_KEY = "auth.pin", "auth.secret"
_N, _R, _P = 2 ** 14, 8, 1  # scrypt: ~16 MB, tens of ms; only on login / PIN change


def valid_pin(pin) -> bool:
    return isinstance(pin, str) and 4 <= len(pin) <= 12 and pin.isascii() and pin.isdigit()


def _hash(pin: str, salt: bytes) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)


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


class Auth:
    def __init__(self, conn):
        self.conn = conn
        row = conn.execute("SELECT value FROM meta WHERE key=?", (PIN_KEY,)).fetchone()
        self.pin = None  # {"salt": hex, "hash": hex} or None (= lock off)
        if row:
            try:
                d = json.loads(row[0])
                self.pin = {"salt": bytes.fromhex(d["salt"]), "hash": bytes.fromhex(d["hash"])}
            except (ValueError, KeyError, TypeError):
                log.warning("stored PIN unreadable: lock stays off")
        row = conn.execute("SELECT value FROM meta WHERE key=?", (SECRET_KEY,)).fetchone()
        self.secret = bytes.fromhex(row[0]) if row else self._rotate()
        self.per_ip = Limiter(5)
        self.glob = Limiter(20)

    @property
    def enabled(self) -> bool:
        return self.pin is not None

    def _rotate(self) -> bytes:
        self.secret = secrets.token_bytes(32)
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (SECRET_KEY, self.secret.hex()))
        self.conn.commit()
        return self.secret

    # ---------- sessions (hot path) ----------
    def _sig(self, exp: str) -> str:
        return hmac.new(self.secret, exp.encode(), hashlib.sha256).hexdigest()

    def token(self, now=None) -> str:
        exp = str(int((now or time.time()) + MAX_AGE))
        return f"{exp}.{self._sig(exp)}"

    def valid(self, tok) -> bool:
        if not tok or "." not in tok:
            return False
        exp, sig = tok.split(".", 1)
        if not exp.isdigit() or int(exp) < time.time():
            return False
        return hmac.compare_digest(sig, self._sig(exp))

    def check(self, cookie_header: str) -> bool:
        """True if the lock is off or the Cookie header carries a valid session."""
        if self.pin is None:
            return True
        if not cookie_header or COOKIE not in cookie_header:
            return False
        for part in cookie_header.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return self.valid(v)
        return False

    # ---------- PIN ----------
    def blocked(self, ip, now=None) -> float:
        now = now or time.time()
        return max(self.per_ip.wait(ip, now), self.glob.wait("*", now))

    def verify(self, pin, ip, now=None) -> bool:
        """Constant-time PIN check; counts failures. Call only when blocked() == 0. Runs scrypt (thread it)."""
        now = now or time.time()
        good = self.pin is not None and isinstance(pin, str) and len(pin) <= 64 and hmac.compare_digest(
            _hash(pin, self.pin["salt"]), self.pin["hash"])
        if good:
            self.per_ip.ok(ip)
        else:
            self.per_ip.fail(ip, now)
            self.glob.fail("*", now)
            log.warning("wrong PIN from %s", ip)
        return good

    def set_pin(self, pin):
        """New PIN (str) or None to turn the lock off. Rotates the cookie secret either way."""
        if pin is None:
            self.conn.execute("DELETE FROM meta WHERE key=?", (PIN_KEY,))
            self.pin = None
        else:
            salt = secrets.token_bytes(16)
            h = _hash(pin, salt)
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                              (PIN_KEY, json.dumps({"salt": salt.hex(), "hash": h.hex(), "n": _N, "r": _R, "p": _P})))
            self.pin = {"salt": salt, "hash": h}
        self.conn.commit()
        self._rotate()
        self.glob.fails.clear()
        log.info("PIN lock %s", "on" if self.pin else "off")


# ---------- HTTP: /api/auth/* (always open; the middleware skips them) ----------
_NS = {"Cache-Control": "no-store"}


def _ip(request) -> str:
    return request.client.host if request.client else "?"


def _cookie(request, resp, tok):
    secure = request.url.scheme == "https"  # trusted proxies already rewrote the scheme (edge.Proxies)
    if tok is None:
        resp.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax", secure=secure)
    else:
        resp.set_cookie(COOKIE, tok, max_age=MAX_AGE, path="/", httponly=True, samesite="lax", secure=secure)
    return resp


async def _json(request):
    raw = await request.body()
    if len(raw) > 512:
        return None
    try:
        d = json.loads(raw or b"{}")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _locked_out(wait):
    return JSONResponse({"error": "too many tries", "wait": int(wait) + 1}, status_code=429,
                        headers={**_NS, "Retry-After": str(int(wait) + 1)})


async def status(request):
    """GET -> {"enabled": lock on, "ok": this browser may use the app}. Renews a half-used session."""
    a = request.app.state.auth
    ok = a.check(request.headers.get("cookie", ""))
    resp = JSONResponse({"enabled": a.enabled, "ok": ok}, headers=_NS)
    if a.enabled and ok:
        exp = int(request.cookies.get(COOKIE, "0.").split(".", 1)[0] or 0)
        if exp - time.time() < MAX_AGE / 2:
            _cookie(request, resp, a.token())
    return resp


async def login(request):
    """POST {"pin"} -> 200 + session cookie | 401 wrong | 429 wait."""
    a = request.app.state.auth
    if not a.enabled:
        return JSONResponse({"enabled": False, "ok": True}, headers=_NS)
    ip = _ip(request)
    wait = a.blocked(ip)
    if wait:
        return _locked_out(wait)
    d = await _json(request)
    pin = d.get("pin") if d else None
    if not await asyncio.to_thread(a.verify, pin, ip):
        wait = a.blocked(ip)
        return _locked_out(wait) if wait else JSONResponse({"error": "wrong PIN"}, status_code=401, headers=_NS)
    return _cookie(request, JSONResponse({"enabled": True, "ok": True}, headers=_NS), a.token())


async def logout(request):
    return _cookie(request, JSONResponse({"ok": False}, headers=_NS), None)


async def set_pin(request):
    """POST {"pin": new 4-12 digits | null, "current": old PIN (needed while the lock is on)}.
    Turn on, change or turn off. Answers like status and gives this browser a fresh session."""
    a = request.app.state.auth
    d = await _json(request)
    if d is None or "pin" not in d:
        return JSONResponse({"error": "bad body"}, status_code=400, headers=_NS)
    new = d["pin"]
    if new is not None and not valid_pin(new):
        return JSONResponse({"error": "PIN must be 4-12 digits"}, status_code=400, headers=_NS)
    if a.enabled:
        if not a.check(request.headers.get("cookie", "")):
            return JSONResponse({"error": "locked"}, status_code=401, headers=_NS)
        ip = _ip(request)
        wait = a.blocked(ip)
        if wait:
            return _locked_out(wait)
        if not await asyncio.to_thread(a.verify, d.get("current"), ip):
            wait = a.blocked(ip)
            return _locked_out(wait) if wait else JSONResponse({"error": "wrong PIN"}, status_code=401, headers=_NS)
    elif new is None:
        return JSONResponse({"enabled": False, "ok": True}, headers=_NS)
    await asyncio.to_thread(a.set_pin, new)
    resp = JSONResponse({"enabled": a.enabled, "ok": True}, headers=_NS)
    return _cookie(request, resp, a.token() if a.enabled else None)


ROUTES = (("/api/auth/status", status, ["GET"]), ("/api/auth/login", login, ["POST"]),
          ("/api/auth/logout", logout, ["POST"]), ("/api/auth/pin", set_pin, ["POST"]))
OPEN = ("/api/auth/", "/api/health", "/api/vod/src/")  # vod/src: local ffmpeg link with its own secret key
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
