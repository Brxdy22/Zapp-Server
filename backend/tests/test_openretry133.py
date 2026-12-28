"""A 500 on open is tried again before it counts toward the upstream hold; refusals are not. No network."""
import unittest

from zapp import vod as zvod

from test_vodslow131 import run
from test_vodstall78 import R, drain

_D = zvod.OPEN_RETRY_S


def setUpModule():
    zvod.OPEN_RETRY_S = 0


def tearDownModule():
    zvod.OPEN_RETRY_S = _D


class OpenRetry(unittest.TestCase):
    def test_one_off_500_is_not_counted(self):
        async def f(v, s, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(st, 206)
            self.assertEqual(len(opens), 2)
            self.assertFalse(v.down)
            await drain(body)
        run(f, [R([], status=500), R([b"a"])])

    def test_lasting_500_counts_once_and_success_resets(self):
        async def f(v, s, opens):
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual((st, len(opens)), (502, 1 + zvod.OPEN_RETRIES))
            self.assertEqual([e[0] for e in v.down.values()], [1])
            for e in v.down.values():
                e[1] = 0  # the hold is over
            st, h, body = await v.proxy(5, "bytes=0-", True, "web")
            self.assertEqual(st, 206)
            self.assertFalse(v.down)
            await drain(body)
        run(f, [R([], status=500), R([], status=500), R([], status=500), R([b"a"])])

    def test_refusals_are_not_retried(self):
        for code in (403, 458):
            async def f(v, s, opens):
                await v.proxy(5, "bytes=0-", True, "web")
                self.assertEqual(len(opens), 1)
            run(f, [R([], status=code)])


if __name__ == "__main__":
    unittest.main()
