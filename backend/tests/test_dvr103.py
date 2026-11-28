"""0.6-dev103 DVR stage S7: series rules. Fake Dispatcharr built from its source (apps/channels/api_views.py
SeriesRulesAPIView / SeriesRulePreviewAPIView / EvaluateSeriesRulesAPIView, managers.future_recordings_for_series,
tasks._evaluate_series_rules_locked) and the live read-only shape GET series-rules/ = {"rules": []}:
- rules are one list (no id): upsert by (tvg_id, title, epg_source_id); DELETE ?tvg_id=&title= removes the rule AND
  every future row with that program.tvg_id + program.title (hand recordings too) -> Zapp puts its own back;
- evaluate dedupes an airing against existing rows by the exact (program.tvg_id, start_time, end_time) strings or the
  episode identity (season/episode, onscreen, sub_title): dev103 writes Zapp's programme times in Dispatcharr's own
  isoformat, so a show recorded by hand is not booked again by a rule;
- rows a rule makes carry no zapp tag: kid_ok false, flagged rule; the T-90 guard skips a rule row that doubles a hand
  recording (stopped + zapp.skipped duplicate, hidden), never the hand one;
- routes: list (counts), create (dedupe, evaluate after), preview (count + next 3, on-air title for the player),
  delete (?upcoming=1|0), evaluate, validation, kids 403, no tokens / paths in answers, guide rules header."""
import asyncio
import copy
import json
import time
import unittest
from types import SimpleNamespace

from zapp import dvr, dvrslots, main

import test_dvr97 as t97
import test_kids as tk

