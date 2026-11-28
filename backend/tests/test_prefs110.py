"""dev110 (F2): new per-profile prefs: avOffsetMs (audio delay), webText (web text size), chanOrder (custom channel
order of Favourites / collections). Validation, PUT per profile, kid profiles may set them, export/import round trip.
No network."""
import json
import unittest

from zapp import profiles

import test_profiles
import test_state

_A = test_profiles.Api
_S = test_state.Api

U1, U2, U3 = "a1b2-c3", "d4e5-f6", "0fe1-77"


class Clean(unittest.TestCase):
    def test_av_offset(self):
        for ok in (0, 50, 250, 500):
            self.assertEqual(profiles.clean_prefs({"avOffsetMs": ok}), {"avOffsetMs": ok})
        for bad in (-50, 25, 550, 1.5, "100", True, None):
            self.assertIsNone(profiles.clean_prefs({"avOffsetMs": bad}), bad)

    def test_web_text(self):
        for ok in ("s", "m", "l", "xl"):
            self.assertEqual(profiles.clean_prefs({"webText": ok}), {"webText": ok})
        for bad in ("xxl", 1, None, ["m"]):
            self.assertIsNone(profiles.clean_prefs({"webText": bad}), bad)

    def test_chan_order(self):
        v = profiles.clean_prefs({"chanOrder": {"fav": [U1, U2, U1], "n:sports": [U3], "n:empty": []}})
        self.assertEqual(v, {"chanOrder": {"fav": [U1, U2], "n:sports": [U3]}})  # dedupe, empty dropped
        self.assertEqual(profiles.clean_prefs({"chanOrder": {}}), {"chanOrder": {}})
        for bad in ({"x": [U1]}, {"fav": U1}, {"fav": ["bad uuid"]}, {"n:": [U1]}, {"n:" + "x" * 65: [U1]},
                    {"n:a\nb": [U1]}, {"fav": [U1] * 0 + ["u"] * 501}, [U1]):
            self.assertIsNone(profiles.clean_prefs({"chanOrder": bad}), str(bad)[:40])
        many = {f"n:c{i}": [U1] for i in range(profiles.ORDER_KEYS + 1)}
        self.assertIsNone(profiles.clean_prefs({"chanOrder": many}))

    def test_night_unchanged(self):
        self.assertEqual(profiles.clean_prefs({"night": "night"}), {"night": "night"})
        self.assertIsNone(profiles.clean_prefs({"night": ["night"]}))
        self.assertIsNone(profiles.clean_prefs({"night": "off", "avOffsetMs": 3}))  # one bad key: all refused


class Route(unittest.TestCase):
    KEYS, setUp, tearDown, add = _A.KEYS, _A.setUp, _A.tearDown, _A.add

    def test_put_merge_per_profile(self):
        r = self.c.put("/api/profiles/prefs", json={"avOffsetMs": 150, "webText": "l"})
        self.assertEqual(r.json(), {"prefs": {"avOffsetMs": 150, "webText": "l"}})
        r = self.c.put("/api/profiles/prefs", json={"chanOrder": {"fav": [U2, U1]}})
        self.assertEqual(r.json()["prefs"], {"avOffsetMs": 150, "webText": "l", "chanOrder": {"fav": [U2, U1]}})
        self.assertEqual(self.c.put("/api/profiles/prefs", json={"avOffsetMs": 600}).status_code, 400)
        b = self.add("B")["id"]
        self.assertEqual(self.c.get("/api/profiles/prefs", headers={"X-Zapp-Profile": str(b)}).json()["prefs"], {})
        fresh = profiles.Profiles(self.conn)  # restart: from meta
        self.assertEqual(fresh.prefs_of(1)["chanOrder"], {"fav": [U2, U1]})


class StateRoundTrip(unittest.TestCase):
    KEYS, setUp, tearDown, export, imp = getattr(_S, "KEYS", ()), _S.setUp, _S.tearDown, _S.export, _S.imp

    def test_export_import(self):
        p = {"night": "subtle", "avOffsetMs": 200, "webText": "xl", "chanOrder": {"fav": [U1], "n:news": [U3, U2]}}
        self.pr.set_prefs(1, p)
        d = self.export().json()
        self.assertEqual(d["data"]["profiles"][0]["prefs"], p)
        self.conn.execute("DELETE FROM meta WHERE key = 'prefs'")
        self.conn.commit()
        self.pr.prefs.clear()
        self.assertEqual(self.imp(d, "merge").status_code, 200)
        self.assertEqual(self.pr.prefs_of(1), p)
        bad = json.loads(json.dumps(d))
        bad["data"]["profiles"][0]["prefs"]["avOffsetMs"] = -100
        self.assertEqual(self.imp(bad).status_code, 400)


del _A, _S

if __name__ == "__main__":
    unittest.main()
