"""1.3.2.3-dev4 Teamarr groups (channels with tvg_id teamarr-event-*) carry ta:true and sort BEFORE the normal groups, alphabetical inside each block."""
import asyncio
import json
import sqlite3
import unittest

from zapp.channels import KEY, ORD, Channels

CH = "/api/channels/channels/"
GR = "/api/channels/groups/"


class DC:
    def __init__(self, chans, groups):
        self.d = {CH: chans, GR: groups}

    async def get_json(self, path, **kw):
        return self.d[path]


def ch(i, g, tvg=None):
    return {"id": i, "uuid": f"u{i}", "name": f"C{i}", "channel_number": i, "channel_group_id": g, "tvg_id": tvg}


def run(chans, groups):
    c = Channels.__new__(Channels)
    c.dc = DC(chans, groups)
    return [g["name"] for g in asyncio.run(Channels._fetch(c))["groups"]]


G = [{"id": 1, "name": "Alpha"}, {"id": 2, "name": "Zeta Sports"}, {"id": 3, "name": "Beta"}, {"id": 4, "name": "Mid Sports"}]


class T(unittest.TestCase):
    def test_teamarr_first(self):
        n = run([ch(1, 1), ch(2, 2, "teamarr-event-9"), ch(3, 3), ch(4, 4, "teamarr-event-1")], G)
        self.assertEqual(n, ["Mid Sports", "Zeta Sports", "Alpha", "Beta"])

    def test_mixed_group_counts(self):
        n = run([ch(1, 1, "x"), ch(2, 1, "teamarr-event-2"), ch(3, 3)], G)
        self.assertEqual(n, ["Alpha", "Beta"])

    def test_flag(self):
        c = Channels.__new__(Channels)
        c.dc = DC([ch(1, 1), ch(2, 2, "teamarr-event-9")], G)
        g = asyncio.run(Channels._fetch(c))["groups"]
        self.assertEqual(g, [{"id": 2, "name": "Zeta Sports", "ta": True}, {"id": 1, "name": "Alpha"}])

    def test_none(self):
        self.assertEqual(run([ch(1, 3), ch(2, 1)], G), ["Alpha", "Beta"])


class Cache(unittest.TestCase):
    """dev2: a list cached before the order rule (no "ord") is dropped, not served for up to TTL."""

    def mk(self, d):
        c = Channels.__new__(Channels)
        c.profile = "all"
        c.conn = sqlite3.connect(":memory:")
        c.conn.execute("CREATE TABLE cache (key TEXT PRIMARY KEY, value TEXT, fetched REAL)")
        c.conn.execute("INSERT INTO cache VALUES (?, ?, 1)", (KEY, json.dumps(d)))
        return c

    def test_old_cache_dropped(self):
        self.assertEqual(self.mk({"channels": [], "groups": []})._load(), (None, 0.0))

    def test_new_cache_kept(self):
        d = {"channels": [], "groups": [], "ord": ORD}
        self.assertEqual(self.mk(d)._load(), (d, 1))

    def test_fetch_stamps(self):
        c = Channels.__new__(Channels)
        c.dc = DC([ch(1, 1)], G)
        self.assertEqual(asyncio.run(Channels._fetch(c))["ord"], ORD)
