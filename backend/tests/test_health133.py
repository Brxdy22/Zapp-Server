"""Settings > account health: memory only, names / states / short texts, admin only."""
import unittest

from zapp import sources as zsrc, vod as zvod

from test_vodslow131 import run


class Health(unittest.TestCase):
    def test_rows(self):
        async def f(v, s, opens):
            provs = [{"id": i, "name": f"P{i}"} for i in (1, 2, 3, 4)]
            v.note_health(1, "ok")
            v._note_refused(2, 458)
            v.note_health(3, "slow", "2 stalls in 120 s")
            v.note_health(3, "ok")
            rows = {r["name"]: r for r in zsrc.health_rows(provs, v)}
            self.assertEqual([rows[f"P{i}"]["state"] for i in (1, 2, 3, 4)], ["ok", "refused", "slow", "unknown"])
            self.assertEqual(rows["P2"]["error"], "upstream 458")
            later = zvod.time.time() + zvod.REFUSED_KEEP + 1
            self.assertEqual(zsrc.health_rows(provs, v, later)[1]["state"], "unknown")
        run(f, [])

    def test_route_is_admin_only(self):
        self.assertIn("/api/vod/health", [p for p, _, _ in zsrc.ROUTES])


if __name__ == "__main__":
    unittest.main()
