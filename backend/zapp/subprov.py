"""dev114 (F6): online subtitle providers. One small class per provider, chosen by name in PROVIDERS; osubs.py
holds everything else (key storage, zip checks, WebVTT, cache). A provider only ever talks to its own fixed https
hosts (SSRF safe): the client never sends a URL, only a provider `ref` that must match REF, and redirects are
followed by hand only to the provider's own hosts. The API key goes in the query string of the search call only;
httpx request logging is off (main.py sets it to WARNING) and errors are logged by type name, never by URL.

Add OpenSubtitles later: a class with the same name / HOSTS / search() / dl_url() and an entry in PROVIDERS."""
import re
from urllib.parse import urlsplit

import httpx

ZIP_MAX = 2 * 1024 * 1024  # bytes of one downloaded archive
JSON_MAX = 1024 * 1024  # bytes of one search answer
TIMEOUT = httpx.Timeout(12, connect=6)
PER_PAGE = 30


class ProviderError(Exception):
    """code: 'key' (provider refused the key), 'down' (network / 5xx / bad answer), 'big' (over a size cap)."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _iso(code) -> str:
    """Provider language code -> ISO 639-1 (lower), 'pt-br' for Brazilian Portuguese, '' when unknown."""
    if not isinstance(code, str):
        return ""
    c = code.strip().lower()
    if c in ("br_pt", "pt_br", "pt-br"):
        return "pt-br"
    c = c.split("_")[0]
    return c if re.fullmatch(r"[a-z]{2}", c) else ""


def _int(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


class SubDL:
    name = "subdl"
    API = "https://api.subdl.com/api/v1/subtitles"
    DL = "https://dl.subdl.com"
    HOSTS = frozenset({"api.subdl.com", "dl.subdl.com", "subdl.com"})
    REF = re.compile(r"/subtitle/[A-Za-z0-9_-]{1,80}\.zip")

    @staticmethod
    def lang_code(iso: str) -> str:
        return "BR_PT" if iso == "pt-br" else iso.upper()

    def params(self, key: str, q: dict, langs) -> dict:
        """Search query: tmdb / imdb id when known, else the name (+ year); tv adds season + episode."""
        p = {"api_key": key, "type": "tv" if q.get("kind") == "episode" else "movie", "subs_per_page": PER_PAGE}
        if q.get("tmdb"):
            p["tmdb_id"] = q["tmdb"]
        elif q.get("imdb"):
            p["imdb_id"] = q["imdb"]
        else:
            p["film_name"] = q.get("name") or ""
            if q.get("year") and q.get("kind") != "episode":
                p["year"] = q["year"]
        if q.get("kind") == "episode":
            if q.get("season") is not None:
                p["season_number"] = q["season"]
            if q.get("episode") is not None:
                p["episode_number"] = q["episode"]
        if langs:
            p["languages"] = ",".join(self.lang_code(x) for x in langs)
        return p

    def ref_of(self, url):
        """Provider url -> bare path ref, or None. dev115: real SubDL urls are relative paths WITH a query string
        ('/subtitle/1-2.zip?api_key=...'): query + fragment are cut here so the key never reaches a ref, the
        cache, a log, an error or a client. An absolute url only counts on the provider's own hosts."""
        if not isinstance(url, str) or len(url) > 2000:
            return None
        try:
            u = urlsplit(url.strip())
        except ValueError:
            return None
        if u.scheme or u.netloc:
            if u.scheme != "https" or (u.hostname or "") not in self.HOSTS or u.username or u.port not in (None, 443):
                return None
        return u.path if self.REF.fullmatch(u.path) else None

    def items(self, d, q: dict) -> list:
        """Provider answer -> [{ref, name, lang, hi, dl}] (bad rows dropped; season packs out for episodes)."""
        if not isinstance(d, dict):
            raise ProviderError("down")
        if d.get("status") is False:
            msg = str(d.get("error") or "").lower()
            if "key" in msg or "token" in msg or "auth" in msg:
                raise ProviderError("key")
            return []  # "can't find movie or tv" and the like
        out, seen = [], set()
        ep = q.get("kind") == "episode"
        for s in d.get("subtitles") or []:
            if not isinstance(s, dict):
                continue
            ref = self.ref_of(s.get("url"))
            if ref is None or ref in seen:
                continue
            if ep:  # movies come with season 0 / episode None: no filter there
                if s.get("full_season"):
                    continue
                sn = _int(s.get("season"))
                if sn and q.get("season") is not None and sn != q["season"]:
                    continue
                e = _int(s.get("episode"))  # None = pack: convert() picks the episode by SxxEyy
                if e and q.get("episode") is not None and e != q["episode"]:
                    continue
            seen.add(ref)
            name = s.get("release_name") or s.get("name") or ""
            name = re.sub(r"[\x00-\x1f\x7f<>]", " ", str(name)).strip()[:120] or "?"
            out.append({"ref": ref, "name": name, "lang": _iso(s.get("language")) or _iso(s.get("lang")),  # 'EN' (lang = 'English')
                        "hi": s.get("hi") is True, "dl": _int(s.get("download_count") or s.get("downloads"))})  # no count in SubDL
            if len(out) >= 60:
                break
        return out

    def dl_url(self, ref) -> str | None:
        """Download url = DL + bare path only (no key: dl.subdl.com needs none)."""
        return self.DL + ref if isinstance(ref, str) and self.REF.fullmatch(ref) else None

    async def search(self, client: httpx.AsyncClient, key: str, q: dict, langs) -> list:
        r = await client.get(self.API, params=self.params(key, q, langs))
        if r.status_code in (401, 403):
            raise ProviderError("key")
        if r.status_code >= 400 and r.status_code != 404:
            raise ProviderError("down")
        if len(r.content) > JSON_MAX:
            raise ProviderError("big")
        try:
            d = r.json()
        except ValueError:
            raise ProviderError("down") from None
        return self.items(d, q)

    async def download(self, client: httpx.AsyncClient, ref) -> bytes:
        url = self.dl_url(ref)
        if url is None:
            raise ProviderError("down")
        return await fetch_capped(client, url, self.HOSTS, ZIP_MAX)


def host_ok(url: str, hosts) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    return u.scheme == "https" and (u.hostname or "") in hosts and u.port in (None, 443) and not u.username


async def fetch_capped(client: httpx.AsyncClient, url: str, hosts, cap: int, hops: int = 2) -> bytes:
    """GET url (fixed hosts only, redirects by hand to the same hosts, at most `hops`), body cut at cap."""
    for _ in range(hops + 1):
        if not host_ok(url, hosts):
            raise ProviderError("down")
        async with client.stream("GET", url) as r:
            if r.status_code in (301, 302, 303, 307, 308):
                loc = r.headers.get("location") or ""
                url = str(httpx.URL(url).join(loc))
                continue
            if r.status_code != 200:
                raise ProviderError("down")
            cl = r.headers.get("content-length")
            if cl and cl.isdigit() and int(cl) > cap:
                raise ProviderError("big")
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > cap:
                    raise ProviderError("big")
            return bytes(buf)
    raise ProviderError("down")


PROVIDERS = {"subdl": SubDL}
