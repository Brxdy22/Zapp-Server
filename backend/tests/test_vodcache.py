"""VOD disk cache files: intervals, sparse file, eviction, disk floor, retention, restart. No network."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from zapp import vodcache as vc


def store(tmp, cap=1000, keep=0, free=10**12, days=3):
    s = vc.Store(Path(tmp) / "c", cap, keep, days)
    s.disk_free = lambda: free
    return s


class Intervals(unittest.TestCase):
    def test_add_merges(self):
        iv = []
        for a, b in ((10, 20), (30, 40), (0, 5), (20, 30), (50, 50)):
            vc.add(iv, a, b)
        self.assertEqual(iv, [[0, 5], [10, 40]])
        vc.add(iv, 3, 100)
        self.assertEqual(iv, [[0, 100]])

    def test_end_and_gap(self):
        iv = [[0, 10], [20, 30]]
        self.assertEqual((vc.end_of(iv, 5), vc.end_of(iv, 10), vc.end_of(iv, 25)), (10, 10, 30))
        self.assertEqual(vc.gap_from(iv, 0, 30), 10)
        self.assertEqual(vc.gap_from(iv, 25, 40), 30)
        self.assertEqual(vc.gap_from(iv, 25, 30), 10)  # wraps to the first hole
        self.assertIsNone(vc.gap_from([[0, 30]], 0, 30))


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_write_read_restart(self):
        s = store(self.tmp.name)
        e = s.open(1, "s", 100, "mkv", 5)
        e.write(50, b"abc")
        e.write(98, b"xyzzy")  # clipped at total
        self.assertEqual(e.read(50, 3), b"abc")
        self.assertEqual(e.path.stat().st_size, 100)
        self.assertEqual(e.path.stat().st_mode & 0o777, 0o600)
        e.save(sync=True)
        e.close()
        (s.root / "orphan.bin").write_bytes(b"x")
        e2 = store(self.tmp.name).get(1, "s")
        self.assertEqual((e2.iv, e2.total, e2.mid), ([[50, 53], [98, 100]], 100, 5))
        self.assertFalse((s.root / "orphan.bin").exists())

    def test_truncated_file_is_not_claimed(self):
        s = store(self.tmp.name)
        e = s.open(1, "s", 100)
        e.write(0, b"a" * 80)
        e.save()
        e.close()
        os.truncate(e.path, 30)
        self.assertEqual(store(self.tmp.name).get(1, "s").iv, [[0, 30]])

    def test_other_size_is_another_file(self):
        s = store(self.tmp.name)
        a = s.open(1, "s", 100)
        a.write(0, b"a")
        b = s.open(1, "s", 200)
        self.assertTrue(a.dead)
        self.assertEqual((b.iv, b.total), ([], 200))
        self.assertIsNot(s.open(2, "s", 200), b)  # another account: never spliced

    def test_evicts_oldest_unused_only(self):
        s = store(self.tmp.name, cap=300)
        a, b = s.open(1, "a", 100), s.open(1, "b", 100)
        a.write(0, b"a" * 100)
        b.write(0, b"b" * 100)
        a.used, b.used = 1, 2
        s.open(1, "c", 150)
        self.assertEqual((s.get(1, "a"), s.get(1, "b")), (None, b))

    def test_never_deletes_in_use_or_pinned_and_nothing_when_hopeless(self):
        s = store(self.tmp.name, cap=300)
        a, b = s.open(1, "a", 100), s.open(1, "b", 100, pinned=True)
        old = s.open(1, "o", 50)
        old.write(0, b"o" * 50)
        a.refs = 1
        self.assertIsNone(s.open(1, "c", 250))
        self.assertIs(s.get(1, "o"), old)  # not deleted for nothing
        self.assertIs(s.get(1, "a"), a)
        self.assertIs(s.get(1, "b"), b)

    def test_disk_floor(self):
        self.assertIsNone(store(self.tmp.name, keep=50, free=120).open(1, "a", 100))
        self.assertIsNotNone(store(self.tmp.name, keep=50, free=150).open(1, "a", 100))

    def test_retention(self):
        s = store(self.tmp.name)
        a, b = s.open(1, "a", 10), s.open(1, "b", 10, pinned=True)
        a.used = b.used = time.time() - 4 * 86400
        s.sweep(keep={b.key})
        self.assertEqual((s.get(1, "a"), s.get(1, "b")), (None, b))
        s.sweep()
        self.assertIsNone(s.get(1, "b"))

    def test_off_unless_env(self):
        with mock.patch.dict(os.environ, {"VOD_CACHE": "0"}):
            self.assertIsNone(vc.from_env(Path(self.tmp.name)))
        with mock.patch.dict(os.environ, {"VOD_CACHE": "1", "VOD_CACHE_GB": "2"}):
            self.assertEqual(vc.from_env(Path(self.tmp.name)).cap, 2 * vc.GB)


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_names(self):
        self.assertEqual(vc.folder_name("A/B\\C\n\x00D", 5), "A B C D [5]")
        self.assertEqual(vc.folder_name("..", 5), "5")
        self.assertEqual(vc.folder_name("../..", "e7"), "e7")
        self.assertEqual(vc.folder_name("", "e7"), "e7")
        long = vc.folder_name("\u00e9" * 400, 123)
        self.assertLessEqual(len(long.encode()), vc.NAME_MAX + 6)
        self.assertEqual(vc.title_of({"name": "Movie Title", "year": 2021}), "Movie Title (2021)")
        self.assertEqual(vc.title_of({"name": "Movie Title (2021)", "year": 2021}), "Movie Title (2021)")
        self.assertEqual(vc.title_of({"name": "x", "folder": "Show S01E02"}), "Show S01E02")

    def test_same_title_apart_and_folders_go(self):
        s = vc.Store(Path(self.tmp.name), 10**6, 0, 3)
        a = s.open(1, "a", 100, mid=1, title="Movie Title (2021)")
        b = s.open(1, "b", 100, mid=2, title="Movie Title (2021)")
        c = s.open(2, "c", 100, mid=1, title="Movie Title (2021)")  # another account, same title
        self.assertNotEqual(a.path.parent, b.path.parent)
        self.assertEqual(a.path.parent, c.path.parent)
        s.drop(a)
        self.assertTrue(c.path.parent.is_dir())
        s.drop(c)
        self.assertFalse(c.path.parent.exists())
        s.clear()
        self.assertEqual(list(s.root.iterdir()), [])
        b = s.open(1, "b", 100, mid=2, title="Movie Title (2021)")
        b.used -= 4 * 86400
        s.sweep()
        self.assertEqual(list(s.root.iterdir()), [])

    def test_flat_layout_moves_in_and_survives_restart(self):
        root = Path(self.tmp.name)
        s = vc.Store(root, 10**6, 0, 3)
        e = s.open(1, "a", 100, mid=5, pinned=True)
        e.write(0, b"abc")
        e.save(sync=True)
        e.close()
        name = e.path.stem
        for p in (e.path, e.path.with_suffix(".json")):  # as an older version left it
            os.replace(p, root / p.name)
        e.path.parent.rmdir()
        (root / "jobs.json").write_text("[]")
        for _ in range(2):
            s = vc.Store(root, 10**6, 0, 3)
            got = s.get(1, "a")
            self.assertEqual((got.path, got.pinned, got.iv, got.read(0, 3)),
                             (root / "5" / f"{name}.bin", True, [[0, 3]], b"abc"))
            got.close()
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["5", "jobs.json"])


if __name__ == "__main__":
    unittest.main()
