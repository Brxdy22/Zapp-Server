"""1.1-dev5: fetch the newest TV app (APK) from the public TV repo's GitHub Releases into the tvapp.py store.

Auto (Settings tvAppAuto): "off" | "fetch" (check daily, store a newer APK) | "update" (fetch + ask every TV whose
app is older to update; the TV picks the moment, same requested flag as Settings > Devices > Update). Manual:
POST /api/tvapp/check (admin) runs the same fetch now. Outbound HTTPS only, no auth, no token.

A release must ship (asset names exact, <ver> = the tag without a leading "v", 2-4 numeric parts like 1.1):
  zapp-tv-<ver>.apk          the signed APK
  zapp-tv-<ver>.apk.sha256   its sha256 (sha256sum format or the bare hex); required, must match
  zapp-tv-<ver>.json         {"versionName": "<ver>", "versionCode": N}; or a "versionCode: N" line in the notes
Drafts and pre-releases are skipped (releases/latest never returns them; checked anyway).

Safety: only https hosts under github.com / githubusercontent.com (redirects followed by hand, each hop checked),
80 MB cap, timeouts, zip magic, size = the asset's size, sha256 must equal the .sha256 asset, never a downgrade
(versionCode must be above the stored one, else nothing happens), one fetch at a time (and never during a manual
upload: Store.busy), file names built from the validated version only. ETag kept in memory (304 = no rate cost).
"""
import asyncio
import hashlib
import json
import logging
import os
import random
import re
import secrets
import time
from urllib.parse import urlsplit

import httpx

from . import tvapp

log = logging.getLogger("zapp.tvfetch")

DEFAULT_REPO = "Brxdy22/Zapp-AndroidTV"
MODES = ("off", "fetch", "update")
REPO_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}")
API = "https://api.github.com/repos/{}/releases/latest"
UA = "zapp"
SMALL = 4096  # .sha256 / .json asset cap
META_MAX = 2 * 1024 * 1024  # release JSON cap
HOPS = 5
BOOT_DELAY = 300  # first auto check 5 min after boot
EVERY = 24 * 3600
JITTER = 1800
WAKE = 3600  # the loop re-reads the mode at least hourly
DEADLINE = 600  # whole fetch, seconds
_SHA = re.compile(r"\b([0-9a-fA-F]{64})\b")
_CODE = re.compile(r"(?im)^[\s>*`-]*versionCode\s*[:=]\s*`?(\d{1,10})`?\s*$")


def ok_repo(v) -> bool:
    return type(v) is str and bool(REPO_RE.fullmatch(v)) and not v.split("/")[1].strip(".") == ""


def allowed(url) -> bool:
    """https, default port, no user info, host github.com / githubusercontent.com or a subdomain of them."""
    try:
        u = urlsplit(url)
        port = u.port
    except (TypeError, ValueError):
        return False
    h = (u.hostname or "").lower()
    if u.scheme != "https" or u.username is not None or u.password is not None or port not in (None, 443):
        return False
    return any(h == d or h.endswith("." + d) for d in ("github.com", "githubusercontent.com"))


class Fail(Exception):
    pass


def _ver(tag):
    v = (tag or "").strip() if isinstance(tag, str) else ""
    v = v[1:] if v[:1] in ("v", "V") else v
    return v if tvapp.VERSION.fullmatch(v) else None


