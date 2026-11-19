"""Edge: trusted-proxy forwarded headers, security headers + CSP hash, upstream down/up tracking, /api/health. No network."""
import base64
import hashlib
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from starlette.requests import Request
from starlette.testclient import TestClient

from zapp import auth, devices, dispatcharr, edge, main


def scope(peer, headers=(), scheme="http"):
    return {"type": "http", "client": (peer, 5000), "scheme": scheme, "path": "/", "query_string": b"",
            "server": ("zapp", 8080), "headers": [(k.encode(), v.encode()) for k, v in headers]}


class Proxies(unittest.TestCase):
    def test_default_trusts_loopback_only(self):
        p = edge.Proxies("127.0.0.1,::1")
        for ip, ok in (("127.0.0.1", True), ("::1", True), ("10.0.0.5", False), ("testclient", False), ("", False)):
            self.assertEqual(p.trusted(ip), ok, ip)

    def test_trusted_peer(self):
        s = scope("127.0.0.1", [("x-forwarded-for", "203.0.113.7"), ("x-forwarded-proto", "https")])
        edge.Proxies("127.0.0.1").apply(s)
        self.assertEqual(s["client"][0], "203.0.113.7")
        self.assertEqual(s["scheme"], "https")
        r = Request(s)
        self.assertTrue(edge.proxied(r))
        self.assertEqual((r.client.host, r.url.scheme), ("203.0.113.7", "https"))

    def test_untrusted_peer_cannot_spoof(self):
        s = scope("198.51.100.9", [("x-forwarded-for", "127.0.0.1"), ("x-forwarded-proto", "https"),
                                    ("x-forwarded-host", "evil.example")])
        edge.Proxies("127.0.0.1,::1").apply(s)
        self.assertEqual((s["client"][0], s["scheme"]), ("198.51.100.9", "http"))
        r = Request(s)
        self.assertFalse(edge.proxied(r))
        self.assertTrue(devices.base_url(r).startswith("http://zapp"))  # Host header path, X-Forwarded-Host ignored

    def test_cidr(self):
        p = edge.Proxies("10.0.0.0/8, fd00::/8")
        self.assertTrue(p.trusted("10.20.30.40"))
        self.assertTrue(p.trusted("fd00::1"))
        self.assertFalse(p.trusted("11.0.0.1"))
        s = scope("10.1.2.3", [("x-forwarded-for", "192.0.2.1")])
        p.apply(s)
        self.assertEqual(s["client"][0], "192.0.2.1")

    def test_star_trusts_all(self):
        s = scope("testclient", [("x-forwarded-for", "192.0.2.1, 10.0.0.9")])
        edge.Proxies("*").apply(s)
        self.assertEqual(s["client"][0], "192.0.2.1")  # every hop trusted: leftmost
        self.assertTrue(s["state"]["proxied"])

    def test_chain_rightmost_untrusted(self):
        p = edge.Proxies("127.0.0.1,10.0.0.0/8")
        # client spoofs a first hop; the real client is the rightmost hop that is not a trusted proxy
        s = scope("127.0.0.1", [("x-forwarded-for", "1.2.3.4, 198.51.100.20, 10.0.0.2"),
                                ("x-forwarded-for", "10.0.0.3")])
        p.apply(s)
        self.assertEqual(s["client"][0], "198.51.100.20")

    def test_proto(self):
        p = edge.Proxies("127.0.0.1")
        for val, want in (("https", "https"), ("HTTP", "http"), ("https, http", "https"), ("gopher", "http")):
            s = scope("127.0.0.1", [("x-forwarded-proto", val)])
            p.apply(s)
            self.assertEqual(s["scheme"], want, val)
            self.assertTrue(s["state"]["proxied"])  # trusted peer, no XFF: client kept, still proxied
            self.assertEqual(s["client"][0], "127.0.0.1")

    def test_bad_entries_ignored(self):
        p = edge.Proxies("nonsense, 10.0.0.1")
        self.assertTrue(p.trusted("10.0.0.1"))
        self.assertFalse(p.trusted("nonsense"))

    def test_cache_bounded(self):
        p = edge.Proxies("10.0.0.0/8")
        for i in range(edge._CACHE_MAX + 10):
            p.trusted(f"192.0.{i // 256}.{i % 256}")
        self.assertLessEqual(len(p._seen), edge._CACHE_MAX)

    def test_secure_cookie_follows_scheme(self):
        resp = SimpleNamespace(set_cookie=lambda *a, **kw: setattr(resp, "kw", kw))
        s = scope("127.0.0.1", [("x-forwarded-proto", "https")])
        edge.Proxies("127.0.0.1").apply(s)
        auth._cookie(Request(s), resp, "t")
        self.assertTrue(resp.kw["secure"])
        s = scope("198.51.100.9", [("x-forwarded-proto", "https")])
        edge.Proxies("127.0.0.1").apply(s)
        auth._cookie(Request(s), resp, "t")
        self.assertFalse(resp.kw["secure"])


