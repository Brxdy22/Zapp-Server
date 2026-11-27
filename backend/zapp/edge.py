"""Outer ASGI edge: forwarded headers from trusted proxies, security headers (+ CSP on index.html)."""
import base64
import hashlib
import ipaddress
import re

# ---------- trusted proxies ----------
_CACHE_MAX = 1024


class Proxies:
    """TRUSTED_PROXIES: comma list of IPs / CIDRs, '*' = all. Parsed once; per-IP answer cached."""

    def __init__(self, spec: str):
        parts = [p.strip() for p in (spec or "").split(",") if p.strip()]
        self.all = "*" in parts
        self.nets = []
        for p in parts:
            if p != "*":
                try:
                    self.nets.append(ipaddress.ip_network(p, strict=False))
                except ValueError:
                    pass  # bad entry: ignored, never trusts more than asked
        self._seen = {}

    def trusted(self, ip) -> bool:
        if self.all:
            return True
        hit = self._seen.get(ip)
        if hit is None:
            try:
                a = ipaddress.ip_address(ip)
                hit = any(a in n for n in self.nets)
            except (ValueError, TypeError):
                hit = False
            if len(self._seen) >= _CACHE_MAX:
                self._seen.clear()
            self._seen[ip] = hit
        return hit

    def apply(self, scope):
        """Trusted peer: X-Forwarded-For (rightmost untrusted hop) -> client, X-Forwarded-Proto -> scheme."""
        client = scope.get("client")
        if not client or not self.trusted(client[0]):
            return
        xff = proto = None
        for k, v in scope.get("headers") or ():
            if k == b"x-forwarded-for":
                xff = v if xff is None else xff + b"," + v
            elif k == b"x-forwarded-proto":
                proto = v
        if xff is not None:
            hops = [h.strip() for h in xff.decode("latin-1").split(",") if h.strip()]
            real = None
            for h in reversed(hops):
                real = h
                if not self.trusted(h):
                    break
            if real is not None:
                scope["client"] = (real, 0)
        if proto is not None:
            p = proto.decode("latin-1").split(",")[0].strip().lower()
            if p in ("http", "https"):
                scope["scheme"] = p
        scope.setdefault("state", {})["proxied"] = True


def proxied(request) -> bool:
    return bool(request.scope.get("state", {}).get("proxied"))


# ---------- security headers ----------
_BASE = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
]
_NOSNIFF = _BASE[:1]
_CSP = ("default-src 'self'; script-src 'self'{}; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https:; "
        "media-src 'self' blob:; worker-src 'self' blob:; connect-src 'self'; font-src 'self' data:; "
        "manifest-src 'self'; frame-src https://www.youtube-nocookie.com; frame-ancestors 'self'; base-uri 'self'; object-src 'none'; form-action 'self'")
_INLINE = re.compile(rb"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script>", re.S | re.I)


def csp_for(html: bytes) -> str:
    """CSP with a sha256 source per inline <script> block of index.html."""
    hs = "".join(f" 'sha256-{base64.b64encode(hashlib.sha256(m).digest()).decode()}'"
                 for m in _INLINE.findall(html) if m.strip())
    return _CSP.format(hs)


class Csp:
    """CSP header for index.html, rebuilt only when its mtime changes (one stat per HTML response)."""

    def __init__(self, index):
        self.index = index
        self._key = None
        self._val = _CSP.format("").encode()

    def value(self) -> bytes:
        try:
            st = self.index.stat()
            key = (st.st_mtime_ns, st.st_size)
            if key != self._key:
                self._val = csp_for(self.index.read_bytes()).encode()
                self._key = key
        except OSError:
            pass
        return self._val


def secure_send(send, csp: Csp, media: bool):
    """Wrap send: add the security headers to http.response.start only, never one already set."""

    async def wrapped(msg):
        if msg["type"] == "http.response.start":
            hdrs = list(msg.get("headers") or ())
            have = {k.lower() for k, _ in hdrs}
            html = False
            if not media:
                for k, v in hdrs:
                    if k.lower() == b"content-type" and v.startswith(b"text/html"):
                        html = True
                        break
            add = [(k, v) for k, v in (_NOSNIFF if media else _BASE) if k not in have]
            if html and b"content-security-policy" not in have:
                add.append((b"content-security-policy", csp.value()))
            if add:
                msg = {**msg, "headers": hdrs + add}
        await send(msg)

    return wrapped
