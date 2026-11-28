"""0.6-dev98 DVR fix: the first Record click showed nothing, so the user clicked again and got a duplicate.
Root cause: a fresh "record now" row has no custom_properties.status until Dispatcharr's run_recording writes it,
and normalize() called a status-less row whose start had passed "unknown" -> no guide marker, no live red dot, no
Stop for the 10 s list cache. Now: status-less + window on now = "recording"; POST /api/dvr/record is idempotent
(same channel, active row over the window -> {item, existing: true}, no create) unless confirm; creates run one at
a time (two clicks in flight = one recording). Rows copy the real Dispatcharr shape (microsecond start, task_id,
no status before start, status written by stop)."""
import asyncio
import json
import time
import unittest

from zapp import dvr

import test_dvr97 as t97


def real_row(rid, ch, start, end, status=None):
    """The shape Dispatcharr's list really returns (read from live, values generic)."""
    cp = {"zapp": {"kid_ok": False}, "program": {"title": "Show", "tvg_id": "x.1",
                                                 "start_time": dvr.iso(start - 600) .replace("Z", ".000Z"),
                                                 "end_time": dvr.iso(end).replace("Z", ".000Z"), "description": "d"},
          "poster_logo_id": 37}
    if status:
        cp["status"] = status
    st = dvr.iso(start).replace("Z", ".561132Z")
    return {"id": rid, "start_time": st, "end_time": dvr.iso(end), "task_id": f"dvr-now-{rid}-abc",
            "channel": ch, "custom_properties": cp}


class Normalize(unittest.TestCase):
    def test_statusless_row_on_now_is_recording(self):
        now = time.time()
        r = dvr.normalize(real_row(1, 54315, int(now) - 2, int(now) + 3600), now)
        self.assertEqual((r["status"], r["ch"], r["start"]), ("recording", 54315, int(now) - 2))
        self.assertEqual(dvr.normalize(real_row(2, 5, int(now) + 600, int(now) + 3600), now)["status"], "scheduled")
        self.assertEqual(dvr.normalize(real_row(3, 5, int(now) - 7200, int(now) - 3600), now)["status"], "unknown")
        self.assertEqual(dvr.normalize(real_row(4, 5, int(now) - 2, int(now) + 3600, "stopped"), now)["status"],
                         "stopped")


class Routes(unittest.TestCase):
    KEYS, add, setup_kid = t97.Routes.KEYS, t97.Routes.add, t97.Routes.setup_kid
    setUp, tearDown = t97.Routes.setUp, t97.Routes.tearDown

    def test_record_now_marks_at_once(self):
        r = self.c.post("/api/dvr/record", json={"ch": 1, "end": int(time.time()) + 1800})
        self.assertEqual(r.status_code, 200, r.text)
        it = r.json()["item"]
        self.assertEqual((it["status"], r.json()["existing"]), ("recording", False))
        # the guide header and the recordings list hold it right after the write (dev97: status "unknown" = none)
        self.assertEqual([m[3] for m in json.loads(self.d.marks()[0])], [it["id"]])
        items = self.c.get("/api/dvr/recordings").json()["items"]
        self.assertEqual([(x["id"], x["status"]) for x in items], [(it["id"], "recording")])

    def test_duplicate_record_returns_existing(self):
        now = int(time.time())
        b = {"ch": 1, "start": now + 600, "end": now + 2400, "program": {"title": "Late news"}}
        a = self.c.post("/api/dvr/record", json=b).json()
        n = len(self.dc.recs)
        r = self.c.post("/api/dvr/record", json=b)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["existing"], r.json()["item"]["id"]), (True, a["item"]["id"]))
        self.assertEqual(len(self.dc.recs), n)
        # live Record on the same channel while that programme records (overlap) = the same row
        self.dc.recs[a["item"]["id"]]["start_time"] = dvr.iso(now - 60)
        self.dc.recs[a["item"]["id"]]["custom_properties"]["status"] = "recording"
        r = self.c.post("/api/dvr/record", json={"ch": 1})
        self.assertEqual((r.json()["existing"], r.json()["item"]["id"]), (True, a["item"]["id"]))
        self.assertEqual(len(self.dc.recs), n)
        # another channel, the next programme (touching only) and confirm still create
        self.assertFalse(self.c.post("/api/dvr/record", json={**b, "ch": 3}).json()["existing"])
        self.assertFalse(self.c.post("/api/dvr/record", json={**b, "start": now + 2400, "end": now + 4200}).json()["existing"])
        self.assertFalse(self.c.post("/api/dvr/record", json={**b, "confirm": True}).json()["existing"])
        self.assertEqual(len(self.dc.recs), n + 3)
        # a stopped row does not block a new recording of that window
        rid = self.c.post("/api/dvr/record", json={"ch": 3, "start": now + 5000, "end": now + 6000}).json()["item"]["id"]
        self.assertEqual(self.c.post(f"/api/dvr/{rid}/stop").status_code, 200)
        r = self.c.post("/api/dvr/record", json={"ch": 3, "start": now + 5000, "end": now + 6000}).json()
        self.assertFalse(r["existing"])
        self.assertNotEqual(r["item"]["id"], rid)

    def test_two_clicks_in_flight_make_one_recording(self):
        now = int(time.time())
        orig = self.dc.post

        async def slow(path, json=None, **kw):
            if path == dvr.PATH:
                await asyncio.sleep(0.05)  # Dispatcharr answering slowly: the 2nd click lands meanwhile
            return await orig(path, json=json, **kw)

        self.dc.post = slow
        async def both():
            import httpx
            tr = httpx.ASGITransport(app=self.c.app)
            async with httpx.AsyncClient(transport=tr, base_url="http://t", cookies=self.c.cookies) as c:
                b = {"ch": 1, "start": now + 600, "end": now + 2400}
                return await asyncio.gather(c.post("/api/dvr/record", json=b), c.post("/api/dvr/record", json=b))

        x, y = asyncio.run(both())
        self.assertEqual((x.status_code, y.status_code), (200, 200), (x.text, y.text))
        self.assertEqual(len([c for c in self.dc.calls if c[0] == "POST" and c[1] == dvr.PATH]), 1)
        self.assertEqual(x.json()["item"]["id"], y.json()["item"]["id"])
        self.assertEqual(sorted([x.json()["existing"], y.json()["existing"]]), [False, True])

    def test_stop_drops_mark_at_once(self):
        rid = self.c.post("/api/dvr/record", json={"ch": 1, "end": int(time.time()) + 1800}).json()["item"]["id"]
        self.assertEqual(self.c.post(f"/api/dvr/{rid}/stop").status_code, 200)
        self.assertEqual(json.loads(self.d.marks()[0]), [])
        self.assertEqual(self.c.get("/api/dvr/recordings").json()["items"][0]["status"], "stopped")


if __name__ == "__main__":
    unittest.main()