resp, iso, A = t97.resp, t97.iso, t97.A
NOW = int(time.time())
T1 = (NOW // 3600 + 3) * 3600  # a future airing, on the hour
SECRET = t97.SECRET


def epg(pid, title, start, mins=60, tvg="news.1", **cp):
    return {"id": pid, "tvg_id": tvg, "title": title, "sub_title": cp.pop("sub_title", None), "description": "",
            "start_time": dvr.epg_iso(start), "end_time": dvr.epg_iso(start + mins * 60), "custom_properties": cp}


class FakeR(t97.FakeD):
    """t97.FakeD + Dispatcharr's series rules (source shapes) + a small EPG for preview / evaluate."""

    def __init__(self, chans=None, status=None):
        super().__init__(chans, status)
        self.rules = []
        self.progs = []
        self.tvg_ch = {"news.1": 1}  # lowest-numbered channel per EPG
        self.evals = 0
        self.rule_calls = []

    async def get_json(self, path, **kw):
        if path == dvr.RULES:
            return {"rules": copy.deepcopy(self.rules)}
        return await super().get_json(path, **kw)

    async def post(self, path, json=None, **kw):
        if path == dvr.RULES:
            self.rule_calls.append(("POST", path, json))
            rec = {"tvg_id": str(json.get("tvg_id") or "").strip(), "mode": json.get("mode") or "all",
                   "title": json.get("title") or "", "title_mode": json.get("title_mode") or "exact",
                   "description": "", "description_mode": "contains"}
            if json.get("channel_id") is not None:
                if json["channel_id"] not in self.tvg_ch.values():
                    return resp(400, {"error": "channel_id does not exist"})
                rec["channel_id"] = json["channel_id"]
            if "(" in rec["title"] and rec["title_mode"] == "contains":
                return resp(400, {"error": "Invalid title pattern: unbalanced at /data/x"})
            ex = next((r for r in self.rules if r["tvg_id"] == rec["tvg_id"] and r["title"] == rec["title"]), None)
            if ex:
                ex.clear()
                ex.update(rec)
            else:
                self.rules.append(rec)
            return resp(200, {"success": True, "rules": copy.deepcopy(self.rules)})
        if path == dvr.RULES + "preview/":
            self.rule_calls.append(("POST", path, json))
            ms = self._match(json)[: json.get("limit") or 25]
            return resp(200, {"matches": [{**{k: p[k] for k in ("id", "tvg_id", "title", "sub_title", "description",
                                                                "start_time", "end_time")},
                                           "season": None, "episode": None, "is_new": bool(p["custom_properties"].get("new"))}
                                          for p in ms], "total": len(ms), "limit": 25, "epg_found": True, "warn": False})
        if path == dvr.RULES + "evaluate/":
            self.rule_calls.append(("POST", path, json))
            return resp(200, {"success": True, **self.evaluate()})
        return await super().post(path, json=json, **kw)

    async def delete(self, path, params=None, **kw):
        if path == dvr.RULES:
            self.rule_calls.append(("DELETE", path, params))
            tvg, title = params.get("tvg_id", ""), params.get("title")
            keep = [r for r in self.rules if not (r["tvg_id"] == tvg and (title is None or r["title"] == title))]
            gone = len(keep) != len(self.rules)
            self.rules = keep
            removed = 0
            if gone:  # managers.future_recordings_for_series: start >= now, program tvg_id / title exact
                for rid, r in list(self.recs.items()):
                    pg = r["custom_properties"].get("program") or {}
                    if dvr._ts(r["start_time"]) >= time.time() and (not tvg or pg.get("tvg_id") == tvg) \
                            and (not title or pg.get("title") == title):
                        del self.recs[rid]
                        removed += 1
            return resp(200, {"success": True, "rules": copy.deepcopy(self.rules), "removed": removed})
        return await super().delete(path, **kw)

    def _match(self, rule):
        out = []
        for p in sorted(self.progs, key=lambda p: p["start_time"]):
            if rule.get("tvg_id") and p["tvg_id"] != rule["tvg_id"]:
                continue
            t, want = p["title"].lower(), (rule.get("title") or "").lower()
            if (rule.get("title_mode") or "exact") == "exact" and t != want:
                continue
            if rule.get("title_mode") == "contains" and want not in t:
                continue
            if (rule.get("mode") or "all") == "new" and not p["custom_properties"].get("new"):
                continue
            if dvr._ts(p["end_time"]) <= time.time():
                continue
            out.append(p)
        return out

    def evaluate(self):
        """tasks._evaluate_series_rules_locked, the parts that matter: exact-key and episode-identity dedupe against
        existing rows (end >= now), earliest airing per episode, rows created with {"program": snapshot} only."""
        self.evals += 1

        def ident(pg):
            if pg.get("season") is not None and pg.get("episode") is not None:
                return f"s{pg['season']}e{pg['episode']}"
            if pg.get("onscreen_episode"):
                return str(pg["onscreen_episode"]).strip().lower()
            if pg.get("sub_title"):
                return str(pg["sub_title"]).strip().lower()
            return None
        keys, eps = set(), set()
        for r in self.recs.values():
            pg = r["custom_properties"].get("program") or {}
            if dvr._ts(r["end_time"]) < time.time() or not pg.get("tvg_id"):
                continue
            if pg.get("start_time") and pg.get("end_time"):
                keys.add((pg["tvg_id"], pg["start_time"], pg["end_time"]))
            i = ident(pg)
            if i:
                eps.add((pg["tvg_id"], str(pg.get("title") or "").lower(), i))
        made = 0
        for rule in self.rules:
            best = {}
            for p in self._match(rule):
                snap = {"season": p["custom_properties"].get("season"), "episode": p["custom_properties"].get("episode"),
                        "onscreen_episode": None, "sub_title": p["sub_title"]}
                i = ident(snap)
                k = f"{p['tvg_id']}|{p['title'].lower()}|{i}" if i else f"id:{p['id']}"
                if k not in best or p["start_time"] < best[k]["start_time"]:
                    best[k] = p
            for p in best.values():
                snap = {"id": p["id"], "tvg_id": p["tvg_id"], "title": p["title"], "sub_title": p["sub_title"],
                        "description": p["description"], "original_air_date": None, "start_time": p["start_time"],
                        "end_time": p["end_time"], "season": p["custom_properties"].get("season"),
                        "episode": p["custom_properties"].get("episode"), "onscreen_episode": None}
                if (p["tvg_id"], p["start_time"], p["end_time"]) in keys:
                    continue
                i = ident(snap)
                if i and (p["tvg_id"], p["title"].lower(), i) in eps:
                    continue
                ch = rule.get("channel_id") or self.tvg_ch.get(p["tvg_id"])
                self.nid += 1
                self.recs[self.nid] = {"id": self.nid, "channel": ch, "start_time": p["start_time"],
                                       "end_time": p["end_time"], "task_id": SECRET,
                                       "custom_properties": {"program": snap}}
                keys.add((p["tvg_id"], p["start_time"], p["end_time"]))
                if i:
                    eps.add((p["tvg_id"], p["title"].lower(), i))
                made += 1
        return {"scheduled": made, "details": []}


def run(co):
    return asyncio.run(co)


def mk(**kw):
    dc = FakeR()
    d = dvr.Dvr(dc, "/nonexistent", ttl=0)
    return d, dc


class Core(unittest.TestCase):
    def test_program_times_in_dispatcharr_form(self):
        p = dvr.clean_program({"title": "X", "start_time": "2026-11-28T20:00:00.000Z", "end_time": "bogus"})
        self.assertEqual(p, {"title": "X", "start_time": "2026-11-28T20:00:00+00:00"})
        self.assertEqual(dvr.epg_iso(T1), dvr.epg_iso(T1).replace("Z", ""))  # +00:00, never Z / millis

    def test_rule_rows_not_kid_ok_and_flagged(self):
        d, dc = mk()
        dc.progs = [epg(1, "Quiz", T1, new=True)]
        run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        rows = run(d.list())
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["kid_ok"], rows[0]["rule"], rows[0]["ch"]), ("scheduled", False, True, 1))
        hand = dvr.normalize({"id": 5, "channel": 1, "start_time": iso(T1), "end_time": iso(T1 + 60),
                              "custom_properties": {"zapp": {"kid_ok": True}, "program": {"title": "a"}}})
        self.assertEqual((hand["rule"], hand["kid_ok"]), (False, True))

    def test_create_dedupe_mode_update_evaluate(self):
        d, dc = mk()
        dc.progs = [epg(1, "Quiz", T1, new=True), epg(2, "Quiz", T1 + 86400, sub_title="Two"), epg(3, "Other", T1)]
        a = run(d.rule_create("Quiz", "exact", "new", 1, "news.1"))
        self.assertEqual((a["existing"], a["updated"], a["scheduled"], a["evaluated"]), (False, False, 1, True))
        self.assertEqual(dc.rule_calls[0], ("POST", dvr.RULES, {"title": "Quiz", "title_mode": "exact", "mode": "new",
                                                                "tvg_id": "news.1", "channel_id": 1}))
        self.assertEqual(dc.rule_calls[1], ("POST", dvr.RULES + "evaluate/", {"tvg_id": "news.1"}))
        n = len(dc.rule_calls)
        b = run(d.rule_create("quiz", "exact", "new", 1, "news.1"))  # same title (any case) + mode + channel
        self.assertEqual((b["existing"], b["rule"]["id"], len(dc.rule_calls)), (True, a["rule"]["id"], n))
        c = run(d.rule_create("quiz", "exact", "all", 1, "news.1"))  # other mode: updated in place, its spelling kept
        self.assertEqual((c["existing"], c["updated"], c["scheduled"], len(dc.rules)), (False, True, 1, 1))
        self.assertEqual(dc.rules[0]["title"], "Quiz")
        self.assertEqual(c["rule"]["id"], a["rule"]["id"])
        self.assertEqual(len(dc.recs), 2)  # evaluate again: the first airing not booked twice

    def test_hand_recording_not_booked_again_by_rule(self):
        d, dc = mk()
        dc.progs = [epg(1, "Late news", T1)]  # no episode identity: only the exact time key dedupes
        prog = dvr.clean_program({"title": "Late news", "tvg_id": "news.1", "start_time": "%sZ" % iso(T1)[:-1],
                                  "end_time": iso(T1 + 3600)})
        run(d.create(1, T1, T1 + 3600, prog, False))
        run(d.rule_create("Late news", "exact", "all", 1, "news.1"))
        self.assertEqual(len(dc.recs), 1, "rule booked the hand recording's airing again")
        # dev102 form (browser toISOString, millis + Z): Dispatcharr's string key misses -> a 2nd row (the guard's job)
        d2, dc2 = mk()
        dc2.progs = [epg(1, "Late news", T1)]
        dc2.add(1, T1, T1 + 3600, None, zapp={"kid_ok": False},
                program={"title": "Late news", "tvg_id": "news.1", "start_time": "%s.000Z" % iso(T1)[:-1],
                         "end_time": "%s.000Z" % iso(T1 + 3600)[:-1]})
        del dc2.recs[dc2.nid]["custom_properties"]["file_path"]
        run(d2.rule_create("Late news", "exact", "all", 1, "news.1"))
        self.assertEqual(len(dc2.recs), 2)

    def test_delete_keeps_hand_rows_and_finished(self):
        d, dc = mk()
        dc.progs = [epg(1, "Quiz", T1), epg(2, "Quiz", T1 + 86400)]
        a = run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        hand = run(d.create(1, T1 + 7 * 3600, T1 + 8 * 3600, dvr.clean_program(
            {"title": "Quiz", "tvg_id": "news.1", "start_time": iso(T1 + 7 * 3600), "end_time": iso(T1 + 8 * 3600)}), True))
        old = dc.add(1, NOW - 7200, NOW - 3600, "completed", program={"title": "Quiz", "tvg_id": "news.1"})
        self.assertEqual(len(dc.recs), 4)
        out = run(d.rule_delete(a["rule"]["id"], upcoming=True))
        self.assertEqual(out, {"removed": 2, "kept": 1, "lost": 0})
        self.assertEqual(dc.rules, [])
        left = sorted(dc.recs.values(), key=lambda r: r["start_time"])
        self.assertEqual([r["id"] for r in left][0], old)  # finished: never touched
        back = left[1]
        self.assertEqual((back["channel"], dvr._ts(back["start_time"]), back["custom_properties"]["zapp"]),
                         (1, T1 + 7 * 3600, {"kid_ok": True, "hand": True}))  # the hand row is back, same window + kid flag
        self.assertNotEqual(back["id"], hand["id"])
        self.assertNotIn("file_path", dc.calls[-1][2]["custom_properties"])
        with self.assertRaises(dvr.DvrError) as e:
            run(d.rule_delete(a["rule"]["id"]))
        self.assertEqual(e.exception.status, 404)

    def test_rule_delete_removes_kid_flagged_rule_rows(self):
        """dev105: a kid mark on a rule's row (zapp dict, no hand flag) is no hand row: removed with the rule. Hand
        rows (flag, or an older Zapp row without the rule snapshot) always come back."""
        d, dc = mk()
        dc.progs = [epg(1, "Quiz", T1), epg(2, "Quiz", T1 + 86400)]
        a = run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        rule_rows = [r for r in dc.recs.values()]
        self.assertEqual(len(rule_rows), 2)
        for r in rule_rows:  # PATCH /api/dvr/{id}/kid on a rule row
            run(d.tag(r["id"], kid_ok=True))
        legacy = dc.add(1, T1 + 9 * 3600, T1 + 10 * 3600, "scheduled", program={"title": "Quiz", "tvg_id": "news.1"},
                        zapp={"kid_ok": False})  # an older hand row (before the flag)
        self.assertTrue(dvr.is_hand(dc.recs[legacy]["custom_properties"]))
        self.assertFalse(dvr.is_hand(dc.recs[rule_rows[0]["id"]]["custom_properties"]))
        out = run(d.rule_delete(a["rule"]["id"], upcoming=True))
        self.assertEqual((out["removed"], out["kept"]), (2, 1))
        left = list(dc.recs.values())
        self.assertEqual(len(left), 1)
        self.assertEqual(dvr._ts(left[0]["start_time"]), T1 + 9 * 3600)

    def test_delete_keep_upcoming(self):
        d, dc = mk()
        dc.progs = [epg(1, "Quiz", T1), epg(2, "Quiz", T1 + 86400)]
        a = run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        out = run(d.rule_delete(a["rule"]["id"], upcoming=False))
        self.assertEqual((out["removed"], out["kept"]), (0, 2))
        self.assertEqual(sorted(dvr._ts(r["start_time"]) for r in dc.recs.values()), [T1, T1 + 86400])
        self.assertTrue(all("zapp" not in r["custom_properties"] for r in dc.recs.values()))  # still not kid OK

    def test_description_rule_never_deleted_from_zapp(self):
        d, dc = mk()
        dc.rules = [{"tvg_id": "", "title": "", "description": "final", "mode": "all", "title_mode": "exact"}]
        rs = run(d.rules())
        self.assertEqual((rs[0]["title"], rs[0]["desc"]), ("final", True))
        with self.assertRaises(dvr.DvrError) as e:
            run(d.rule_delete(rs[0]["id"]))
        self.assertEqual(e.exception.status, 400)
        self.assertEqual(dc.rule_calls, [])

    def test_counts_and_marks(self):
        d, dc = mk()
        dc.progs = [epg(1, "Quiz", T1), epg(2, "Quiz", T1 + 86400)]
        run(d.rule_create("Quiz", "exact", "all", 1, "news.1"))
        dc.add(1, NOW - 7200, NOW - 3600, "completed", program={"title": "quiz", "tvg_id": "news.1"})
        dc.add(2, NOW - 7200, NOW - 3600, "completed", program={"title": "Quiz"})  # other channel: not counted
        rs = run(d.rules({1: {"name": "News 1", "tvg_id": "news.1"}}))
        self.assertEqual({k: rs[0][k] for k in ("title", "mode", "ch", "channel", "upcoming", "recorded")},
                         {"title": "Quiz", "mode": "all", "ch": 1, "channel": "News 1", "upcoming": 2, "recorded": 1})
        j, tag, _ = d.rule_marks()
        self.assertEqual(json.loads(j), [["Quiz", 1, rs[0]["id"], "all", "exact"]])
        self.assertTrue(tag)
        dc.rules.append({"tvg_id": "", "title": "Café", "mode": "new", "title_mode": "contains"})
        run(d.rules_raw(fresh=True))
        j2, tag2, _ = d.rule_marks()
        self.assertNotEqual(tag, tag2)
        j2.encode("ascii")  # header safe

    def test_rule_header_capped_with_more_tag(self):
        """dev105: many rules: X-Zapp-Dvr-Rules cut under RULE_BYTES, `more` = the whole list's tag."""
        d, dc = mk()
        for i in range(60):
            dc.rules.append({"tvg_id": "", "title": f"Some long series title number {i}", "mode": "all",
                             "title_mode": "exact"})
        run(d.rules_raw(fresh=True))
        j, tag, more = d.rule_marks()
        self.assertLessEqual(len(j), dvr.RULE_BYTES)
        self.assertTrue(json.loads(j))
        self.assertEqual(more, tag)
        dc.rules[:] = dc.rules[:2]
        run(d.rules_raw(fresh=True))
        self.assertEqual(d.rule_marks()[2], "")

    def test_preview_next_three(self):
        d, dc = mk()
        dc.progs = [epg(i, "Quiz", T1 + i * 86400, new=i % 2 == 0, sub_title=f"E{i}") for i in range(6)]
        p = run(d.rule_preview("Quiz", "exact", "new", "news.1"))
        self.assertEqual((p["count"], p["more"], p["epg"]), (3, False, True))
        self.assertEqual([x["sub"] for x in p["next"]], ["E0", "E2", "E4"])
        p = run(d.rule_preview("Quiz", "exact", "all", "news.1"))
        self.assertEqual((p["count"], len(p["next"])), (6, 3))
        self.assertEqual(dc.rules, [])  # preview never saves


