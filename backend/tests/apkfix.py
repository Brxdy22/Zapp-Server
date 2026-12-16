"""1.1-dev13 test fixtures: build a minimal binary AndroidManifest.xml (AXML) and a tiny APK (zip) without aapt."""
import io
import struct
import zipfile

NS = "http://schemas.android.com/apk/res/android"
NO = 0xFFFFFFFF


def _pool(strings, utf8=False):
    data, offs = bytearray(), []
    for s in strings:
        offs.append(len(data))
        if utf8:
            e = s.encode("utf-8")
            data += bytes([len(s), len(e)]) + e + b"\x00"
        else:
            data += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\x00\x00"
    while len(data) % 4:
        data += b"\x00"
    hs = 28
    start = hs + 4 * len(strings)
    body = b"".join(struct.pack("<I", o) for o in offs) + bytes(data)
    return struct.pack("<HHIIIIII", 0x0001, hs, hs + len(body), len(strings), 0, 0x100 if utf8 else 0, start, 0) + body


def axml(package="com.brxdy22.zapp", code=31, name="1.1", utf8=False, code_as_string=False, name_raw=True,
         name_ref=False, root="manifest", with_resmap=True, extra_attrs=0):
    # string indexes: 0 versionCode, 1 versionName (resource-mapped), then the rest
    strings = ["versionCode", "versionName", "android", NS, root, "package", package, name, str(code)]
    rmap = struct.pack("<II", 0x0101021B, 0x0101021C) if with_resmap else b""
    sp = _pool(strings, utf8)
    chunks = [sp]
    if with_resmap:
        chunks.append(struct.pack("<HHI", 0x0180, 8, 8 + len(rmap)) + rmap)
    chunks.append(struct.pack("<HHIIIII", 0x0100, 16, 24, 1, NO, 2, 3))  # namespace start

    def attr(ns, nm, raw, dtype, data):
        return struct.pack("<IIIHBBI", ns, nm, raw, 8, 0, dtype, data)

    attrs = []
    if code_as_string:
        attrs.append(attr(3, 0, 8, 0x03, 8))
    else:
        attrs.append(attr(3, 0, NO, 0x10, code))
    if name_ref:
        attrs.append(attr(3, 1, NO, 0x01, 0x7F0B0001))
    elif name_raw:
        attrs.append(attr(3, 1, 7, 0x03, 7))
    else:
        attrs.append(attr(3, 1, NO, 0x03, 7))
    attrs.append(attr(NO, 5, 6, 0x03, 6))
    for _ in range(extra_attrs):
        attrs.append(attr(NO, 2, 2, 0x03, 2))
    ext = struct.pack("<IIHHHHHH", NO, 4, 20, 20, len(attrs), 0, 0, 0) + b"".join(attrs)
    chunks.append(struct.pack("<HHIII", 0x0102, 16, 16 + len(ext), 1, NO) + ext)
    chunks.append(struct.pack("<HHIIIII", 0x0103, 16, 24, 1, NO, NO, 4))
    body = b"".join(chunks)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(body)) + body


def apk(package="com.brxdy22.zapp", code=31, name="1.1", manifest=None, pad=b"", extra=None, method=zipfile.ZIP_DEFLATED):
    """Deterministic zip: AndroidManifest.xml (+ optional padding entry)."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        i = zipfile.ZipInfo("AndroidManifest.xml", (2020, 1, 1, 0, 0, 0))
        i.compress_type = method
        z.writestr(i, axml(package, code, name) if manifest is None else manifest)
        if pad:
            p = zipfile.ZipInfo("classes.dex", (2020, 1, 1, 0, 0, 0))
            z.writestr(p, pad)
        for n, d in (extra or {}).items():
            z.writestr(zipfile.ZipInfo(n, (2020, 1, 1, 0, 0, 0)), d)
    return b.getvalue()