def parse_release(j) -> dict:
    """GitHub release JSON -> {version, tag, apk: {url, size}, sha: url, meta: url | None, body}. Raises Fail."""
    if not isinstance(j, dict):
        raise Fail("bad answer from GitHub")
    if j.get("draft") or j.get("prerelease"):
        raise Fail("latest release is a draft or pre-release")
    assets = {}
    for a in j.get("assets") or ():
        if isinstance(a, dict) and isinstance(a.get("name"), str) and isinstance(a.get("browser_download_url"), str):
            assets[a["name"]] = a
    v = _ver(j.get("tag_name"))
    if v is None or f"zapp-tv-{v}.apk" not in assets:  # tag not a plain version: the one zapp-tv-<ver>.apk asset
        found = {m.group(1) for n in assets if (m := re.fullmatch(r"zapp-tv-(.+)\.apk", n)) and _ver(m.group(1))}
        if len(found) != 1:
            raise Fail("release has no zapp-tv-<version>.apk asset")
        v = found.pop()
    apk = assets[tvapp.apk_name(v)]
    sha = assets.get(tvapp.apk_name(v) + ".sha256")
    if sha is None:
        raise Fail(f"release has no zapp-tv-{v}.apk.sha256 asset")
    meta = assets.get(f"zapp-tv-{v}.json")
    size = apk.get("size")
    if type(size) is not int or not 0 < size <= tvapp.MAX_APK:
        raise Fail("APK asset size missing or over 80 MB")
    for u in (apk["browser_download_url"], sha["browser_download_url"], meta and meta["browser_download_url"]):
        if u is not None and not allowed(u):
            raise Fail("asset URL not on github.com")
    body = j.get("body") if isinstance(j.get("body"), str) else ""
    return {"version": v, "tag": str(j.get("tag_name") or "")[:40], "apk": {"url": apk["browser_download_url"],
            "size": size}, "sha": sha["browser_download_url"], "meta": meta and meta["browser_download_url"],
            "body": body[:20000]}


def code_from(meta_raw, body, version) -> int | None:
    """versionCode from the zapp-tv-<ver>.json asset (versionName must match) or a "versionCode: N" notes line."""
    if meta_raw is not None:
        try:
            m = json.loads(meta_raw)
        except ValueError:
            m = None
        if isinstance(m, dict) and m.get("versionName") == version and type(m.get("versionCode")) is int:
            c = m["versionCode"]
            return c if 0 < c <= tvapp.CODE_MAX else None
    hits = {int(x) for x in _CODE.findall(body or "")}
    if len(hits) == 1:
        c = hits.pop()
        return c if 0 < c <= tvapp.CODE_MAX else None
    return None


def sha_from(raw) -> str | None:
    m = _SHA.search(raw.decode("ascii", "replace")) if raw else None
    return m.group(1).lower() if m else None


