"""1.1-dev4: TV app (APK) updates served by Zapp. See docs/DEVICE_API.md "TV app update".

Pull only: an admin uploads a signed APK in Settings > TV app; paired TVs ask GET /api/device/app-update (their
version from X-Zapp-App), download GET /api/device/app-apk (Range, ETag = sha256) and report progress to
POST /api/device/app-update/status. The server never reaches into a TV. The TV checks the signing cert and asks
the user to confirm the install; the server only checks the zip magic, size and computes sha256.

Store: DATA_DIR/tvapp/ holds zapp-tv-<versionName>.apk + .sha256 and meta.json (current entry fields plus
"previous"). Newest + previous only; files not named in meta.json are removed after each change. File names come
from the validated versionName only (the uploaded file name is never used).

Upload: multipart/form-data (file; versionName / versionCode optional overrides that must equal the APK manifest,
1.1-dev13: apkmeta reads them; package must be apkmeta.APP_ID), parsed by a small streaming parser (no extra
dependency): the file part goes straight to a temp file in the store dir, hashed on the way, cut at MAX_APK.
"""
import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path

from starlette.responses import FileResponse, JSONResponse, Response

from . import apkmeta
from . import devices as zdev

log = logging.getLogger("zapp.tvapp")

MAX_APK = 80 * 1024 * 1024
SLACK = 64 * 1024  # multipart framing + text fields on top of the file
FIELD_MAX = 64
HEAD_MAX = 2048
VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){1,3}\Z")  # 1.1, 1.1.1, 1.0.0.1
CODE_MAX = 2100000000  # Android's versionCode ceiling
MAGIC = b"PK\x03\x04"
APK_TYPE = "application/vnd.android.package-archive"
STATES = ("downloading", "verifying", "awaiting-confirm", "installed", "failed",
          "waiting", "installing",  # 1.1-dev6: optional extra steps a later TV build may send (1.1 does not)
          "awaiting-approval")  # 1.1-dev7 (TV 1.1.1+): downloaded + verified, waits for Approve (admin or TV button)
DETAIL_MAX = 120
STATUS_BODY = 2048  # longer detail is cut to DETAIL_MAX
FLUSH = 1024 * 1024
_NS = {"Cache-Control": "no-store"}
_BOUND = re.compile(r'boundary=(?:"([^"]{1,70})"|([^\s;,"]{1,70}))', re.I)
_DISP = re.compile(rb'\bname="([^"]{0,64})"')
_FILE = re.compile(rb'\bfilename="')
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def apk_name(v: str) -> str:
    if not VERSION.fullmatch(v or ""):
        raise ValueError("bad version")
    return f"zapp-tv-{v}.apk"


class Bad(Exception):
    def __init__(self, msg, status=400):
        super().__init__(msg)
        self.msg, self.status = msg, status


