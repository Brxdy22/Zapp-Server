"""1.1-dev12 ADB helper keepalive: helperKeepalive validator (400 on bad), config on the jobs poll (204 only when off
and no jobs; ETag busted by a config / busy change), busy list from stream requests, heartbeat allow-list with the new
optional fields (ip / mac still refused), values kept in meta across a restart, admin view fields."""
import json
import time
import unittest

from zapp import devices, helper, settings

from test_helper9 import Base, J

KA = {"enabled": True, "intervalMin": 15, "quiet": None}


class Validator(unittest.TestCase):
    def test_ok_and_bad(self):
        ok = settings.ka_ok
        for v in ({}, KA, {"enabled": False}, {"intervalMin": 5}, {"intervalMin": 60},
                  {"quiet": {"from": "22:00", "to": "07:00"}}, {"quiet": {"from": "01:00", "to": "05:30"}}):
            self.assertTrue(ok(v), v)
        for v in (None, [], "on", {"enabled": 1}, {"enabled": "true"}, {"intervalMin": 7}, {"intervalMin": 15.0},
                  {"intervalMin": True}, {"intervalMin": 1}, {"quiet": {"from": "22:00"}}, {"quiet": "22-07"},
                  {"quiet": {"from": "24:00", "to": "07:00"}}, {"quiet": {"from": "7:00", "to": "08:00"}},
                  {"quiet": {"from": "22:00", "to": "22:00"}}, {"quiet": {"from": "22:00", "to": "07:00", "x": 1}},
                  {"enabled": True, "ip": "192.0.2.1"}):
            self.assertFalse(ok(v), v)
        self.assertEqual(settings.clean({"helperKeepalive": {"enabled": True}}),
                         {"helperKeepalive": {"enabled": True, "intervalMin": 15, "quiet": None}})
        self.assertIsNone(settings.clean({"helperKeepalive": {"intervalMin": 3}}))


