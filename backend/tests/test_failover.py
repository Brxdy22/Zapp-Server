"""Live upstream failover: silence (not elapsed time) decides, retry ladder with a Retry-After floor, admin next
stream once per outage after the external watcher window, one connection at a time. No network."""
import asyncio
import time
import unittest
from unittest import mock

from zapp import live
from zapp.live import LADDER, NEXT_AFTER, SILENCE, SILENCE_FIRST, Remux, retry_wait, silence_act


class Pure(unittest.TestCase):
    def test_ladder(self):
        self.assertEqual([retry_wait(t) for t in (1, 2, 3, 4)], [1, 2, 4, 8])
        self.assertEqual(retry_wait(9), 8)
        self.assertEqual(retry_wait(0), 1)

    def test_retry_after_floor(self):
        self.assertEqual(retry_wait(1, "3"), 3)
        self.assertEqual(retry_wait(1, "60"), 3)  # clamped: never a long hold
        self.assertEqual(retry_wait(1, "0"), 1)
        self.assertEqual(retry_wait(4, "2"), 8)  # ladder wins when longer
        self.assertEqual(retry_wait(2, "soon"), 2)
        self.assertEqual(retry_wait(2, None), 2)

    def test_silence(self):
        self.assertEqual(silence_act(5, 5, False, True, False), "wait")
        self.assertEqual(silence_act(SILENCE, SILENCE, False, True, False), "reconnect")
        self.assertEqual(silence_act(SILENCE_FIRST - 1, SILENCE_FIRST - 1, True, True, False), "wait")  # fresh: own window
        self.assertEqual(silence_act(SILENCE_FIRST, SILENCE_FIRST, True, True, False), "reconnect")

    def test_next_after_watcher_window(self):
        self.assertGreater(NEXT_AFTER, 30)  # external VPN/failover watcher window: never act first
        self.assertEqual(silence_act(NEXT_AFTER - 1, 2, False, True, False), "wait")
        self.assertEqual(silence_act(NEXT_AFTER, 2, False, True, False), "next")
        self.assertEqual(silence_act(NEXT_AFTER, 2, False, True, True), "wait")  # once per outage
        self.assertEqual(silence_act(NEXT_AFTER, 2, False, False, False), "wait")  # no admin / off


class FakeDc:
    def __init__(self, code=200):
        self.posts = []
        self.code = code

    async def post(self, path, **kw):
        self.posts.append(path)
        return type("R", (), {"status_code": self.code})()

    async def get_json(self, path, **kw):
        return {"clients": []}


def job(dc):
    j = Remux.__new__(Remux)
    j.dc, j.uuid, j.name, j.ua = dc, "u1", "t", "ua"
    j.last_byte, j.quiet_since, j.switched, j.can_next, j.reconnecting = 0.0, None, False, True, False
    j.out = []

    async def write(b):
        j.out.append(b)
    j._write = write
    return j


async def chunks(seq):
    for c in seq:
        if c is None:
            await asyncio.sleep(3600)  # silence: the connection stays open, nothing arrives
        yield c


FAST = dict(POLL=0.01, SILENCE=0.08, SILENCE_FIRST=0.15, NEXT_AFTER=0.3)


class Read(unittest.TestCase):
    def run_read(self, seq, dc, had=True, **over):
        j = job(dc)
        with mock.patch.multiple(live, **{**FAST, **over}):
            t = time.time()
            asyncio.run(asyncio.wait_for(j._read(chunks(seq), had, lambda: False), 5))
        return j, time.time() - t

    def test_end_is_not_a_stall(self):
        j, _ = self.run_read([b"a", b"b"], FakeDc())
        self.assertEqual(j.out, [b"a", b"b"])

    def test_silence_reconnects(self):
        dc = FakeDc()
        j, took = self.run_read([b"a", None], dc, NEXT_STREAM=False)
        self.assertEqual(j.out, [b"a"])
        self.assertLess(took, 1)
        self.assertIsNotNone(j.quiet_since)  # outage clock survives into the reconnect
        self.assertEqual(dc.posts, [])  # nobody else's client was stopped (status lists none of ours)

    def test_next_stream_keeps_connection(self):
        dc = FakeDc()
        j = job(dc)
        j.quiet_since = time.time() - 10  # an outage already running across reconnects
        with mock.patch.multiple(live, **FAST, NEXT_STREAM=True):
            asyncio.run(asyncio.wait_for(j._read(chunks([None]), False, lambda: False), 5))
        self.assertEqual(dc.posts, ["/proxy/ts/next_stream/u1"])
        self.assertTrue(j.switched)

    def test_no_admin_never_asks_again(self):
        dc = FakeDc(403)
        j = job(dc)
        j.quiet_since = time.time() - 10
        with mock.patch.multiple(live, **FAST, NEXT_STREAM=True):
            asyncio.run(asyncio.wait_for(j._read(chunks([None]), False, lambda: False), 5))
        self.assertFalse(j.can_next)

    def test_bytes_end_outage(self):
        j = job(FakeDc())
        j.quiet_since, j.switched, j.reconnecting = 1.0, True, True
        with mock.patch.multiple(live, **FAST):
            asyncio.run(j._read(chunks([b"x"]), True, lambda: False))
        self.assertIsNone(j.quiet_since)
        self.assertFalse(j.switched or j.reconnecting)


if __name__ == "__main__":
    unittest.main()
