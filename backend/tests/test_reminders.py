"""dev65 /api/reminders (default profile's reminders, shared + Dispatcharr-synced)."""
import tempfile
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from zapp import auth, db, main, profiles
from zapp.sync import FavSync

FUT = 4_000_000_000


class Api(unittest.TestCase):
    KEYS = ("db", "auth", "profiles", "sync")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = c = db.connect(Path(self.tmp.name))
        st = main._inner.state
        st.db = c
        st.auth = auth.Auth(c, required=False)
        st.profiles = self.pr = profiles.Profiles(c)
        st.sync = self.sy = FavSync(None, c, "off")  # off: no Dispatcharr push in tests
        self.c = TestClient(main.app)

    def tearDown(self):
        for k in self.KEYS:
            if hasattr(main._inner.state, k):
                delattr(main._inner.state, k)
        self.conn.close()
        self.tmp.cleanup()

    def test_add_list_delete(self):
        self.assertEqual(self.c.get("/api/reminders").json()["rows"], [])
        r = self.c.post("/api/reminders", json={"add": [[7, FUT, FUT + 60, "Show", "Chan"], [8, 10, 20, "past", ""],
                                                        ["x"]]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["rows"], [[7, FUT, FUT + 60, "Show", "Chan"]])  # past + bad rows dropped
        r = self.c.post("/api/reminders", json={"del": [f"7:{FUT}"]})
        self.assertEqual(r.json()["rows"], [])

    def test_bad_body_and_other_profiles(self):
        self.assertEqual(self.c.post("/api/reminders", content=b"[]").status_code, 400)
        self.assertEqual(self.c.post("/api/reminders", json={"del": [1]}).status_code, 400)
        b = self.c.post("/api/profiles", json={"name": "Two"}).json()["profile"]["id"]
        self.assertEqual(self.c.get("/api/reminders", headers={"X-Zapp-Profile": str(b)}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