class Keepalive(Base):
    def setUp(self):
        super().setUp()
        self.did, self.dh = self.pair()
        self.hh = self.token()

    def put(self, v, code=200):
        r = self.web.put("/api/settings", json={"helperKeepalive": v})
        self.assertEqual(r.status_code, code, r.text)
        return r

    def test_settings_put_get(self):
        g = self.web.get("/api/settings").json()["settings"]["helperKeepalive"]
        self.assertEqual(g, {"enabled": False, "intervalMin": 15, "quiet": None})
        self.put({"enabled": True, "intervalMin": 30, "quiet": {"from": "23:00", "to": "06:30"}})
        self.put({"intervalMin": 20}, 400)
        self.put({"enabled": "yes"}, 400)
        g = self.web.get("/api/settings").json()["settings"]["helperKeepalive"]
        self.assertEqual(g, {"enabled": True, "intervalMin": 30, "quiet": {"from": "23:00", "to": "06:30"}})
        self.assertEqual(self.web.get("/api/helper").json()["keepalive"], g)

    def test_config_delivery_and_etag(self):
        self.assertEqual(self.cli.get(J, headers=self.hh).status_code, 204)  # off + no jobs: unchanged
        self.put(KA)
        r = self.cli.get(J, headers=self.hh)
        self.assertEqual(r.status_code, 200)
        c = r.json()["config"]
        self.assertEqual(r.json()["jobs"], [])
        self.assertEqual(set(c), {"keepalive", "busy"})
        self.assertEqual(c["keepalive"]["enabled"], True)
        self.assertEqual(c["keepalive"]["interval_min"], 15)
        self.assertIsNone(c["keepalive"]["quiet"])
        self.assertIsInstance(c["keepalive"]["utc_offset_min"], int)
        self.assertEqual(c["busy"], [])
        tag = r.headers["etag"]
        self.assertEqual(self.cli.get(J, headers={**self.hh, "If-None-Match": tag}).status_code, 304)
        self.put({**KA, "quiet": {"from": "22:00", "to": "07:00"}})  # config change busts the 304
        r = self.cli.get(J, headers={**self.hh, "If-None-Match": tag})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["config"]["keepalive"]["quiet"], {"from": "22:00", "to": "07:00"})
        tag = r.headers["etag"]
        self.cli.get("/api/live/5/index.m3u8", headers=self.dh)  # the TV plays: busy list changes
        r = self.cli.get(J, headers={**self.hh, "If-None-Match": tag})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["config"]["busy"], [self.did])
        self.put({"enabled": False})  # off again: 204 = off for the helper
        self.assertEqual(self.cli.get(J, headers=self.hh).status_code, 204)

    def test_old_helper_shape_kept(self):
        self.put(KA)
        b = self.cli.get(J, headers=self.hh).json()
        self.assertEqual(set(b), {"jobs", "poll", "config"})
        self.assertNotIn("192.0.2", json.dumps(b))

    def test_busy_from_streams(self):
        d = self.d
        now = time.time()
        for p, want in (("/api/live/3/index.m3u8", True), ("/api/live/3/12.ts", True), ("/api/live/3/info", False),
                        ("/api/logo/3", False), ("/api/vod/poster/1", False), ("/api/vod/movies/1/play", True),
                        ("/api/vod/episodes/2/hls/copy/3.ts", True), ("/api/dvr/4/play", True),
                        ("/api/vod/src/abc", True), ("/api/playback", True), ("/api/live/3/release", False),
                        ("/api/guide", False)):
            self.assertEqual(devices.streaming(p), want, p)
        d.stream_seen(self.did, now - 10)
        d.stream_seen(999, now)  # unknown device: ignored
        self.assertEqual(d.busy(now), [self.did])
        self.assertEqual(d.busy(now + devices.BUSY_FOR), [])  # stale after ~2 min
        self.assertEqual(d.streamed, {})
        # a logo / guide fetch by the TV never marks it busy, a segment does
        self.cli.get("/api/logo/1", headers=self.dh)
        self.assertEqual(d.busy(), [])
        self.cli.get("/api/live/1/0.ts", headers=self.dh)
        self.assertEqual(d.busy(), [self.did])
        # a web session (no device token) never marks anything busy
        d.streamed.clear()
        self.cli.get("/api/live/1/0.ts")
        self.assertEqual(d.busy(), [])

    def test_heartbeat_new_fields(self):
        now = time.time()
        ok = {"device_id": self.did, "reachable": True, "last_adb_ok": now - 5, "kind": "fire",
              "last_probe": now - 5, "detail": "ok"}
        self.assertEqual(self.hello(self.hh, [ok]).status_code, 204)
        for d in helper.DETAILS:
            self.assertEqual(self.hello(self.hh, [{**ok, "detail": d}]).status_code, 204, d)
        for s in helper.SKIPS:
            self.assertEqual(self.hello(self.hh, [{**ok, "skip": s}]).status_code, 204, s)
        for extra in ({"ip": "192.0.2.10"}, {"host": "tv.local"}, {"mac": "00:00:00:00:00:00"}, {"port": 5555},
                      {"detail": "connected to 192.0.2.10:5555"}, {"detail": 3}, {"skip": "sleeping"},
                      {"last_probe": "yesterday"}, {"last_probe": now + 10 ** 7}, {"last_probe": True},
                      {"serial": "x"}):
            self.assertEqual(self.hello(self.hh, [{**ok, **extra}]).status_code, 400, extra)
        self.assertEqual(self.hello(self.hh, [{**ok, "skip": "playing"}]).status_code, 204)
        tv = self.web.get("/api/helper").json()["helper"]["tvs"][0]
        self.assertEqual((tv["detail"], tv["skip"], tv["reachable"]), ("ok", "playing", True))
        self.assertAlmostEqual(tv["last_probe"], now - 5, places=3)

    def test_tvs_kept_across_restart(self):
        now = time.time()
        t = {"device_id": self.did, "reachable": True, "last_adb_ok": now - 60, "kind": "android",
             "last_probe": now - 60, "detail": "ok"}
        self.assertEqual(self.hello(self.hh, [t]).status_code, 204)
        self.h._write(helper.TVS_KEY)  # the background write, run now
        raw = self.conn.execute("SELECT value FROM meta WHERE key=?", (helper.TVS_KEY,)).fetchone()[0]
        self.assertNotIn("192.0.2", raw)
        h2 = helper.Helper(self.conn, self.d, self.set)
        self.assertEqual(h2.tv(self.did)["detail"], "ok")
        self.assertTrue(h2.tv(self.did)["reachable"])
        # junk in meta is dropped, never trusted
        self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                          (helper.TVS_KEY, json.dumps({str(self.did): {"reachable": "yes", "ip": "x"}, "x": 1})))
        self.assertEqual(helper.Helper(self.conn, self.d, self.set).tvs, {})

    def test_view_busy_only_when_on(self):
        self.d.stream_seen(self.did)
        self.assertEqual(self.web.get("/api/helper").json()["busy"], [])
        self.put(KA)
        self.assertEqual(self.web.get("/api/helper").json()["busy"], [self.did])

    def test_helper_token_cannot_put_settings(self):
        r = self.cli.put("/api/settings", headers=self.hh, json={"helperKeepalive": KA})
        self.assertEqual(r.status_code, 403)
        r = self.cli.put("/api/settings", headers=self.dh, json={"helperKeepalive": KA})
        self.assertIn(r.status_code, (401, 403))

    def test_utc_offset(self):
        self.assertTrue(-1440 < helper.utc_offset_min(time.time()) < 1440)


if __name__ == "__main__":
    unittest.main()
