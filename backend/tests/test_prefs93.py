"""dev93: per-profile player prefs (night mode preset): validation, per-profile storage, in GET /api/profiles,
survives a restart (meta row), dropped with the profile, open to non-admins and kid profiles. No network."""
import unittest

from zapp import auth, kids, profiles

import test_profiles

_A = test_profiles.Api


class Prefs(unittest.TestCase):
    KEYS, setUp, tearDown, add = _A.KEYS, _A.setUp, _A.tearDown, _A.add  # Api's fixture, not its tests

    def test_get_put_per_profile(self):
        self.assertEqual(self.c.get("/api/profiles/prefs").json(), {"prefs": {}})
        self.assertEqual(self.c.get("/api/profiles").json()["prefs"], {})
        r = self.c.put("/api/profiles/prefs", json={"night": "balanced"})
        self.assertEqual(r.json(), {"prefs": {"night": "balanced"}})
        b = self.add("B")["id"]
        hb = {"X-Zapp-Profile": str(b)}
        self.assertEqual(self.c.get("/api/profiles/prefs", headers=hb).json()["prefs"], {})  # own per profile
        self.c.put("/api/profiles/prefs", json={"night": "night"}, headers=hb)
        self.assertEqual(self.c.get("/api/profiles", headers=hb).json()["prefs"], {"night": "night"})
        self.assertEqual(self.c.get("/api/profiles").json()["prefs"], {"night": "balanced"})
        # restart: read back from meta
        fresh = profiles.Profiles(self.conn)
        self.assertEqual((fresh.prefs_of(1), fresh.prefs_of(b)), ({"night": "balanced"}, {"night": "night"}))
        # delete drops it
        self.assertEqual(self.c.delete(f"/api/profiles/{b}").status_code, 200)
        self.assertNotIn(b, self.pr.prefs)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM meta WHERE key = ?", (f"p{b}/prefs",)).fetchone())

    def test_validation(self):
        for bad in ({}, {"night": "loud"}, {"night": 1}, {"other": "off"}, [], "x"):
            self.assertEqual(self.c.put("/api/profiles/prefs", json=bad).status_code, 400, bad)
        self.assertEqual(self.pr.prefs_of(1), {})
        self.assertIsNone(profiles.clean_prefs({"night": "off", "x": 1}))
        self.assertEqual(profiles.clean_prefs({"night": "off"}), {"night": "off"})

    def test_open_to_users_and_kids(self):
        self.assertFalse(auth.admin_only("/api/profiles/prefs", "PUT"))
        self.assertTrue(auth.admin_only("/api/profiles/5", "PUT"))  # the rest stays admin
        self.assertIn("/api/profiles/prefs", kids.ALLOW)


del _A  # not a module attribute: discovery would run Api's tests again

if __name__ == "__main__":
    unittest.main()