class Store:
    """Stored APKs (newest + previous); meta kept in memory, read once at boot (no hashing at boot)."""

    def __init__(self, root):
        self.root = Path(root)
        self.current = self.previous = None
        self.busy = False
        try:
            m = json.loads((self.root / "meta.json").read_text())
            prev = m.pop("previous", None)
            self.current = self._ok(m)
            self.previous = self._ok(prev) if self.current else None
        except FileNotFoundError:
            pass
        except Exception:
            log.warning("tvapp meta.json unreadable: ignored", exc_info=True)
        try:
            for p in self.root.glob(".up-*"):  # an upload cut by a restart
                p.unlink(missing_ok=True)
        except OSError:
            pass

    def _ok(self, e):
        """A meta entry whose APK exists with the recorded size, else None."""
        if not isinstance(e, dict):
            return None
        try:
            e = {"versionName": str(e["versionName"]), "versionCode": int(e["versionCode"]), "size": int(e["size"]),
                 "sha256": str(e["sha256"]), "uploaded": float(e["uploaded"])}
            if not re.fullmatch(r"[0-9a-f]{64}", e["sha256"]):
                return None
            if (self.root / apk_name(e["versionName"])).stat().st_size != e["size"]:
                return None
        except (KeyError, TypeError, ValueError, OSError):
            return None
        return e

    def path(self, e=None) -> Path:
        return self.root / apk_name((e or self.current)["versionName"])

    def view(self) -> dict:
        return {"current": self.current, "previous": self.previous}

    def version(self):
        return self.current["versionName"] if self.current else None

    # ---------- writes (run off the loop) ----------
    def _save(self):
        if self.current is None:
            (self.root / "meta.json").unlink(missing_ok=True)
        else:
            tmp = self.root / f".meta-{secrets.token_hex(4)}"
            tmp.write_text(json.dumps({**self.current, "previous": self.previous}))
            os.replace(tmp, self.root / "meta.json")
        keep = {apk_name(e["versionName"]) for e in (self.current, self.previous) if e}
        keep |= {k[:-4] + ".sha256" for k in keep}
        for p in self.root.glob("zapp-tv-*"):
            if p.name not in keep:
                p.unlink(missing_ok=True)

    def commit(self, tmp: Path, name: str, code: int, size: int, sha: str) -> dict:
        """Move an uploaded temp file in as the current APK; the old current becomes previous (same name:
        replaced, previous kept)."""
        e = {"versionName": name, "versionCode": code, "size": size, "sha256": sha, "uploaded": time.time()}
        dst = self.root / apk_name(name)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
        side = dst.with_suffix(".sha256")
        stmp = self.root / f".sha-{secrets.token_hex(4)}"
        stmp.write_text(f"{sha}  {dst.name}\n")
        os.replace(stmp, side)
        old = self.current
        if old is not None and old["versionName"] != name:
            self.previous = old
        elif self.previous is not None and self.previous["versionName"] == name:
            self.previous = None
        self.current = e
        self._save()
        log.info("TV app %s (code %s, %d bytes) stored", name, code, size)
        return e

    def clear(self):
        self.current = self.previous = None
        self._save()
        log.info("TV app store emptied")


