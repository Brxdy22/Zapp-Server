"""1.3.3.3: stalls / under-bitrate are reported to Gluetun AutoSwitch (debounced, failures ignored). No network."""
import unittest

from zapp import vod as zvod

from test_vodslow131 import R, run, settle, drain


class Report(unittest.TestCase):
    def setUp(self):
        self.posts, self.real = [], zvod.httpx.AsyncClient
        self.sw, zvod.SLOW_SWITCH = zvod.SLOW_SWITCH, False
        test = self

        class Client:
            def __init__(self, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json):
                test.posts.append((url, json))
                if test.fail:
                    raise OSError("no listener")

        self.fail = False
        zvod.httpx.AsyncClient = Client

    def tearDown(self):
        zvod.httpx.AsyncClient, zvod.SLOW_SWITCH = self.real, self.sw

    def stalls(self):
        async def f(v, s, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            await drain(body)
            await settle()
        run(f, [R([b"a"], hang=True), R(hang=True), R(hang=True), R(hang=True)])

    def test_stalls_post_once(self):
        self.stalls()
        self.assertEqual(len(self.posts), 1)
        url, body = self.posts[0]
        self.assertEqual(url, "http://127.0.0.1:9733/vod-slow")
        self.assertEqual((body["vod"], body["sources"]), ("5", 2))
        self.assertTrue(body["account"] and body["title"])

    def test_failure_ignored(self):
        self.fail = True
        self.stalls()
        self.assertEqual(len(self.posts), 1)

    def test_refusal_is_not_reported(self):
        async def f(v, s, opens):
            src = await v.source(5, "web")
            v._slow_hit(5, src, "upstream 458")
            await settle()
        run(f, [])
        self.assertEqual(self.posts, [])

    def test_refused_or_failed_other_source_is_not_counted(self):
        async def f(v, s, opens):
            count = lambda: s.slow_info(5, 1)
            self.assertEqual(len((await count())[1]), 1)
            v._note_refused(2, 458)
            self.assertEqual(len((await count())[1]), 0)
            v.refused[2] = (458, zvod.time.time() - zvod.REFUSED_KEEP - 1)  # old: counts again
            self.assertEqual(len((await count())[1]), 1)
            s.failed[5] = {2: zvod.time.time()}
            self.assertEqual(len((await count())[1]), 0)
            s.failed.clear()
            v._note_refused(1, 403)  # the playing account itself always counts (sent as "refused")
            self.assertEqual(len((await count())[1]), 1)
        run(f, [])


    def test_slow_held_and_full_others_are_not_counted(self):
        async def f(v, s, opens):
            s.slowed[5] = {2: zvod.time.time()}
            self.assertEqual((await s.slow_info(5, 1))[1], [])
            s.slowed.clear()
            v.note_down(9, 2, 520)
            self.assertEqual((await s.slow_info(5, 1))[1], [])
        run(f, [])

if __name__ == "__main__":
    unittest.main()
