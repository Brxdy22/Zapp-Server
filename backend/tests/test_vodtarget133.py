"""1.3.3.3-dev4: no switch to an account AutoSwitch knows is refusing, or that just answered 500/502/503.
No network."""
import unittest

from zapp import vod as zvod

from test_vodslow131 import acct, run


class Target(unittest.TestCase):
    def setUp(self):
        self.real, self.refused, self.fail = zvod.httpx.AsyncClient, [], False
        self.gets = []
        test = self

        class Client:
            def __init__(self, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def get(self, url):
                test.gets.append(url)
                if test.fail:
                    raise OSError("no listener")

                class A:
                    def json(self):
                        return {"refused": test.refused}
                return A()

        zvod.httpx.AsyncClient = Client

    def tearDown(self):
        zvod.httpx.AsyncClient = self.real

    def go(self, check):
        async def f(v, s, opens):
            await v.source(5, "web")
            other = next(x["name"] for x in await s.list(5) if x["account"] == 2)
            await check(v, s, other)
        run(f, [])

    def test_refused_by_autoswitch_is_no_target(self):
        async def check(v, s, other):
            self.refused = [other]
            self.assertFalse(await s.slow(5, 1, "x"))
            self.assertEqual(acct(v), 1)
            self.assertEqual((await s.slow_info(5, 1))[1], [])
            self.assertFalse(await s.fallback(5, 1))  # hand-pick fallback: same rule, stays
            self.assertNotIn(5, s.failed)
            self.assertEqual(self.gets, [zvod.AUTOSWITCH_ACCOUNTS_URL])  # cached
        self.go(check)

    def test_5xx_pauses_the_account(self):
        async def check(v, s, other):
            for st in (500, 502, 503):
                v.pause5.clear()
                v._note_refused(2, st)
                self.assertFalse(await s.slow(5, 1, "x"), st)
            v.pause5[2] = zvod.time.time() - 1  # over: a target again
            self.assertTrue(await s.slow(5, 1, "x"))
            self.assertEqual(acct(v), 2)
        self.go(check)

    def test_no_autoswitch_fails_open(self):
        async def check(v, s, other):
            self.fail = True
            self.assertTrue(await s.slow(5, 1, "x"))
            self.assertEqual(acct(v), 2)
        self.go(check)


if __name__ == "__main__":
    unittest.main()
