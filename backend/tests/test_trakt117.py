"""dev117: the Trakt client secret is optional (public / PKCE app). PUT with the id alone works (id still checked);
with no secret, device/token, refresh (oauth/token) and revoke bodies never carry a client_secret field; with a
secret everything is as in dev116. GET never returns id / secret."""
import asyncio
import json
import time

from zapp import scrobble
from zapp.scrobble import Scrobble, ok_app

from test_trakt116 import ACC, CID, REF, SEC, Base


def bodies(fake, path):
    return [r[3] for r in fake.reqs if r[1] == path]


class OkApp(Base):
    def test_ok_app(self):
        self.assertTrue(ok_app(CID))
        self.assertTrue(ok_app(CID, ""))
        self.assertTrue(ok_app(CID, SEC))
        for cid, sec in (("short", ""), ("", ""), (CID, "x"), (CID, None), (None, ""), (CID, "bad secret!" * 3)):
            self.assertFalse(ok_app(cid, sec), (cid, sec))


class IdOnly(Base):
    async def put(self, body):
        return await scrobble.app_route(self.req(method="PUT", body=json.dumps(body).encode()))

    async def test_put_id_only(self):
        for body in ({"id": CID}, {"id": CID, "secret": ""}, {"id": CID, "secret": None}, {"id": f" {CID} ", "secret": "  "}):
            r = await self.put(body)
            self.assertEqual(r.status_code, 200, body)
            self.assertEqual(json.loads(r.body), {"set": True, "provider": "trakt"})
            self.assertNotIn(CID.encode(), r.body)
            self.assertEqual(self.tr.app, {"id": CID, "secret": ""})
        self.assertEqual(Scrobble(self.conn, self.st).app, {"id": CID, "secret": ""})  # survives a restart
        for body in ({"id": "short"}, {"id": "", "secret": SEC}, {"secret": SEC}, {"id": CID, "secret": 5},
                     {"id": CID, "secret": "x"}):
            self.assertEqual((await self.put(body)).status_code, 400, body)
        self.assertTrue(self.tr.on)
        r = await self.put({"id": ""})  # id '' + no secret clears
        self.assertFalse(json.loads(r.body)["set"])
        self.assertFalse(self.tr.on)

    async def test_old_row_with_secret_still_reads(self):
        self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('trakt.app', ?)",
                          (json.dumps({"id": CID, "secret": SEC}),))
        self.assertEqual(Scrobble(self.conn, self.st).app, {"id": CID, "secret": SEC})
        self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('trakt.app', ?)", (json.dumps({"id": CID}),))
        self.assertEqual(Scrobble(self.conn, self.st).app, {"id": CID, "secret": ""})

    async def test_secret_dropped_keeps_links(self):
        self.tr.set_app(CID, SEC)
        self.link_now()
        self.tr.set_app(CID, "")  # same id, secret removed: links kept
        self.assertIn(1, self.tr.toks)

    async def flow(self, sec):
        self.tr.set_app(CID, sec)
        await self.tr.link(1)
        for _ in range(60):
            if 1 in self.tr.toks:
                break
            await asyncio.sleep(0.1)
        self.assertIn(1, self.tr.toks)
        dev = bodies(self.fake, "/oauth/device/token")[-1]
        self.tr._save(1, {"access": ACC, "refresh": REF, "expires": time.time() + 60}, "viewer")  # inside the margin
        self.assertTrue(await self.tr.token(1))
        ref = bodies(self.fake, "/oauth/token")[-1]
        await scrobble.link_route(self.req(method="DELETE"))
        await asyncio.sleep(0.05)
        rev = bodies(self.fake, "/oauth/revoke")[-1]
        return dev, ref, rev

    async def test_bodies_without_secret(self):
        dev, ref, rev = await self.flow("")
        self.assertEqual(dev, {"code": "devcode-XYZ", "client_id": CID})
        self.assertEqual(ref, {"refresh_token": REF, "client_id": CID, "redirect_uri": "urn:ietf:wg:oauth:2.0:oob",
                               "grant_type": "refresh_token"})
        self.assertEqual(rev["client_id"], CID)
        for b in (dev, ref, rev):
            self.assertNotIn("client_secret", b)
        self.assertEqual(bodies(self.fake, "/oauth/device/code")[-1], {"client_id": CID})

    async def test_bodies_with_secret_unchanged(self):
        dev, ref, rev = await self.flow(SEC)
        self.assertEqual(dev, {"code": "devcode-XYZ", "client_id": CID, "client_secret": SEC})
        self.assertEqual(ref, {"refresh_token": REF, "client_id": CID, "client_secret": SEC,
                               "redirect_uri": "urn:ietf:wg:oauth:2.0:oob", "grant_type": "refresh_token"})
        self.assertEqual(rev["client_secret"], SEC)


if __name__ == "__main__":
    import unittest

    unittest.main()