class Headers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.index = Path(self.tmp.name) / "index.html"
        self.index.write_bytes(b"<html><head><script>var a=1;</script><script type=\"module\" src=\"/x.js\"></script>"
                               b"</head></html>")

    def tearDown(self):
        self.tmp.cleanup()

    async def send_through(self, headers, media=False, csp=None):
        out = []

        async def send(m):
            out.append(m)
        w = edge.secure_send(send, csp or edge.Csp(self.index), media)
        await w({"type": "http.response.start", "status": 200, "headers": headers})
        await w({"type": "http.response.body", "body": b"x"})
        self.assertEqual(out[1], {"type": "http.response.body", "body": b"x"})  # body untouched
        return dict(out[0]["headers"])

    async def test_html_gets_csp_with_hash(self):
        h = await self.send_through([(b"content-type", b"text/html; charset=utf-8")])
        want = base64.b64encode(hashlib.sha256(b"var a=1;").digest()).decode()
        csp = h[b"content-security-policy"].decode()
        self.assertIn(f"script-src 'self' 'sha256-{want}';", csp)
        self.assertEqual(csp.count("sha256-"), 1)  # external module script: no hash
        self.assertIn("frame-ancestors 'self'", csp)
        for k in (b"x-content-type-options", b"referrer-policy", b"x-frame-options", b"permissions-policy"):
            self.assertIn(k, h)

    async def test_json_no_csp_and_present_kept(self):
        h = await self.send_through([(b"content-type", b"application/json"), (b"x-frame-options", b"DENY")])
        self.assertNotIn(b"content-security-policy", h)
        self.assertEqual(h[b"x-frame-options"], b"DENY")
        self.assertEqual(h[b"referrer-policy"], b"same-origin")

    async def test_media_nosniff_only(self):
        h = await self.send_through([(b"content-type", b"video/mp2t")], media=True)
        self.assertEqual(set(h), {b"content-type", b"x-content-type-options"})

    async def test_csp_cached_per_mtime(self):
        c = edge.Csp(self.index)
        v1 = c.value()
        self.assertIs(c.value(), v1)  # same file: cached bytes
        self.index.write_bytes(b"<script>var b=2;</script>")
        st = self.index.stat()
        import os
        os.utime(self.index, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
        self.assertNotEqual(c.value(), v1)

    def test_real_index_hash(self):
        """Source index.html (full-repo mount) and the built one (DIST_DIR in the image): one hash per inline script."""
        import os
        here = Path(__file__).resolve().parents
        cands = [here[2] / "frontend" / "index.html"] if len(here) > 2 else []
        if os.environ.get("DIST_DIR"):
            cands.append(Path(os.environ["DIST_DIR"]) / "index.html")
        found = [p for p in cands if p.is_file()]
        if not found:
            self.skipTest("no index.html mounted")
        for idx in found:
            html = idx.read_bytes()
            blocks = [m for m in edge._INLINE.findall(html) if m.strip()]
            self.assertGreaterEqual(len(blocks), 1, idx)
            csp = edge.csp_for(html)
            self.assertEqual(csp.count("sha256-"), len(blocks), idx)
            for m in blocks:
                self.assertIn("'sha256-" + base64.b64encode(hashlib.sha256(m).digest()).decode() + "'", csp)

    def test_app_adds_headers(self):
        c = TestClient(main.app)
        r = c.get("/api/health")
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        self.assertEqual(r.headers["permissions-policy"], "camera=(), microphone=(), geolocation=()")
        self.assertNotIn("content-security-policy", r.headers)


def mock(handler):
    return dispatcharr.Dispatcharr("http://dc", "u", "p", transport=httpx.MockTransport(handler))


class Upstream(unittest.IsolatedAsyncioTestCase):
    async def test_flips(self):
        mode = {"v": "up"}

        def h(req):
            if mode["v"] == "err":
                raise httpx.ConnectError("refused", request=req)
            return httpx.Response(503 if mode["v"] == "5xx" else 404)
        dc = mock(h)
        self.assertIsNone(dc.down_since)
        await dc.http.get("/x")
        self.assertIsNone(dc.down_since)
        mode["v"] = "err"
        with self.assertRaises(httpx.ConnectError):
            await dc.http.get("/x")
        t0 = dc.down_since
        self.assertIsNotNone(t0)
        mode["v"] = "5xx"
        await dc.http.get("/x")
        self.assertEqual(dc.down_since, t0)  # first failure time kept
        mode["v"] = "up"
        await dc.http.get("/x")  # any answer < 500: up again
        self.assertIsNone(dc.down_since)
        await dc.close()

    async def test_timeout_marks_down(self):
        def h(req):
            raise httpx.ReadTimeout("slow", request=req)
        dc = mock(h)
        with self.assertRaises(httpx.ReadTimeout):
            await dc.get("/api/x")
        self.assertIsNotNone(dc.down_since)
        await dc.close()

    async def test_probe_throttle(self):
        calls = {"n": 0, "up": False}

        def h(req):
            calls["n"] += 1
            if not calls["up"]:
                raise httpx.ConnectError("refused", request=req)
            return httpx.Response(200)
        dc = mock(h)
        await dc.probe()
        self.assertEqual(calls["n"], 0)  # not down: no upstream call
        dc.down_since = time.time()
        import asyncio
        await asyncio.gather(*(dc.probe() for _ in range(10)))
        self.assertEqual(calls["n"], 1)  # concurrent callers share one probe
        calls["up"] = True
        await dc.probe()
        self.assertEqual(calls["n"], 1)  # within PROBE_EVERY: no new call
        self.assertIsNotNone(dc.down_since)
        dc._probed -= dispatcharr.PROBE_EVERY
        await dc.probe()
        self.assertEqual(calls["n"], 2)
        self.assertIsNone(dc.down_since)
        await dc.close()


class Health(unittest.TestCase):
    def tearDown(self):
        if hasattr(main._inner.state, "dc"):
            delattr(main._inner.state, "dc")

    def test_health(self):
        c = TestClient(main.app)
        r = c.get("/api/health")
        self.assertEqual(r.json(), {"ok": True, "name": "zapp", "upstream": "ok"})
        self.assertEqual(r.headers["cache-control"], "no-store")
        calls = []
        main._inner.state.dc = SimpleNamespace(down_since=time.time(), probe=lambda: calls.append(1) or _done())
        r = c.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "name": "zapp", "upstream": "down"})
        self.assertEqual(calls, [1])
        main._inner.state.dc = SimpleNamespace(down_since=None, probe=lambda: calls.append(1) or _done())
        self.assertEqual(c.get("/api/health").json()["upstream"], "ok")
        self.assertEqual(calls, [1])  # up: no probe


async def _noop():
    pass


def _done():
    return _noop()
