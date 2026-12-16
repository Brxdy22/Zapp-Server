"""1.1-dev13: binary AndroidManifest reader (apkmeta): fixtures, real APKs when present, malformed input."""
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from zapp import apkmeta

import apkfix

BUILD = Path(__file__).resolve().parents[3]  # folder holding zapp, zapp-androidtv, zapp-tools
REAL = ((str(BUILD / "zapp-androidtv/dist/zapp-tv-1.2.apk"), "1.2", 34),
        (str(BUILD / "zapp-tools/tv-test/zapp-tv-1.2.1.apk"), "1.2.1", 35))


class Parse(unittest.TestCase):
    def test_utf16_and_utf8(self):
        for u8 in (False, True):
            self.assertEqual(apkmeta.parse(apkfix.axml(code=35, name="1.2.1", utf8=u8)),
                             {"package": "com.brxdy22.zapp", "versionCode": 35, "versionName": "1.2.1"})

    def test_value_forms(self):
        m = apkmeta.parse(apkfix.axml(code=40, name="2.0", name_raw=False, code_as_string=True))
        self.assertEqual((m["versionCode"], m["versionName"]), (40, "2.0"))
        m = apkmeta.parse(apkfix.axml(code=41, with_resmap=False))  # names only: matched by string
        self.assertEqual(m["versionCode"], 41)
        with self.assertRaisesRegex(apkmeta.ApkError, "resource reference"):
            apkmeta.parse(apkfix.axml(name_ref=True))

    def test_bad(self):
        good = apkfix.axml()
        cases = [b"", b"<?xml version='1.0'?><manifest/>", good[:7], good[:40], good[:-30],
                 apkfix.axml(root="application"), apkfix.axml(package="nodots"), apkfix.axml(code=0),
                 apkfix.axml(name="")]
        bad = bytearray(good)
        struct.pack_into("<I", bad, 4, 0xFFFFFFF0)  # file size beyond the data
        cases.append(bytes(bad))
        bad = bytearray(good)
        struct.pack_into("<I", bad, 8 + 4, 4)  # string pool chunk smaller than its header
        cases.append(bytes(bad))
        bad = bytearray(good)
        struct.pack_into("<I", bad, 8 + 8, 0x7FFFFFFF)  # absurd string count
        cases.append(bytes(bad))
        for c in cases:
            with self.assertRaises(apkmeta.ApkError, msg=repr(c[:20])):
                apkmeta.parse(c)
        with self.assertRaises(apkmeta.ApkError):
            apkmeta.parse(b"\x03\x00\x08\x00" + struct.pack("<I", apkmeta.MAX_MANIFEST + 9) + bytes(apkmeta.MAX_MANIFEST + 1))

    def test_zero_size_chunk_no_loop(self):
        b = bytearray(apkfix.axml())
        struct.pack_into("<HHI", b, 8, 0x0001, 0, 0)
        with self.assertRaises(apkmeta.ApkError):
            apkmeta.parse(bytes(b))

    def test_fuzz_never_crashes(self):
        import random
        good = apkfix.axml(code=35, name="1.2.1")
        rnd = random.Random(13)
        for _ in range(1500):
            b = bytearray(good)
            for _ in range(rnd.randint(1, 6)):
                b[rnd.randrange(len(b))] = rnd.randrange(256)
            try:
                apkmeta.parse(bytes(b))
            except apkmeta.ApkError:
                pass


class Read(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def f(self, data):
        p = self.d / f"a{len(os.listdir(self.d))}.apk"
        p.write_bytes(data)
        return p

    def test_fixture_apk(self):
        for m in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            self.assertEqual(apkmeta.read(self.f(apkfix.apk(code=36, name="1.3", method=m))),
                             {"package": "com.brxdy22.zapp", "versionCode": 36, "versionName": "1.3"})
        # trailing junk after the zip still reads
        self.assertEqual(apkmeta.read(self.f(apkfix.apk() + b"x"))["versionCode"], 31)

    def test_bad_zips(self):
        with self.assertRaisesRegex(apkmeta.ApkError, "no AndroidManifest"):
            apkmeta.read(self.f(apkfix.apk(manifest=b"", extra={}).replace(b"AndroidManifest.xml", b"AndroidManifest.xmX")))
        with self.assertRaisesRegex(apkmeta.ApkError, "cannot read"):
            apkmeta.read(self.f(b"PK\x03\x04" + bytes(range(256)) * 40))
        with self.assertRaisesRegex(apkmeta.ApkError, "cannot read"):
            apkmeta.read(self.f(apkfix.apk()[:60]))
        with self.assertRaisesRegex(apkmeta.ApkError, "not binary XML"):
            apkmeta.read(self.f(apkfix.apk(manifest=b"<manifest package='x.y'/>")))
        with self.assertRaisesRegex(apkmeta.ApkError, "more than one"):
            import io
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                import warnings
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    z.writestr("AndroidManifest.xml", apkfix.axml())
                    z.writestr("AndroidManifest.xml", apkfix.axml(code=99))
            apkmeta.read(self.f(b.getvalue()))

    def test_zip_bomb_and_oversize(self):
        big = apkfix.axml() + bytes(apkmeta.MAX_MANIFEST)  # highly compressible: tiny compressed, 2 MB+ inflated
        with self.assertRaisesRegex(apkmeta.ApkError, "too big"):
            apkmeta.read(self.f(apkfix.apk(manifest=big)))
        # header lies (small file_size) but the data inflates past the cap: the read is cut at the cap
        data = bytearray(apkfix.apk(manifest=big))
        n = data.find(b"PK\x01\x02")  # central directory record: uncompressed size at +24
        struct.pack_into("<I", data, n + 24, 1000)
        struct.pack_into("<I", data, 22, 1000)  # local header uncompressed size
        with self.assertRaises(apkmeta.ApkError):
            apkmeta.read(self.f(bytes(data)))

    def test_real_apks(self):
        for path, name, code in REAL:
            with self.subTest(path=path):
                if not os.path.exists(path):
                    self.skipTest(f"{path} not present")
                self.assertEqual(apkmeta.read(path), {"package": apkmeta.APP_ID, "versionCode": code,
                                                      "versionName": name})


if __name__ == "__main__":
    unittest.main()
