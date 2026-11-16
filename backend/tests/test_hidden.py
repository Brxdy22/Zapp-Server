"""Hidden channels / groups per profile: the filtered list, the hide-everything guard, routes, backup round
trip, profile scoping. No network."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from zapp import db, hidden, state
from zapp.hidden import Hidden, empties, visible

DATA = {"channels": [{"id": 1, "group_id": 10, "name": "A"}, {"id": 2, "group_id": 10, "name": "B"},
                     {"id": 3, "group_id": 20, "name": "C"}],
        "groups": [{"id": 10, "name": "News"}, {"id": 20, "name": "Kids"}]}


class Pure(unittest.TestCase):
    def test_visible(self):
        self.assertIs(visible(DATA, set(), set()), DATA)
        v = visible(DATA, {1}, set())
        self.assertEqual([c["id"] for c in v["channels"]], [2, 3])
        v = visible(DATA, {3}, set())
        self.assertEqual([g["id"] for g in v["groups"]], [10])  # emptied group drops too
        v = visible(DATA, set(), {10})
        self.assertEqual(([c["id"] for c in v["channels"]], [g["id"] for g in v["groups"]]), ([3], [20]))

    def test_empties(self):
        self.assertFalse(empties(DATA["channels"], {1, 2}, set()))
        self.assertTrue(empties(DATA["channels"], {3}, {10}))
        self.assertFalse(empties([], {1}, set()))


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = db.connect(Path(self.tmp.name))
        self.h = Hidden(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_per_profile_and_guard(self):
        ch = DATA["channels"]
        self.assertTrue(self.h.set(1, "channel", 1, True, ch))
        self.assertTrue(self.h.set(1, "group", 20, True, ch))
        self.assertFalse(self.h.set(1, "channel", 2, True, ch))  # the last one: refused
        self.assertEqual(self.h.marks(1), ({1}, {20}))
        self.assertEqual(self.h.marks(2), (set(), set()))  # other profile untouched
        self.assertIsNone(self.h.body(DATA, 2))
        v = self.h.view(DATA, 1)
        self.assertEqual([c["id"] for c in v["channels"]], [2])
        self.assertIs(self.h.view(DATA, 1), v)  # stable: search caches on it
        b = self.h.body(DATA, 1)
        self.assertIs(self.h.body(DATA, 1), b)
        self.assertTrue(self.h.set(1, "channel", 1, False, ch))
        self.assertEqual(self.h.marks(1), (set(), {20}))

    def test_backup_round_trip(self):
        self.h.set(1, "channel", 2, True, DATA["channels"])
        self.h.set(1, "group", 20, True, DATA["channels"])
        out = state._profile_data(self.conn, 1)
        self.assertEqual(out["hidden"], {"channels": [2], "groups": [20]})
        self.assertEqual(hidden.clean_marks(out["hidden"]), {"channels": [2], "groups": [20]})
        self.assertIsNone(hidden.clean_marks(None))
        for bad in ([1], {"channels": "x"}, {"channels": [0]}, {"groups": [True]}):
            with self.assertRaises(ValueError):
                hidden.clean_marks(bad)
        hidden.apply_marks(self.conn, 3, {"channels": [7], "groups": []}, False)
        self.h.reload()
        self.assertEqual(self.h.marks(3), ({7}, set()))


if __name__ == "__main__":
    unittest.main()
