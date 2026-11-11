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

from . import __version__

log = logging.getLogger("zapp.stats")

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
  id INTEGER PRIMARY KEY, kind TEXT, item TEXT, name TEXT, start REAL, stop REAL, secs REAL);
CREATE INDEX IF NOT EXISTS plays_start ON plays (start);
"""

SAMPLE = 5  # play sampler tick
MIN_PLAY = 15  # shorter plays (zapping through) are not logged
BODY_TTL = 2.0
TTL = {"sys": 3.0, "gpu": 5.0, "dc": 10.0, "db": 20.0, "ch": 60.0}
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


class Stats:
    def __init__(self, state, data_dir: Path, tmp_root: Path):
        self.s = state  # app.state: live, vod, channels, catalog, series, dc
        self.tmp_root = tmp_root
        self.conn = sqlite3.connect(data_dir / "zapp.db", check_same_thread=False, timeout=10)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.dblock = threading.Lock()  # one thread at a time on self.conn
        self.open: dict[str, list] = {}  # key -> [kind, item, name, start, last]
        self.uuids: tuple[float, dict] = (-1.0, {})  # channels.fetched -> {uuid: channel id}
        self.pieces: dict[str, tuple[float, object]] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.body: tuple[float, bytes | None] = (0.0, None)
        self.cpu_prev = None
        self.gpu_bin = shutil.which("nvidia-smi")
        self.started = time.time()
        self.sampler = asyncio.create_task(self._sample_loop())

    # ---------- play log ----------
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
        for mid, src in list(vod.sources.items()):
            if not src.closed:
                kind = "episode" if isinstance(mid, str) else "movie"
                item = mid[1:] if isinstance(mid, str) else str(mid)
                cur[f"v:{mid}"] = (kind, item, src.name, now, vod.seen.get(mid, now))
        ended = []
        for k, p in list(self.open.items()):
            if k in cur:
                p[4] = max(p[4], cur[k][4])
            else:
                ended.append(self.open.pop(k))
        for k, v in cur.items():
            if k not in self.open:
                self.open[k] = [v[0], v[1], v[2], min(v[3], now), v[4]]
        return ended

    def _write(self, rows):
        rows = [(r[0], r[1], r[2], r[3], r[4], r[4] - r[3]) for r in rows if r[4] - r[3] >= MIN_PLAY]
        if not rows:
            return
        with self.dblock:
            self.conn.executemany("INSERT INTO plays (kind, item, name, start, stop, secs) VALUES (?, ?, ?, ?, ?, ?)",
                                  rows)
            self.conn.commit()
        self.pieces.pop("db", None)  # fresh usage numbers on the next poll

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
        except Exception:
            pass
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
        out = {"ok": accts is not None, "checked": time.time(), "ms": round((time.monotonic() - t0) * 1000)}
        if isinstance(accts, list):
            prov = []
            for a in accts:
                profs = a.get("profiles") or []
                used = sum(int(p.get("current_viewers") or 0) for p in profs if p.get("is_active", True))
                limit = int(a.get("max_streams") or 0)
                prov.append({"name": a.get("name") or f"#{a.get('id')}", "used": used, "limit": limit or None,
                             "active": bool(a.get("is_active", True))})
            out["providers"] = sorted(prov, key=lambda p: (not p["active"], -p["used"], p["name"].lower()))
        if isinstance(ts, dict):
            out["live_channels"] = ts.get("count", len(ts.get("channels") or []))
            out["live_clients"] = sum(int(c.get("client_count") or 0) for c in ts.get("channels") or [])
        if isinstance(vs, dict):
            out["vod_connections"] = vs.get("total_connections")
        return out

    def _db(self):
        q = lambda sql, *a: self.conn.execute(sql, a).fetchall()  # noqa: E731
        now = time.time()
        day0 = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
        out = {"catalog": {}, "usage": {}}
        with self.dblock:
            for kind, t, m in (("movies", "movies", "tmdb_meta"), ("series", "series", "tmdb_tv_meta")):
                try:
                    n, tid = q(f"SELECT COUNT(*), COUNT(tmdb_id) FROM {t}")[0]
                    ids = q(f"SELECT COUNT(DISTINCT tmdb_id) FROM {t} WHERE tmdb_id IS NOT NULL")[0][0]
                    done, ok = q(f"SELECT COUNT(*), COALESCE(SUM(ok = 1), 0) FROM {m} WHERE ok >= 0 AND tmdb_id IN "
                                 f"(SELECT tmdb_id FROM {t} WHERE tmdb_id IS NOT NULL)")[0]
                    out["catalog"][kind] = {"count": n, "with_tmdb": tid, "tmdb_ids": ids, "filled": done,
                                            "matched": ok}
                except sqlite3.OperationalError:
                    out["catalog"][kind] = None  # index not built yet
            u = out["usage"]
            for key, since in (("today", day0), ("week", now - 7 * 86400), ("all", 0)):
                n, secs = q("SELECT COUNT(*), COALESCE(SUM(secs), 0) FROM plays WHERE start >= ?", since)[0]
                u[key] = {"plays": n, "secs": round(secs)}
            since = now - 30 * 86400
            u["top_channels"] = [{"id": r[0], "name": r[1], "plays": r[2], "secs": round(r[3])} for r in q(
                "SELECT item, MAX(name), COUNT(*), SUM(secs) s FROM plays WHERE kind = 'live' AND start >= ? "
                "GROUP BY item ORDER BY s DESC LIMIT 10", since)]
            u["top_titles"] = [{"kind": r[0], "id": r[1], "name": r[2], "plays": r[3], "secs": round(r[4])} for r in q(
                "SELECT kind, item, MAX(name), COUNT(*), SUM(secs) s FROM plays WHERE kind != 'live' AND start >= ? "
                "GROUP BY kind, item ORDER BY s DESC LIMIT 10", since)]
            u["recent"] = [{"kind": r[0], "id": r[1], "name": r[2], "start": r[3], "secs": round(r[4])} for r in q(
                "SELECT kind, item, name, start, secs FROM plays ORDER BY start DESC LIMIT 15")]
        return out

    def _kick(self, name, fn):
        hit = self.pieces.get(name)
        if hit and time.time() - hit[0] < TTL[name]:
            return
        t = self.tasks.get(name)
        if t and not t.done():
            return

        async def run():
            try:
                v = await fn() if inspect.iscoroutinefunction(fn) else await asyncio.to_thread(fn)
            except Exception:
                log.exception("stats %s", name)
                v = (self.pieces.get(name) or (0, None))[1]
            self.pieces[name] = (time.time(), v)

        self.tasks[name] = asyncio.create_task(run())

    async def _refresh(self):
        self._kick("sys", self._sys)
        self._kick("gpu", self._gpu)
        self._kick("dc", self._dc)
        self._kick("db", self._db)
        if self.s.channels.data is None:
            self._kick("ch", self.s.channels.get)  # loads its SQLite cache (or Dispatcharr) once
        pending = [t for t in self.tasks.values() if not t.done()]
        if pending:
            # first poll (nothing yet) waits briefly; later polls show the last values
            await asyncio.wait(pending, timeout=1.5 if not self.pieces else 0.05)

    # ---------- live (in memory, every request) ----------
    def _live(self):
        now = time.time()
        live = []
        for uuid, job in list(self.s.live.jobs.items()):
            live.append({"id": self._chan_id(uuid), "name": job.name, "since": job.started,
                         "viewers": len(job.viewers), "alive": job.alive, "ready": job.caught_up,
                         "idle": round(now - job.last, 1), "fail": (job.fail or {}).get("reason")})
        vod = []
        v = self.s.vod
        for mid, src in list(v.sources.items()):
            job = v.jobs.get(mid)
            o = self.open.get(f"v:{mid}")
            vod.append({"kind": "episode" if isinstance(mid, str) else "movie",
                        "id": int(mid[1:]) if isinstance(mid, str) else mid, "name": src.name,
                        "since": o[3] if o else now, "mode": job.mode if job else "direct",
                        "enc": getattr(job, "enc", None) if job and job.mode == "transcode" else None,
                        "paused": bool(job and job.paused), "idle": round(now - v.seen.get(mid, now), 1)})
        return {"live": live, "vod": vod}

    def _index(self):
        out = {}
        for name, c in (("movies", self.s.catalog), ("series", self.s.series)):
            fs = c.fill_state
            out[name] = {"ready": c.ready, "built_at": c.built_at or None,
                         "building": bool(c.build_task and not c.build_task.done()),
                         "filling": bool(fs.get("running")), "rate": fs.get("rate")}
        return out

    async def response_body(self) -> bytes:
        at, body = self.body
        if body is not None and time.time() - at < BODY_TTL:
            return body
        await self._refresh()
        p = {k: v[1] for k, v in self.pieces.items() if k != "ch"}
        dbp = p.get("db") or {}
        ch = self.s.channels.data
        catalog = dict(dbp.get("catalog") or {})
        catalog["channels"] = len(ch["channels"]) if ch else None
        out = {
            "now": time.time(),
            "version": __version__,
            "uptime": round(time.time() - self.started),
            "playing": self._live(),
            "dispatcharr": p.get("dc"),
            "system": {**(p.get("sys") or {}), "gpu": p.get("gpu")},
            "index": self._index(),
            "catalog": catalog,
            "usage": dbp.get("usage"),
        }
        body = json.dumps(out, separators=(",", ":")).encode()
        self.body = (time.time(), body)
        return body
