"""dev73 setup check card (Server tab): Dispatcharr client login outcome + Stats._setup from in-memory state.
No network: httpx.MockTransport, a closed port only through the transport error path."""
import json
import time
import unittest
from types import SimpleNamespace

import httpx

from zapp.dispatcharr import Dispatcharr
from zapp.stats import Stats


def mk(handler, user="svc", pw="svc-pass", url="http://dc"):
    return Dispatcharr(url, user, pw, transport=httpx.MockTransport(handler))


def tok():
    # unsigned test JWT with a far exp (only the payload is read)
    import base64
    body = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + 3600}).encode()).decode().rstrip("=")
    return f"x.{body}.y"


class Login(unittest.IsolatedAsyncioTestCase):
    async def test_ok_then_refused(self):
        state = {"pw_ok": True}

        def h(req):
            if req.url.path == "/api/accounts/token/":
                if state["pw_ok"]:
                    return httpx.Response(200, json={"access": tok(), "refresh": "r"})
                return httpx.Response(401, json={"detail": "no"})
            return httpx.Response(200, json=[])

        dc = mk(h)
        self.assertIsNone(dc.auth_ok)
        self.assertTrue(dc.configured)
        await dc.get_json("/api/m3u/accounts/")
        self.assertIs(dc.auth_ok, True)
        state["pw_ok"] = False
        with self.assertRaises(httpx.HTTPStatusError):
            await dc.token(force=True)
        self.assertIs(dc.auth_ok, False)
        self.assertIsNone(dc.down_since)  # a 401 is an answer: still reachable
        await dc.close()

    async def test_down_keeps_unknown(self):
        def h(req):
            raise httpx.ConnectError("refused")

        dc = mk(h)
        with self.assertRaises(httpx.ConnectError):
            await dc.token()
        self.assertIsNone(dc.auth_ok)
        self.assertIsNotNone(dc.down_since)
        await dc.close()

    def test_not_configured(self):
        self.assertFalse(Dispatcharr("", "", "").configured)
        self.assertFalse(Dispatcharr("http://dc", "u", "").configured)


class Setup(unittest.TestCase):
    def st(self, down=None, auth=None, conf=True, tmdb=False):
        s = Stats.__new__(Stats)
        s.s = SimpleNamespace(dc=SimpleNamespace(down_since=down, auth_ok=auth, configured=conf),
                              tmdb=SimpleNamespace(on=tmdb))
        return s

    def test_all_good(self):
        r = self.st(auth=True, tmdb=True)._setup({"ok": True}, 300)
        self.assertEqual(r, {"configured": True, "reach": True, "auth": True, "tmdb": True, "channels": 300})

    def test_auth_refused(self):
        r = self.st(auth=False)._setup({"ok": False}, None)
        self.assertEqual((r["reach"], r["auth"], r["tmdb"], r["channels"]), (True, False, False, None))

    def test_down(self):
        r = self.st(down=time.time(), auth=True)._setup({"ok": False}, 12)
        self.assertEqual((r["reach"], r["auth"], r["channels"]), (False, None, 12))  # old auth not shown as ok

    def test_not_configured(self):
        r = self.st(conf=False)._setup(None, None)
        self.assertEqual((r["configured"], r["reach"], r["auth"]), (False, False, None))

    def test_empty_channels(self):
        self.assertEqual(self.st(auth=True)._setup({"ok": True}, 0)["channels"], 0)


if __name__ == "__main__":
    unittest.main()
