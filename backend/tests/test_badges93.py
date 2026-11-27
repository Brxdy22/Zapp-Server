"""dev93 tile badges: "Subs" (probe saw a text subtitle track -> flag SUB -> card sb) and "New" (added lately, not
the first import -> card nw) on shelf cards and the Movies / Series grid. Index / in-memory data only. No network."""
import json
import unittest

from zapp import quality as zq
from zapp.playback import is_new, recent_cutoff

from test_quality import info
from test_shelves import NOW, Base


class SubsFlag(unittest.TestCase):
    def test_text_subs_only(self):
        i = info()
        i["tracks"]["subs"] = [{"i": 0, "text": False}]  # image subs (PGS): the player cannot show them
        self.assertEqual(zq.flags(i), [])
        i["tracks"]["subs"].append({"i": 1, "text": True})
        self.assertEqual(zq.flags(i), ["SUB"])
        self.assertEqual(zq.flags(info(h=2160, w=3840, ch=6)), ["4K", "5.1"])  # no subs: no flag
        self.assertEqual(zq.page(("4K", "SUB")), ["4K", "SUB"])
        self.assertEqual(zq.tile(("SUB",)), [])  # never one of the 2 quality chips

    def test_card_sb(self):
        q = zq.Quality.__new__(zq.Quality)
        q.map = {("movie", 1): ("SUB",), ("movie", 2): ("4K",)}
        self.assertEqual(q.apply({"id": 1}, "movie", 1), {"id": 1, "sb": 1})
        self.assertNotIn("sb", q.apply({"id": 2}, "movie", 2))

    def test_is_new(self):
        cut = recent_cutoff(NOW - 100 * 86400, NOW)
        self.assertTrue(is_new(NOW - 86400, cut))
        self.assertFalse(is_new(NOW - 30 * 86400, cut))
        self.assertFalse(is_new(None, cut))
        self.assertFalse(is_new(NOW, None))
        first = recent_cutoff(NOW - 86400, NOW)  # whole catalog imported yesterday: nothing is "new"
        self.assertFalse(is_new(NOW - 86400, first))


class NewBadge(Base):
    async def test_shelf_and_grid(self):
        self.conn.execute("UPDATE movies SET added = ? WHERE id = 6", (NOW - 86400,))
        self.conn.commit()
        self.m._bump(True)
        items = {x["id"]: x for x in (await self.get("new"))["items"] if x["kind"] == "movie"}
        self.assertEqual(items[6].get("nw"), 1)
        self.assertNotIn("nw", items[1])
        g = {x["id"]: x for x in json.loads(self.m.list(sort="added").raw)["items"]}
        self.assertEqual(g[6].get("nw"), 1)
        self.assertNotIn("nw", g[2])


if __name__ == "__main__":
    unittest.main()
