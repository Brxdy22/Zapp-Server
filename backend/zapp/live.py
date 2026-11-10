"""Live playback: one upstream MPEG-TS connection per channel, piped into one
ffmpeg that copies video, converts audio to AAC (browsers cannot play AC3)
and writes short HLS segments to a tmp dir. Shared by all clients; killed
after IDLE seconds without requests (restarted on demand;
segment numbers start at epoch seconds so sequence never goes backwards) and on shutdown.
"""
import asyncio
import logging
import shutil
import time
from pathlib import Path

LIVE_SEGS = 9  # segments served to clients (~18-22 s): room for a ~12 s live offset
IDLE = 120  # covers a paused tab; still frees the provider connection soon
log = logging.getLogger("zapp.live")


class Remux:
    def __init__(self, dc, uuid: str, root: Path):
        self.dc = dc
        self.uuid = uuid
        self.dir = root / uuid
        self.last = time.time()
        self.caught_up = False
        self.proc = None
        self.pump = None

    async def start(self):
        self.started = time.time()
        shutil.rmtree(self.dir, ignore_errors=True)
        self.dir.mkdir(parents=True)
        self.proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
            "-fflags", "+genpts", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ac", "2",
            "-f", "hls", "-hls_time", "2", "-hls_list_size", "15", "-start_number", str(int(time.time())),
            "-hls_flags", "delete_segments+omit_endlist",
            "-hls_segment_filename", str(self.dir / "%d.ts"),
            str(self.dir / "index.m3u8"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
        )
        self.pump = asyncio.create_task(self._pump())

    async def _pump(self):
        r = None
        try:
            r = await self.dc.open_stream(
                f"/proxy/ts/stream/{self.uuid}?output_format=mpegts"
            )
            if r.status_code != 200:
                log.warning("upstream status %s", r.status_code)
                return
            async for chunk in r.aiter_bytes():
                self.proc.stdin.write(chunk)
                await self.proc.stdin.drain()
        except (asyncio.CancelledError, BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            log.warning("upstream error: %s", type(e).__name__)
        finally:
            if r is not None:
                await r.aclose()
            try:
                self.proc.stdin.close()
            except Exception:
                pass

    @property
    def alive(self) -> bool:
        return self.proc is not None and self.proc.returncode is None and not self.pump.done()

    async def stop(self):
        if self.pump:
            self.pump.cancel()
            await asyncio.gather(self.pump, return_exceptions=True)
        if self.proc and self.proc.returncode is None:
            self.proc.terminate()
            try:
                await asyncio.wait_for(self.proc.wait(), 5)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        shutil.rmtree(self.dir, ignore_errors=True)


def _trim(text: str, keep: int) -> str:
    """Keep only the newest `keep` segments; bump MEDIA-SEQUENCE to match."""
    lines = text.splitlines()
    head, segs, cur = [], [], []
    for ln in lines:
        if not ln:
            continue
        if ln.startswith("#") and not segs and not cur and not (ln.startswith(("#EXTINF", "#EXT-X-PROGRAM-DATE-TIME")) or ln == "#EXT-X-DISCONTINUITY"):
            head.append(ln)
        elif ln.startswith("#"):
            cur.append(ln)
        else:
            segs.append(cur + [ln])
            cur = []
    drop = max(0, len(segs) - keep)
    out = []
    for ln in head:
        if ln.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            ln = f"#EXT-X-MEDIA-SEQUENCE:{int(ln.split(':', 1)[1]) + drop}"
        out.append(ln)
    for seg in segs[drop:]:
        out.extend(seg)
    out.extend(cur)  # trailing tags (e.g. ENDLIST)
    return "\n".join(out) + "\n"


class Live:
    def __init__(self, dc, data_dir: Path):
        self.dc = dc
        self.root = data_dir / "tmp" / "live"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        self.jobs: dict[str, Remux] = {}
        self.lock = asyncio.Lock()
        self.reaper = asyncio.create_task(self._reap())

    async def _reap(self):
        while True:
            await asyncio.sleep(5)
            for uuid, job in list(self.jobs.items()):
                if not job.alive or time.time() - job.last > IDLE:
                    self.jobs.pop(uuid, None)
                    await job.stop()

    async def job(self, uuid: str) -> Remux:
        async with self.lock:
            job = self.jobs.get(uuid)
            if job and not job.alive:
                self.jobs.pop(uuid)
                await job.stop()
                job = None
            if not job:
                job = Remux(self.dc, uuid, self.root)
                await job.start()
                self.jobs[uuid] = job
            job.last = time.time()
            return job

    def _caught_up(self, job) -> bool:
        """A fresh start first gets the upstream backlog in a burst. Serve the
        playlist only once segments arrive at real-time pace, else players
        would start on old backlog segments and stay far behind live."""
        if job.caught_up:
            return True
        segs = sorted(job.dir.glob("*.ts"), key=lambda p: p.stat().st_mtime)
        if len(segs) >= 2 and segs[-1].stat().st_mtime - segs[-2].stat().st_mtime > 1.0:
            job.caught_up = True
        elif time.time() - job.started > 20:  # give up waiting
            job.caught_up = True
        return job.caught_up

    async def playlist(self, uuid: str) -> bytes | None:
        job = await self.job(uuid)
        f = job.dir / "index.m3u8"
        for _ in range(100):  # wait up to ~25 s for first real-time segments
            if f.is_file() and self._caught_up(job):
                return _trim(f.read_text(), LIVE_SEGS).encode()
            if not job.alive:
                return None
            await asyncio.sleep(0.25)
        return None

    def segment(self, uuid: str, seq: int) -> Path | None:
        job = self.jobs.get(uuid)
        if not job:
            return None
        job.last = time.time()
        f = job.dir / f"{seq}.ts"
        return f if f.is_file() else None

    async def close(self):
        self.reaper.cancel()
        for job in list(self.jobs.values()):
            await job.stop()
        self.jobs.clear()
        shutil.rmtree(self.root, ignore_errors=True)
