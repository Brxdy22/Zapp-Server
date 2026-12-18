#!/usr/bin/env python3
"""Zapp ADB helper: pull-based installer for Zapp TV app updates.

Polls the Zapp server for helper jobs, waits until the TV is reachable over
network ADB and idle, then installs the stored APK. Standard library only.

Never logs the helper token, MAC addresses, adb keys or TV hosts: log lines
use the job id and the Zapp device id only.
"""
import argparse
import fcntl
import hashlib
import http.client
import ipaddress
import json
import os
import queue
import random
import re
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = "1.1.5-dev1"
PACKAGE = "com.brxdy22.zapp"
USER_AGENT = "zapp-adb-helper/" + VERSION

FINAL_STATES = ("installed", "failed", "cancelled")
POLL_EVERY = 15          # s, server may override with "poll"
HELLO_EVERY = 30         # s
BACKOFF_START = 30       # s
BACKOFF_MAX = 600        # s
WAIT_REPORT_EVERY = 600  # s between repeated waiting-for-tv reports
WOL_FAST_EVERY = 600     # s, during the first hour
WOL_FAST_FOR = 3600      # s
WOL_SLOW_EVERY = 3600    # s, after the first hour
SLICE = 5                # s, max sleep slice (cancel is checked between slices)
LOCK_WAIT = 30           # s to wait for a busy per-TV lock before backing off
MAX_APK = 512 * 1024 * 1024
DEFAULT_TOKEN_FILE = "/run/secrets/zapp_helper_token"
DEFAULT_TVS_FILE = "/config/tvs.json"

KA_FLOOR = 300           # s, never probe one TV more often than this
KA_MAX = 3600            # s, backoff cap
KA_GAP = 60              # s, min spacing between two TVs' due times
KA_JITTER = 0.2          # next = delay * (1 + rand * KA_JITTER)
KA_INTERVALS = (5, 10, 15, 30, 60)   # minutes the server may send
PROBE_BUDGET = 6         # s for connect + get-state
PROBE_CLEANUP = 5        # s each for disconnect / kill-server
PROBE_DETAILS = ("ok", "adb refused", "no route/timeout", "unauthorized", "offline")
SKIP_REASONS = ("quiet", "playing", "in use", "job")

# check-in nudge after a verified install: explicit broadcast to the TV app's receiver.
# Both actions are protected broadcasts, so Android may refuse the shell uid: best effort only.
NUDGE_COMPONENT = PACKAGE + "/.UpdatedReceiver"
NUDGE_ACTIONS = ("android.intent.action.MY_PACKAGE_REPLACED", "android.intent.action.BOOT_COMPLETED")
NUDGE_BUDGET = 5.0       # s total for both tries
NUDGE_DENIED = ("permission denial", "not allowed", "securityexception", "security exception")

# one launch after a verified install (clears Android's "stopped" state), then back to Home.
# Explicit exported launcher activity: same command on Android TV 10, Google TV 14 and Fire OS 6.
LAUNCH_COMPONENT = PACKAGE + "/.MainActivity"
LAUNCH_BUDGET = 15.0     # s for `am start -W` (waits until the activity is drawn)
LAUNCH_SETTLE = 6.0      # s between launch and HOME (per TV: "launch_settle_s", 1..30)
LAUNCH_SETTLE_MIN, LAUNCH_SETTLE_MAX = 1.0, 30.0
# screen wake around the launch: an asleep screen never lets the app reach onResume (no check-in).
POWER_BUDGET = 10.0      # s for `dumpsys power`
WAKE_WAIT = 4.0          # s max to wait for Awake after KEYCODE_WAKEUP
WAKE_POLL = 0.5          # s between wakefulness checks
ASLEEP_STATES = ("asleep", "dozing")
HOME_BUDGET = 5.0        # s for `input keyevent KEYCODE_HOME`
LAUNCH_ERRORS = ("error", "exception", "permission denial", "not allowed")

NET_ERRORS = (urllib.error.URLError, OSError, http.client.HTTPException, ValueError)


# --------------------------------------------------------------------------- errors

class ConfigError(Exception):
    pass


class RedirectRefused(Exception):
    """The server answered with a redirect. The helper never follows redirects."""

    def __init__(self, code):
        super().__init__("redirect refused (HTTP %s)" % code)
        self.code = code


class JobGone(Exception):
    """The server no longer knows the job (404) or it is already final (409)."""


class JobStop(Exception):
    """The job was cancelled or the helper is shutting down."""


class FinalFail(Exception):
    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


class Transient(Exception):
    def __init__(self, detail):
        super().__init__(detail)
        self.detail = detail


# --------------------------------------------------------------------------- logging

class Logger:
    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self._lock = threading.Lock()
        self._last = {}

    def __call__(self, msg):
        line = "%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), msg)
        with self._lock:
            try:
                self.stream.write(line)
                self.stream.flush()
            except (OSError, ValueError):
                pass

    def limited(self, key, msg, every=300):
        """Log msg unless the same msg for key was logged less than `every` s ago."""
        now = time.monotonic()
        with self._lock:
            last = self._last.get(key)
            if last and last[0] == msg and now - last[1] < every:
                return
            self._last[key] = (msg, now)
        self(msg)

    def clear(self, key):
        with self._lock:
            self._last.pop(key, None)


# --------------------------------------------------------------------------- config

def validate_zapp_url(url, env=None):
    """Return the base URL without trailing slash. Only https:// is accepted.

    The single exception (tests only): ZAPP_INSECURE_TEST=1 allows http://127.0.0.1.
    """
    env = os.environ if env is None else env
    try:
        parts = urllib.parse.urlsplit((url or "").strip())
        host = parts.hostname
        parts.port  # noqa: B018  (raises ValueError on a bad port)
    except ValueError:
        raise ConfigError("ZAPP_URL is not a valid URL")
    if parts.scheme == "https" and host:
        pass
    elif parts.scheme == "http" and host == "127.0.0.1" and env.get("ZAPP_INSECURE_TEST") == "1":
        pass
    else:
        raise ConfigError("ZAPP_URL must be an https:// URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError("ZAPP_URL must not contain credentials, a query or a fragment")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def read_token(path):
    with open(path, "r", encoding="utf-8") as f:
        token = f.read().strip()
    if not re.fullmatch(r"[\x21-\x7e]{8,512}", token or ""):
        raise ConfigError("helper token file is empty or malformed")
    return token


_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-]{0,252}|\[[0-9A-Fa-f:.]+\]")
_MAC_RE = re.compile(r"[0-9A-Fa-f]{2}([:-])(?:[0-9A-Fa-f]{2}\1){4}[0-9A-Fa-f]{2}")