class Fetcher:
    def __init__(self, store, devices=None, settings=None, transport=None):
        self.store, self.devices, self.settings = store, devices, settings
        self.transport = transport  # tests: httpx.MockTransport
        self.lock = asyncio.Lock()
        self.last = None  # {at, ok, version, error, stored}
        self.remote = None  # {version, code} of the latest release seen
        self.etag = self.cached = None  # conditional request: ETag + the parsed release it belongs to
        self.code_for = None  # (version, code) read for self.cached
        self.task = None
        self.wake = None  # asyncio.Event, made in start() (bound to the running loop)
        self.auto_at = 0.0  # last automatic run

    # ---------- settings ----------
    def cfg(self):
        s = self.settings.get()["settings"] if self.settings is not None else {}
        mode = s.get("tvAppAuto", "off")
        repo = s.get("tvAppRepo") or DEFAULT_REPO
        return (mode if mode in MODES else "off"), (repo if ok_repo(repo) else DEFAULT_REPO)

    def view(self) -> dict:
        mode, repo = self.cfg()
        ap = self.settings.get()["settings"].get("tvAppApprove", "on") if self.settings is not None else "on"
        return {"auto": {"mode": mode, "repo": repo, "last": self.last, "running": self.lock.locked(),
                         "approve": ap if ap in ("on", "off") else "on"},  # 1.1-dev7 Settings tvAppApprove
                "latest_remote": self.remote}

    # ---------- HTTP ----------
    def _client(self):
        return httpx.AsyncClient(transport=self.transport, follow_redirects=False, headers={"User-Agent": UA},
                                 timeout=httpx.Timeout(30, connect=10))

    async def _open(self, c, url, headers=None):
        """GET following redirects by hand (each hop must pass allowed()); returns a streaming response."""
        for _ in range(HOPS + 1):
            if not allowed(url):
                raise Fail("download left github.com")
            r = await c.send(c.build_request("GET", url, headers=headers), stream=True)
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("location", "")
                await r.aclose()
                url = str(httpx.URL(url).join(loc))
                continue
            return r
        raise Fail("too many redirects")

    async def _small(self, c, url, cap=SMALL) -> bytes:
        r = await self._open(c, url)
        try:
            if r.status_code != 200:
                raise Fail(f"asset download HTTP {r.status_code}")
            out = bytearray()
            async for b in r.aiter_bytes():
                out += b
                if len(out) > cap:
                    raise Fail("asset too big")
            return bytes(out)
        finally:
            await r.aclose()

    async def _release(self, c, repo, force):
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.etag and self.cached and self.cached[0] == repo and not force:
            h["If-None-Match"] = self.etag
        r = await self._open(c, API.format(repo), h)
        try:
            if r.status_code == 304 and self.cached and self.cached[0] == repo:
                return self.cached[1]
            if r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0":
                raise Fail("GitHub rate limit reached; try later")
            if r.status_code == 404:
                raise Fail("no release found (repo or latest release missing)")
            if r.status_code != 200:
                raise Fail(f"GitHub HTTP {r.status_code}")
            raw = bytearray()
            async for b in r.aiter_bytes():
                raw += b
                if len(raw) > META_MAX:
                    raise Fail("release answer too big")
            try:
                rel = parse_release(json.loads(raw))
            except ValueError:
                raise Fail("bad answer from GitHub")
            self.etag, self.cached, self.code_for = r.headers.get("etag"), (repo, rel), None
            return rel
        finally:
            await r.aclose()

    async def _apk(self, c, rel, want_sha):
        """Stream the APK into a temp file in the store dir; returns (tmp, size). Checks cap, size, magic, sha."""
        root = self.store.root
        await asyncio.to_thread(root.mkdir, parents=True, exist_ok=True)
        tmp = root / f".up-{secrets.token_hex(8)}"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        ok = False
        try:
            r = await self._open(c, rel["apk"]["url"])
            try:
                if r.status_code != 200:
                    raise Fail(f"APK download HTTP {r.status_code}")
                h, size, head, pend = hashlib.sha256(), 0, b"", bytearray()
                async for b in r.aiter_bytes():
                    size += len(b)
                    if size > tvapp.MAX_APK or size > rel["apk"]["size"]:
                        raise Fail("APK bigger than expected (max 80 MB)")
                    if len(head) < 4:
                        head += b[:4 - len(head)]
                    h.update(b)
                    pend += b
                    if len(pend) >= tvapp.FLUSH:
                        buf, pend = bytes(pend), bytearray()
                        await asyncio.to_thread(os.write, fd, buf)
                if pend:
                    await asyncio.to_thread(os.write, fd, bytes(pend))
            finally:
                await r.aclose()
            if size != rel["apk"]["size"]:
                raise Fail("APK size differs from the release")
            if head != tvapp.MAGIC:
                raise Fail("not an APK (zip) file")
            if h.hexdigest() != want_sha:
                raise Fail("sha256 mismatch: APK not stored")
            ok = True
            return tmp, size, want_sha
        finally:
            os.close(fd)
            if not ok:
                tmp.unlink(missing_ok=True)

    # ---------- the fetch ----------
    async def run(self, force=False, auto=False) -> dict:
        """Check the latest release and store a newer APK. Returns self.last. Never raises."""
        if self.lock.locked():
            return {**(self.last or {}), "busy": True}
        async with self.lock:
            mode, repo = self.cfg()
            res = {"at": time.time(), "ok": False, "version": None, "error": None, "stored": False}
            try:
                await asyncio.wait_for(self._run(repo, force, res), DEADLINE)
                res["ok"] = True
            except Fail as e:
                res["error"] = str(e)
            except asyncio.TimeoutError:
                res["error"] = "timed out"
            except httpx.HTTPError as e:
                res["error"] = f"GitHub unreachable ({type(e).__name__})"
            except Exception as e:  # never break the app
                log.warning("TV app fetch: %s", type(e).__name__, exc_info=True)
                res["error"] = f"failed ({type(e).__name__})"
            if res["ok"] and mode == "update" and self.devices is not None:
                n = self.request_older()
                if n:
                    log.info("TV app auto update: %d TV(s) asked to update", n)
            if not res["ok"]:
                log.info("TV app fetch (%s): %s", "auto" if auto else "manual", res["error"])
            self.last = res
            return res

    async def _run(self, repo, force, res):
        st = self.store
        async with self._client() as c:
            rel = await self._release(c, repo, force)
            v = res["version"] = rel["version"]
            if self.code_for and self.code_for[0] == v:
                code = self.code_for[1]
            else:
                raw = await self._small(c, rel["meta"]) if rel["meta"] else None
                code = code_from(raw, rel["body"], v)
                if code is None:
                    raise Fail(f"release {v} has no versionCode: add zapp-tv-{v}.json "
                               '{"versionName", "versionCode"} or a "versionCode: N" line in the notes')
                self.code_for = (v, code)
            self.remote = {"version": v, "code": code}
            cur = st.current
            if cur is not None and code <= cur["versionCode"]:
                return  # same or older than the stored app: nothing to do (never a downgrade)
            if st.busy:
                raise Fail("an upload is running; try again")
            want = sha_from(await self._small(c, rel["sha"]))
            if want is None:
                raise Fail("bad .sha256 asset")
            st.busy = True
            try:
                tmp, size, sha = await self._apk(c, rel, want)
                try:
                    await asyncio.to_thread(st.commit, tmp, v, code, size, sha)
                finally:
                    tmp.unlink(missing_ok=True)
            finally:
                st.busy = False
            res["stored"] = True
            log.info("TV app %s (code %d) fetched from GitHub", v, code)

    def request_older(self) -> int:
        """update mode: ask every TV whose app is older than the stored APK (not already asked, not failed)."""
        d, ids = self.devices, []
        for did in list(d.meta):
            if d.upd.get(did) or (d.ustat.get(did) or {}).get("state") == "failed":
                continue
            if d.request_update(did):
                ids.append(did)
        if hasattr(d, "mark_batch"):
            d.mark_batch(ids)  # 1.1-dev6: "Updating n of m TVs" in Settings > Devices
        return len(ids)

    # ---------- background ----------
    def start(self):
        if self.task is None:
            self.wake = asyncio.Event()
            self.task = asyncio.create_task(self._loop())

    def kick(self):
        """Settings changed: re-read the mode now."""
        if self.wake is not None:
            self.wake.set()

    async def _loop(self):
        start = time.monotonic() + BOOT_DELAY + random.uniform(0, 60)
        due = start
        while True:
            now = time.monotonic()
            mode, _ = self.cfg()
            if mode != "off" and now >= max(due, start):
                await self.run(auto=True)
                due = time.monotonic() + EVERY + random.uniform(0, JITTER)
                continue
            wait = min(WAKE, max(1.0, (max(due, start) - now) if mode != "off" else WAKE))
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), wait)
            except asyncio.TimeoutError:
                pass

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):
                pass
            self.task = None


async def check(request):
    """Admin: POST /api/tvapp/check[?force=1] -> run the GitHub fetch now; answers {current, previous, auto,
    latest_remote, result}. 409 while another fetch runs."""
    f = getattr(request.app.state, "tvfetch", None)
    st = getattr(request.app.state, "tvapp", None)
    if f is None or st is None:
        return tvapp.JSONResponse({"error": "not ready"}, status_code=503, headers=tvapp._NS)
    if f.lock.locked():
        return tvapp.JSONResponse({"error": "a check is running"}, status_code=409, headers=tvapp._NS)
    res = await f.run(force=request.query_params.get("force") == "1")
    return tvapp.JSONResponse({**st.view(), **f.view(), "result": res}, headers=tvapp._NS)


ROUTES = (("/api/tvapp/check", check, ["POST"]),)
