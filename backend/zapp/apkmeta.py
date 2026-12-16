"""1.1-dev13: read package / versionCode / versionName from an APK's binary AndroidManifest.xml (AXML). Stdlib only.

Never executes anything. Bounds: only the one zip entry AndroidManifest.xml is opened (exactly one such entry,
stored or deflated, not encrypted), its compressed and uncompressed sizes are capped (MAX_MANIFEST), the read is
cut at the cap whatever the header says, every chunk / string offset is bounds checked, and the chunk walk is a
flat loop that must advance (no recursion). Only the root <manifest> start element is looked at.

AXML layout used (frameworks/base ResourceTypes.h): file chunk RES_XML_TYPE 0x0003, then chunks; string pool
0x0001 (UTF-8 or UTF-16), resource map 0x0180 (attribute name index -> resource id), start element 0x0102.
android:versionCode = 0x0101021b (int), android:versionName = 0x0101021c (string). package has no resource id.
"""
import re
import struct
import zipfile

APP_ID = "com.brxdy22.zapp"  # the Zapp TV app's applicationId; uploads / fetches must carry it
MAX_MANIFEST = 2 * 1024 * 1024
MAX_ENTRIES = 65535
MAX_STR = 4096  # chars; manifest strings we read are short
ID_VERSION_CODE = 0x0101021B
ID_VERSION_NAME = 0x0101021C
NO_INDEX = 0xFFFFFFFF
T_REFERENCE, T_STRING, T_INT_DEC, T_INT_HEX = 0x01, 0x03, 0x10, 0x11
_PKG = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+\Z")


class ApkError(ValueError):
    pass