class Tv:
    __slots__ = ("device_id", "host", "port", "mac", "kind", "broadcast", "keepalive", "nudge", "launch",
                 "wake", "launch_settle")

    def __init__(self, device_id, host, port=5555, mac=None, kind="android", broadcast=None, keepalive=True,
                 nudge=True, launch=True, wake=True, launch_settle=LAUNCH_SETTLE):
        self.device_id = device_id
        self.host = host
        self.port = port
        self.mac = mac
        self.kind = kind
        self.broadcast = broadcast
        self.keepalive = keepalive
        self.nudge = nudge
        self.launch = launch
        self.wake = wake
        self.launch_settle = launch_settle

    @property
    def serial(self):
        return "%s:%d" % (self.host, self.port)

    def __repr__(self):  # never expose host or MAC
        return "Tv(device_id=%d, kind=%s)" % (self.device_id, self.kind)


def parse_tvs(data):
    """Parse tvs.json content. Returns ({device_id: Tv}, [warnings]). Warnings never hold host/MAC."""
    tvs, warnings = {}, []
    if not isinstance(data, dict):
        return tvs, ["tvs.json must be a JSON object keyed by Zapp device id"]
    for key, entry in data.items():
        if str(key).startswith("_"):
            continue  # comments
        label = "tvs.json entry %r" % (str(key)[:12],)
        try:
            device_id = int(str(key), 10)
            if device_id <= 0:
                raise ValueError
        except ValueError:
            warnings.append(label + ": key must be a Zapp device id (number)")
            continue
        if not isinstance(entry, dict):
            warnings.append(label + ": must be an object")
            continue
        unknown = set(entry) - {"host", "port", "mac", "kind", "broadcast", "keepalive", "nudge", "launch",
                                 "wake", "launch_settle_s"}
        if unknown:
            warnings.append(label + ": unknown keys ignored: " + ", ".join(sorted(k[:20] for k in unknown)))
        host = entry.get("host")
        if not isinstance(host, str) or not _HOST_RE.fullmatch(host):
            warnings.append(label + ": missing or invalid host")
            continue
        port = entry.get("port", 5555)
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            warnings.append(label + ": invalid port")
            continue
        kind = entry.get("kind", "android")
        if kind not in ("android", "fire"):
            warnings.append(label + ": kind must be android or fire")
            continue
        mac = entry.get("mac") or None
        if mac is not None and (not isinstance(mac, str) or not _MAC_RE.fullmatch(mac)):
            warnings.append(label + ": invalid mac (WoL disabled for this TV)")
            mac = None
        broadcast = entry.get("broadcast") or None
        if broadcast is not None:
            try:
                ipaddress.IPv4Address(broadcast)
            except (ValueError, TypeError):
                warnings.append(label + ": invalid broadcast (using 255.255.255.255)")
                broadcast = None
        keepalive = entry.get("keepalive", True)
        if not isinstance(keepalive, bool):
            warnings.append(label + ": keepalive must be true or false (using true)")
            keepalive = True
        nudge = entry.get("nudge", True)
        if not isinstance(nudge, bool):
            warnings.append(label + ": nudge must be true or false (using true)")
            nudge = True
        launch = entry.get("launch", True)
        if not isinstance(launch, bool):
            warnings.append(label + ": launch must be true or false (using true)")
            launch = True
        wake = entry.get("wake", True)
        if not isinstance(wake, bool):
            warnings.append(label + ": wake must be true or false (using true)")
            wake = True
        settle = entry.get("launch_settle_s", LAUNCH_SETTLE)
        if isinstance(settle, bool) or not isinstance(settle, (int, float)) or settle != settle:
            warnings.append(label + ": launch_settle_s must be a number of seconds (using %g)" % LAUNCH_SETTLE)
            settle = LAUNCH_SETTLE
        elif not LAUNCH_SETTLE_MIN <= settle <= LAUNCH_SETTLE_MAX:
            settle = min(max(float(settle), LAUNCH_SETTLE_MIN), LAUNCH_SETTLE_MAX)
            warnings.append(label + ": launch_settle_s out of range 1..30 (using %g)" % settle)
        tvs[device_id] = Tv(device_id, host, port, mac, kind, broadcast, keepalive, nudge, launch,
                            wake, float(settle))
    return tvs, warnings


def lock_name(host):
    return re.sub(r"[^A-Za-z0-9._-]", "_", host) + ".lock"


