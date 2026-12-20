"""dev149 reliability: persistent counters (stalls, failovers, provider_down, start times), a rotating file log on
the data volume, and the deep health answer. Everything here is O(1) per event; disk writes are batched."""
import json
import logging
import logging.handlers
import os
import time
from pathlib import Path

KEEP_TIMES = 200  # start-time samples kept (ring)
FLUSH_EVERY = 60  # s between counter file writes (at most)
NAMES = ("stalls", "failovers", "provider_down", "starts", "decode_errors", "transcodes", "limit_refused")


def _env_int(name, d, lo, hi):
    try:
        return min(hi, max(lo, int(os.environ.get(name, d))))
    except ValueError:
        return d


TRANSCODE_AFTER = _env_int("LIVE_TRANSCODE_AFTER", 0, 0, 100)  # decode errors on one channel; 0 = off (default)


class Counters:
    def __init__(self):
        self.path = None
        self.n = {k: 0 for k in NAMES}
        self.times: list = []  # start times (s), newest last
        self.since = time.time()
        self.dirty = False
        self.flushed = 0.0

    def attach(self, data_dir):
        """Load the saved counters from the data dir (survives restarts)."""
        self.path = Path(data_dir) / "counters.json"
        try:
            d = json.loads(self.path.read_text())
            for k in NAMES:
                self.n[k] = int(d.get("n", {}).get(k, 0))
            self.times = [float(x) for x in d.get("times", [])][-KEEP_TIMES:]
            self.since = float(d.get("since", self.since))
        except Exception:
            pass

    def inc(self, name, k=1):
        self.n[name] = self.n.get(name, 0) + k
        self._mark()

    def start_time(self, secs: float):
        self.n["starts"] += 1
        self.times.append(round(secs, 2))
        del self.times[:-KEEP_TIMES]
        self._mark()

    def _mark(self):
        self.dirty = True
        if self.path is not None and time.time() - self.flushed > FLUSH_EVERY:
            self.flush()

    def flush(self):
        if self.path is None or not self.dirty:
            return
        self.flushed, self.dirty = time.time(), False
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"n": self.n, "times": self.times, "since": self.since}))
            tmp.replace(self.path)
        except OSError:
            pass

    def snapshot(self) -> dict:
        t = sorted(self.times)

        def pct(p):
            return t[min(len(t) - 1, int(len(t) * p))] if t else None

        return {**self.n, "start_p50": pct(0.5), "start_p95": pct(0.95), "since": self.since}


COUNTERS = Counters()


def setup_file_log(data_dir) -> str | None:
    """Rotating file log under the data dir (logs/zapp.log, 2 MB x 5). None when the dir is not writable."""
    try:
        d = Path(data_dir) / "logs"
        d.mkdir(parents=True, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(d / "zapp.log", maxBytes=2 << 20, backupCount=5, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        h.setLevel(logging.INFO)
        logging.getLogger().addHandler(h)
        return str(d / "zapp.log")
    except OSError:
        return None


def newest_segment_age(root) -> float | None:
    """Seconds since the newest live segment file was written under root (None: no segment at all)."""
    best = 0.0
    try:
        for d in Path(root).iterdir():
            if d.is_dir():
                for f in d.glob("*.ts"):
                    best = max(best, f.stat().st_mtime)
    except OSError:
        return None
    return time.time() - best if best else None
