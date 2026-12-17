"""dev112: skip intro / recap / credits. Chapter title classifier + chapters() rules, the probe asking ffprobe
for chapters in its one run, GET .../marks (cached probe only, ETag/304, kid title gate), prefs skipBtn / skipAuto /
skipLearn (caps, bad entries dropped quietly, PUT + export/import round trip). No network."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from starlette.requests import Request

from zapp import kidvod, main, profiles, skipmarks
from zapp.skipmarks import chapters, clean_learn, kind_of

import test_certs
import test_profiles
import test_state

_A = test_profiles.Api
_S = test_state.Api
_H = test_certs.Handle


def ch(s, e, title):
    return {"start_time": f"{s:.6f}", "end_time": f"{e:.6f}", "tags": {"title": title}}


class Classify(unittest.TestCase):
    def test_titles(self):
        cases = {
            "Intro": "intro", "Opening": "intro", "Opening Credits": "intro", "Main Titles": "intro",
            "Title Sequence": "intro", "OP": "intro", "Vorspann": "intro", "Générique": "intro",
            "Recap": "recap", "Previously on": "recap", "Rückblick": "recap",
            "End Credits": "credits", "Credits": "credits", "Ending": "credits", "ED": "credits",
            "Closing": "credits", "Outro": "credits", "Abspann": "credits",
            "Chapter 1": None, "Chapter 03": None, "Ed's story": None, "Operation": None, "Opera": None,
            "": None, None: None, 5: None, "Introspection": None,
        }
        for t, want in cases.items():
            self.assertEqual(kind_of(t), want, t)


class Chapters(unittest.TestCase):
    def test_typical_episode(self):
        chs = [ch(0, 20, "Recap"), ch(20, 50, "Opening"), ch(50, 1500, "Chapter 3"), ch(1500, 1560, "End Credits")]
        self.assertEqual(chapters(chs, 1560.0), [
            {"type": "recap", "start": 0.0, "end": 20.0}, {"type": "intro", "start": 20.0, "end": 50.0},
            {"type": "credits", "start": 1500.0, "end": 1560.0}])

    def test_merge_place_and_length(self):
        chs = [ch(30, 60, "Opening"), ch(60, 90, "Opening Credits"),  # merged: 30..90
               ch(1000, 1001, "Intro"),  # second intro: dropped (one per type)
               ch(100, 101, "Credits"),  # 1 s and in the first half: dropped
               ch(1700, 1790, "Credits")]
        self.assertEqual(chapters(chs, 1800), [{"type": "intro", "start": 30.0, "end": 90.0},
                                               {"type": "credits", "start": 1700.0, "end": 1790.0}])
        self.assertEqual(chapters([ch(1700, 1750, "Intro")], 1800), [])  # intro late in the title
        self.assertEqual(chapters([ch(0, 400, "Intro")], 1800), [])  # 400 s intro: not a real one
        self.assertEqual(chapters([ch(1700, 1900, "Credits")], 1800), [{"type": "credits", "start": 1700.0, "end": 1800.0}])

    def test_junk(self):
        self.assertEqual(chapters(None), [])
        self.assertEqual(chapters("x"), [])
        self.assertEqual(chapters([5, {"start_time": "a", "end_time": "b", "tags": {"title": "Intro"}},
                                   {"start_time": "10", "end_time": "5", "tags": {"title": "Intro"}},
                                   {"tags": "Intro"}]), [])
        self.assertEqual(chapters([ch(10, 40, "Intro")], 0), [{"type": "intro", "start": 10.0, "end": 40.0}])
        many = [ch(i, i + 0.5, f"Chapter {i}") for i in range(5000)]
        self.assertEqual(chapters(many, 6000), [])

    def test_probe_asks_chapters_once(self):
        src = (main.__file__.replace("main.py", "vod.py"))
        text = Path(src).read_text()
        self.assertIn(":chapter=start_time,end_time:chapter_tags=title", text)
        self.assertEqual(text.count('"ffprobe"'), 1)  # one probe run, no second ffprobe for chapters
        self.assertIn('info["marks"] = skipmarks.chapters(chs, dur)', text)


class Learn(unittest.TestCase):
    def test_caps(self):
        self.assertIsNone(clean_learn([1, 2]))
        self.assertEqual(clean_learn({}), {})
        v = clean_learn({"5:1": [30, 115], "5:2": [0, 901], "x:1": [1, 2], "6:1": [10, 5], "7:1": [0, 400],
                         "8:1": [1.5, 9], "9:1": [1, 2, 3], "10:1": "a", "11:0": [0, 85]})
        self.assertEqual(v, {"5:1": 85, "11:0": 85})  # 1.1.3: old [start, end] pairs become the length
        many = {f"{i}:1": [0, 85] for i in range(1, 260)}
        got = clean_learn(many)
        self.assertEqual(len(got), skipmarks.LEARN_MAX)
        self.assertEqual(list(got)[-1], "259:1")  # newest kept
        self.assertNotIn("1:1", got)

    def test_prefs(self):
        self.assertEqual(profiles.clean_prefs({"skipBtn": False}), {"skipBtn": False})
        self.assertEqual(profiles.clean_prefs({"skipAuto": True}), {"skipAuto": True})
        self.assertIsNone(profiles.clean_prefs({"skipBtn": "no"}))
        self.assertIsNone(profiles.clean_prefs({"skipLearn": []}))
        # a stored bad entry never sinks the whole prefs row (other keys survive)
        self.assertEqual(profiles.clean_prefs({"night": "night", "skipLearn": {"1:1": [0, 9999]}}),
                         {"night": "night", "skipLearn": {}})


class Marks(unittest.IsolatedAsyncioTestCase):
    def _req(self, path_params, cached, inm=None):
        vod = SimpleNamespace(_cached_info=lambda mid: cached.get(mid))
        hd = [(b"if-none-match", inm.encode())] if inm else []
        return Request({"type": "http", "method": "GET", "path": "/x", "query_string": b"", "headers": hd,
                        "path_params": path_params, "app": SimpleNamespace(state=SimpleNamespace(vod=vod)),
                        "state": {"profile": 1}})

    async def test_cached_only_etag(self):
        mk = [{"type": "intro", "start": 20.0, "end": 50.0}]
        cached = {7: {"marks": mk}, "e9": {"tracks": {}}}  # e9: probed before dev112 (no key)
        r = await main.vod_marks(self._req({"mid": 7}, cached))
        self.assertEqual(json.loads(r.body), {"marks": mk})
        tag = r.headers["etag"]
        self.assertEqual((await main.vod_marks(self._req({"mid": 7}, cached, tag))).status_code, 304)
        r = await main.vod_marks(self._req({"eid": 9}, cached))
        self.assertEqual(json.loads(r.body), {"marks": []})
        r = await main.vod_marks(self._req({"eid": 10}, cached))  # never played: nothing, no probe
        self.assertEqual(json.loads(r.body), {"marks": []})
        self.assertNotEqual(r.headers["etag"], tag)

    def test_routes(self):
        src = Path(main.__file__).read_text()
        self.assertIn('Route("/api/vod/movies/{mid:int}/marks", vod_marks)', src)
        self.assertIn('Route("/api/vod/episodes/{eid:int}/marks", vod_marks)', src)


class KidGate(unittest.IsolatedAsyncioTestCase):
    state, go = _H.state, _H.call

    async def test_marks_gate(self):
        self.assertEqual((await self.go("/api/vod/movies/2/marks"))[0], 403)
        self.assertEqual((await self.go("/api/vod/movies/1/marks"))[0], 200)
        self.assertEqual((await self.go("/api/vod/episodes/70/marks"))[0], 200)
        self.assertEqual((await self.go("/api/vod/episodes/71/marks"))[0], 403)
        self.assertNotIn("/api/vod/movies/1/marks", kidvod.LISTS)


class Route(unittest.TestCase):
    KEYS, setUp, tearDown, add = _A.KEYS, _A.setUp, _A.tearDown, _A.add

    def test_put_per_profile(self):
        r = self.c.put("/api/profiles/prefs", json={"skipBtn": False, "skipLearn": {"5:1": [30, 115], "x": [1, 2]}})
        self.assertEqual(r.status_code, 200)
        p = r.json()["prefs"]
        self.assertEqual((p["skipBtn"], p["skipLearn"]), (False, {"5:1": 85}))
        b = self.add("B")["id"]
        self.assertNotIn("skipBtn", self.c.get("/api/profiles/prefs", headers={"X-Zapp-Profile": str(b)}).json()["prefs"])
        self.assertEqual(self.c.put("/api/profiles/prefs", json={"skipAuto": 1}).status_code, 400)


class StateRoundTrip(unittest.TestCase):
    KEYS, setUp, tearDown, export, imp = getattr(_S, "KEYS", ()), _S.setUp, _S.tearDown, _S.export, _S.imp

    def test_export_import(self):
        self.pr.set_prefs(1, {"skipAuto": True, "skipLearn": {"5:1": [30, 115]}})
        d = self.export().json()
        pr = d["data"]["profiles"][0]["prefs"]
        self.assertEqual((pr["skipAuto"], pr["skipLearn"]), (True, {"5:1": 85}))  # 1.1.3: stored as length
        self.conn.execute("DELETE FROM meta WHERE key = 'prefs'")
        self.conn.commit()
        self.pr.prefs.clear()
        edited = json.loads(json.dumps(d))
        edited["data"]["profiles"][0]["prefs"]["skipLearn"] = {"5:1": [30, 115], "6:1": [0, 5000]}
        self.assertEqual(self.imp(edited, "merge").status_code, 200)
        self.assertEqual(self.pr.prefs_of(1)["skipLearn"], {"5:1": 85})
        bad = json.loads(json.dumps(d))
        bad["data"]["profiles"][0]["prefs"]["skipBtn"] = "yes"
        self.assertEqual(self.imp(bad).status_code, 400)


del _A, _S, _H

if __name__ == "__main__":
    unittest.main()
