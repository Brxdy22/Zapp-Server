"""1.1-dev5: fetch the newest TV app (APK) from the public TV repo's GitHub Releases into the tvapp.py store.

Auto (Settings tvAppAuto): "off" | "fetch" (check daily, store a newer APK) | "update" (fetch + ask every TV whose
app is older to update; the TV picks the moment, same requested flag as Settings > Devices > Update). Manual:
POST /api/tvapp/check (admin) runs the same fetch now. Outbound HTTPS only, no auth, no token.

A release must ship (asset names exact, <ver> = the tag without a leading "v", 2-4 numeric parts like 1.1):
  zapp-tv-<ver>.apk          the signed APK
  zapp-tv-<ver>.apk.sha256   its sha256 (sha256sum format or the bare hex); required, must match
  zapp-tv-<ver>.json         optional since 1.1-dev13: {"versionName": "<ver>", "versionCode": N}, or a
                             "versionCode: N" notes line; only a hint, the APK manifest is read after the sha256
                             check and decides (hint present and different: fail)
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

from . import devices as zdev
from .reqbody import capped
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
    def __init__(self, msg, status=502):  # 1.1-dev13: HTTP status for POST /api/tvapp/fetch
        super().__init__(msg)
        self.status = status


OLDER = "Older than the stored version: TVs cannot install a lower version code"
TAG_RE = re.compile(r"v?\d{1,4}(?:\.\d{1,4}){1,3}\Z")
LIST_API = "https://api.github.com/repos/{}/releases?per_page=30"
TAG_API = "https://api.github.com/repos/{}/releases/tags/{}"
LIST_TTL = 600  # releases list cache, seconds (60 unauthenticated GitHub calls per hour)
REFRESH_GAP = 30  # ?refresh=1 at most this often
LIST_MAX = 30


def _ver(tag):
    v = (tag or "").strip() if isinstance(tag, str) else ""
    v = v[1:] if v[:1] in ("v", "V") else v
    return v if tvapp.VERSION.fullmatch(v) else None


def parse_release(j, pre=False) -> dict:
    """GitHub release JSON -> {version, tag, apk: {url, size}, sha: url, meta: url | None, body}. Raises Fail.
    pre: allow a pre-release (manual fetch of a picked release, 1.1-dev13); drafts never."""
    if not isinstance(j, dict):
        raise Fail("bad answer from GitHub")
    if j.get("draft") or (j.get("prerelease") and not pre):
        raise Fail("latest release is a draft or pre-release")
    assets = {}
    for a in j.get("assets") or ():
        if isinstance(a, dict) and isinstance(a.get("name"), str) and isinstance(a.get("browser_download_url"), str):
            assets[a["name"]] = a
    v = _ver(j.get("tag_name"))
    if v is None or f"zapp-tv-{v}.apk" not in assets:  # tag not a plain version: the one zapp-tv-<ver>.apk asset
        found = {m.group(1) for n in assets if (m := re.fullmatch(r"zapp-tv-(.+)\.apk", n)) and _ver(m.group(1))}
        if len(found) != 1:
            raise Fail("release has no zapp-tv-<version>.apk asset", 400)
        v = found.pop()
    apk = assets[tvapp.apk_name(v)]
    sha = assets.get(tvapp.apk_name(v) + ".sha256")
    if sha is None:
        raise Fail(f"release has no zapp-tv-{v}.apk.sha256 asset", 400)
    meta = assets.get(f"zapp-tv-{v}.json")
    size = apk.get("size")
    if type(size) is not int or not 0 < size <= tvapp.MAX_APK:
        raise Fail("APK asset size missing or over 80 MB", 400)
    for u in (apk["browser_download_url"], sha["browser_download_url"], meta and meta["browser_download_url"]):
        if u is not None and not allowed(u):
            raise Fail("asset URL not on github.com")
    body = j.get("body") if isinstance(j.get("body"), str) else ""
    return {"version": v, "tag": str(j.get("tag_name") or "")[:40], "apk": {"url": apk["browser_download_url"],
            "size": size}, "sha": sha["browser_download_url"], "meta": meta and meta["browser_download_url"],
            "body": body[:20000]}


def code_from(meta_raw, body, version) -> int | None:
    """Optional hint since 1.1-dev13 (the APK manifest is authoritative): versionCode from the zapp-tv-<ver>.json asset (versionName must match) or a "versionCode: N" notes line."""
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
        self.rel_cache = None  # 1.1-dev13 release list: {repo, etag, raw, mono, at}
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
            hint = None
            if self.code_for and self.code_for[0] == v:
                code = self.code_for[1]  # read from this release's APK before
            else:  # 1.1-dev13: .json asset / notes line = optional hint, the APK manifest decides
                raw = await self._small(c, rel["meta"]) if rel["meta"] else None
                code = hint = code_from(raw, rel["body"], v)
            self.remote = {"version": v, "code": code}
            cur = st.current
            if cur is not None and (not zdev.older(cur["versionName"], v)
                                    or (code is not None and code <= cur["versionCode"])):
                return  # same or older than the stored app: nothing to do (never a downgrade)
            m = await self._store_rel(c, rel, hint, older_ok=True)
            self.code_for = (v, m["versionCode"])
            self.remote = {"version": v, "code": m["versionCode"]}
            res["stored"] = m.get("stored", False)

    async def _store_rel(self, c, rel, hint, older_ok=False) -> dict:
        """Download the release APK (sha256 from the .sha256 asset required), read its manifest, store it unless its
        versionCode is at or below the stored one (older_ok: quietly skip, else Fail 409). Returns the manifest
        (+ stored: bool). Caller holds self.lock."""
        st, v = self.store, rel["version"]
        if st.busy:
            raise Fail("a fetch or upload is running; try again", 409)
        want = sha_from(await self._small(c, rel["sha"]))
        if want is None:
            raise Fail("bad .sha256 asset")
        st.busy = True
        try:
            tmp, size, sha = await self._apk(c, rel, want)
            try:
                try:
                    m = await asyncio.to_thread(tvapp.manifest, tmp)
                except tvapp.Bad as e:
                    raise Fail(e.msg, 400)
                code = m["versionCode"]
                if m["versionName"] != v:
                    raise Fail(f"APK versionName {m['versionName']} differs from the release version {v}", 400)
                if hint is not None and hint != code:
                    raise Fail(f"release says versionCode {hint} (.json asset or notes) but the APK has {code}: "
                               "fix or drop the hint", 400)
                cur = st.current
                if cur is not None and code <= cur["versionCode"]:
                    if older_ok:
                        return {**m, "stored": False}
                    raise Fail(OLDER, 409)
                await asyncio.to_thread(st.commit, tmp, v, code, size, sha)
            finally:
                tmp.unlink(missing_ok=True)
        finally:
            st.busy = False
        log.info("TV app %s (code %d) fetched from GitHub", v, code)
        return {**m, "stored": True}

    # ---------- 1.1-dev13: release list + fetch a picked release ----------
    async def _json(self, c, url, etag=None):
        """GitHub API GET -> (status, etag, parsed json | None). 304 -> (304, etag, None). Raises Fail."""
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if etag:
            h["If-None-Match"] = etag
        r = await self._open(c, url, h)
        try:
            if r.status_code == 304:
                return 304, etag, None
            if r.status_code == 429 or (r.status_code == 403 and r.headers.get("x-ratelimit-remaining") == "0"):
                raise Fail("GitHub rate limit reached; try later", 429)
            if r.status_code == 404:
                raise Fail("release not found (repo or tag missing)", 404)
            if r.status_code != 200:
                raise Fail(f"GitHub HTTP {r.status_code}")
            raw = bytearray()
            async for b in r.aiter_bytes():
                raw += b
                if len(raw) > META_MAX:
                    raise Fail("GitHub answer too big")
            try:
                return 200, r.headers.get("etag"), json.loads(raw)
            except ValueError:
                raise Fail("bad answer from GitHub")
        finally:
            await r.aclose()

    def _item(self, j, cur) -> dict | None:
        if not isinstance(j, dict) or j.get("draft"):
            return None
        tag = str(j.get("tag_name") or "")[:40]
        names = {a["name"]: a for a in j.get("assets") or ()
                 if isinstance(a, dict) and isinstance(a.get("name"), str)}
        v = _ver(tag)
        if v is None or f"zapp-tv-{v}.apk" not in names:
            found = {m.group(1) for n in names if (m := re.fullmatch(r"zapp-tv-(.+)\.apk", n)) and _ver(m.group(1))}
            v = found.pop() if len(found) == 1 else v
        apk = names.get(f"zapp-tv-{v}.apk") if v else None
        sha = names.get(f"zapp-tv-{v}.apk.sha256") if v else None
        ok_url = all(isinstance(a.get("browser_download_url"), str) and allowed(a["browser_download_url"])
                     for a in (apk, sha) if a is not None)
        note = ("not a version tag" if v is None else "no APK asset" if apk is None
                else "no .sha256 asset" if sha is None else "" if ok_url else "asset not on github.com")
        size = apk.get("size") if apk is not None and type(apk.get("size")) is int else None
        pub = j.get("published_at") if isinstance(j.get("published_at"), str) else None
        name = j.get("name") if isinstance(j.get("name"), str) else ""
        return {"tag": tag, "name": name[:80], "version": v, "published": pub and pub[:25],
                "prerelease": bool(j.get("prerelease")), "latest": False, "size": size,
                "has_apk": apk is not None and ok_url, "has_sha": sha is not None and ok_url,
                "stored": bool(cur and v and v == cur["versionName"]),
                "newer": (zdev.older(cur["versionName"], v) if cur and v else None), "note": note}

    async def releases(self, refresh=False) -> dict:
        """GET /api/tvapp/releases: up to 30 releases of the configured repo, newest first. Cached LIST_TTL in
        memory (ETag kept); refresh busts it at most every REFRESH_GAP s (else served from cache, throttled)."""
        _, repo = self.cfg()
        now = time.monotonic()
        rc, throttled = self.rel_cache, False
        if rc and rc["repo"] == repo:
            if refresh and now - rc["mono"] < REFRESH_GAP:
                refresh, throttled = False, True
            if not refresh and now - rc["mono"] < LIST_TTL:
                return self._list_view(rc, True, throttled)
        async with self._client() as c:
            st, etag, j = await self._json(c, LIST_API.format(repo), rc["etag"] if rc and rc["repo"] == repo else None)
        if st == 304:
            rc["mono"], rc["at"] = now, time.time()
        else:
            if not isinstance(j, list):
                raise Fail("bad answer from GitHub")
            rc = self.rel_cache = {"repo": repo, "etag": etag, "raw": [x for x in j[:LIST_MAX] if isinstance(x, dict)],
                                   "mono": now, "at": time.time()}
        return self._list_view(rc, False, throttled)

    def _list_view(self, rc, cached, throttled) -> dict:
        cur = self.store.current
        items = [i for i in (self._item(j, cur) for j in rc["raw"]) if i is not None]
        for i in items:
            if not i["prerelease"]:
                i["latest"] = True
                break
        return {"repo": rc["repo"], "at": rc["at"], "cached": cached, "throttled": throttled, "items": items}

    async def fetch_tag(self, tag) -> dict:
        """POST /api/tvapp/fetch: store exactly the release with this tag via the verified path. Raises Fail."""
        if type(tag) is not str or len(tag) > 20 or not TAG_RE.fullmatch(tag):
            raise Fail("bad tag (like v1.2 or 1.2.1)", 400)
        if self.lock.locked() or self.store.busy:
            raise Fail("a fetch or upload is running; try again", 409)
        async with self.lock:
            _, repo = self.cfg()
            async with self._client() as c:
                rc = self.rel_cache
                j = next((x for x in rc["raw"] if x.get("tag_name") == tag), None) \
                    if rc and rc["repo"] == repo and time.monotonic() - rc["mono"] < LIST_TTL else None
                if j is None:
                    _, _, j = await self._json(c, TAG_API.format(repo, tag))
                if not isinstance(j, dict) or j.get("draft"):
                    raise Fail("release not found (repo or tag missing)", 404)
                rel = parse_release(j, pre=True)
                v, cur = rel["version"], self.store.current
                if cur is not None and not zdev.older(cur["versionName"], v):
                    raise Fail(OLDER, 409)
                raw = await self._small(c, rel["meta"]) if rel["meta"] else None
                m = await self._store_rel(c, rel, code_from(raw, rel["body"], v))
            return {"version": m["versionName"], "code": m["versionCode"], "stored": True}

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


async def releases(request):
    """Admin: GET /api/tvapp/releases[?refresh=1] (1.1-dev13) -> {repo, at, cached, throttled, items}."""
    f = getattr(request.app.state, "tvfetch", None)
    if f is None or getattr(request.app.state, "tvapp", None) is None:
        return tvapp.JSONResponse({"error": "not ready"}, status_code=503, headers=tvapp._NS)
    try:
        return tvapp.JSONResponse(await f.releases(request.query_params.get("refresh") == "1"), headers=tvapp._NS)
    except Fail as e:
        return tvapp.JSONResponse({"error": str(e)}, status_code=e.status, headers=tvapp._NS)
    except httpx.HTTPError as e:
        return tvapp.JSONResponse({"error": f"GitHub unreachable ({type(e).__name__})"}, status_code=502,
                                  headers=tvapp._NS)


async def fetch(request):
    """Admin: POST /api/tvapp/fetch {tag} (1.1-dev13) -> store that release's APK; {view..., result}."""
    f = getattr(request.app.state, "tvfetch", None)
    st = getattr(request.app.state, "tvapp", None)
    if f is None or st is None:
        return tvapp.JSONResponse({"error": "not ready"}, status_code=503, headers=tvapp._NS)
    try:
        body = await capped(request, 1024)
        tag = json.loads(body).get("tag") if body else None
    except (ValueError, AttributeError):
        tag = None
    try:
        res = await asyncio.wait_for(f.fetch_tag(tag), DEADLINE)
    except Fail as e:
        return tvapp.JSONResponse({"error": str(e)}, status_code=e.status, headers=tvapp._NS)
    except asyncio.TimeoutError:
        return tvapp.JSONResponse({"error": "timed out"}, status_code=504, headers=tvapp._NS)
    except httpx.HTTPError as e:
        return tvapp.JSONResponse({"error": f"GitHub unreachable ({type(e).__name__})"}, status_code=502,
                                  headers=tvapp._NS)
    log.info("TV app %s (code %d) fetched from GitHub release %s (admin pick)", res["version"], res["code"], tag)
    return tvapp.JSONResponse({**st.view(), **f.view(), "result": res}, headers=tvapp._NS)


ROUTES = (("/api/tvapp/check", check, ["POST"]),
          ("/api/tvapp/releases", releases, ["GET"]),  # 1.1-dev13
          ("/api/tvapp/fetch", fetch, ["POST"]))  # 1.1-dev13