class Guard(unittest.TestCase):
    def setUp(self):
        self.g, self.d, self.dc, _, _ = t97.setup(t97.CHANS, {"channels": []}, {}, t97.Clock(t97.T0))
        dc = FakeR(t97.CHANS, {"channels": []})
        dc.tvg_ch = {"news.1": 10}
        self.g.dc = self.d.dc = dc
        self.dc = dc

    def test_rule_copy_of_hand_recording_skipped(self):
        T0 = t97.T0
        hand = self.dc.add(10, T0, T0 + 3600, None, zapp={"kid_ok": False}, program={"title": "Match"})
        rule = self.dc.add(10, T0, T0 + 3600, None, program={"title": "Match", "original_air_date": None})
        other = self.dc.add(40, T0, T0 + 3600, None, program={"title": "Docs", "original_air_date": None})
        self.d.invalidate()
        run(self.d.list())
        self.g.clock.t = T0 - 60
        run(self.g.tick())
        cp = self.dc.recs[rule]["custom_properties"]
        self.assertEqual((cp["status"], cp["zapp"]["skipped"]), ("stopped", "duplicate"))
        self.assertNotIn("status", self.dc.recs[hand]["custom_properties"])  # the hand one records
        self.assertNotIn("status", self.dc.recs[other]["custom_properties"])  # a rule row alone records
        ids = [r["id"] for r in run(self.d.list())]
        self.assertNotIn(rule, ids)  # hidden from Zapp's list
        self.assertIn("duplicate", [x["decision"] for x in self.g.decisions])

    def test_dup_of_pure(self):
        r = {"id": 1, "ch": 5, "start": 100, "end": 3700, "status": "scheduled", "rule": True}
        h = {"id": 2, "ch": 5, "start": 3600, "end": 7200, "status": "scheduled", "rule": False}
        self.assertIsNone(dvrslots.dup_of(r, [r, h]))  # the next show touching it by 100 s: not the same airing
        h["start"] = 2000
        self.assertIsNone(dvrslots.dup_of(r, [r, h]))  # 1700 of 3600 s: under half
        h["start"] = 1800
        self.assertEqual(dvrslots.dup_of(r, [r, h])["id"], 2)
        self.assertIsNone(dvrslots.dup_of({**r, "rule": False}, [h]))  # hand rows never skipped
        self.assertIsNone(dvrslots.dup_of(r, [r, {**h, "rule": True}]))  # two rule rows: Dispatcharr's dedupe
        self.assertIsNone(dvrslots.dup_of(r, [r, {**h, "ch": 6}]))
        self.assertIsNone(dvrslots.dup_of(r, [r, {**h, "status": "stopped"}]))


