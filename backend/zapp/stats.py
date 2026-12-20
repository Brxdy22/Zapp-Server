"""Dashboard stats: play log + /api/stats.

Nothing here sits on the playback path. The play log is a 5 s sampler over
the in-memory job tables (no hooks in live/vod); rows are written only when a
play ends, from a worker thread on an own SQLite connection. /api/stats work
runs only while someone polls it: each piece (system, GPU, Dispatcharr,
SQLite counts) has its own TTL and refreshes in the background, so a request
never waits on nvidia-smi, the network or a COUNT query: it answers from the
last values and the live job tables (dict reads only).
"""
import asyncio
import inspect
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import httpx

from . import TV_APP, __version__, health
from .devices import STALE_DAYS
from . import db as dbm
from .profiles import DEFAULT

log = logging.getLogger("zapp.stats")

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
  id INTEGER PRIMARY KEY, kind TEXT, item TEXT, name TEXT, start REAL, stop REAL, secs REAL, sid INTEGER,
  profile_id INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS plays_start ON plays (start);
CREATE INDEX IF NOT EXISTS plays_kind_start ON plays (kind, start);
"""

SAMPLE = 5  # play sampler tick
MIN_PLAY = 15  # shorter plays (zapping through) are not logged
KEEP_DAYS = 365  # play log retention; pruned at most once a day, on a write (worker thread)
CAT_TTL = 60.0  # catalogue counts (COUNT DISTINCT + tmdb_id subquery) change only on index/fill runs
BODY_TTL = 2.0
TTL = {"sys": 3.0, "gpu": 5.0, "dc": 10.0, "db": 20.0, "use": 20.0, "ch": 60.0, "pb": 15.0, "hero": 60.0, "res": 15.0}
DC_TIMEOUT = 4.0
GPU_TIMEOUT = 3.0
GPU_Q = "name,utilization.gpu,utilization.encoder,utilization.decoder,memory.used,memory.total,temperature.gpu"
CG = Path("/sys/fs/cgroup")


def _read(p) -> str | None:
    try:
        return Path(p).read_text()
    except OSError:
        return None


def _num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def drop(pieces, name):
    """Forget piece `name` for every profile scope ("use:3", "pb:all" ...)."""
    for k in [k for k in pieces if k == name or k.startswith(name + ":")]:
        pieces.pop(k, None)


class Stats:
    def __init__(self, state, data_dir: Path, tmp_root: Path):
        self.s = state  # app.state: live, vod, channels, catalog, series, dc
        self.tmp_root = tmp_root
        self.conn = dbm.open_file(data_dir / "zapp.db", check_same_thread=False, timeout=10, factory=dbm.Safe)
        self.conn.execute(f"PRAGMA busy_timeout = {dbm.STATS_BUSY_MS}")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        dbm.v2_indexes(self.conn)
        self.dblock = threading.Lock()  # one thread at a time on self.conn
        self.open: dict[str, list] = {}  # key -> [kind, item, name, start, last, series id, {profile ids}]
        self.owner: dict[str, set] = {}  # key -> profiles that asked for this stream (note()), one log row each
        self.uuids: tuple[float, dict] = (-1.0, {})  # channels.fetched -> {uuid: channel id}
        self.pieces: dict[str, tuple[float, object]] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.body: dict = {}  # scope (profile id | "all") -> (at, body)
        self.cpu_prev = None
        self.gpu_bin = shutil.which("nvidia-smi")
        self.started = time.time()
        self.pruned = 0.0
        self.cat: tuple[float, dict] = (0.0, {})
        self.sampler = asyncio.create_task(self._sample_loop())

    # ---------- play log ----------
    def note(self, key, pid):
        """A profile asked for stream key ("l:<uuid>" live playlist, "v:<mid>" VOD play): O(1), on the loop."""
        o = self.owner.get(key)
        if o is None:
            if len(self.owner) > 500:  # never unbounded (keys are dropped when their play ends)
                self.owner.clear()
            o = self.owner[key] = set()
        o.add(pid)

    def _chan_id(self, uuid: str):
        ch = self.s.channels
        if self.uuids[0] != ch.fetched:
            data = ch.data or {}
            self.uuids = (ch.fetched, {c["uuid"]: c["id"] for c in data.get("channels", ())})
        return self.uuids[1].get(uuid)

    def _sample(self):
        now = time.time()
        cur = {}
        for uuid, job in list(self.s.live.jobs.items()):
            if job.alive and job.connected:
                cid = self._chan_id(uuid)
                cur["l:" + uuid] = ("live", str(cid if cid is not None else uuid), job.name, job.started, job.last)
        vod = self.s.vod
        for sk, src in list(vod.sources.items()):
            if not src.closed:
                mid = src.mid  # session key: the title, or (title, viewer) for a second player of it
                kind = "episode" if isinstance(mid, str) else "movie"
                item = mid[1:] if isinstance(mid, str) else str(mid)
                last = vod.seen.get(sk, now)
                old = cur.get(f"v:{mid}")
                cur[f"v:{mid}"] = (kind, item, src.name, now, max(last, old[4]) if old else last)
        ended = []
        for k, p in list(self.open.items()):
            if k in cur:
                p[4] = max(p[4], cur[k][4])
                if k in self.owner:
                    p[6] |= self.owner[k]
            else:
                ended.append(self.open.pop(k))
                self.owner.pop(k, None)
        for k, v in cur.items():
            if k not in self.open:
                sid = None
                if v[0] == "episode":  # in-memory lookup: the episode was just opened, its series info is loaded
                    sid = (getattr(self.s, "shows", None) and self.s.shows.eps.get(int(v[1])) or {}).get("sid")
                self.open[k] = [v[0], v[1], v[2], min(v[3], now), v[4], sid, set(self.owner.get(k) or (DEFAULT,))]
        return ended

    def _write(self, rows):
        rows = [(r[0], r[1], r[2], r[3], r[4], r[4] - r[3], r[5] if len(r) > 5 else None, pid)
                for r in rows if r[4] - r[3] >= MIN_PLAY
                for pid in sorted(r[6] if len(r) > 6 and r[6] else (DEFAULT,))]
        if not rows:
            return
        with self.dblock:
            self.conn.executemany("INSERT INTO plays (kind, item, name, start, stop, secs, sid, profile_id) "
                                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            now = time.time()
            if now - self.pruned > 86400:  # indexed range delete on plays_start: cheap
                self.pruned = now
                self.conn.execute("DELETE FROM plays WHERE start < ?", (now - KEEP_DAYS * 86400,))
            self.conn.commit()
        self.drop("use")  # fresh usage numbers on the next poll
        self.drop("pb")  # and on the Catalog tab

    def drop(self, name):
        drop(self.pieces, name)

    async def _sample_loop(self):
        while True:
            await asyncio.sleep(SAMPLE)
            try:
                ended = self._sample()
                if ended:
                    await asyncio.to_thread(self._write, ended)
            except Exception:
                log.exception("play sampler")

    async def close(self):
        self.sampler.cancel()
        for t in self.tasks.values():
            t.cancel()
        try:
            self._write(list(self.open.values()))
        except Exception as e:
            log.debug("final stats flush failed: %s", e)
        self.conn.close()

    # ---------- pieces (background, TTL) ----------
    def _sys(self):
        out = {}
        st = _read("/proc/stat")
        cg = _read(CG / "cpu.stat")
        now = time.monotonic()
        if st:
            f = [int(x) for x in st.split("\n", 1)[0].split()[1:]]
            total, idle = sum(f[:8]), f[3] + f[4]
            usage = None
            if cg:
                for line in cg.splitlines():
                    if line.startswith("usage_usec "):
                        usage = int(line.split()[1])
            prev, self.cpu_prev = self.cpu_prev, (now, total, idle, usage)
            if prev and total > prev[1]:
                dt = total - prev[1]
                out["cpu"] = round(100 * (1 - (idle - prev[2]) / dt), 1)
                if usage is not None and prev[3] is not None and now > prev[0]:
                    # cgroup usage over wall time, as % of the whole machine
                    out["cpu_zapp"] = round(100 * (usage - prev[3]) / 1e6 / (now - prev[0]) / (os.cpu_count() or 1), 1)
        out["cores"] = os.cpu_count()
        mi = _read("/proc/meminfo")
        if mi:
            m = {}
            for line in mi.splitlines():
                k, _, v = line.partition(":")
                if k in ("MemTotal", "MemAvailable"):
                    m[k] = int(v.split()[0]) * 1024
            if len(m) == 2:
                out["ram"] = {"used": m["MemTotal"] - m["MemAvailable"], "total": m["MemTotal"]}
        mc = _num(_read(CG / "memory.current"))
        if mc is not None:
            out["ram_zapp"] = int(mc)
        la = _read("/proc/loadavg")
        if la:
            out["load"] = [float(x) for x in la.split()[:3]]
        try:
            du = shutil.disk_usage(self.tmp_root)
            out["tmp"] = {"used": du.used, "total": du.total}
        except OSError:
            pass
        return out

    async def _gpu(self):
        if not self.gpu_bin:
            return None
        try:
            proc = await asyncio.create_subprocess_exec(
                self.gpu_bin, f"--query-gpu={GPU_Q}", "--format=csv,noheader,nounits",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), GPU_TIMEOUT)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return None
        except OSError:
            self.gpu_bin = None
            return None
        gpus = []
        for line in out.decode(errors="replace").strip().splitlines():
            f = [x.strip() for x in line.split(",")]
            if len(f) >= 7:
                gpus.append({"name": f[0], "util": _num(f[1]), "enc": _num(f[2]), "dec": _num(f[3]),
                             "mem_used": _num(f[4]), "mem_total": _num(f[5]), "temp": _num(f[6])})
        return gpus or None

    async def _dc(self):
        """Provider connections from Dispatcharr (only the fields shown; never credentials)."""
        dc = self.s.dc

        async def get(path):
            try:
                return await asyncio.wait_for(dc.get_json(path), DC_TIMEOUT)
            except Exception:
                return None

        t0 = time.monotonic()
        accts, ts, vs = await asyncio.gather(get("/api/m3u/accounts/"), get("/proxy/ts/status"),
                                             get("/proxy/vod/stats/"))
        # checked/ms: when this cached sample was taken and how long Dispatcharr took (no extra requests)
        out = {"ok": accts is not None or ts is not None, "checked": time.time(),
               "ms": round((time.monotonic() - t0) * 1000)}
        # m3u profile id -> account id / name (profiles are where Dispatcharr counts provider connections)
        p2a, names = {}, {}
        for a in accts if isinstance(accts, list) else ():
            names[a.get("id")] = a.get("name") or f"#{a.get('id')}"
            for p in a.get("profiles") or []:
                p2a[p.get("id")] = a.get("id")
        busy: dict = {}  # account id -> connections counted from the live/VOD lists below
        live = []
        if isinstance(ts, dict):
            chans = ts.get("channels") or []
            out["live_channels"] = ts.get("count", len(chans))
            out["live_clients"] = sum(int(c.get("client_count") or 0) for c in chans)
            for c in chans:  # never copy url/owner: url carries provider credentials
                aid = p2a.get(c.get("m3u_profile_id"))
                if aid is not None:
                    busy[aid] = busy.get(aid, 0) + 1
                live.append({
                    "uuid": c.get("channel_id"), "name": c.get("channel_name") or c.get("stream_name") or "?",
                    "state": c.get("state"), "since": _num(c.get("started_at")),
                    "provider": names.get(aid), "res": c.get("resolution"), "codec": c.get("video_codec"),
                    "fps": _num(c.get("source_fps")), "kbps": _num(c.get("avg_bitrate_kbps")),
                    "clients": [{"id": k.get("client_id"), "ua": k.get("user_agent"), "ip": k.get("ip_address"),
                                 "since": _num(k.get("connected_at"))} for k in c.get("clients") or []]})
            out["live"] = live
        if isinstance(vs, dict):
            out["vod_connections"] = vs.get("total_connections")
            vod = []
            for v in vs.get("vod_connections") or []:
                md = v.get("content_metadata") or {}
                name = v.get("content_name") or "?"
                if v.get("content_type") == "episode" and md.get("series_name"):
                    sn, en = _num(md.get("season_number")), _num(md.get("episode_number"))
                    se = f"S{int(sn):02d}E{int(en):02d}" if sn is not None and en is not None else ""
                    ep = md.get("episode_name") or ""
                    if (se and se in ep) or md["series_name"] in ep:
                        ep = ""  # provider-style episode names repeat series and SxxEyy
                    name = " ".join(x for x in (md["series_name"], se, ep) if x)
                for k in v.get("connections") or []:
                    prof = k.get("m3u_profile") or {}
                    aid = prof.get("account_id") or p2a.get(prof.get("m3u_profile_id"))
                    if aid is not None:
                        busy[aid] = busy.get(aid, 0) + 1
                    vod.append({"kind": "episode" if v.get("content_type") == "episode" else "movie", "name": name,
                                "id": k.get("client_id"), "ua": k.get("user_agent"), "ip": k.get("client_ip"),
                                "since": _num(k.get("connected_at")), "last": _num(k.get("last_activity")),
                                "pos": _num(k.get("position_seconds")), "dur": _num(md.get("duration_secs")),
                                "provider": names.get(aid) or prof.get("account_name")})
            out["vod"] = vod
        if isinstance(accts, list):
            prov = []
            for a in accts:
                profs = a.get("profiles") or []
                used = sum(int(p.get("current_viewers") or 0) for p in profs if p.get("is_active", True))
                # current_viewers is a DB field that often stays 0; the live/VOD lists are what runs now
                used = max(used, busy.get(a.get("id"), 0))
                limit = int(a.get("max_streams") or 0)
                prov.append({"name": names[a.get("id")], "used": used, "limit": limit or None,
                             "active": bool(a.get("is_active", True))})
            out["providers"] = sorted(prov, key=lambda p: (not p["active"], -p["used"], p["name"].lower()))
        return out

    def _db(self):
        q = lambda sql, *a: self.conn.execute(sql, a).fetchall()  # noqa: E731
        now = time.time()
        out = {"catalog": {}}
        with self.dblock:
            cat_at, cat = self.cat
            fresh = now - cat_at < CAT_TTL
            for kind, t, m in (("movies", "movies", "tmdb_meta"), ("series", "series", "tmdb_tv_meta")):
                if fresh and cat.get(kind) is not None:
                    out["catalog"][kind] = cat[kind]
                    continue
                try:
                    n, tid = q(f"SELECT COUNT(*), COUNT(tmdb_id) FROM {t}")[0]
                    ids = q(f"SELECT COUNT(DISTINCT tmdb_id) FROM {t} WHERE tmdb_id IS NOT NULL")[0][0]
                    done, ok = q(f"SELECT COUNT(*), COALESCE(SUM(ok = 1), 0) FROM {m} WHERE ok >= 0 AND tmdb_id IN "
                                 f"(SELECT tmdb_id FROM {t} WHERE tmdb_id IS NOT NULL)")[0]
                    out["catalog"][kind] = {"count": n, "with_tmdb": tid, "tmdb_ids": ids, "filled": done,
                                            "matched": ok}
                except sqlite3.OperationalError:
                    out["catalog"][kind] = None  # index not built yet
            if not fresh:
                self.cat = (now, dict(out["catalog"]))  # None (not built) is retried on the next poll
        return out

    def _usage(self, scope):
        """Server tab usage numbers of one profile (scope = id) or of everyone ("all"). Indexed on
        plays_profile_start / plays_start."""
        q = lambda sql, *a: self.conn.execute(sql, a).fetchall()  # noqa: E731
        w, a = ("profile_id = ? AND ", (scope,)) if scope != "all" else ("", ())
        now = time.time()
        day0 = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        u = {}
        with self.dblock:
            for key, since in (("today", day0), ("week", now - 7 * 86400), ("all", 0)):
                n, secs = q(f"SELECT COUNT(*), COALESCE(SUM(secs), 0) FROM plays WHERE {w}start >= ?", *a, since)[0]
                u[key] = {"plays": n, "secs": round(secs)}
            since = now - 30 * 86400
            u["top_channels"] = [{"id": r[0], "name": r[1], "plays": r[2], "secs": round(r[3])} for r in q(
                f"SELECT item, MAX(name), COUNT(*), SUM(secs) s FROM plays WHERE {w}kind = 'live' AND start >= ? "
                "GROUP BY item ORDER BY s DESC LIMIT 10", *a, since)]
            u["top_titles"] = [{"kind": r[0], "id": r[1], "name": r[2], "plays": r[3], "secs": round(r[4])} for r in q(
                f"SELECT kind, item, MAX(name), COUNT(*), SUM(secs) s FROM plays WHERE {w}kind != 'live' AND start >= ? "
                "GROUP BY kind, item ORDER BY s DESC LIMIT 10", *a, since)]
            u["recent"] = [{"kind": r[0], "id": r[1], "name": r[2], "start": r[3], "secs": round(r[4])} for r in q(
                f"SELECT kind, item, name, start, secs FROM plays {'WHERE profile_id = ? ' if a else ''}"
                "ORDER BY start DESC LIMIT 15", *a)]
        return u

    def _kick(self, name, fn):
        hit = self.pieces.get(name)
        if hit and time.time() - hit[0] < TTL[name.split(":", 1)[0]]:
            return
        t = self.tasks.get(name)
        if t and not t.done():
            return

        async def run():
            try:
                v = await fn() if inspect.iscoroutinefunction(fn) else await asyncio.to_thread(fn)
            except httpx.HTTPError as e:  # Dispatcharr down / refusing: one line, not a traceback per retry
                log.warning("stats %s: %s", name, type(e).__name__)
                v = (self.pieces.get(name) or (0, None))[1]
            except Exception:
                log.exception("stats %s", name)
                v = (self.pieces.get(name) or (0, None))[1]
            self.pieces[name] = (time.time(), v)

        self.tasks[name] = asyncio.create_task(run())

    async def _refresh(self, scope):
        self._kick("sys", self._sys)
        self._kick("gpu", self._gpu)
        self._kick("dc", self._dc)
        self._kick("db", self._db)
        self._kick(f"use:{scope}", lambda: self._usage(scope))
        if self.s.channels.data is None:
            self._kick("ch", self.s.channels.get)  # loads its SQLite cache (or Dispatcharr) once
        pending = [t for t in self.tasks.values() if not t.done()]
        if pending:
            # first poll (nothing yet) waits briefly; later polls show the last values
            await asyncio.wait(pending, timeout=1.5 if not self.pieces or f"use:{scope}" not in self.pieces else 0.05)

    # ---------- live (in memory, every request) ----------
    def _live(self):
        now = time.time()
        live = []
        for uuid, job in list(self.s.live.jobs.items()):
            live.append({"uuid": uuid, "id": self._chan_id(uuid), "name": job.name, "since": job.started,
                         "viewers": len(job.viewers), "alive": job.alive, "ready": job.caught_up,
                         "idle": round(now - job.last, 1), "fail": (job.fail or {}).get("reason")})
        vod = []
        v = self.s.vod
        for sk, src in list(v.sources.items()):
            mid = src.mid  # sk: the title, or (title, viewer) for a second player of it
            job = v.jobs.get(sk)
            o = self.open.get(f"v:{mid}")
            vod.append({"kind": "episode" if isinstance(mid, str) else "movie",
                        "id": int(mid[1:]) if isinstance(mid, str) else mid, "name": src.name,
                        "since": o[3] if o else now, "mode": job.mode if job else "direct",
                        "enc": getattr(job, "enc", None) if job and job.mode == "transcode" else None,
                        "paused": bool(job and job.paused), "idle": round(now - v.seen.get(sk, now), 1)})
        return {"live": live, "vod": vod}

    def _streams(self, dc, zp):
        """Everything that plays now: Dispatcharr's lists (all apps) joined with Zapp's own jobs.

        Dispatcharr is the source of truth for other apps; Zapp's own rows are checked against the live
        job tables on every request, so a stream Zapp just stopped vanishes at once (Dispatcharr's view is
        up to TTL["dc"] old) and one it just started shows before Dispatcharr lists it. In-memory only."""
        now = time.time()
        jobs = self.s.live.jobs
        uas = {j.ua: uuid for uuid, j in list(jobs.items())}
        zl = {r["uuid"]: r for r in zp["live"]}  # uuid -> zapp live row
        v = self.s.vod
        sids = {src.sid: src.mid for src in list(v.sources.values()) if src.sid and not src.closed}
        zvr = {(r["kind"], r["id"]): r for r in zp["vod"]}
        my_ua = self.s.dc.http.headers.get("user-agent") or "\0"
        ok = bool(dc and dc.get("ok") and "live" in dc)
        live, vod = [], []
        seen_l, seen_v = set(), set()
        for c in (dc or {}).get("live") or () if ok else ():
            clients = []
            for k in c["clients"]:
                ua = k.get("ua") or ""
                own = "zapp-job/" in ua
                if own and ua not in uas:
                    continue  # Zapp already stopped this one; Dispatcharr's snapshot is behind
                clients.append({"ip": k.get("ip"), "ua": ua, "since": k.get("since"), "zapp": own})
            if c["clients"] and not clients:
                continue
            uuid = c.get("uuid")
            z = zl.get(uuid)
            seen_l.add(uuid)
            row = {**c, "clients": clients, "id": self._chan_id(uuid) if uuid else None,
                   "zapp": z is not None or any(k["zapp"] for k in clients), "others": sum(not k["zapp"] for k in clients)}
            row.pop("uuid", None)
            if z:  # Zapp's own job on this channel: its browser viewers and health
                row.update(viewers=z["viewers"], ready=z["ready"], fail=z["fail"], idle=z["idle"])
            live.append(row)
        for uuid, z in zl.items():
            if uuid not in seen_l:  # starting, or Dispatcharr not reachable
                live.append({**z, "zapp": True, "only": True, "others": 0, "clients": [], "provider": None})
        for k in (dc or {}).get("vod") or () if ok else ():
            mid = sids.get(k.get("id"))
            own = mid is not None
            if not own and str(k.get("ua") or "").startswith(my_ua) and k.get("ip") == "127.0.0.1":
                continue  # Zapp's own session that already ended; Dispatcharr's snapshot is behind
            row = {**k, "zapp": own, "idle": round(now - k["last"], 1) if k.get("last") else None}
            row.pop("id", None)
            if mid is not None:
                key = ("episode" if isinstance(mid, str) else "movie", int(mid[1:]) if isinstance(mid, str) else mid)
                seen_v.add(key)
                z = zvr.get(key)
                if z:
                    row.update(id=z["id"], mode=z["mode"], enc=z["enc"], paused=z["paused"])
            vod.append(row)
        for key, z in zvr.items():
            if key not in seen_v:
                vod.append({**z, "zapp": True, "only": True, "provider": None})
        return {"source": "dispatcharr" if ok else "zapp", "live": live, "vod": vod}

    def _index(self):
        out = {}
        for name, c in (("movies", self.s.catalog), ("series", self.s.series)):
            fs = c.fill_state
            out[name] = {"ready": c.ready, "built_at": c.built_at or None,
                         "building": bool(c.build_task and not c.build_task.done()),
                         "filling": bool(fs.get("running")), "rate": fs.get("rate")}
        return out

    def _tv(self):
        """Paired TVs and their app versions (Server tab, "TV app older than server" hint). In memory, tiny."""
        d = getattr(self.s, "devices", None)
        apps, stale = d.apps() if d is not None else ([], 0)
        return {"app": TV_APP, "devices": apps, "stale": stale, "stale_days": STALE_DAYS}

    def _setup(self, dc, channels):
        """Setup check card (Server tab): from state already in memory, no extra upstream call.
        reach: Dispatcharr answered (not down); auth: service login accepted (None = not tried yet);
        tmdb: optional key set; channels: count Zapp has (None = list not loaded yet)."""
        c = self.s.dc
        down = getattr(c, "down_since", None) is not None
        ok = bool(dc and dc.get("ok"))
        auth = getattr(c, "auth_ok", None)
        tm = getattr(self.s, "tmdb", None)
        conf = bool(getattr(c, "configured", True))
        reach = conf and (ok or not down)
        return {"configured": conf, "reach": reach, "auth": True if ok else auth if reach else None,
                "tmdb": bool(tm and tm.on), "channels": channels}

    def _introdb(self):
        sk = getattr(self.s, "skipdb", None)
        try:
            return sk.status() if sk is not None else None
        except Exception:
            return None

    async def response_body(self, scope=DEFAULT) -> bytes:
        """scope: profile id or "all" (the usage numbers; everything else is shared)."""
        at, body = self.body.get(scope) or (0.0, None)
        if body is not None and time.time() - at < BODY_TTL:
            return body
        await self._refresh(scope)
        p = {k: v[1] for k, v in self.pieces.items() if k != "ch"}
        dbp = p.get("db") or {}
        ch = self.s.channels.data
        catalog = dict(dbp.get("catalog") or {})
        catalog["channels"] = len(ch["channels"]) if ch else None
        catalog["catchup"] = getattr(self.s.channels, "catchup", None) if ch else None
        zp = self._live()
        dc = p.get("dc")
        # raw live/VOD lists go out merged in "streams" only, not twice
        dcs = {k: v for k, v in dc.items() if k not in ("live", "vod")} if dc else None
        out = {
            "now": time.time(),
            "version": __version__,
            "uptime": round(time.time() - self.started),
            "playing": zp,
            "streams": self._streams(dc, zp),
            "dispatcharr": dcs,
            "system": {**(p.get("sys") or {}), "gpu": p.get("gpu")},
            "index": self._index(),
            "catalog": catalog,
            "usage": p.get(f"use:{scope}"),
            "usage_profile": scope,
            "tv": self._tv(),
            "setup": self._setup(dc, catalog["channels"]),
            "reliability": health.COUNTERS.snapshot(),  # dev149 Server tab
            "introdb": self._introdb(),  # 1.1.3 IntroDB dump status (Server tab, About)
        }
        body = json.dumps(out, separators=(",", ":")).encode()
        if len(self.body) > 20:
            self.body.clear()
        self.body[scope] = (time.time(), body)
        return body