def read(path) -> dict:
    """APK file -> {"package", "versionCode", "versionName"}. Raises ApkError with a clear message."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > MAX_ENTRIES:
                raise ApkError("APK has too many zip entries")
            hits = [i for i in infos if i.filename == "AndroidManifest.xml"]
            if not hits:
                raise ApkError("APK has no AndroidManifest.xml")
            if len(hits) > 1:
                raise ApkError("APK has more than one AndroidManifest.xml")
            i = hits[0]
            if i.flag_bits & 0x1:
                raise ApkError("APK manifest is encrypted")
            if i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ApkError("APK manifest uses an unsupported compression")
            if i.file_size > MAX_MANIFEST or i.compress_size > MAX_MANIFEST:
                raise ApkError("APK manifest too big")
            with z.open(i) as f:
                data = f.read(MAX_MANIFEST + 1)
            if len(data) > MAX_MANIFEST:
                raise ApkError("APK manifest too big")
    except ApkError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, EOFError, OSError, NotImplementedError, ValueError,
            RuntimeError, struct.error) as e:
        raise ApkError(f"cannot read the APK ({type(e).__name__})") from None
    return parse(data)


def _u16(b, o):
    return struct.unpack_from("<H", b, o)[0]


def _u32(b, o):
    return struct.unpack_from("<I", b, o)[0]


class _Pool:
    def __init__(self, b, start, size):
        hs = _u16(b, start + 2)
        if hs < 28 or size < hs:
            raise ApkError("bad manifest string pool")
        self.b, self.start, self.end = b, start, start + size
        self.count = _u32(b, start + 8)
        flags = _u32(b, start + 16)
        self.utf8 = bool(flags & 0x100)
        self.strings = start + _u32(b, start + 20)
        if self.count > (size - hs) // 4 or start + hs + 4 * self.count > self.end or self.strings > self.end:
            raise ApkError("bad manifest string pool")
        self.offs = start + hs

    def get(self, i):
        if i == NO_INDEX:
            return None
        if i >= self.count:
            raise ApkError("bad manifest string index")
        b, end = self.b, self.end
        o = self.strings + _u32(b, self.offs + 4 * i)
        try:
            if self.utf8:
                n = b[o]  # utf-16 length (skipped), 1 or 2 bytes
                o += 2 if n & 0x80 else 1
                n = b[o]
                if n & 0x80:
                    n = ((n & 0x7F) << 8) | b[o + 1]
                    o += 2
                else:
                    o += 1
                if n > MAX_STR * 4 or o + n > end:
                    raise ApkError("bad manifest string")
                return b[o:o + n].decode("utf-8", "replace")
            n = _u16(b, o)
            o += 2
            if n & 0x8000:
                n = ((n & 0x7FFF) << 16) | _u16(b, o)
                o += 2
            if n > MAX_STR or o + 2 * n > end:
                raise ApkError("bad manifest string")
            return b[o:o + 2 * n].decode("utf-16-le", "replace")
        except (IndexError, struct.error):
            raise ApkError("bad manifest string") from None


def parse(b: bytes) -> dict:
    """AXML bytes -> {"package", "versionCode", "versionName"}. Raises ApkError."""
    try:
        return _parse(bytes(b))
    except struct.error:
        raise ApkError("manifest truncated") from None


def _parse(b: bytes) -> dict:
    if len(b) > MAX_MANIFEST:
        raise ApkError("APK manifest too big")
    if len(b) < 8 or _u16(b, 0) != 0x0003:
        raise ApkError("AndroidManifest.xml is not binary XML")
    hs, total = _u16(b, 2), _u32(b, 4)
    if hs < 8 or total > len(b) or total < hs:
        raise ApkError("manifest truncated")
    pool, resmap, o = None, [], hs
    while o + 8 <= total:
        t, chs, size = _u16(b, o), _u16(b, o + 2), _u32(b, o + 4)
        if chs < 8 or size < chs or o + size > total:
            raise ApkError("bad manifest chunk")
        if t == 0x0001 and pool is None:
            pool = _Pool(b, o, size)
        elif t == 0x0180:
            n = (size - chs) // 4
            resmap = list(struct.unpack_from(f"<{n}I", b, o + chs))
        elif t == 0x0102:
            if pool is None:
                raise ApkError("manifest has no string pool")
            return _manifest(b, o, chs, size, pool, resmap)
        o += size
    raise ApkError("manifest has no <manifest> element")


def _manifest(b, o, chs, size, pool, resmap):
    x = o + chs  # ResXMLTree_attrExt
    if chs < 16 or x + 20 > o + size:
        raise ApkError("bad manifest element")
    if pool.get(_u32(b, x + 4)) != "manifest":
        raise ApkError("manifest root is not <manifest>")
    astart, asize, acount = _u16(b, x + 8), _u16(b, x + 10), _u16(b, x + 12)
    if asize < 20 or x + astart + asize * acount > o + size:
        raise ApkError("bad manifest attributes")
    pkg = code = name = None
    for k in range(acount):
        a = x + astart + k * asize
        ni, raw, dtype, data = _u32(b, a + 4), _u32(b, a + 8), b[a + 15], _u32(b, a + 16)
        rid = resmap[ni] if ni < len(resmap) else None
        an = pool.get(ni) if rid is None else None
        if rid == ID_VERSION_CODE or (rid is None and an == "versionCode"):
            if dtype in (T_INT_DEC, T_INT_HEX):
                code = data
            elif raw != NO_INDEX or dtype == T_STRING:
                s = pool.get(raw if raw != NO_INDEX else data) or ""
                code = int(s) if re.fullmatch(r"\d{1,10}", s.strip()) else None
            if code is None:
                raise ApkError("APK versionCode is not a plain number")
        elif rid == ID_VERSION_NAME or (rid is None and an == "versionName"):
            if dtype == T_REFERENCE:
                raise ApkError("APK versionName is a resource reference (not supported)")
            name = pool.get(raw if raw != NO_INDEX else (data if dtype == T_STRING else NO_INDEX))
        elif rid is None and an == "package":
            pkg = pool.get(raw if raw != NO_INDEX else (data if dtype == T_STRING else NO_INDEX))
    if not pkg or not _PKG.fullmatch(pkg) or len(pkg) > 255:
        raise ApkError("APK has no valid package name")
    if code is None or not 0 < code <= 2100000000:
        raise ApkError("APK has no valid versionCode")
    if not name:
        raise ApkError("APK has no versionName")
    return {"package": pkg, "versionCode": code, "versionName": name.strip()}