class Routes(unittest.TestCase):
    KEYS, add, setup_kid = tk.Routes.KEYS, tk.Routes.add, tk.Routes.setup_kid

    def setUp(self):
        tk.Routes.setUp(self)
        st = main._inner.state
        data = {"channels": [{"id": 1, "group_id": 10, "name": "News 1", "uuid": "u1", "tvg_id": "news.1"},
                             {"id": 3, "group_id": 20, "name": "Toons", "uuid": "u3"}], "groups": tk.DATA["groups"]}
        by_id = {c["id"]: c for c in data["channels"]}

        async def get():
            return data

        async def find(cid):
            return by_id.get(cid)

        st.channels = SimpleNamespace(get=get, find=find, data=data, by_id=by_id)
        self.dc = FakeR()
        self.dc.progs = [epg(1, "Quiz", T1, new=True), epg(2, "Quiz", T1 + 86400)]
        st.dvr = self.d = dvr.Dvr(self.dc, "/nonexistent", ttl=10)
        self.pokes = 0
        st.dvrguard = SimpleNamespace(poke=self._poke, on=lambda: False, forget=lambda rid: None)

    def _poke(self):
        self.pokes += 1

    def tearDown(self):
        for x in ("dvr", "dvrguard", "guide"):
            if hasattr(main._inner.state, x):
                delattr(main._inner.state, x)
        tk.Routes.tearDown(self)

    def test_create_list_delete(self):
        r = self.c.post("/api/dvr/rules", json={"title": "  Quiz\n", "ch": 1})
        self.assertEqual(r.status_code, 200, r.text)
        o = r.json()
        self.assertEqual((o["rule"]["title"], o["rule"]["mode"], o["rule"]["title_mode"], o["rule"]["channel"],
                          o["scheduled"], o["existing"]), ("Quiz", "new", "exact", "News 1", 1, False))
        self.assertEqual(self.pokes, 1)
        self.assertNotIn(SECRET, r.text)
        self.assertTrue(self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1}).json()["existing"])
        rs = self.c.get("/api/dvr/rules").json()["rules"]
        self.assertEqual([(x["title"], x["upcoming"], x["channel"]) for x in rs], [("Quiz", 1, "News 1")])
        rid = rs[0]["id"]
        r = self.c.delete(f"/api/dvr/rules/{rid}")
        self.assertEqual((r.status_code, r.json()["removed"]), (200, 1))
        self.assertEqual(self.c.get("/api/dvr/rules").json()["rules"], [])
        self.assertEqual(self.c.delete(f"/api/dvr/rules/{rid}").status_code, 404)

    def test_validation(self):
        for bad in ({}, {"title": ""}, {"title": "  "}, {"title": 5}, {"title": "a", "mode": "x"},
                    {"title": "a", "title_mode": "regex"}, {"title": "a", "ch": "1"}, {"title": "a", "tvg_id": 3},
                    {"title": "a", "ch": True}):
            self.assertEqual(self.c.post("/api/dvr/rules", json=bad).status_code, 400, bad)
        self.assertEqual(self.c.post("/api/dvr/rules", json={"title": "a", "ch": 99}).status_code, 404)
        r = self.c.post("/api/dvr/rules", json={"title": "a", "ch": 3})  # no guide id: never an all-channel rule
        self.assertEqual((r.status_code, r.json()["error"]), (400, "channel has no guide id"))
        self.assertEqual(self.c.post("/api/dvr/rules", content=b"x" * 3000).status_code, 400)
        r = self.c.post("/api/dvr/rules", json={"title": "a (b", "title_mode": "contains", "ch": 1})
        self.assertEqual((r.status_code, r.json()["error"]), (400, "title pattern not valid"))
        self.assertNotIn("/data", r.text)
        for bad in ("XYZ", "0123456789ab0", "../x"):
            self.assertIn(self.c.delete(f"/api/dvr/rules/{bad}").status_code, (400, 404, 405), bad)
        self.assertEqual(self.c.delete("/api/dvr/rules/0123456789ab?upcoming=2").status_code, 400)
        long = self.c.post("/api/dvr/rules", json={"title": "Q" * 500, "ch": 1})
        self.assertEqual(len(long.json()["rule"]["title"]), 200)
        self.assertEqual(len(self.dc.rules[-1]["title"]), 200)

    def test_preview_and_player_title(self):
        r = self.c.post("/api/dvr/rules/preview", json={"title": "Quiz", "mode": "all", "ch": 1})
        o = r.json()
        self.assertEqual((r.status_code, o["title"], o["count"], len(o["next"]), o["channel"]), (200, "Quiz", 2, 2, "News 1"))
        self.assertEqual(self.dc.rules, [])

        class G:
            async def now_prog(self, cid, t):
                return {"title": "Quiz", "start": iso(NOW - 60), "end": iso(NOW + 600)}
        main._inner.state.guide = G()
        o = self.c.post("/api/dvr/rules/preview", json={"ch": 1}).json()
        self.assertEqual((o["title"], o["count"]), ("Quiz", 1))  # mode new by default

        class N:
            async def now_prog(self, cid, t):
                return None
        main._inner.state.guide = N()
        self.assertEqual(self.c.post("/api/dvr/rules/preview", json={"ch": 1}).status_code, 404)

    def test_evaluate_route(self):
        self.dc.rules = [{"tvg_id": "news.1", "title": "Quiz", "mode": "all", "title_mode": "exact", "channel_id": 1}]
        r = self.c.post("/api/dvr/rules/evaluate", json={})
        self.assertEqual((r.status_code, r.json()["scheduled"]), (200, 2))

    def test_kids_403(self):
        self.setup_kid()
        h = {"X-Zapp-Profile": str(self.kid)}
        for m, p, b in (("GET", "/api/dvr/rules", None), ("POST", "/api/dvr/rules", {"title": "Quiz", "ch": 1}),
                        ("POST", "/api/dvr/rules/preview", {"title": "Quiz"}), ("POST", "/api/dvr/rules/evaluate", {}),
                        ("DELETE", "/api/dvr/rules/0123456789ab", None)):
            r = self.c.request(m, p, json=b, headers=h)
            self.assertEqual(r.status_code, 403, (m, p))
        self.assertEqual(self.dc.rule_calls, [])

    def test_upstream_down_clean(self):
        async def boom(*a, **k):
            raise OSError("connect to 10.0.0.9:9191 failed token=abc")
        self.dc.get_json = boom
        r = self.c.get("/api/dvr/rules")
        self.assertEqual((r.status_code, r.json()), (502, {"error": "dispatcharr unavailable"}))
        self.dc.post = boom
        r = self.c.post("/api/dvr/rules", json={"title": "Quiz", "ch": 1})
        self.assertEqual(r.status_code, 502)
        self.assertNotIn("9191", r.text)


if __name__ == "__main__":
    unittest.main()