# ---------- multipart upload (streaming) ----------
class _Up:
    def __init__(self, root: Path):
        self.root = root
        self.tmp = None
        self.fd = None
        self.h = hashlib.sha256()
        self.size = 0
        self.head = b""
        self.pend = bytearray()
        self.files = 0

    def open(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.tmp = self.root / f".up-{secrets.token_hex(8)}"
        self.fd = os.open(self.tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    def _flush(self, data):
        self.h.update(data)
        os.write(self.fd, data)

    async def data(self, b):
        if not b:
            return
        self.size += len(b)
        if self.size > MAX_APK:
            raise Bad("APK too big (max 80 MB)", 413)
        if len(self.head) < 4:
            self.head += b[:4 - len(self.head)]
        self.pend += b
        if len(self.pend) >= FLUSH:
            buf, self.pend = bytes(self.pend), bytearray()
            await asyncio.to_thread(self._flush, buf)

    async def end(self):
        if self.pend:
            buf, self.pend = bytes(self.pend), bytearray()
            await asyncio.to_thread(self._flush, buf)

    def close(self, drop):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
        if drop and self.tmp is not None:
            self.tmp.unlink(missing_ok=True)


async def _parse(request, up: _Up) -> dict:
    """Stream a multipart body: text fields (<= FIELD_MAX bytes) returned, the "file" part written via up."""
    ct = request.headers.get("content-type", "")
    m = _BOUND.search(ct)
    if not ct.lower().startswith("multipart/form-data") or not m:
        raise Bad("multipart/form-data expected")
    d = b"\r\n--" + (m.group(1) or m.group(2)).encode("latin-1")
    cl = request.headers.get("content-length")
    if cl is not None:
        try:
            if int(cl) > MAX_APK + SLACK:
                raise Bad("APK too big (max 80 MB)", 413)
        except ValueError:
            raise Bad("bad content-length")
    fields, buf, state, total = {}, bytearray(b"\r\n"), "pre", 0
    name = None
    val = bytearray()
    is_file = False
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_APK + SLACK:
            raise Bad("APK too big (max 80 MB)", 413)
        buf += chunk
        while True:
            if state == "pre":
                i = buf.find(d)
                if i < 0:
                    if len(buf) > HEAD_MAX:
                        raise Bad("bad form")
                    break
                del buf[:i + len(d)]
                state = "delim"
            elif state == "delim":
                if len(buf) < 2:
                    break
                if buf[:2] == b"--":
                    state = "done"
                    break
                if buf[:2] != b"\r\n":
                    raise Bad("bad form")
                del buf[:2]
                state = "head"
            elif state == "head":
                i = buf.find(b"\r\n\r\n")
                if i < 0:
                    if len(buf) > HEAD_MAX:
                        raise Bad("bad form")
                    break
                head = bytes(buf[:i])
                del buf[:i + 4]
                n = _DISP.search(head)
                name = n.group(1).decode("latin-1") if n else ""
                is_file = name == "file" and bool(_FILE.search(head))
                if is_file:
                    up.files += 1
                    if up.files > 1:
                        raise Bad("one file only")
                    up.open()
                val = bytearray()
                state = "body"
            elif state == "body":
                i = buf.find(d)
                cut = i if i >= 0 else max(0, len(buf) - len(d) + 1)
                part = bytes(buf[:cut])
                del buf[:cut]
                if is_file:
                    await up.data(part)
                else:
                    val += part
                    if len(val) > FIELD_MAX:
                        raise Bad("field too long")
                if i < 0:
                    break
                del buf[:len(d)]
                if is_file:
                    await up.end()
                elif name:
                    fields[name] = val.decode("utf-8", "replace").strip()
                state = "delim"
            else:  # done: ignore the epilogue
                buf.clear()
                break
    if state != "done":
        raise Bad("bad form")
    return fields


async def _upload(request, st: Store):
    if st.busy:
        raise Bad("another upload is running", 409)
    st.busy = True
    up = _Up(st.root)
    ok = False
    try:
        f = await _parse(request, up)
        # 1.1-dev13: versionName / versionCode are optional overrides; the APK manifest is authoritative
        name, code = f.get("versionName", ""), f.get("versionCode", "")
        if name and not VERSION.fullmatch(name):
            raise Bad("bad versionName (like 1.1 or 1.1.1)")
        if code and (not re.fullmatch(r"\d{1,10}", code) or not 0 < int(code) <= CODE_MAX):
            raise Bad("bad versionCode")
        if up.tmp is None or up.size == 0:
            raise Bad("APK file missing")
        if up.head != MAGIC:
            raise Bad("not an APK (zip) file")
        up.close(False)
        m = await asyncio.to_thread(manifest, up.tmp)
        if name and name != m["versionName"]:
            raise Bad(f"versionName {name} does not match the APK ({m['versionName']}); the APK is authoritative: "
                      "leave the field empty")
        if code and int(code) != m["versionCode"]:
            raise Bad(f"versionCode {code} does not match the APK ({m['versionCode']}); the APK is authoritative: "
                      "leave the field empty")
        name, code = m["versionName"], m["versionCode"]
        cur = st.current
        if cur is not None and code < cur["versionCode"]:
            raise Bad(f"older than the stored app (code {cur['versionCode']})", 409)
        await asyncio.to_thread(st.commit, up.tmp, name, code, up.size, up.h.hexdigest())
        ok = True
        return m
    finally:
        up.close(not ok)
        st.busy = False


def manifest(path) -> dict:
    """1.1-dev13: package / versionCode / versionName from the APK manifest; Bad(400) unless it is the Zapp TV app
    with a store-safe versionName."""
    try:
        m = apkmeta.read(path)
    except apkmeta.ApkError as e:
        raise Bad(str(e))
    if m["package"] != apkmeta.APP_ID:
        raise Bad(f"APK package is {m['package'][:80]}, expected {apkmeta.APP_ID}")
    if not VERSION.fullmatch(m["versionName"]):
        raise Bad(f"APK versionName {_CTRL.sub('', m['versionName'])[:40]!r} is not like 1.1 or 1.1.1")
    if m["versionCode"] > CODE_MAX:
        raise Bad("APK versionCode too big")
    return m


def _store(request) -> Store | None:
    return getattr(request.app.state, "tvapp", None)


async def tvapp(request):
    """Admin: GET -> {current, previous, auto?, latest_remote?}; POST multipart -> store a new APK; DELETE -> remove all."""
    st = _store(request)
    if st is None:
        return JSONResponse({"error": "not ready"}, status_code=503, headers=_NS)
    extra = {}
    if request.method == "POST":
        try:
            extra["upload"] = await _upload(request, st)  # 1.1-dev13: what the APK manifest said
        except Bad as e:
            return JSONResponse({"error": e.msg}, status_code=e.status, headers=_NS)
    elif request.method == "DELETE":
        if st.busy:
            return JSONResponse({"error": "an upload is running"}, status_code=409, headers=_NS)
        await asyncio.to_thread(st.clear)
    f = getattr(request.app.state, "tvfetch", None)  # 1.1-dev5: GitHub auto/manual fetch state (additive)
    sc = getattr(request.app.state, "tvsched", None)  # 1.1-dev11: schedule, next_run, last_run (additive)
    return JSONResponse({**st.view(), **(f.view() if f is not None else {}), **(sc.view() if sc is not None else {}),
                         **extra},
                        headers=_NS)


# ---------- device side ----------
def _did(request):
    did = request.scope.get("state", {}).get("device")
    d = getattr(request.app.state, "devices", None)
    return (did, d) if did is not None and d is not None and did in d.meta else (None, d)


def _no():
    return JSONResponse({"error": "device token needed"}, status_code=401, headers=_NS)


def offer(d, did, raw=None) -> dict | None:
    """{version, code, sha256, size, url, requested, approved, run} when the stored APK is newer than the device's
    app. 1.1-dev7: approved = Approve pressed for this run or Settings tvAppApprove off; run = run id (new per
    Update / Retry). TV 1.1 ignores both."""
    st = getattr(d, "tvapp", None)
    cur = st.current if st is not None else None
    if cur is None:
        return None
    app = zdev.app_of(raw) or d.meta.get(did, {}).get("app")
    if not zdev.older(app, cur["versionName"]):
        return None
    req = bool(d.upd.get(did))
    if hasattr(d, "acked"):
        d.acked(did, req)  # 1.1-dev6: the TV now knows it was asked (stage "waiting for idle"); dev7: heartbeat
    ok = d.approved(did) if hasattr(d, "approved") else True
    run = d.run_id(did) if hasattr(d, "run_id") else 0
    return {"version": cur["versionName"], "code": cur["versionCode"], "sha256": cur["sha256"], "size": cur["size"],
            "url": "/api/device/app-apk", "requested": req, "approved": ok, "run": run}


async def app_update(request):
    """Device: GET -> 204 when nothing newer than its X-Zapp-App version, else the offer."""
    did, d = _did(request)
    if did is None:
        return _no()
    o = offer(d, did, zdev.app_raw(request.scope))
    if o is None:
        return Response(status_code=204, headers=_NS)
    return JSONResponse(o, headers=_NS)


async def app_apk(request):
    """Device: the stored APK (Range, ETag = "<sha256>"). 404 when none stored."""
    did, d = _did(request)
    if did is None:
        return _no()
    st = getattr(d, "tvapp", None)
    cur = st.current if st is not None else None
    if cur is None:
        return JSONResponse({"error": "no app stored"}, status_code=404, headers=_NS)
    return FileResponse(st.path(cur), media_type=APK_TYPE, filename=apk_name(cur["versionName"]),
                        headers={"etag": f'"{cur["sha256"]}"', "cache-control": "no-cache"})


async def app_status(request):
    """Device: POST {state, detail?, pct?} -> 204. 1.1-dev6: feeds the update run (devices.set_status: step times,
    history, persisted); installed / failed end the request."""
    did, d = _did(request)
    if did is None:
        return _no()
    from .reqbody import capped
    raw = await capped(request, STATUS_BODY)
    try:
        b = json.loads(raw) if raw is not None else None
    except ValueError:
        b = None
    if not isinstance(b, dict) or b.get("state") not in STATES:
        return JSONResponse({"error": "bad status"}, status_code=400, headers=_NS)
    det, pct = b.get("detail"), b.get("pct")
    if det is not None and not isinstance(det, str):
        return JSONResponse({"error": "bad detail"}, status_code=400, headers=_NS)
    if pct is not None and (type(pct) is not int):
        return JSONResponse({"error": "bad pct"}, status_code=400, headers=_NS)
    det = (_CTRL.sub(" ", det)[:DETAIL_MAX].strip() or None) if det else None
    d.set_status(did, b["state"], det, max(0, min(100, pct)) if pct is not None else None)
    return Response(status_code=204, headers=_NS)


ROUTES = (("/api/tvapp", tvapp, ["GET", "POST", "DELETE"]),
          ("/api/device/app-update", app_update, ["GET"]),
          ("/api/device/app-update/status", app_status, ["POST"]),
          ("/api/device/app-apk", app_apk, ["GET", "HEAD"]))
ADMIN = "/api/tvapp"
APK_PATH = "/api/device/app-apk"
