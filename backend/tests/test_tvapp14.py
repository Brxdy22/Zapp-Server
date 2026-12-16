"""1.1-dev14: no downgrade option on purpose. An older / same APK stays refused (409) on upload and on a GitHub fetch,
even when a client sends allow_older / force; wrong package stays 400. A TV whose reported app is at or above the
stored APK is never offered or asked to update (single, Update all, GitHub update mode, schedule, helper)."""
import unittest

from zapp import helper as zhelper, tvapp, tvfetch, tvsched

import apkfix
from test_tvapp13 import Base


class NoDowngrade(Base):
    def test_upload_older_or_same_refused_even_with_flag(self):
        self.store("1.2.1", 35)
        for v, code in (("1.2", 34), ("1.1", 31)):
            for extra in ({}, {"allow_older": "1"}, {"force": "1"}):
                r = self.web.post("/api/tvapp", data=extra,
                                  files={"file": ("x.apk", apkfix.apk(code=code, name=v), tvapp.APK_TYPE)})
                self.assertEqual(r.status_code, 409, r.text)
                self.assertIn("older than the stored app", r.json()["error"])
        self.assertEqual((self.s.current["versionName"], self.s.current["versionCode"]), ("1.2.1", 35))
        self.assertIsNone(self.s.previous)
        self.assertFalse(self.s.busy)

    def test_fetch_older_refused_even_with_flag(self):
        self.store("1.2.1", 35)
        for body in ({"tag": "v1.2"}, {"tag": "v1.2", "allow_older": True}, {"tag": "v1.2.1", "force": True}):
            r = self.web.post("/api/tvapp/fetch", json=body)
            self.assertEqual((r.status_code, r.json()["error"]), (409, tvfetch.OLDER))
        self.assertEqual(self.s.current["versionName"], "1.2.1")

    def test_wrong_package_still_400(self):
        self.store("1.2", 34)
        r = self.web.post("/api/tvapp", data={"allow_older": "1"},
                          files={"file": ("x.apk", apkfix.apk(package="com.example.other", code=40, name="1.4"),
                                          tvapp.APK_TYPE)})
        self.assertEqual(r.status_code, 400)
        self.assertIn("expected com.brxdy22.zapp", r.json()["error"])

    def test_releases_list_marks_older_and_stored(self):
        self.store("1.2.1", 35)
        items = {i["tag"]: i for i in self.web.get("/api/tvapp/releases").json()["items"]}
        self.assertEqual((items["v1.2.1"]["stored"], items["v1.2"]["newer"], items["v1.3"]["newer"]), (True, False, True))


class TvNewerSkip(Base):
    def add_tv(self, app):
        code, _ = self.d.start()
        did = self.d.approve(code, "TV " + app)["id"]
        self.d.meta[did]["app"] = app
        return did

    def test_tv_at_or_above_stored_never_asked(self):
        self.store("1.2", 34)
        new, same, old = self.add_tv("1.2.1"), self.add_tv("1.2"), self.add_tv("1.1")
        for did in (new, same):
            self.assertIsNone(self.d.available(did))
            self.assertIsNone(self.d.request_update(did))
            self.assertIsNone(tvapp.offer(self.d, did))
            self.assertFalse(self.d.upd.get(did))
        self.assertEqual(self.d.available(old), "1.2")
        self.assertEqual(self.d.update_all(), 1)  # only the older TV
        self.assertEqual(set(k for k, x in self.d.upd.items() if x), {old})
        rows = {r["id"]: r for r in self.d.list()}
        self.assertEqual((rows[new]["available"], rows[same]["available"], rows[old]["available"]), (None, None, "1.2"))

    def test_github_update_mode_and_schedule_skip_newer_tv(self):
        self.store("1.2", 34)
        new = self.add_tv("1.3")
        self.assertEqual(self.f.request_older(), 0)
        res = tvsched.Scheduler(self.conn, self.d, self.set).run()
        self.assertEqual(res["requested"], 0)
        self.assertFalse(self.d.upd.get(new))

    def test_helper_refuses_newer_tv(self):
        self.store("1.2", 34)
        new = self.add_tv("1.2.1")
        hp = zhelper.Helper(self.conn, self.d) if hasattr(zhelper, "Helper") else None
        if hp is None:
            self.skipTest("no helper class")
        self.d.helper = hp
        hp.th = "x"
        job, err = hp.start(new)
        self.assertIsNone(job)
        self.assertEqual(err, (409, "no newer app"))


if __name__ == "__main__":
    unittest.main()