def _hhmm(v):
    m = re.fullmatch(r"([01]?[0-9]|2[0-3]):([0-5][0-9])", v) if isinstance(v, str) else None
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _isint(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_keepalive(config):
    """Validate the server's poll "config". Returns None (disabled) or
    {"interval": s, "quiet": (from_min, to_min)|None, "offset": min, "busy": frozenset}."""
    if not isinstance(config, dict):
        return None
    ka = config.get("keepalive")
    if not isinstance(ka, dict) or ka.get("enabled") is not True:
        return None
    iv = ka.get("interval_min")
    if isinstance(iv, bool) or not isinstance(iv, (int, float)) or iv != iv:
        iv = 15
    elif iv < 5:
        iv = 5
    elif iv not in KA_INTERVALS:
        iv = 15
    quiet = None
    q = ka.get("quiet")
    if isinstance(q, dict):
        f, t = _hhmm(q.get("from")), _hhmm(q.get("to"))
        if f is not None and t is not None and f != t:
            quiet = (f, t)
    off = ka.get("utc_offset_min")
    if not _isint(off) or not -1440 < off < 1440:
        off = 0
    busy = config.get("busy")
    busy = frozenset(b for b in busy[:200] if _isint(b)) if isinstance(busy, list) else frozenset()
    return {"interval": max(KA_FLOOR, int(iv) * 60), "quiet": quiet, "offset": off, "busy": busy}


def in_quiet(ka, now):
    """True if `now` (UTC epoch s) falls in the quiet window, in the server's local time."""
    q = ka and ka.get("quiet")
    if not q or q[0] == q[1]:
        return False
    m = (int(now // 60) % 1440 + ka["offset"]) % 1440
    f, t = q
    return f <= m < t if f < t else (m >= f or m < t)


def _ts(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1e11 else None


# --------------------------------------------------------------------------- media / wol

_PLAYING_RE = re.compile(r"state\s*=\s*(?:PLAYING|BUFFERING|3|6)(?![0-9A-Za-z_])")


def media_busy(dump):
    """True if any media session is playing (or buffering)."""
    return bool(_PLAYING_RE.search(dump or ""))


_WAKEFULNESS_RE = re.compile(r"mWakefulness=(\w+)")
_AM_STATUS_RE = re.compile(r"^\s*Status:\s*(\S+)", re.M)
_AM_TIME_RE = re.compile(r"^\s*(TotalTime|WaitTime):\s*(\d+)", re.M)


def wakefulness(dump):
    """'awake' / 'asleep' / 'dozing' / 'dreaming' from `dumpsys power`, or None if unknown."""
    m = _WAKEFULNESS_RE.search(dump or "")
    return m.group(1).lower() if m else None


def parse_am_start_w(rc, out):
    """Parse `am start -W` output. Returns (ok, detail): detail is ms waited (int or None) when ok,
    else a short reason ("timeout", "error", "status <x>"). Never holds device data."""
    low = (out or "").lower()
    if rc == 124 and low.strip() == "timeout":
        return False, "timeout"
    if rc != 0 or any(e in low for e in LAUNCH_ERRORS):
        return False, "error"
    m = _AM_STATUS_RE.search(out or "")
    if m and m.group(1).lower() != "ok":
        return False, "status " + re.sub(r"[^a-z_]", "", m.group(1).lower())[:20]
    times = dict((k, int(v)) for k, v in _AM_TIME_RE.findall(out or ""))
    return True, times.get("TotalTime", times.get("WaitTime"))


def magic_packet(mac):
    raw = bytes.fromhex(re.sub(r"[:-]", "", mac))
    if len(raw) != 6:
        raise ValueError("bad mac")
    return b"\xff" * 6 + raw * 16


def send_wol(mac, broadcast=None):
    pkt = magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.sendto(pkt, (broadcast or "255.255.255.255", 9))


# --------------------------------------------------------------------------- adb

class Adb:
    def __init__(self, path="adb", env=None):
        self.path = path
        self.env = env

    def run(self, *args, timeout=60):
        """Run adb. Returns (returncode, stdout+stderr). Never raises."""
        try:
            p = subprocess.run([self.path, *args], capture_output=True, text=True,
                               timeout=timeout, check=False, env=self.env,
                               errors="replace", stdin=subprocess.DEVNULL)
            return p.returncode, (p.stdout or "") + (p.stderr or "")
        except subprocess.TimeoutExpired:
            return 124, "timeout"
        except OSError:
            return 127, "adb not runnable"


def classify_connect(out):
    low = (out or "").lower()
    if "refused" in low:
        return "adb refused"
    return "no route/timeout"


# --------------------------------------------------------------------------- http

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect: the helper only ever talks to the ZAPP_URL host."""

    def http_error_302(self, req, fp, code, msg, headers):
        try:
            fp.close()
        except Exception:
            pass
        raise RedirectRefused(code)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise RedirectRefused(code)


class Response:
    def __init__(self, status, headers, body=b"", raw=None):
        self.status = status
        self.headers = headers
        self.body = body
        self.raw = raw

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class ZappClient:
    def __init__(self, base_url, token, timeout=20, opener=None):
        self.base = base_url.rstrip("/")
        b = urllib.parse.urlsplit(self.base)
        self._origin = (b.scheme, b.netloc.lower())
        self.host = b.hostname or ""
        self._token = token
        self.timeout = timeout
        handlers = [urllib.request.ProxyHandler({}), _NoRedirect()]
        if b.scheme == "https":
            handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self.opener = opener or urllib.request.build_opener(*handlers)

    def __repr__(self):
        return "ZappClient()"

    def _same_origin(self, url):
        u = urllib.parse.urlsplit(url)
        return (u.scheme, u.netloc.lower()) == self._origin

    def request(self, method, path, body=None, headers=None, timeout=None, stream=False):
        url = self.base + path
        data = None
        if body is not None:
            data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("User-Agent", USER_AGENT)
        req.add_header("Accept", "application/json, */*")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        if self._same_origin(url):
            req.add_unredirected_header("Authorization", "Bearer " + self._token)
        try:
            resp = self.opener.open(req, timeout=timeout or self.timeout)
        except urllib.error.HTTPError as e:
            try:
                b = e.read(65536)
            except Exception:
                b = b""
            finally:
                e.close()
            return Response(e.code, e.headers, b)
        if stream:
            return Response(resp.status, resp.headers, None, resp)
        try:
            b = resp.read(4 * 1024 * 1024)
        finally:
            resp.close()
        return Response(resp.status, resp.headers, b)

    def short_error(self, exc):
        reason = getattr(exc, "reason", None) or exc
        text = str(reason).replace("\n", " ")[:100]
        if self.host:
            text = text.replace(self.host, "<zapp>")
        if self._token:
            text = text.replace(self._token, "<token>")
        return "%s: %s" % (type(exc).__name__, text)


# --------------------------------------------------------------------------- jobs

class Job:
    def __init__(self, data):
        self.id = int(data["id"])
        self.device_id = int(data["device_id"])
        t = data["target"]
        self.target = {
            "version": str(t["version"]),
            "code": int(t.get("code") or 0),
            "sha256": str(t["sha256"]).lower(),
            "size": int(t["size"]),
        }
        if not re.fullmatch(r"[0-9a-f]{64}", self.target["sha256"]):
            raise ValueError("bad sha256")
        if not 0 < self.target["size"] <= MAX_APK:
            raise ValueError("bad size")
        self.deadline = float(data["deadline"])
        self.cancel = bool(data.get("cancel"))
        self.stop = threading.Event()
        self.wake = threading.Event()   # keepalive saw the TV come back: retry now
        self.stop_reason = None

    def request_stop(self, reason):
        if not self.stop.is_set():
            self.stop_reason = reason
            self.stop.set()


class RealClock:
    def __init__(self, stop_event):
        self.stop_event = stop_event

    def time(self):
        return time.time()

    def sleep(self, seconds):
        self.stop_event.wait(max(0.0, seconds))


class Helper:
    def __init__(self, client, tvs_path, adb, data_dir, lock_dir=None, clock=None,
                 wol=send_wol, log=None, dry_run=False, rand=None):
        self.client = client
        self.tvs_path = tvs_path
        self.adb = adb
        self.data_dir = data_dir
        self.tmp_dir = os.path.join(data_dir, "tmp")
        self.lock_dir = lock_dir or os.path.join(data_dir, "locks")
        self.stopping = threading.Event()
        self.clock = clock or RealClock(self.stopping)
        self.wol = wol
        self.log = log or Logger()
        self.dry_run = dry_run
        self.poll_every = POLL_EVERY
        self.poll_extra = 0
        self.etag = None
        self.tvs = {}
        self._tvs_sig = None
        self._state_lock = threading.Lock()
        self.tv_state = {}   # device_id -> {"reachable": bool, "last_adb_ok": float|None}
        self.jobs = {}       # job id -> Job (active)
        self.done = {}       # job id -> {"state", "detail", "confirmed"}
        self.workers = {}    # device_id -> (thread, queue)
        self.dry_seen = set()
        self.rand = rand or random.random
        self.keepalive = None    # parse_keepalive() result, None = off
        self._ka_due = {}        # device_id -> next due time
        self._ka_fails = {}      # device_id -> consecutive failed probes
        self._ka_interval = None
        self._ka_sig = None
        self._active = {}        # device_id -> running job attempts
        self._probe_gate = threading.Lock()
        self._hello_soon = False
        self._state_blob = None
        self.state_path = os.path.join(data_dir, "state.json")
        self._load_state()

    # ---- helpers
    def jlog(self, job, msg):
        self.log("job=%d tv=%d %s" % (job.id, job.device_id, msg))

    def reload_tvs(self):
        try:
            st = os.stat(self.tvs_path)
            sig = (st.st_mtime, st.st_size)
        except OSError:
            sig = None
        if sig == self._tvs_sig:
            return
        self._tvs_sig = sig
        if sig is None:
            self.tvs = {}
            self.log("tvs.json not found: no TVs configured")
            return
        try:
            with open(self.tvs_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            self.log("tvs.json unreadable or not valid JSON: keeping previous TV list")
            return
        tvs, warnings = parse_tvs(data)
        for w in warnings:
            self.log(w)
        self.tvs = tvs
        self.log("tvs.json loaded: %d TV(s), device ids %s" % (len(tvs), sorted(tvs) or "-"))

    def heartbeat(self):
        path = os.path.join(self.data_dir, "heartbeat")
        try:
            with open(path, "a"):
                pass
            os.utime(path, None)
        except OSError:
            self.log.limited("heartbeat", "cannot write heartbeat file")

    def _set_tv(self, tv, reachable, ok_time=None, detail=None):
        kv = {"reachable": bool(reachable)}
        if ok_time is not None:
            kv["last_adb_ok"] = float(ok_time)
        if detail is not None:
            kv["detail"] = detail
        return self._update_tv(tv.device_id, **kv)

    def _update_tv(self, did, **kv):
        """Change tv_state[did]; persist if anything changed. Returns the old state."""
        with self._state_lock:
            st = self.tv_state.setdefault(did, {"reachable": False, "last_adb_ok": None})
            old = dict(st)
            st.update(kv)
            if st != old:
                self._save_state_locked()
            return old

    def _save_state_locked(self):
        data = {str(d): {k: v for k, v in st.items()
                         if k in ("reachable", "last_adb_ok", "last_probe", "detail", "skip") and v is not None}
                for d, st in self.tv_state.items()}
        blob = json.dumps(data, sort_keys=True, separators=(",", ":"))
        if blob == self._state_blob:
            return
        tmp = self.state_path + ".tmp"
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(blob)
            os.replace(tmp, self.state_path)
            self._state_blob = blob
        except OSError as e:
            self.log.limited("state", "cannot write state file (%s)" % (e.strerror or type(e).__name__))

    def _load_state(self):
        try:
            with open(self.state_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for key, v in data.items():
            if not re.fullmatch(r"[1-9][0-9]{0,9}", key) or not isinstance(v, dict):
                continue
            st = {"reachable": v.get("reachable") is True, "last_adb_ok": _ts(v.get("last_adb_ok"))}
            if _ts(v.get("last_probe")) is not None:
                st["last_probe"] = _ts(v["last_probe"])
            if v.get("detail") in PROBE_DETAILS:
                st["detail"] = v["detail"]
            if v.get("skip") in SKIP_REASONS:
                st["skip"] = v["skip"]
            self.tv_state[int(key)] = st

    # ---- server calls
    def report(self, job, state, detail=None):
        """POST a job status. Returns True on success. Raises JobGone on 404/409 (non-final)."""
        body = {"state": state}
        if detail:
            body["detail"] = str(detail)[:120]
        self.jlog(job, "state=%s%s" % (state, (" detail=%s" % body["detail"]) if detail else ""))
        if self.dry_run:
            return True
        for attempt in range(4):
            try:
                resp = self.client.request("POST", "/api/helper/jobs/%d/status" % job.id, body)
            except RedirectRefused:
                self.jlog(job, "status post: redirect refused")
                return False
            except NET_ERRORS as e:
                self.log.limited("status", "status post failed: " + self.client.short_error(e), 60)
                self.clock.sleep(2 * (attempt + 1))
                continue
            if resp.status in (200, 204):
                return True
            if resp.status == 404:
                raise JobGone()
            if resp.status == 409:
                if state in FINAL_STATES:
                    return True  # already final on the server
                raise JobGone()
            if resp.status == 429 or resp.status >= 500:
                self.clock.sleep(2 * (attempt + 1))
                continue
            self.jlog(job, "status post rejected (HTTP %d)" % resp.status)
            return False
        return False

    def final(self, job, state, detail=None):
        self.done[job.id] = {"state": state, "detail": detail, "confirmed": False}
        try:
            ok = self.report(job, state, detail)
        except JobGone:
            self.done.pop(job.id, None)
            return
        if ok and job.id in self.done:
            self.done[job.id]["confirmed"] = True

    def hello(self):
        tvs = []
        with self._state_lock:
            for did in sorted(self.tvs)[:50]:
                st = self.tv_state.get(did) or {}
                item = {
                    "device_id": int(did),
                    "reachable": bool(st.get("reachable", False)),
                    "last_adb_ok": st.get("last_adb_ok"),
                    "kind": self.tvs[did].kind,
                }
                for k in ("last_probe", "detail", "skip"):
                    if st.get(k) is not None:
                        item[k] = st[k]
                tvs.append(item)
        body = {"version": VERSION, "tvs": tvs}
        try:
            resp = self.client.request("POST", "/api/helper/hello", body)
        except RedirectRefused as e:
            self.log.limited("hello", "hello: %s" % e)
            return False
        except NET_ERRORS as e:
            self.log.limited("hello", "hello failed: " + self.client.short_error(e))
            return False
        if resp.status in (200, 204):
            self.log.clear("hello")
            return True
        if resp.status in (401, 403):
            self.log.limited("hello", "hello: helper token rejected (HTTP %d)" % resp.status)
        else:
            self.log.limited("hello", "hello: HTTP %d" % resp.status)
        return False

    def poll(self):
        headers = {"If-None-Match": self.etag} if self.etag else None
        try:
            resp = self.client.request("GET", "/api/helper/jobs", headers=headers)
        except RedirectRefused as e:
            self.log.limited("poll", "poll: %s" % e)
            return
        except NET_ERRORS as e:
            self.log.limited("poll", "poll failed: " + self.client.short_error(e))
            return
        if resp.status == 304:
            self.log.clear("poll")
            return
        if resp.status == 204:
            self.log.clear("poll")
            self.etag = None
            self.keepalive = None
            self._sync_jobs([])
            return
        if resp.status == 200:
            self.log.clear("poll")
            try:
                data = resp.json()
                jobs = data.get("jobs") or []
                if not isinstance(jobs, list):
                    raise ValueError
            except (ValueError, AttributeError):
                self.log.limited("poll", "poll: bad JSON from server")
                return
            try:
                p = int(data.get("poll") or POLL_EVERY)
                self.poll_every = min(300, max(5, p))
            except (TypeError, ValueError):
                pass
            self.etag = resp.headers.get("ETag")
            self.keepalive = parse_keepalive(data.get("config"))
            self._sync_jobs(jobs)
            return
        if resp.status in (401, 403):
            self.log.limited("poll", "poll: helper token rejected (HTTP %d)" % resp.status)
        elif resp.status == 429:
            try:
                self.poll_extra = min(600, int(resp.headers.get("Retry-After") or 60))
            except ValueError:
                self.poll_extra = 60
            self.log.limited("poll", "poll: rate limited (HTTP 429)")
        else:
            self.log.limited("poll", "poll: HTTP %d" % resp.status)

    def _sync_jobs(self, items):
        listed = set()
        for item in items:
            try:
                job = Job(item)
            except (KeyError, TypeError, ValueError):
                self.log.limited("badjob", "poll: ignoring malformed job")
                continue
            listed.add(job.id)
            done = self.done.get(job.id)
            if done is not None:
                if not done["confirmed"]:
                    self.final(job, done["state"], done["detail"])
                continue
            active = self.jobs.get(job.id)
            if active is not None:
                active.cancel = job.cancel
                if job.cancel:
                    active.request_stop("cancel")
                continue
            if self.dry_run:
                if job.id not in self.dry_seen:
                    self.dry_seen.add(job.id)
                    tv = self.tvs.get(job.device_id)
                    if tv is None:
                        self.jlog(job, "dry-run: would report failed (TV not in tvs.json)")
                    elif job.cancel:
                        self.jlog(job, "dry-run: would report cancelled")
                    else:
                        self.jlog(job, "dry-run: would queue; kind=%s wol=%s target=%s; then wait "
                                       "for TV reachable+idle, download, verify, install -r"
                                  % (tv.kind, "yes" if tv.mac else "no", job.target["version"][:32]))
                continue
            if job.cancel:
                if self.clock.time() >= job.deadline:
                    self.final(job, "failed", "TV never came online")
                else:
                    self.final(job, "cancelled")
                continue
            self.jobs[job.id] = job
            self._enqueue(job)
        for jid in list(self.jobs):
            if jid not in listed:
                self.jobs[jid].request_stop("gone")
        for jid in list(self.done):
            if jid not in listed:
                self.done.pop(jid, None)
        for jid in list(self.dry_seen):
            if jid not in listed:
                self.dry_seen.discard(jid)

    def _enqueue(self, job):
        w = self.workers.get(job.device_id)
        if w is None or not w[0].is_alive():
            q = queue.Queue()
            t = threading.Thread(target=self._worker, args=(q,), daemon=True,
                                 name="tv-%d" % job.device_id)
            w = (t, q)
            self.workers[job.device_id] = w
            t.start()
        w[1].put(job)

    def _worker(self, q):
        while not self.stopping.is_set():
            try:
                job = q.get(timeout=1)
            except queue.Empty:
                continue
            self.run_job(job)

    # ---- job flow
    def run_job(self, job):
        try:
            self._run_job(job)
        except JobGone:
            self.jlog(job, "server forgot the job; dropping it")
        except JobStop:
            self._check_stop(job)
        except Exception as e:  # never let a worker die silently
            self.jlog(job, "helper error: %s" % type(e).__name__)
            self.final(job, "failed", "helper error: %s" % type(e).__name__)
        finally:
            self.jobs.pop(job.id, None)

    def _check_stop(self, job):
        if not job.stop.is_set():
            return False
        if job.stop_reason == "cancel" and job.id not in self.done:
            if self.clock.time() >= job.deadline:
                self.final(job, "failed", "TV never came online")
            else:
                self.final(job, "cancelled")
        elif job.stop_reason != "cancel":
            self.jlog(job, "stopped (%s)" % job.stop_reason)
        return True

    def wait(self, job, seconds):
        end = self.clock.time() + seconds
        while not job.stop.is_set():
            if job.wake.is_set():
                job.wake.clear()
                return
            rem = end - self.clock.time()
            if rem <= 0:
                return
            self.clock.sleep(min(SLICE, rem))

    def _run_job(self, job):
        tv = self.tvs.get(job.device_id)
        if tv is None:
            self.final(job, "failed", "TV not in tvs.json")
            return
        if self._check_stop(job):
            return
        self.report(job, "queued")
        backoff = BACKOFF_START
        last_wait_report = None
        wol_first = wol_last = None
        while True:
            if self._check_stop(job):
                return
            now = self.clock.time()
            if now >= job.deadline:
                self.final(job, "failed", "TV never came online")
                return
            outcome, detail = self.attempt(job, tv)
            if outcome == "done" or self._check_stop(job):
                return
            if outcome == "unreachable" and tv.mac:
                now = self.clock.time()
                due = wol_last is None or now - wol_last >= (
                    WOL_FAST_EVERY if now - wol_first < WOL_FAST_FOR else WOL_SLOW_EVERY)
                if due:
                    try:
                        self.wol(tv.mac, tv.broadcast)
                    except Exception as e:
                        self.jlog(job, "WoL send failed (%s)" % type(e).__name__)
                    if wol_first is None:
                        wol_first = now
                        self.report(job, "waking")
                    wol_last = now
            now = self.clock.time()
            if last_wait_report is None or now - last_wait_report >= WAIT_REPORT_EVERY:
                self.report(job, "waiting-for-tv", detail)
                last_wait_report = now
            left = job.deadline - self.clock.time()
            if left <= 0:
                self.final(job, "failed",
                           "TV busy until deadline" if outcome == "busy" else "TV never came online")
                return
            self.wait(job, min(backoff, left))
            backoff = min(backoff * 2, BACKOFF_MAX)
            if self.clock.time() >= job.deadline and not job.stop.is_set():
                self.final(job, "failed",
                           "TV busy until deadline" if outcome == "busy" else "TV never came online")
                return

    def _acquire_lock(self, job, tv):
        try:
            os.makedirs(self.lock_dir, exist_ok=True)
            fd = os.open(os.path.join(self.lock_dir, lock_name(tv.host)), os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as e:
            self.jlog(job, "lock dir not writable (%s)" % (e.strerror or type(e).__name__))
            return None
        end = self.clock.time() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except BlockingIOError:
                if self.clock.time() >= end or job.stop.is_set():
                    os.close(fd)
                    return None
                self.clock.sleep(SLICE)

    def attempt(self, job, tv):
        """One connect/check/install pass. Returns (outcome, detail):
        ("done", None) final state already reported; ("unreachable", detail); ("busy", "TV busy")."""
        if self.dry_run:
            return "done", None
        did = tv.device_id
        with self._probe_gate:   # waits for a running keepalive probe (<= ~16 s)
            with self._state_lock:
                self._active[did] = self._active.get(did, 0) + 1
        job.wake.clear()
        try:
            return self._attempt(job, tv)
        finally:
            with self._state_lock:
                n = self._active.get(did, 0) - 1
                if n > 0:
                    self._active[did] = n
                else:
                    self._active.pop(did, None)

    def _attempt(self, job, tv):
        fd = self._acquire_lock(job, tv)
        if fd is None:
            return "unreachable", "TV in use by another adb host"
        serial = tv.serial
        apk_path = os.path.join(self.tmp_dir, "job-%d.apk" % job.id)
        try:
            _, out = self.adb.run("connect", serial, timeout=30)
            low = out.lower()
            if "connected to" not in low and "authenticate" not in low:
                self._set_tv(tv, False, detail=classify_connect(out))
                return "unreachable", classify_connect(out)
            rc, out = self.adb.run("-s", serial, "get-state", timeout=20)
            text = out.strip().lower()
            if "unauthorized" in text or "authenticate" in text:
                self._set_tv(tv, True, detail="unauthorized")
                self.final(job, "failed", "adb not authorized")
                return "done", None
            if rc != 0 or text.splitlines()[-1:] != ["device"]:
                self._set_tv(tv, False, detail="offline")
                return "unreachable", "adb offline"
            self._set_tv(tv, True, self.clock.time(), "ok")
            rc, out = self.adb.run("-s", serial, "shell", "dumpsys", "media_session", timeout=30)
            if rc != 0 or media_busy(out):
                return "busy", "TV busy"
            if self._check_stop(job):
                return "done", None
            self.download(job, apk_path)
            if self._check_stop(job):
                return "done", None
            self.report(job, "installing")
            rc, out = self.adb.run("-s", serial, "install", "-r", apk_path, timeout=900)
            if rc != 0 or "Success" not in out:
                m = re.search(r"INSTALL_[A-Z_]+", out)
                self.final(job, "failed", "install failed" + (": " + m.group(0) if m else ""))
                return "done", None
            rc, out = self.adb.run("-s", serial, "shell", "dumpsys", "package", PACKAGE, timeout=60)
            m = re.search(r"versionName=(\S+)", out)
            name = m.group(1) if m else None
            if name != job.target["version"]:
                self.final(job, "failed", "version mismatch after install")
                return "done", None
            self.final(job, "installed", name)
            self.nudge(job, tv)
            self.launch(job, tv)
            return "done", None
        except FinalFail as e:
            self.final(job, "failed", e.detail)
            return "done", None
        except Transient as e:
            return "unreachable", e.detail
        except JobStop:
            self._check_stop(job)
            return "done", None
        finally:
            try:
                os.unlink(apk_path)
            except OSError:
                pass
            self.adb.run("disconnect", serial, timeout=15)
            if tv.kind == "fire":
                self.adb.run("kill-server", timeout=15)
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)

    def download(self, job, path):
        os.makedirs(self.tmp_dir, exist_ok=True)
        try:
            resp = self.client.request("GET", "/api/helper/apk?job=%d" % job.id, timeout=60, stream=True)
        except RedirectRefused:
            raise Transient("download redirect refused")
        except NET_ERRORS:
            raise Transient("download failed")
        if resp.status == 409:
            raise FinalFail("APK changed on server")
        if resp.status == 404:
            raise JobGone()
        if resp.status == 410:
            job.request_stop("cancel")
            raise JobStop()
        if resp.status != 200 or resp.raw is None:
            raise Transient("download failed (HTTP %d)" % resp.status)
        want_size, want_sha = job.target["size"], job.target["sha256"]
        h = hashlib.sha256()
        n = 0
        head = b""
        too_big = False
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f, resp.raw as raw:
                while True:
                    chunk = raw.read(1024 * 1024)
                    if not chunk:
                        break
                    n += len(chunk)
                    if n > want_size:
                        too_big = True
                        break
                    if len(head) < 4:
                        head += chunk[:4 - len(head)]
                    h.update(chunk)
                    f.write(chunk)
        except NET_ERRORS:
            _unlink(path)
            raise Transient("download failed")
        if too_big or n != want_size:
            _unlink(path)
            raise FinalFail("size mismatch")
        if h.hexdigest() != want_sha:
            _unlink(path)
            raise FinalFail("sha256 mismatch")
        if head != b"PK\x03\x04":
            _unlink(path)
            raise FinalFail("not an APK")
        return path

    def nudge(self, job, tv):
        """Best-effort check-in nudge: `am broadcast` to the app's UpdatedReceiver (explicit component).
        MY_PACKAGE_REPLACED first; on denial/failure one try with BOOT_COMPLETED. Never starts an
        activity, never sends keys (that is launch()). Never raises, never changes the job result."""
        try:
            if not tv.nudge or self.dry_run:
                return
            end = time.monotonic() + NUDGE_BUDGET
            result, action = "failed", NUDGE_ACTIONS[0]
            for action in NUDGE_ACTIONS:
                left = end - time.monotonic()
                if left < 0.5:
                    result = "timeout"
                    break
                rc, out = self.adb.run("-s", tv.serial, "shell", "am", "broadcast",
                                       "-n", NUDGE_COMPONENT, "-a", action, timeout=left)
                low = (out or "").lower()
                if rc == 124 and low.strip() == "timeout":
                    result = "timeout"
                    break
                if any(d in low for d in NUDGE_DENIED):
                    result = "denied"
                    continue
                if rc == 0 and "broadcast completed" in low:
                    result = "ok"
                    break
                result = "failed"
            self.jlog(job, "nudge %s action=%s" % (result, action.rsplit(".", 1)[-1]))
        except Exception as e:  # noqa: BLE001 - nudge must never hurt the job
            try:
                self.jlog(job, "nudge failed (%s)" % type(e).__name__)
            except Exception:  # noqa: BLE001
                pass

    # ---- keepalive (reachability probe)
    def launch(self, job, tv):
        """Best-effort: start the app once (clears the "stopped" state a fresh install leaves), wait the
        TV's settle time, then KEYCODE_HOME. Only runs from _attempt after installed + versionName verify,
        so the TV was idle at job start; re-checks media_session right before wake/launch and skips if
        something plays now. If the screen is asleep/dozing (and "wake" is on) it sends one
        KEYCODE_WAKEUP first and KEYCODE_SLEEP at the end, so the TV ends as it was found. A TV found
        awake is never put to sleep. Never raises, never changes the job result."""
        woke = False
        serial = tv.serial
        try:
            if not tv.launch or self.dry_run:
                return
            rc, out = self.adb.run("-s", serial, "shell", "dumpsys", "media_session", timeout=15)
            if rc != 0 or media_busy(out):
                self.jlog(job, "launch skipped (TV busy)")
                return
            if tv.wake:
                rc, out = self.adb.run("-s", serial, "shell", "dumpsys", "power", timeout=POWER_BUDGET)
                if rc == 0 and wakefulness(out) in ASLEEP_STATES:
                    rc, out = self.adb.run("-s", serial, "shell", "input", "keyevent", "KEYCODE_WAKEUP",
                                           timeout=HOME_BUDGET)
                    if rc == 0 and not any(e in (out or "").lower() for e in LAUNCH_ERRORS):
                        woke = True
                        self.jlog(job, "woke screen")
                        waited = 0.0
                        while waited < WAKE_WAIT:
                            self.clock.sleep(WAKE_POLL)
                            waited += WAKE_POLL
                            rc, out = self.adb.run("-s", serial, "shell", "dumpsys", "power",
                                                   timeout=POWER_BUDGET)
                            if rc == 0 and wakefulness(out) == "awake":
                                break
                    else:
                        self.jlog(job, "wake failed")
            rc, out = self.adb.run("-s", serial, "shell", "am", "start", "-W", "-n", LAUNCH_COMPONENT,
                                   "-a", "android.intent.action.MAIN",
                                   "-c", "android.intent.category.LAUNCHER", timeout=LAUNCH_BUDGET)
            ok, detail = parse_am_start_w(rc, out)
            if ok:
                self.jlog(job, "launch ok (waited %s ms)" % (detail if detail is not None else "?"))
            else:
                self.jlog(job, "launch failed (%s)" % detail)
            # an error means nothing started: no Home. A timeout (adb or am status) may still have
            # started it: go Home.
            if ok or detail != "error":
                self.clock.sleep(tv.launch_settle)
                rc, out = self.adb.run("-s", serial, "shell", "input", "keyevent", "KEYCODE_HOME",
                                       timeout=HOME_BUDGET)
                home = "ok" if rc == 0 and not any(e in (out or "").lower() for e in LAUNCH_ERRORS) else "failed"
                self.jlog(job, "home %s" % home)
        except Exception as e:  # noqa: BLE001 - launch must never hurt the job
            try:
                self.jlog(job, "launch failed (%s)" % type(e).__name__)
            except Exception:  # noqa: BLE001
                pass
        finally:
            if woke:  # only a screen the helper woke goes back to sleep
                try:
                    rc, out = self.adb.run("-s", serial, "shell", "input", "keyevent", "KEYCODE_SLEEP",
                                           timeout=HOME_BUDGET)
                    ok = rc == 0 and not any(e in (out or "").lower() for e in LAUNCH_ERRORS)
                    self.jlog(job, "slept screen" if ok else "sleep failed")
                except Exception as e:  # noqa: BLE001
                    try:
                        self.jlog(job, "sleep failed (%s)" % type(e).__name__)
                    except Exception:  # noqa: BLE001
                        pass

    def probe(self, tv):
        """connect + get-state, then always disconnect (fire: kill-server). Nothing else.
        Returns a PROBE_DETAILS value, or None if the per-TV lock is held by anyone."""
        try:
            os.makedirs(self.lock_dir, exist_ok=True)
            fd = os.open(os.path.join(self.lock_dir, lock_name(tv.host)), os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as e:
            self.log.limited("ka-lock", "keepalive: lock dir not writable (%s)" % (e.strerror or type(e).__name__))
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        serial = tv.serial
        end = time.monotonic() + PROBE_BUDGET
        try:
            _, out = self.adb.run("connect", serial, timeout=PROBE_BUDGET)
            low = out.lower()
            if "authenticate" in low or "unauthorized" in low:
                return "unauthorized"
            if "connected to" not in low:
                return classify_connect(out)
            rc, out = self.adb.run("-s", serial, "get-state", timeout=max(1.0, end - time.monotonic()))
            text = out.strip().lower()
            if "unauthorized" in text or "authenticate" in text:
                return "unauthorized"
            return "ok" if rc == 0 and text.splitlines()[-1:] == ["device"] else "offline"
        finally:
            try:
                self.adb.run("disconnect", serial, timeout=PROBE_CLEANUP)
                if tv.kind == "fire":
                    self.adb.run("kill-server", timeout=PROBE_CLEANUP)
            finally:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(fd)

    def _probe_conflict(self, tv):
        """A job attempt would be hurt (or would hurt us): same TV, or kill-server on either side."""
        with self._state_lock:
            if self._active.get(tv.device_id):
                return True
            if not self._active:
                return False
            if tv.kind == "fire":
                return True
            return any(getattr(self.tvs.get(d), "kind", "") == "fire" for d in self._active)

    def _ka_place(self, did, due, now):
        lp = (self.tv_state.get(did) or {}).get("last_probe")
        if lp is not None and lp <= now:
            due = max(due, lp + KA_FLOOR)
        for other in sorted(v for d, v in self._ka_due.items() if d != did):
            if abs(other - due) < KA_GAP:
                due = other + KA_GAP
        self._ka_due[did] = due

    def _ka_next(self, did, ka, now, fail):
        """fail: None = skipped, False = reachable, True = not reachable (backoff)."""
        iv = ka["interval"]
        if fail:
            n = self._ka_fails[did] = self._ka_fails.get(did, 0) + 1
            delay = min(iv * 2 ** min(n, 12), KA_MAX)
        else:
            if fail is False:
                self._ka_fails.pop(did, None)
            delay = iv
        self._ka_place(did, now + delay * (1 + self.rand() * KA_JITTER), now)

    def keepalive_tick(self):
        """Probe every due TV once. Called from the main loop; cheap when nothing is due."""
        ka = self.keepalive
        eligible = sorted(d for d, tv in self.tvs.items() if tv.keepalive)
        sig = None if ka is None else (ka["interval"], len(eligible))
        if sig != self._ka_sig:
            if ka is None:
                if self._ka_sig is not None:
                    self.log("keepalive off")
                    for d in list(self.tv_state):
                        self._update_tv(d, skip=None)
            elif self.dry_run:
                self.log("dry-run: keepalive on, would check %d TV(s) every %d min" % (len(eligible), ka["interval"] // 60))
            else:
                self.log("keepalive on: %d TV(s) every %d min" % (len(eligible), ka["interval"] // 60))
            self._ka_sig = sig
        if ka is None or self.dry_run:
            self._ka_due.clear()
            self._ka_interval = None
            return
        if ka["interval"] != self._ka_interval:
            self._ka_interval = ka["interval"]
            self._ka_due.clear()
        now = self.clock.time()
        for d in list(self._ka_due):
            if d not in eligible:
                self._ka_due.pop(d, None)
                self._ka_fails.pop(d, None)
        missing = [d for d in eligible if d not in self._ka_due]
        for j, d in enumerate(missing):
            self._ka_place(d, now + ka["interval"] * j / len(missing), now)
        quiet = in_quiet(ka, now)
        for d in sorted((d for d in eligible if self._ka_due[d] <= now), key=self._ka_due.get):
            if self.stopping.is_set():
                return
            self._ka_one(self.tvs[d], ka, quiet)

    def _ka_one(self, tv, ka, quiet):
        did, now = tv.device_id, self.clock.time()
        lp = (self.tv_state.get(did) or {}).get("last_probe")
        if lp is not None and 0 <= now - lp < KA_FLOOR:
            self._ka_place(did, lp + KA_FLOOR, now)
            return
        skip = "quiet" if quiet else "playing" if did in ka["busy"] else None
        detail = None
        if skip is None:
            with self._probe_gate:
                if self._probe_conflict(tv):
                    skip = "job"
                else:
                    try:
                        detail = self.probe(tv)
                    except Exception as e:
                        self.log.limited("ka-err", "keepalive tv=%d error: %s" % (did, type(e).__name__))
                        self._ka_next(did, ka, self.clock.time(), None)
                        return
                    if detail is None:
                        skip = "in use"
        now = self.clock.time()
        if skip:
            old = self._update_tv(did, skip=skip)
            self._hello_soon = self._hello_soon or old.get("skip") != skip
            self._ka_next(did, ka, now, None)
            return
        reachable = detail in ("ok", "unauthorized")
        kv = {"reachable": reachable, "last_probe": now, "detail": detail, "skip": None}
        if detail == "ok":
            kv["last_adb_ok"] = now
        old = self._update_tv(did, **kv)
        if old.get("detail") != detail:
            self.log.limited("ka-%d" % did, "keepalive tv=%d %s" % (did, detail))
        if old.get("reachable") != reachable or old.get("detail") != detail or old.get("skip"):
            self._hello_soon = True
        if detail == "ok" and not (old.get("reachable") and old.get("detail") in (None, "ok")):
            with self._state_lock:
                mid = bool(self._active.get(did))
            for job in list(self.jobs.values()):
                if job.device_id == did and not mid and not job.stop.is_set():
                    job.wake.set()
        self._ka_next(did, ka, now, not reachable)

    # ---- main loop
    def run(self, max_iterations=None):
        mode = " (dry-run: no adb, no WoL, no download, no status posts)" if self.dry_run else ""
        self.log("zapp-adb-helper %s started%s" % (VERSION, mode))
        next_poll = next_hello = 0.0
        i = 0
        while not self.stopping.is_set():
            self.reload_tvs()
            now = self.clock.time()
            if now >= next_poll:
                self.poll()
                next_poll = self.clock.time() + self.poll_every + self.poll_extra
                self.poll_extra = 0
            if now >= next_hello or self._hello_soon:
                self._hello_soon = False
                self.hello()
                next_hello = self.clock.time() + HELLO_EVERY
            try:
                self.keepalive_tick()
            except Exception as e:  # never let the probe loop die silently
                self.log.limited("ka-err", "keepalive error: %s" % type(e).__name__)
            self.heartbeat()
            i += 1
            if max_iterations is not None and i >= max_iterations:
                break
            gap = min([next_poll, next_hello] + list(self._ka_due.values())) - self.clock.time()
            self.clock.sleep(min(SLICE, max(0.5, gap)))

    def shutdown(self, timeout=60):
        self.stopping.set()
        for job in list(self.jobs.values()):
            job.request_stop("shutdown")
        end = time.monotonic() + timeout
        for t, _ in list(self.workers.values()):
            t.join(max(0.1, end - time.monotonic()))
        self.log("zapp-adb-helper stopped")


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


# --------------------------------------------------------------------------- entry

def main(argv=None, env=None, log=None):
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(prog="zapp-adb-helper")
    ap.add_argument("--dry-run", action="store_true",
                    help="poll + hello + log only: no adb, no WoL, no download, no status posts")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)
    log = log or Logger()
    try:
        base = validate_zapp_url(env.get("ZAPP_URL", ""), env)
        if env.get("ZAPP_HELPER_TOKEN"):
            log("ZAPP_HELPER_TOKEN env is ignored: put the token in the secret file")
        token_file = env.get("ZAPP_HELPER_TOKEN_FILE") or DEFAULT_TOKEN_FILE
        token = read_token(token_file)
    except ConfigError as e:
        log("config error: %s" % e)
        return 2
    except OSError as e:
        log("config error: cannot read helper token file (%s)" % (e.strerror or type(e).__name__))
        return 2
    data_dir = env.get("DATA_DIR") or "/data"
    try:
        os.makedirs(os.path.join(data_dir, "tmp"), exist_ok=True)
    except OSError as e:
        log("config error: data dir not writable (%s)" % (e.strerror or type(e).__name__))
        return 2
    helper = Helper(
        ZappClient(base, token),
        env.get("TVS_FILE") or DEFAULT_TVS_FILE,
        Adb(env.get("ADB") or "adb"),
        data_dir,
        lock_dir=env.get("LOCK_DIR") or os.path.join(data_dir, "locks"),
        log=log,
        dry_run=args.dry_run,
    )

    def _stop(signum, frame):
        helper.stopping.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    helper.run()
    helper.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
