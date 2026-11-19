"""dev65 "Still trying" source n of m (srcinfo.py)."""
import asyncio
import unittest

from zapp.srcinfo import SrcInfo, place, _ids

U = "a-b-c"


class Resp:
    def __init__(self, code, body):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


class DC:
    def __init__(self, streams, status, code=200):
        self.streams, self.st, self.code, self.calls = streams, status, code, []

    async def get(self, path, **kw):
        self.calls.append(path)
        if path.startswith("/proxy/ts/status"):
            return Resp(self.code, self.st)
        return Resp(self.code, {"id": 7, "streams": self.streams})


class Place(unittest.TestCase):
    def test_n_of_m(self):
        st = {"channels": [{"channel_id": "x", "stream_id": 1}, {"channel_id": U, "stream_id": 30}]}
        self.assertEqual(place([10, 20, 30], st, U), {"n": 3, "m": 3})

    def test_not_running_or_unknown_stream(self):
        self.assertEqual(place([10, 20], {"channels": []}, U), {"n": None, "m": 2})
        self.assertEqual(place([10, 20], {"channels": [{"channel_id": U, "stream_id": 99}]}, U), {"n": None, "m": 2})
        self.assertEqual(place([10, 20], None, U), {"n": None, "m": 2})
        self.assertEqual(place([], {"channels": [{"channel_id": U, "stream_id": 10}]}, U), {})

    def test_ids(self):
        self.assertEqual(_ids([3, {"id": 4}, True, "x", None]), [3, 4])
        self.assertEqual(_ids(None), [])


class Fetch(unittest.TestCase):
    def test_memo_and_errors(self):
        dc = DC([5, 6], {"channels": [{"channel_id": U, "stream_id": 6}]})
        s = SrcInfo(dc)

        async def go():
            a = await s.get(7, U)
            b, c = await asyncio.gather(s.get(7, U), s.get(7, U))
            return a, b, c

        a, b, c = asyncio.run(go())
        self.assertEqual(a, {"n": 2, "m": 2})
        self.assertEqual(b, a)
        self.assertEqual(len(dc.calls), 2)  # one status + one stream list, the rest from the memo

    def test_forbidden_is_empty(self):
        s = SrcInfo(DC([5], None, code=403))
        self.assertEqual(asyncio.run(s.get(7, U)), {})

    def test_exception_is_empty(self):
        class Bad:
            async def get(self, *a, **k):
                raise OSError("down")

        self.assertEqual(asyncio.run(SrcInfo(Bad()).get(7, U)), {})


if __name__ == "__main__":
    unittest.main()
