"""Tests for the Zapp ADB helper. Stdlib unittest only; no device, no LAN, no real adb.

Run: python -m unittest discover -s tests -v   (from tools/adb-helper)
"""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.dont_write_bytecode = True

import helper  # noqa: E402

TOKEN = "test-helper-token-abcdef0123456789"
TV_HOST = "192.0.2.10"
TV_MAC = "00:00:00:00:00:00"
APK = b"PK\x03\x04" + b"fake-apk-body" * 100
NOW = 1_800_000_000.0   # 08:00 UTC
HELLO_KEYS = {"device_id", "reachable", "last_adb_ok", "kind", "last_probe", "detail", "skip"}


def ka_cfg(interval=5, quiet=None, offset=0, busy=None, enabled=True):
    return {"keepalive": {"enabled": enabled, "interval_min": interval, "quiet": quiet,
                          "utc_offset_min": offset}, "busy": busy or []}


def target_for(data, version="1.1-dev9"):
    return {"version": version, "code": 110, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}


def job_json(jid=1, device_id=1, data=APK, deadline=None, cancel=False, version="1.1-dev9"):
    return {"id": jid, "device_id": device_id, "device_name": "TV",
            "target": target_for(data, version), "deadline": deadline or NOW + 86400,
            "state": "requested", "cancel": cancel}


class ServerState:
    def __init__(self):
        self.reset()

    def reset(self):
        self.lock = threading.Lock()
        self.requests = []      # (method, path, headers dict, body bytes)
        self.statuses = []      # (job id, body dict)
        self.hellos = []
        self.jobs_reply = (204, None, None)   # (status, body, etag)
        self.apk_status = 200
        self.apk_bytes = APK
        self.status_code = 204
        self.redirect_to = None


class Handler(BaseHTTPRequestHandler):
    state = None

    def log_message(self, *a):
        pass

    def _record(self, body=b""):
        with self.state.lock:
            self.state.requests.append((self.command, self.path, dict(self.headers), body))

    def _send(self, code, body=None, headers=None):
        data = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if code not in (204, 304):
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data and code not in (204, 304):
            self.wfile.write(data)

    def do_GET(self):
        self._record()
        st = self.state
        u = urllib.parse.urlsplit(self.path)
        if st.redirect_to:
            return self._send(302, headers={"Location": st.redirect_to})
        if u.path == "/api/helper/jobs":
            code, body, etag = st.jobs_reply
            if etag and self.headers.get("If-None-Match") == etag:
                return self._send(304)
            return self._send(code, body, {"ETag": etag} if etag else None)
        if u.path == "/api/helper/apk":
            if st.apk_status != 200:
                return self._send(st.apk_status, {"error": "x"})
            return self._send(200, st.apk_bytes, {"Content-Type": "application/vnd.android.package-archive"})
        self._send(404, {"error": "nf"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        self._record(body)
        st = self.state
        if st.redirect_to:
            return self._send(307, headers={"Location": st.redirect_to})
        if self.path == "/api/helper/hello":
            st.hellos.append(json.loads(body))
            return self._send(204)
        parts = self.path.strip("/").split("/")
        if len(parts) == 5 and parts[:3] == ["api", "helper", "jobs"] and parts[4] == "status":
            st.statuses.append((int(parts[3]), json.loads(body)))
            return self._send(st.status_code)
        self._send(404)


def start_server():
    state = ServerState()
    handler = type("H", (Handler,), {"state": state})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


class FakeClock:
    def __init__(self, start=NOW):
        self.t = start
        self.hooks = []

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += max(0.0, s)
        for h in list(self.hooks):
            h(self.t)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv, cls.state = start_server()
        cls.url = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.state.reset()
        self.tmp = tempfile.mkdtemp(prefix="adbh-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.wols = []
        self.logbuf = io.StringIO()

    def make(self, scenario=None, tvs=None, dry_run=False, clock=None, rand=None):
        tvs = tvs if tvs is not None else {"1": {"host": TV_HOST, "port": 5555, "kind": "android"}}
        tvs_path = os.path.join(self.tmp, "tvs.json")
        with open(tvs_path, "w") as f:
            json.dump(tvs, f)
        self.sc_path = os.path.join(self.tmp, "scenario.json")
        with open(self.sc_path, "w") as f:
            json.dump(scenario or {}, f)
        self.adb_log = os.path.join(self.tmp, "adb.log")
        wrapper = os.path.join(self.tmp, "adb")
        with open(wrapper, "w") as f:
            f.write('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, os.path.join(HERE, "fake_adb.py")))
        os.chmod(wrapper, 0o755)
        env = dict(os.environ, FAKE_ADB_SCENARIO=self.sc_path, FAKE_ADB_LOG=self.adb_log,
                   FAKE_ADB_STATE=os.path.join(self.tmp, "adbstate.json"), PYTHONDONTWRITEBYTECODE="1")
        base = helper.validate_zapp_url(self.url, {"ZAPP_INSECURE_TEST": "1"})
        self.clock = clock or FakeClock()
        h = helper.Helper(helper.ZappClient(base, TOKEN, timeout=5), tvs_path, helper.Adb(wrapper, env=env),
                          os.path.join(self.tmp, "data"), lock_dir=os.path.join(self.tmp, "locks"),
                          clock=self.clock, wol=lambda mac, bc: self.wols.append((self.clock.t, bc)),
                          log=helper.Logger(self.logbuf), dry_run=dry_run, rand=rand)
        h.reload_tvs()
        return h

    def adb_calls(self):
        if not os.path.exists(self.adb_log):
            return []
        with open(self.adb_log) as f:
            return [json.loads(line) for line in f if line.strip()]

    def cmds(self):
        return [c["args"][0] for c in self.adb_calls()]

    def run_job(self, h, data):
        job = helper.Job(data)
        h.jobs[job.id] = job
        h.run_job(job)
        return job

    def states(self):
        return [b["state"] for _, b in self.state.statuses]

    def last(self):
        return self.state.statuses[-1][1]

    def tmp_apks(self):
        d = os.path.join(self.tmp, "data", "tmp")
        return [n for n in os.listdir(d) if n.endswith(".apk")] if os.path.isdir(d) else []


class TestUrlAndToken(unittest.TestCase):
    def test_non_https_refused(self):
        for url in ("http://zapp.example.com", "ftp://zapp.example.com", "zapp.example.com", "", "https://"):
            with self.assertRaises(helper.ConfigError):
                helper.validate_zapp_url(url, {})
        with self.assertRaises(helper.ConfigError):
            helper.validate_zapp_url("http://zapp.example.com", {"ZAPP_INSECURE_TEST": "1"})
        with self.assertRaises(helper.ConfigError):
            helper.validate_zapp_url("http://127.0.0.1:8080", {})
        with self.assertRaises(helper.ConfigError):
            helper.validate_zapp_url("https://user:pw@zapp.example.com", {})
        self.assertEqual(helper.validate_zapp_url("https://zapp.example.com/", {}), "https://zapp.example.com")

    def test_main_exits_on_http(self):
        buf = io.StringIO()
        rc = helper.main([], env={"ZAPP_URL": "http://zapp.example.com"}, log=helper.Logger(buf))
        self.assertEqual(rc, 2)
        self.assertIn("https", buf.getvalue())

    def test_main_never_prints_token_on_bad_file(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        p = os.path.join(tmp, "tok")
        with open(p, "w") as f:
            f.write("short")
        buf = io.StringIO()
        rc = helper.main([], env={"ZAPP_URL": "https://zapp.example.com", "ZAPP_HELPER_TOKEN_FILE": p,
                                  "ZAPP_HELPER_TOKEN": "envtokenvalue123"}, log=helper.Logger(buf))
        self.assertEqual(rc, 2)
        self.assertIn("malformed", buf.getvalue())
        self.assertNotIn("short", buf.getvalue())
        self.assertNotIn("envtokenvalue123", buf.getvalue())

    def test_parse_tvs(self):
        tvs, warns = helper.parse_tvs({
            "1": {"host": TV_HOST, "mac": TV_MAC, "kind": "fire", "broadcast": "192.0.2.255"},
            "x": {"host": TV_HOST},
            "2": {"host": "-bad"},
            "3": {"host": TV_HOST, "kind": "other"},
            "_comment": "ignored",
        })
        self.assertEqual(sorted(tvs), [1])
        self.assertEqual(tvs[1].port, 5555)
        self.assertEqual(len(warns), 3)
        joined = " ".join(warns) + repr(tvs[1])
        self.assertNotIn(TV_HOST, joined)
        self.assertNotIn(TV_MAC, joined)

    def test_media_busy(self):
        self.assertTrue(helper.media_busy("state=PlaybackState {state=3, position=1}"))
        self.assertTrue(helper.media_busy("  state=PLAYING"))
        self.assertFalse(helper.media_busy("state=PlaybackState {state=2, position=1}"))
        self.assertFalse(helper.media_busy("state=30x"))
        self.assertFalse(helper.media_busy(""))

    def test_magic_packet(self):
        p = helper.magic_packet("00:00:00:00:00:00")
        self.assertEqual(len(p), 102)
        self.assertEqual(p[:6], b"\xff" * 6)
        self.assertEqual(p[6:], b"\x00" * 96)


class TestJobs(Base):
    def test_success_android(self):
        h = self.make()
        self.run_job(h, job_json())
        self.assertEqual(self.states(), ["queued", "installing", "installed"])
        self.assertEqual(self.last().get("detail"), "1.1-dev9")
        calls = self.adb_calls()
        inst = [c for c in calls if c["args"][0] == "install"][0]
        self.assertTrue(inst["apk_exists"])
        self.assertEqual(inst["apk_size"], len(APK))
        self.assertEqual(inst["args"][:2], ["install", "-r"])
        self.assertEqual(self.cmds()[-1], "disconnect")
        self.assertNotIn("kill-server", self.cmds())
        self.assertEqual(self.tmp_apks(), [])
        self.assertTrue(h.tv_state[1]["reachable"])
        self.assertIsInstance(h.tv_state[1]["last_adb_ok"], float)
        # never wake keys; the only key event is the post-launch HOME
        keys = [c["args"] for c in calls if "keyevent" in c["args"]]
        self.assertEqual(keys, [HOME_ARGV])
        for c in calls:
            for bad in ("WAKEUP", "POWER", "monkey"):
                self.assertNotIn(bad, " ".join(c["args"]))
        # auth header only to the Zapp host, UA set
        for _, _, hdrs, _ in self.state.requests:
            self.assertEqual(hdrs.get("Authorization"), "Bearer " + TOKEN)
            self.assertEqual(hdrs.get("User-Agent"), "zapp-adb-helper/" + helper.VERSION)

    def test_backoff_and_deadline(self):
        waits = [30, 60, 120, 240, 480, 600, 600, 100]
        h = self.make({"connect": "timeout"})
        rec = []
        orig = h.wait
        h.wait = lambda job, s: (rec.append(s), orig(job, s))[1]
        self.run_job(h, job_json(deadline=NOW + sum(waits)))
        self.assertEqual(rec, waits)
        self.assertEqual(self.last(), {"state": "failed", "detail": "TV never came online"})
        w = [b for _, b in self.state.statuses if b["state"] == "waiting-for-tv"]
        self.assertEqual(w[0]["detail"], "no route/timeout")
        # first report then at most every 10 min: attempts at 0,30,90,210,450,930,1530,2130
        self.assertEqual(len(w), 4)
        self.assertNotIn("waking", self.states())  # no mac -> no WoL
        self.assertEqual(self.wols, [])
        self.assertEqual(self.cmds().count("disconnect"), self.cmds().count("connect"))

    def test_refused_detail_and_wol(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC, "broadcast": "192.0.2.255"}}
        h = self.make({"connect": "refused"}, tvs=tvs)
        self.run_job(h, job_json(deadline=NOW + 3 * 3600))
        self.assertEqual(self.states().count("waking"), 1)
        w = [b for _, b in self.state.statuses if b["state"] == "waiting-for-tv"]
        self.assertEqual(w[0]["detail"], "adb refused")
        times = [t - NOW for t, _ in self.wols]
        self.assertEqual(times[0], 0)
        self.assertTrue(all(bc == "192.0.2.255" for _, bc in self.wols))
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertTrue(all(g >= 600 for g in gaps))
        late = [b - a for a, b in zip(times, times[1:]) if a >= 3600]
        self.assertTrue(all(g >= 3600 for g in late))
        self.assertGreaterEqual(len(times), 6)
        self.assertNotIn(TV_MAC, self.logbuf.getvalue())

    def test_idle_gate(self):
        h = self.make({"media": ["playing", "playing_word", "idle"]})
        self.run_job(h, job_json())
        st = self.states()
        self.assertEqual(st[-1], "installed")
        w = [b for _, b in self.state.statuses if b["state"] == "waiting-for-tv"]
        self.assertEqual(w[0]["detail"], "TV busy")
        self.assertEqual(self.cmds().count("install"), 1)
        self.assertEqual(self.wols, [])

    def test_busy_until_deadline(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC}}
        h = self.make({"media": "playing"}, tvs=tvs)
        self.run_job(h, job_json(deadline=NOW + 1000))
        self.assertEqual(self.last(), {"state": "failed", "detail": "TV busy until deadline"})
        self.assertNotIn("install", self.cmds())
        self.assertEqual(self.wols, [])  # reachable TV: never WoL (could wake the screen)

    def test_sha_mismatch_deletes_file(self):
        h = self.make()
        self.state.apk_bytes = b"PK\x03\x04" + b"X" * (len(APK) - 4)
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "failed", "detail": "sha256 mismatch"})
        self.assertNotIn("install", self.cmds())
        self.assertEqual(self.tmp_apks(), [])
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_size_mismatch(self):
        h = self.make()
        self.state.apk_bytes = APK + b"extra"
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "failed", "detail": "size mismatch"})
        self.assertEqual(self.tmp_apks(), [])
        self.state.statuses.clear()
        self.state.apk_bytes = APK[:-5]
        self.run_job(h, job_json(jid=2))
        self.assertEqual(self.last(), {"state": "failed", "detail": "size mismatch"})

    def test_not_zip(self):
        bad = b"NOTZIP" * 50
        h = self.make()
        self.state.apk_bytes = bad
        self.run_job(h, job_json(data=bad))
        self.assertEqual(self.last(), {"state": "failed", "detail": "not an APK"})
        self.assertEqual(self.tmp_apks(), [])
        self.assertNotIn("install", self.cmds())

    def test_apk_409(self):
        h = self.make()
        self.state.apk_status = 409
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "failed", "detail": "APK changed on server"})
        self.assertNotIn("install", self.cmds())

    def test_apk_410_cancelled(self):
        h = self.make()
        self.state.apk_status = 410
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "cancelled"})

    def test_version_mismatch(self):
        h = self.make({"version_name": "1.0"})
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "failed", "detail": "version mismatch after install"})
        self.assertEqual(self.tmp_apks(), [])

    def test_install_failure(self):
        h = self.make({"install": "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"})
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "failed",
                                       "detail": "install failed: INSTALL_FAILED_INSUFFICIENT_STORAGE"})

    def test_unauthorized(self):
        h = self.make({"get_state": "unauthorized"})
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "failed", "detail": "adb not authorized"})
        self.assertEqual(self.cmds().count("connect"), 1)
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_fire_cleanup_success_and_exception(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make(tvs=tvs)
        self.run_job(h, job_json())
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])

        open(self.adb_log, "w").close()
        self.state.statuses.clear()

        def boom(job, path):
            raise RuntimeError("boom")
        h.download = boom
        self.run_job(h, job_json(jid=2))
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])
        self.assertEqual(self.last(), {"state": "failed", "detail": "helper error: RuntimeError"})

    def test_fire_cleanup_when_unreachable(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make({"connect": "timeout"}, tvs=tvs)
        self.run_job(h, job_json(deadline=NOW + 40))
        c = self.cmds()
        self.assertEqual(c.count("connect"), 2)
        self.assertEqual(c.count("disconnect"), 2)
        self.assertEqual(c.count("kill-server"), 2)

    def test_android_disconnect_on_exception(self):
        h = self.make()
        orig = h.adb.run

        def run(*args, **kw):
            if args[:3] == ("-s", TV_HOST + ":5555", "install"):
                raise RuntimeError("adb crashed")
            return orig(*args, **kw)
        h.adb.run = run
        self.run_job(h, job_json())
        self.assertEqual(self.cmds()[-1], "disconnect")
        self.assertNotIn("kill-server", self.cmds())
        self.assertEqual(self.tmp_apks(), [])
        self.assertEqual(self.last()["state"], "failed")

    def test_cancel_mid_wait(self):
        h = self.make({"connect": "timeout"})
        data = job_json()
        job = helper.Job(data)
        h.jobs[job.id] = job
        fired = {}

        def hook(t):
            if t - NOW >= 47 and "t" not in fired:
                fired["t"] = t
                job.request_stop("cancel")
        self.clock.hooks.append(hook)
        h.run_job(job)
        self.assertEqual(self.last(), {"state": "cancelled"})
        self.assertLessEqual(self.clock.t - fired["t"], 5)
        self.assertEqual(self.cmds().count("connect"), 2)

    def test_cancel_via_poll(self):
        h = self.make()
        job = helper.Job(job_json())
        h.jobs[job.id] = job
        h._sync_jobs([job_json(cancel=True)])
        self.assertTrue(job.stop.is_set())
        self.assertEqual(job.stop_reason, "cancel")
        # job vanished from the list -> gone, no report
        job2 = helper.Job(job_json(jid=2))
        h.jobs[2] = job2
        h._sync_jobs([job_json(cancel=True)])
        self.assertEqual(job2.stop_reason, "gone")

    def test_new_cancelled_job_reported_without_adb(self):
        h = self.make()
        h._sync_jobs([job_json(cancel=True)])
        self.assertEqual(self.last(), {"state": "cancelled"})
        h._sync_jobs([job_json(jid=2, cancel=True, deadline=NOW - 1)])
        self.assertEqual(self.last(), {"state": "failed", "detail": "TV never came online"})
        self.assertEqual(self.cmds(), [])

    def test_unknown_tv(self):
        h = self.make()
        self.run_job(h, job_json(device_id=99))
        self.assertEqual(self.last(), {"state": "failed", "detail": "TV not in tvs.json"})
        self.assertEqual(self.cmds(), [])

    def test_status_404_forgets_job(self):
        h = self.make()
        self.state.status_code = 404
        self.run_job(h, job_json())
        self.assertEqual(self.states(), ["queued"])
        self.assertEqual(self.cmds(), [])
        self.assertEqual(h.jobs, {})

    def test_status_body_keys(self):
        h = self.make({"media": ["playing", "idle"]})
        self.run_job(h, job_json())
        for _, b in self.state.statuses:
            self.assertTrue(set(b) <= {"state", "detail", "pct"}, b)
            self.assertIn(b["state"], ("queued", "waking", "waiting-for-tv", "installing",
                                       "installed", "failed", "cancelled"))
            self.assertLessEqual(len(b.get("detail", "")), 120)


class TestLoop(Base):
    def test_hello_schema(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC, "kind": "fire"}, "2": {"host": "192.0.2.11"}}
        h = self.make(tvs=tvs)
        self.assertTrue(h.hello())
        self.run_job(h, job_json())
        h.hello()
        for body in self.state.hellos:
            self.assertEqual(set(body), {"version", "tvs"})
            self.assertEqual(body["version"], helper.VERSION)
            for tv in body["tvs"]:
                self.assertTrue({"device_id", "reachable", "last_adb_ok", "kind"} <= set(tv) <= HELLO_KEYS, tv)
                self.assertIsInstance(tv["device_id"], int)
                self.assertIsInstance(tv["reachable"], bool)
                self.assertTrue(tv["last_adb_ok"] is None or isinstance(tv["last_adb_ok"], float))
        raw = json.dumps(self.state.hellos)
        for bad in (TV_HOST, "192.0.2.11", TV_MAC, "5555", "host", "mac"):
            self.assertNotIn(bad, raw)
        first, second = self.state.hellos
        self.assertEqual(first["tvs"][0], {"device_id": 1, "reachable": False, "last_adb_ok": None, "kind": "fire"})
        self.assertTrue(second["tvs"][0]["reachable"])
        self.assertEqual(second["tvs"][1]["kind"], "android")
        # hello never probes a TV
        n = len(self.adb_calls())
        h.hello()
        self.assertEqual(len(self.adb_calls()), n)

    def test_etag_and_204(self):
        h = self.make(dry_run=True)
        self.state.jobs_reply = (200, {"jobs": [], "poll": 15}, '"e1"')
        h.poll()
        h.poll()
        gets = [r for r in self.state.requests if r[1] == "/api/helper/jobs"]
        self.assertNotIn("If-None-Match", gets[0][2])
        self.assertEqual(gets[1][2].get("If-None-Match"), '"e1"')
        self.state.jobs_reply = (204, None, None)
        h.poll()
        self.assertIsNone(h.etag)

    def test_dry_run_no_side_effects(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC}}
        h = self.make(dry_run=True, tvs=tvs)
        self.state.jobs_reply = (200, {"jobs": [job_json(), job_json(jid=2, device_id=7)], "poll": 15}, '"e"')
        h.run(max_iterations=12)
        self.assertEqual(self.adb_calls(), [])
        self.assertEqual(self.wols, [])
        self.assertEqual(self.state.statuses, [])
        self.assertFalse(any("/apk" in r[1] for r in self.state.requests))
        self.assertGreaterEqual(len(self.state.hellos), 1)
        out = self.logbuf.getvalue()
        self.assertEqual(out.count("job=1 tv=1 dry-run: would queue"), 1)
        self.assertIn("job=2 tv=7 dry-run: would report failed", out)
        os.makedirs(os.path.join(self.tmp, "data"), exist_ok=True)
        h.heartbeat()
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "data", "heartbeat")))

    def test_redirect_refused(self):
        other_srv, other = start_server()
        self.addCleanup(other_srv.server_close)
        self.addCleanup(other_srv.shutdown)
        other_url = "http://127.0.0.1:%d/api/helper/jobs" % other_srv.server_address[1]
        h = self.make()
        self.state.redirect_to = other_url
        with self.assertRaises(helper.RedirectRefused):
            h.client.request("GET", "/api/helper/jobs")
        h.poll()
        self.assertFalse(h.hello())
        self.assertIn("redirect refused", self.logbuf.getvalue())
        self.assertEqual(other.requests, [])
        # also same-host redirects are refused
        self.state.redirect_to = self.url + "/api/helper/other"
        with self.assertRaises(helper.RedirectRefused):
            h.client.request("GET", "/api/helper/jobs")
        self.assertFalse(any(r[1] == "/api/helper/other" for r in self.state.requests))

    def test_auth_only_to_zapp_origin(self):
        c = helper.ZappClient("https://zapp.example.com", TOKEN)
        self.assertTrue(c._same_origin("https://zapp.example.com/api/helper/jobs"))
        self.assertFalse(c._same_origin("https://evil.example.net/api/helper/jobs"))
        self.assertFalse(c._same_origin("http://zapp.example.com/api/helper/jobs"))
        self.assertNotIn(TOKEN, repr(c))

    def test_token_never_logged(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC, "kind": "fire"}}
        h = self.make({"connect": ["timeout", "refused", "ok"], "media": ["playing", "idle"]}, tvs=tvs)
        self.state.jobs_reply = (200, {"jobs": [job_json()]}, '"a"')
        h.poll()          # real worker thread runs the job
        end = time.time() + 20
        while time.time() < end and 1 not in h.done:
            time.sleep(0.05)
        self.assertEqual(h.done.get(1, {}).get("state"), "installed")
        self.state.jobs_reply = (401, {"error": "bad token"}, None)
        h.poll()
        h.hello()
        self.state.status_code = 401
        h.report(helper.Job(job_json(jid=5)), "queued")
        h.shutdown(timeout=5)
        out = self.logbuf.getvalue()
        self.assertIn("job=1 tv=1 state=installed", out)
        self.assertIn("token rejected", out)
        for secret in (TOKEN, TV_MAC, TV_HOST, "5555"):
            self.assertNotIn(secret, out)

    def test_network_error_logged_cleanly(self):
        buf = io.StringIO()
        c = helper.ZappClient("http://127.0.0.1:1", TOKEN, timeout=2)
        h = helper.Helper(c, os.path.join(self.tmp, "none.json"), helper.Adb("/nonexistent"),
                          os.path.join(self.tmp, "d"), clock=FakeClock(), log=helper.Logger(buf), dry_run=True)
        os.makedirs(os.path.join(self.tmp, "d"))
        h.run(max_iterations=3)
        out = buf.getvalue()
        self.assertIn("poll failed", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn(TOKEN, out)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "d", "heartbeat")))


class TestLock(Base):
    def test_lock_busy_backs_off(self):
        import fcntl
        h = self.make({"connect": "ok"})
        os.makedirs(os.path.join(self.tmp, "locks"))
        fd = os.open(os.path.join(self.tmp, "locks", helper.lock_name(TV_HOST)), os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            self.run_job(h, job_json(deadline=NOW + 60))
        finally:
            os.close(fd)
        w = [b for _, b in self.state.statuses if b["state"] == "waiting-for-tv"]
        self.assertEqual(w[0]["detail"], "TV in use by another adb host")
        self.assertEqual(self.cmds(), [])
        self.assertEqual(self.last()["state"], "failed")


class TestKeepalive(Base):
    def ka(self, h, **kw):
        h.keepalive = helper.parse_keepalive(ka_cfg(**kw))
        return h.keepalive

    def st(self, h, did=1):
        return h.tv_state.get(did, {})

    def test_probe_is_connect_getstate_disconnect_only(self):
        h = self.make(rand=lambda: 0)
        self.ka(h)
        h.keepalive_tick()
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect"])
        for c in self.adb_calls():
            self.assertNotIn(c["args"][0], ("shell", "install", "kill-server"))
        st = self.st(h)
        self.assertEqual((st["reachable"], st["detail"], st["last_probe"], st["last_adb_ok"]), (True, "ok", NOW, NOW))
        self.assertIsNone(st.get("skip"))
        self.assertIn("keepalive tv=1 ok", self.logbuf.getvalue())
        self.assertEqual(self.wols, [])

    def test_fire_kill_server(self):
        h = self.make(tvs={"1": {"host": TV_HOST, "kind": "fire", "mac": TV_MAC}}, rand=lambda: 0)
        self.ka(h)
        h.keepalive_tick()
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect", "kill-server"])
        self.assertEqual(self.wols, [])

    def test_disconnect_on_timeout_and_exception(self):
        old = helper.PROBE_BUDGET
        helper.PROBE_BUDGET = 1
        self.addCleanup(setattr, helper, "PROBE_BUDGET", old)
        h = self.make({"connect": "hang", "hang_s": 5}, tvs={"1": {"host": TV_HOST, "kind": "fire"}})
        self.ka(h)
        t0 = time.monotonic()
        h.keepalive_tick()
        self.assertLess(time.monotonic() - t0, 4)
        self.assertEqual(self.cmds(), ["connect", "disconnect", "kill-server"])
        self.assertEqual((self.st(h)["reachable"], self.st(h)["detail"]), (False, "no route/timeout"))
        # exception mid-probe: disconnect still runs, lock released, loop survives
        os.unlink(os.path.join(self.tmp, "data", "state.json"))   # else the 5 min floor holds
        h2 = self.make()
        open(self.adb_log, "w").close()
        orig = h2.adb.run

        def run(*args, **kw):
            if "get-state" in args:
                raise RuntimeError("adb crashed")
            return orig(*args, **kw)
        h2.adb.run = run
        self.ka(h2)
        h2.keepalive_tick()
        self.assertEqual(self.cmds(), ["connect", "disconnect"])
        self.assertIn("keepalive tv=1 error: RuntimeError", self.logbuf.getvalue())
        self.assertNotIn("Traceback", self.logbuf.getvalue())
        self.assertIn(1, h2._ka_due)
        h2.adb.run = orig
        self.assertEqual(h2.probe(h2.tvs[1]), "ok")   # lock was released

    def test_classify(self):
        cases = [({"connect": "refused"}, "adb refused", False), ({"connect": "noroute"}, "no route/timeout", False),
                 ({"connect": "timeout"}, "no route/timeout", False), ({"connect": "auth"}, "unauthorized", True),
                 ({"connect": "already"}, "ok", True), ({"get_state": "unauthorized"}, "unauthorized", True),
                 ({"get_state": "offline"}, "offline", False)]
        for sc, detail, reach in cases:
            h = self.make(sc)
            self.ka(h)
            h.keepalive_tick()
            self.assertEqual((self.st(h)["detail"], self.st(h)["reachable"]), (detail, reach), sc)
            self.assertEqual(self.cmds()[-1], "disconnect")
            os.unlink(self.adb_log)
            os.unlink(os.path.join(self.tmp, "data", "state.json"))

    def test_lock_held_skips(self):
        import fcntl
        h = self.make()
        self.ka(h)
        os.makedirs(os.path.join(self.tmp, "locks"))
        fd = os.open(os.path.join(self.tmp, "locks", helper.lock_name(TV_HOST)), os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            h.keepalive_tick()
        finally:
            os.close(fd)
        self.assertEqual(self.cmds(), [])
        self.assertEqual(self.st(h)["skip"], "in use")
        self.assertIsNone(self.st(h).get("last_probe"))

    def test_job_attempt_running_skips(self):
        h = self.make(rand=lambda: 0)
        self.ka(h)
        orig = h.adb.run
        seen = []

        def run(*args, **kw):
            if args[0] == "connect" and not seen:
                seen.append(1)
                h.keepalive_tick()   # probe is due right now, but the job holds the TV
            return orig(*args, **kw)
        h.adb.run = run
        self.run_job(h, job_json())
        self.assertEqual(self.states()[-1], "installed")
        self.assertEqual(self.cmds().count("connect"), 1)
        self.assertEqual(self.st(h)["skip"], "job")
        self.assertEqual(h._active, {})
        # fire probe while any attempt runs; android probe while a fire attempt runs
        tvs = {"1": {"host": TV_HOST}, "2": {"host": "192.0.2.11", "kind": "fire"}}
        h = self.make(tvs=tvs)
        ka = self.ka(h)
        open(self.adb_log, "w").close()
        h._active[1] = 1
        h._ka_one(h.tvs[2], ka, False)
        self.assertEqual(self.st(h, 2)["skip"], "job")
        h._active = {2: 1}
        h._ka_one(h.tvs[1], ka, False)
        self.assertEqual(self.st(h, 1)["skip"], "job")
        self.assertEqual(self.cmds(), [])

    def test_busy_skips(self):
        h = self.make(rand=lambda: 0)
        self.ka(h, busy=[1, "x"])
        h.keepalive_tick()
        self.assertEqual(self.cmds(), [])
        self.assertEqual(self.st(h)["skip"], "playing")
        self.assertEqual(h._ka_due[1], NOW + 300)

    def test_quiet_hours(self):
        q = helper.parse_keepalive
        self.assertTrue(helper.in_quiet(q(ka_cfg(quiet={"from": "22:00", "to": "06:00"}, offset=-300)), NOW))  # 03:00
        self.assertFalse(helper.in_quiet(q(ka_cfg(quiet={"from": "22:00", "to": "06:00"})), NOW))  # 08:00
        self.assertTrue(helper.in_quiet(q(ka_cfg(quiet={"from": "07:59", "to": "08:01"})), NOW))
        self.assertFalse(helper.in_quiet(q(ka_cfg(quiet={"from": "08:01", "to": "09:00"})), NOW))
        self.assertTrue(helper.in_quiet(q(ka_cfg(quiet={"from": "23:00", "to": "01:00"}, offset=900)), NOW))  # 23:00
        self.assertFalse(helper.in_quiet(q(ka_cfg(quiet={"from": "23:00", "to": "01:00"}, offset=1020)), NOW))  # 01:00
        self.assertTrue(helper.in_quiet(q(ka_cfg(quiet={"from": "23:00", "to": "01:00"}, offset=-480)), NOW))  # 00:00
        self.assertFalse(helper.in_quiet(q(ka_cfg(quiet={"from": "08:00", "to": "08:00"})), NOW))
        self.assertFalse(helper.in_quiet(None, NOW))
        h = self.make(rand=lambda: 0)
        self.ka(h, quiet={"from": "22:00", "to": "06:00"}, offset=-300)
        h.keepalive_tick()
        self.assertEqual(self.cmds(), [])
        self.assertEqual(self.st(h)["skip"], "quiet")
        self.assertEqual(h._ka_due[1], NOW + 300)
        self.ka(h, quiet={"from": "22:00", "to": "06:00"}, offset=0)
        self.clock.t = NOW + 300
        h.keepalive_tick()
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect"])
        self.assertIsNone(self.st(h).get("skip"))

    def test_five_minute_floor(self):
        import random as _r
        for iv in (1, 5):
            h = self.make({"connect": "refused"} if iv == 1 else None, rand=_r.Random(iv).random,
                          clock=FakeClock())
            self.ka(h, interval=iv)
            times = []
            orig = h.adb.run
            h.adb.run = lambda *a, **k: (times.append(self.clock.t) if a[0] == "connect" else None, orig(*a, **k))[1]
            for _ in range(360):
                h.keepalive_tick()
                self.clock.t += 10
            self.assertGreaterEqual(len(times), 2)
            self.assertLessEqual(len(times), 12)
            self.assertTrue(all(b - a >= 300 for a, b in zip(times, times[1:])), times)
        # persisted recent probe is honoured after a restart
        h = self.make(rand=lambda: 0)
        h._update_tv(1, last_probe=NOW - 100)
        self.ka(h)
        open(self.adb_log, "w").close()
        h.keepalive_tick()
        self.assertEqual(self.cmds(), [])
        self.assertEqual(h._ka_due[1], NOW + 200)

    def test_backoff_and_reset(self):
        h = self.make({"connect": "timeout"}, rand=lambda: 0)
        self.ka(h)
        delays = []
        for _ in range(6):
            self.clock.t = h._ka_due.get(1, NOW)
            h.keepalive_tick()
            delays.append(h._ka_due[1] - self.clock.t)
        self.assertEqual(delays, [600, 1200, 2400, 3600, 3600, 3600])
        with open(self.sc_path, "w") as f:
            json.dump({"connect": "auth"}, f)   # unauthorized = reachable: no backoff
        self.clock.t = h._ka_due[1]
        h.keepalive_tick()
        self.assertEqual(h._ka_due[1] - self.clock.t, 300)
        self.assertEqual(h._ka_fails, {})

    def test_jitter_bounds(self):
        h = self.make()
        ka = self.ka(h)
        for r in (0.0, 0.25, 0.5, 0.999):
            h.rand = lambda r=r: r
            h._ka_due.clear()
            h._ka_next(1, ka, NOW, False)
            d = h._ka_due[1] - NOW
            self.assertAlmostEqual(d, 300 * (1 + 0.2 * r), places=5)
            self.assertTrue(300 <= d <= 360)
            h._ka_fails = {1: 5}
            h._ka_next(1, ka, NOW, True)
            self.assertTrue(3600 <= h._ka_due[1] - NOW <= 4320)
            h._ka_fails = {}

    def test_stagger(self):
        import random as _r
        tvs = {str(i): {"host": "192.0.2.%d" % (10 + i)} for i in range(1, 5)}
        h = self.make({"connect": ["refused", "ok", "timeout", "ok", "refused"]}, tvs=tvs, rand=_r.Random(7).random)
        self.ka(h)
        h.keepalive_tick()
        self.assertEqual(self.cmds().count("connect"), 1)   # only the first TV is due at once
        self.assertEqual([h._ka_due[d] - NOW for d in (2, 3, 4)], [75, 150, 225])   # spread over the interval
        for _ in range(500):
            self.clock.t += 7
            h.keepalive_tick()
            v = sorted(h._ka_due.values())
            self.assertTrue(all(b - a >= 59.999 for a, b in zip(v, v[1:])), v)
        self.assertGreater(self.cmds().count("connect"), 8)

    def test_state_persisted_and_reloaded(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC}, "2": {"host": "192.0.2.11"}}
        h = self.make(tvs=tvs, rand=lambda: 0)
        self.ka(h, busy=[2])
        h.keepalive_tick()
        self.clock.t = NOW + 150
        h.keepalive_tick()
        self.clock.t = NOW
        path = os.path.join(self.tmp, "data", "state.json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with open(path) as f:
            raw = f.read()
        for bad in (TV_HOST, "192.0.2.11", TV_MAC, "5555", "host", "mac"):
            self.assertNotIn(bad, raw)
        self.assertFalse(os.path.exists(path + ".tmp"))
        data = json.loads(raw)
        data["9"] = {"reachable": "yes", "detail": "weird", "skip": "x", "last_probe": "now"}
        data["abc"] = {"reachable": True}
        data["3"] = [1]
        with open(path, "w") as f:
            json.dump(data, f)
        h2 = self.make(tvs=tvs)
        self.assertEqual(h2.tv_state[1], {"reachable": True, "last_adb_ok": NOW, "last_probe": NOW, "detail": "ok"})
        self.assertEqual(h2.tv_state[2], {"reachable": False, "last_adb_ok": None, "skip": "playing"})
        self.assertEqual(h2.tv_state[9], {"reachable": False, "last_adb_ok": None})
        self.assertEqual(sorted(h2.tv_state), [1, 2, 9])
        self.assertTrue(h2.hello())
        tv1, tv2 = self.state.hellos[-1]["tvs"]
        self.assertEqual(tv1, {"device_id": 1, "reachable": True, "last_adb_ok": NOW, "kind": "android",
                               "last_probe": NOW, "detail": "ok"})
        self.assertEqual(tv2, {"device_id": 2, "reachable": False, "last_adb_ok": None, "kind": "android",
                               "skip": "playing"})
        # job results persist too
        os.unlink(path)
        self.clock.t = NOW + 1000
        self.run_job(h2, job_json())
        with open(path) as f:
            self.assertEqual(json.load(f)["1"]["last_adb_ok"], NOW + 1000)

    def test_comeback_wakes_waiting_job(self):
        h = self.make({"connect": ["timeout", "ok"]}, rand=lambda: 0)
        self.ka(h)
        h._ka_due[1] = NOW + 10       # first probe while the job waits (backoff 30 s)
        h._ka_interval = h.keepalive["interval"]
        h._ka_sig = (h.keepalive["interval"], 1)
        fired = []

        def hook(t):
            if t >= NOW + 10 and not fired:
                fired.append(t)
                h.keepalive_tick()
        self.clock.hooks.append(hook)
        self.run_job(h, job_json())
        self.assertEqual(self.states()[-1], "installed")
        self.assertLess(self.clock.t - NOW, 20)   # not the 30 s backoff
        self.assertEqual(self.cmds().count("install"), 1)
        self.assertEqual(self.cmds()[:6], ["connect", "disconnect", "connect", "get-state", "disconnect", "connect"])

    def test_disabled_means_zero_probes(self):
        tvs = {"1": {"host": TV_HOST}}
        for reply in ((204, None, None), (200, {"jobs": []}, '"a"'), (200, {"jobs": [], "config": {}}, '"b"'),
                      (200, {"jobs": [], "config": ka_cfg(enabled=False)}, '"c"'),
                      (200, {"jobs": [], "config": {"keepalive": "on"}}, '"d"')):
            h = self.make(tvs=tvs)
            self.state.jobs_reply = reply
            h.run(max_iterations=60)
            self.assertIsNone(h.keepalive)
            self.assertEqual(self.adb_calls(), [], reply)
        # positive control: enabled config from the server probes
        h = self.make(tvs=tvs)
        self.state.jobs_reply = (200, {"jobs": [], "config": ka_cfg()}, '"e"')
        h.run(max_iterations=3)
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect"])
        self.assertIn("keepalive on: 1 TV(s) every 5 min", self.logbuf.getvalue())
        # hello right after the state change carries the probe result
        self.assertEqual(self.state.hellos[-1]["tvs"][0]["detail"], "ok")

    def test_per_tv_keepalive_false(self):
        tvs = {"1": {"host": TV_HOST, "keepalive": False}, "2": {"host": "192.0.2.11", "keepalive": "no"}}
        h = self.make(tvs=tvs, rand=lambda: 0)
        self.assertFalse(h.tvs[1].keepalive)
        self.assertTrue(h.tvs[2].keepalive)
        self.assertIn("keepalive must be true or false", self.logbuf.getvalue())
        self.ka(h)
        for _ in range(100):
            h.keepalive_tick()
            self.clock.t += 60
        self.assertTrue(self.adb_calls())
        self.assertTrue(all(c["args"][1] == "192.0.2.11:5555" for c in self.adb_calls() if c["args"][0] == "connect"))
        self.assertNotIn(1, h._ka_due)

    def test_parse_keepalive(self):
        p = helper.parse_keepalive
        for bad in (None, [], {}, {"keepalive": None}, {"keepalive": {"enabled": "true"}}, ka_cfg(enabled=False)):
            self.assertIsNone(p(bad))
        self.assertEqual(p(ka_cfg(interval=1))["interval"], 300)
        self.assertEqual(p(ka_cfg(interval=7))["interval"], 900)
        self.assertEqual(p(ka_cfg(interval="x"))["interval"], 900)
        self.assertEqual(p(ka_cfg(interval=True))["interval"], 900)
        self.assertEqual(p(ka_cfg(interval=60))["interval"], 3600)
        self.assertEqual(p({"keepalive": {"enabled": True}}),
                         {"interval": 900, "quiet": None, "offset": 0, "busy": frozenset()})
        self.assertIsNone(p(ka_cfg(quiet={"from": "25:00", "to": "06:00"}))["quiet"])
        self.assertIsNone(p(ka_cfg(quiet="22:00-06:00"))["quiet"])
        self.assertIsNone(p(ka_cfg(quiet={"from": "06:00", "to": "06:00"}))["quiet"])
        self.assertEqual(p(ka_cfg(quiet={"from": "22:30", "to": "6:05"}))["quiet"], (1350, 365))
        self.assertEqual(p(ka_cfg(offset="x"))["offset"], 0)
        self.assertEqual(p(ka_cfg(offset=99999))["offset"], 0)
        self.assertEqual(p(ka_cfg(offset=-300))["offset"], -300)
        self.assertEqual(p(ka_cfg(busy=[1, "2", True, 3.0, 4]))["busy"], frozenset({1, 4}))
        self.assertEqual(p({"keepalive": {"enabled": True}, "busy": "1"})["busy"], frozenset())

    def test_config_from_poll(self):
        h = self.make(dry_run=True)
        self.state.jobs_reply = (200, {"jobs": [], "config": ka_cfg(interval=10, busy=[3])}, '"k1"')
        h.poll()
        self.assertEqual(h.keepalive["interval"], 600)
        self.assertEqual(h.keepalive["busy"], frozenset({3}))
        h.poll()   # 304 keeps the last config
        gets = [r for r in self.state.requests if r[1] == "/api/helper/jobs"]
        self.assertEqual(gets[-1][2].get("If-None-Match"), '"k1"')
        self.assertEqual(h.keepalive["interval"], 600)
        self.state.jobs_reply = (200, {"jobs": []}, '"k2"')
        h.poll()
        self.assertIsNone(h.keepalive)
        self.state.jobs_reply = (200, {"jobs": [], "config": ka_cfg()}, '"k3"')
        h.poll()
        self.assertIsNotNone(h.keepalive)
        self.state.jobs_reply = (204, None, None)
        h.poll()
        self.assertIsNone(h.keepalive)

    def test_hello_optional_keys(self):
        tvs = {"1": {"host": TV_HOST, "mac": TV_MAC, "kind": "fire"}, "2": {"host": "192.0.2.11"},
               "3": {"host": "192.0.2.12"}}
        h = self.make({"connect": ["ok", "refused"]}, tvs=tvs, rand=lambda: 0)
        self.ka(h, busy=[3])
        for _ in range(25):   # each TV due once (0, 100, 200 s)
            h.keepalive_tick()
            self.clock.t += 10
        h.hello()
        tvs_out = {t["device_id"]: t for t in self.state.hellos[-1]["tvs"]}
        self.assertEqual(tvs_out[1]["detail"], "ok")
        self.assertEqual(tvs_out[2]["detail"], "adb refused")
        self.assertEqual(tvs_out[3]["skip"], "playing")
        self.assertNotIn("detail", tvs_out[3])
        self.assertNotIn("last_probe", tvs_out[3])
        for t in tvs_out.values():
            self.assertTrue(set(t) <= HELLO_KEYS)
            self.assertIn(t.get("detail", "ok"), helper.PROBE_DETAILS)
            self.assertIn(t.get("skip", "job"), helper.SKIP_REASONS)
            self.assertTrue(t.get("last_probe") is None or isinstance(t["last_probe"], float))
        raw = json.dumps(self.state.hellos) + self.logbuf.getvalue()
        for bad in (TV_HOST, "192.0.2.11", "192.0.2.12", TV_MAC, "5555"):
            self.assertNotIn(bad, raw)

    def test_dry_run_zero_adb(self):
        h = self.make(dry_run=True, tvs={"1": {"host": TV_HOST}, "2": {"host": "192.0.2.11", "keepalive": False}})
        self.state.jobs_reply = (200, {"jobs": [], "config": ka_cfg(interval=10)}, '"d"')
        h.run(max_iterations=50)
        self.assertEqual(self.adb_calls(), [])
        out = self.logbuf.getvalue()
        self.assertEqual(out.count("dry-run: keepalive on, would check 1 TV(s) every 10 min"), 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "data", "state.json")))

    def test_disable_clears_skip(self):
        h = self.make(rand=lambda: 0)
        self.ka(h, busy=[1])
        h.keepalive_tick()
        self.assertEqual(self.st(h)["skip"], "playing")
        h.keepalive = None
        h.keepalive_tick()
        self.assertIsNone(self.st(h).get("skip"))
        self.assertEqual(h._ka_due, {})
        self.assertIn("keepalive off", self.logbuf.getvalue())


SERIAL = TV_HOST + ":5555"
MPR = "android.intent.action.MY_PACKAGE_REPLACED"
BOOT = "android.intent.action.BOOT_COMPLETED"


HOME_ARGV = ["shell", "input", "keyevent", "KEYCODE_HOME"]
START_ARGV = ["shell", "am", "start", "-W", "-n", "com.brxdy22.zapp/.MainActivity", "-a", "android.intent.action.MAIN",
              "-c", "android.intent.category.LAUNCHER"]


def bc_argv(action):
    return ["shell", "am", "broadcast", "-n", "com.brxdy22.zapp/.UpdatedReceiver", "-a", action]


class TestNudge(Base):
    def bcasts(self):
        return [c for c in self.adb_calls() if c["args"][:3] == ["shell", "am", "broadcast"]]

    def test_ok_after_verify_before_disconnect(self):
        h = self.make(tvs={"1": {"host": TV_HOST, "launch": False}})
        self.run_job(h, job_json())
        self.assertEqual(self.states(), ["queued", "installing", "installed"])
        calls = self.adb_calls()
        args = [c["args"] for c in calls]
        i_pkg = max(i for i, a in enumerate(args) if a[1:3] == ["dumpsys", "package"])
        i_bc = [i for i, a in enumerate(args) if a[:3] == ["shell", "am", "broadcast"]]
        i_dc = args.index(["disconnect", SERIAL])
        self.assertEqual(len(i_bc), 1)
        self.assertTrue(i_pkg < i_bc[0] < i_dc)
        self.assertEqual(calls[i_bc[0]]["serial"], SERIAL)
        self.assertEqual(args[i_bc[0]], bc_argv(MPR))
        self.assertEqual(self.cmds()[-1], "disconnect")
        for a in args:   # never an activity, keys, monkey
            joined = " ".join(a)
            for bad in ("am start", "input", "keyevent", "monkey", "start-activity"):
                self.assertNotIn(bad, joined)
        self.assertIn("nudge ok action=MY_PACKAGE_REPLACED", self.logbuf.getvalue())

    def test_denied_then_boot_completed(self):
        h = self.make({"broadcast": ["denied", "completed"]})
        self.run_job(h, job_json())
        self.assertEqual([c["args"] for c in self.bcasts()], [bc_argv(MPR), bc_argv(BOOT)])
        self.assertIn("nudge ok action=BOOT_COMPLETED", self.logbuf.getvalue())
        self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})

    def test_both_denied_job_still_installed(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make({"broadcast": "denied"}, tvs=tvs)
        self.run_job(h, job_json())
        self.assertEqual(len(self.bcasts()), 2)
        self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})
        self.assertEqual(self.states().count("installed"), 1)
        self.assertIn("nudge denied action=BOOT_COMPLETED", self.logbuf.getvalue())
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])

    def test_failed_output_retries_once(self):
        h = self.make({"broadcast": "error"})
        self.run_job(h, job_json())
        self.assertEqual(len(self.bcasts()), 2)
        self.assertIn("nudge failed action=BOOT_COMPLETED", self.logbuf.getvalue())
        self.assertEqual(self.last()["state"], "installed")

    def test_timeout_respected(self):
        self.patch_budget(1.5)
        h = self.make({"broadcast": "hang", "hang_s": 20})
        t0 = time.monotonic()
        self.run_job(h, job_json())
        took = time.monotonic() - t0
        self.assertLess(took, 8)
        self.assertEqual(len(self.bcasts()), 1)   # whole budget used by the first try
        self.assertIn("nudge timeout action=MY_PACKAGE_REPLACED", self.logbuf.getvalue())
        self.assertEqual(self.last()["state"], "installed")
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_default_budget_is_5s(self):
        self.assertEqual(helper.NUDGE_BUDGET, 5.0)

    def patch_budget(self, v):
        old = helper.NUDGE_BUDGET
        helper.NUDGE_BUDGET = v
        self.addCleanup(setattr, helper, "NUDGE_BUDGET", old)

    def test_raise_still_disconnects(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make(tvs=tvs)
        orig = h.adb.run

        def run(*args, **kw):
            if args[2:5] == ("shell", "am", "broadcast"):
                raise RuntimeError("adb crashed")
            return orig(*args, **kw)
        h.adb.run = run
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])
        self.assertIn("nudge failed (RuntimeError)", self.logbuf.getvalue())

    def test_opt_out(self):
        h = self.make(tvs={"1": {"host": TV_HOST, "nudge": False}})
        self.run_job(h, job_json())
        self.assertEqual(self.bcasts(), [])
        self.assertEqual(self.last()["state"], "installed")
        self.assertNotIn("nudge", self.logbuf.getvalue())

    def test_parse_flag(self):
        tvs, warns = helper.parse_tvs({"1": {"host": TV_HOST}, "2": {"host": TV_HOST, "nudge": False},
                                       "3": {"host": TV_HOST, "nudge": "no"}})
        self.assertEqual((tvs[1].nudge, tvs[2].nudge, tvs[3].nudge), (True, False, True))
        self.assertEqual(len(warns), 1)
        self.assertIn("nudge", warns[0])

    def test_not_after_failed_install(self):
        h = self.make({"install": "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"})
        self.run_job(h, job_json())
        self.assertEqual(self.bcasts(), [])
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_not_after_failed_verify(self):
        h = self.make({"version_name": "1.0"})
        self.run_job(h, job_json())
        self.assertEqual(self.bcasts(), [])
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_never_on_probe(self):
        h = self.make(rand=lambda: 0)
        h.keepalive = helper.parse_keepalive(ka_cfg())
        h.keepalive_tick()
        self.assertEqual(self.bcasts(), [])
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect"])

    def test_dry_run_zero_adb(self):
        h = self.make(dry_run=True)
        self.run_job(h, job_json())
        h.nudge(helper.Job(job_json(jid=9)), h.tvs[1])
        self.assertEqual(self.adb_calls(), [])


class TestLaunch(Base):
    def argv(self):
        return [c["args"] for c in self.adb_calls()]

    def starts(self):
        return [a for a in self.argv() if a[:3] == ["shell", "am", "start"]]

    def keys(self):
        return [a for a in self.argv() if a[:3] == ["shell", "input", "keyevent"]]

    def test_launch_after_verify_and_nudge_then_home(self):
        h = self.make()
        t0 = self.clock.t
        self.run_job(h, job_json())
        self.assertEqual(self.states(), ["queued", "installing", "installed"])
        args = self.argv()
        i_pkg = max(i for i, a in enumerate(args) if a[1:3] == ["dumpsys", "package"])
        i_bc = max(i for i, a in enumerate(args) if a[:3] == ["shell", "am", "broadcast"])
        i_st = args.index(START_ARGV)
        i_home = args.index(HOME_ARGV)
        i_dc = args.index(["disconnect", SERIAL])
        self.assertTrue(i_pkg < i_bc < i_st < i_home < i_dc)
        self.assertEqual(args[i_st - 2], ["shell", "dumpsys", "media_session"])   # idle re-check
        self.assertEqual(args[i_st - 1], ["shell", "dumpsys", "power"])           # screen state
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(len(self.keys()), 1)
        self.assertGreaterEqual(self.clock.t - t0, helper.LAUNCH_SETTLE)
        self.assertEqual(helper.LAUNCH_SETTLE, 6.0)
        self.assertNotIn(["shell", "input", "keyevent", "KEYCODE_WAKEUP"], args)
        self.assertNotIn(["shell", "input", "keyevent", "KEYCODE_SLEEP"], args)
        self.assertEqual(self.adb_calls()[i_st]["serial"], SERIAL)
        self.assertIn("launch ok (waited 1234 ms)", self.logbuf.getvalue())
        self.assertIn("home ok", self.logbuf.getvalue())
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_launch_error_does_not_fail_job_no_home(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make({"start": "missing"}, tvs=tvs)
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})
        self.assertEqual(self.states().count("installed"), 1)
        self.assertEqual(len(self.starts()), 1)
        self.assertEqual(self.keys(), [])
        self.assertIn("launch failed", self.logbuf.getvalue())
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])

    def test_launch_rc_error_and_home_error_still_installed(self):
        h = self.make({"start": "closed"})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertEqual(self.keys(), [])
        h2 = self.make({"key": "closed"})
        self.run_job(h2, job_json(jid=2))
        self.assertEqual(self.last()["state"], "installed")
        self.assertIn("launch failed (error)", self.logbuf.getvalue())
        self.assertIn("home failed", self.logbuf.getvalue())

    def test_launch_raise_still_disconnects(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make(tvs=tvs)
        orig = h.adb.run

        def run(*args, **kw):
            if args[2:5] == ("shell", "am", "start"):
                raise RuntimeError("adb crashed")
            return orig(*args, **kw)
        h.adb.run = run
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])
        self.assertIn("launch failed (RuntimeError)", self.logbuf.getvalue())

    def test_skipped_if_tv_busy_now(self):
        h = self.make({"media": ["idle", "playing"]})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.keys(), [])
        self.assertIn("launch skipped (TV busy)", self.logbuf.getvalue())

    def test_opt_out(self):
        h = self.make(tvs={"1": {"host": TV_HOST, "launch": False}})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertEqual(self.starts(), [])
        self.assertEqual(self.keys(), [])
        self.assertNotIn("launch", self.logbuf.getvalue())
        self.assertEqual(len([a for a in self.argv() if a[1:3] == ["dumpsys", "media_session"]]), 1)

    def test_parse_flag(self):
        tvs, warns = helper.parse_tvs({"1": {"host": TV_HOST}, "2": {"host": TV_HOST, "launch": False},
                                       "3": {"host": TV_HOST, "launch": 0}})
        self.assertEqual((tvs[1].launch, tvs[2].launch, tvs[3].launch), (True, False, True))
        self.assertEqual(len(warns), 1)
        self.assertIn("launch", warns[0])

    def test_not_after_failed_install(self):
        h = self.make({"install": "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "failed")
        self.assertEqual((self.starts(), self.keys()), ([], []))

    def test_not_after_failed_verify(self):
        h = self.make({"version_name": "1.0"})
        self.run_job(h, job_json())
        self.assertEqual((self.starts(), self.keys()), ([], []))

    def test_not_when_busy_at_job_start(self):
        h = self.make({"media": "playing"})
        job = helper.Job(job_json())
        h.jobs[job.id] = job
        self.assertEqual(h.attempt(job, h.tvs[1]), ("busy", "TV busy"))
        self.assertEqual((self.starts(), self.keys()), ([], []))
        self.assertNotIn("install", self.cmds())

    def test_never_on_probe(self):
        h = self.make(rand=lambda: 0)
        h.keepalive = helper.parse_keepalive(ka_cfg())
        h.keepalive_tick()
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect"])
        self.assertEqual((self.starts(), self.keys()), ([], []))

    def test_dry_run_zero_adb(self):
        h = self.make(dry_run=True)
        self.run_job(h, job_json())
        h.launch(helper.Job(job_json(jid=9)), h.tvs[1])
        self.assertEqual(self.adb_calls(), [])


WAKE_ARGV = ["shell", "input", "keyevent", "KEYCODE_WAKEUP"]
SLEEP_ARGV = ["shell", "input", "keyevent", "KEYCODE_SLEEP"]
POWER_ARGV = ["shell", "dumpsys", "power"]


class TestWake(Base):
    def argv(self):
        return [c["args"] for c in self.adb_calls()]

    def keys(self):
        return [a[3] for a in self.argv() if a[:3] == ["shell", "input", "keyevent"]]

    def starts(self):
        return [a for a in self.argv() if a[:3] == ["shell", "am", "start"]]

    def test_asleep_wakes_launches_home_then_sleeps_back(self):
        for state in ("Asleep", "Dozing"):
            with self.subTest(state=state):
                self.setUp()
                h = self.make({"power": [state, "Asleep", "Awake"]})
                self.run_job(h, job_json())
                self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})
                args = self.argv()
                i_media = max(i for i, a in enumerate(args) if a[1:3] == ["dumpsys", "media_session"])
                i_wake, i_st = args.index(WAKE_ARGV), args.index(START_ARGV)
                i_home, i_sleep = args.index(HOME_ARGV), args.index(SLEEP_ARGV)
                i_dc = args.index(["disconnect", SERIAL])
                self.assertTrue(i_media < i_wake < i_st < i_home < i_sleep < i_dc)
                # waited for Awake: power polled until awake, then no more polls
                self.assertEqual(args[i_wake + 1:i_st], [POWER_ARGV, POWER_ARGV])
                self.assertEqual(self.keys(), ["KEYCODE_WAKEUP", "KEYCODE_HOME", "KEYCODE_SLEEP"])
                log = self.logbuf.getvalue()
                for line in ("woke screen", "launch ok (waited 1234 ms)", "home ok", "slept screen"):
                    self.assertIn(line, log)
                self.assertLess(log.index("woke screen"), log.index("launch ok"))
                self.assertLess(log.index("home ok"), log.index("slept screen"))

    def test_wake_wait_is_bounded(self):
        h = self.make({"power": "Asleep"})
        t0 = self.clock.t
        self.run_job(h, job_json())
        polls = [a for a in self.argv() if a == POWER_ARGV]
        self.assertEqual(len(polls), 1 + int(helper.WAKE_WAIT / helper.WAKE_POLL))
        self.assertEqual(len(self.starts()), 1)   # still launches
        self.assertEqual(self.keys(), ["KEYCODE_WAKEUP", "KEYCODE_HOME", "KEYCODE_SLEEP"])
        self.assertLess(self.clock.t - t0, helper.WAKE_WAIT + helper.LAUNCH_SETTLE + 60)

    def test_awake_no_wake_no_sleep(self):
        for state in ("Awake", "Dreaming", "none", "fail"):
            with self.subTest(state=state):
                self.setUp()
                h = self.make({"power": state})
                self.run_job(h, job_json())
                self.assertEqual(self.keys(), ["KEYCODE_HOME"])
                self.assertEqual(len(self.starts()), 1)
                log = self.logbuf.getvalue()
                self.assertNotIn("woke screen", log)
                self.assertNotIn("slept screen", log)

    def test_wake_false_launches_without_power_check(self):
        h = self.make({"power": "Asleep"}, tvs={"1": {"host": TV_HOST, "wake": False}})
        self.run_job(h, job_json())
        self.assertNotIn(POWER_ARGV, self.argv())
        self.assertEqual(self.keys(), ["KEYCODE_HOME"])
        self.assertEqual(len(self.starts()), 1)

    def test_launch_false_disables_all(self):
        h = self.make({"power": "Asleep"}, tvs={"1": {"host": TV_HOST, "launch": False, "wake": True}})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertNotIn(POWER_ARGV, self.argv())
        self.assertEqual((self.keys(), self.starts()), ([], []))

    def test_busy_now_nothing(self):
        h = self.make({"media": ["idle", "playing"], "power": "Asleep"})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertNotIn(POWER_ARGV, self.argv())
        self.assertEqual((self.keys(), self.starts()), ([], []))
        self.assertIn("launch skipped (TV busy)", self.logbuf.getvalue())

    def test_launch_error_after_wake_still_sleeps_back_no_home(self):
        tvs = {"1": {"host": TV_HOST, "kind": "fire"}}
        h = self.make({"power": ["Asleep", "Awake"], "start": "missing"}, tvs=tvs)
        self.run_job(h, job_json())
        self.assertEqual(self.last(), {"state": "installed", "detail": "1.1-dev9"})
        self.assertEqual(self.keys(), ["KEYCODE_WAKEUP", "KEYCODE_SLEEP"])
        self.assertIn("launch failed (error)", self.logbuf.getvalue())
        self.assertEqual(self.cmds()[-2:], ["disconnect", "kill-server"])
        self.assertEqual(self.cmds().count("kill-server"), 1)

    def test_launch_raise_after_wake_still_sleeps_back(self):
        h = self.make({"power": ["Asleep", "Awake"]})
        orig = h.adb.run

        def run(*args, **kw):
            if args[2:5] == ("shell", "am", "start"):
                raise RuntimeError("adb crashed")
            return orig(*args, **kw)
        h.adb.run = run
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertEqual(self.keys(), ["KEYCODE_WAKEUP", "KEYCODE_SLEEP"])
        self.assertIn("launch failed (RuntimeError)", self.logbuf.getvalue())
        self.assertEqual(self.cmds()[-1], "disconnect")

    def test_wake_key_fails_no_sleep(self):
        h = self.make({"power": "Asleep", "key_wakeup": "closed"})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertEqual(self.keys(), ["KEYCODE_WAKEUP", "KEYCODE_HOME"])
        log = self.logbuf.getvalue()
        self.assertIn("wake failed", log)
        self.assertNotIn("slept screen", log)

    def test_sleep_key_fails_logged_job_ok(self):
        h = self.make({"power": ["Asleep", "Awake"], "key_sleep": "closed"})
        self.run_job(h, job_json())
        self.assertEqual(self.last()["state"], "installed")
        self.assertIn("sleep failed", self.logbuf.getvalue())

    def test_settle_override_and_clamp(self):
        tvs, warns = helper.parse_tvs({
            "1": {"host": TV_HOST}, "2": {"host": TV_HOST, "launch_settle_s": 10},
            "3": {"host": TV_HOST, "launch_settle_s": 0.2}, "4": {"host": TV_HOST, "launch_settle_s": 99},
            "5": {"host": TV_HOST, "launch_settle_s": "5"}, "6": {"host": TV_HOST, "launch_settle_s": True},
            "7": {"host": TV_HOST, "launch_settle_s": 2.5}, "8": {"host": TV_HOST, "wake": "no"},
            "9": {"host": TV_HOST, "wake": False}})
        self.assertEqual([tvs[i].launch_settle for i in range(1, 8)], [6.0, 10.0, 1.0, 30.0, 6.0, 6.0, 2.5])
        self.assertEqual([tvs[i].wake for i in (1, 8, 9)], [True, True, False])
        self.assertEqual(len(warns), 5)
        self.assertFalse(any("unknown" in w for w in warns))
        for w in warns:
            self.assertNotIn(TV_HOST, w)

    def test_settle_override_used(self):
        h = self.make(tvs={"1": {"host": TV_HOST, "launch_settle_s": 20}})
        rec = []
        orig = h.adb.run

        def run(*args, **kw):
            if list(args[2:]) == HOME_ARGV:
                rec.append(self.clock.t)
            if args[2:5] == ("shell", "am", "start"):
                rec.append(self.clock.t)
            return orig(*args, **kw)
        h.adb.run = run
        self.run_job(h, job_json())
        self.assertEqual(len(rec), 2)
        self.assertEqual(rec[1] - rec[0], 20.0)

    def test_am_start_w_parse(self):
        p = helper.parse_am_start_w
        ok_out = "Starting: Intent { }\nStatus: ok\nLaunchState: COLD\nTotalTime: 812\nWaitTime: 830\nComplete\n"
        self.assertEqual(p(0, ok_out), (True, 812))
        self.assertEqual(p(0, "Status: ok\nWaitTime: 77\nComplete\n"), (True, 77))
        self.assertEqual(p(0, "Starting: Intent { }\n"), (True, None))
        self.assertEqual(p(0, "Starting: Intent { }\nStatus: timeout\nComplete\n"), (False, "status timeout"))
        self.assertEqual(p(124, "timeout"), (False, "timeout"))
        self.assertEqual(p(0, "Error type 3\nError: Activity class {x} does not exist.\n"), (False, "error"))
        self.assertEqual(p(1, "error: closed\n"), (False, "error"))
        self.assertEqual(p(0, None), (True, None))

    def test_am_start_w_variants_logged(self):
        cases = {"ok_waitonly": "launch ok (waited 77 ms)", "ok_bare": "launch ok (waited ? ms)",
                 "status_timeout": "launch failed (status timeout)", "hang": "launch failed (timeout)"}
        for v, line in cases.items():
            with self.subTest(v=v):
                self.setUp()
                h = self.make({"start": v})
                self.run_job(h, job_json())
                self.assertEqual(self.last()["state"], "installed")
                self.assertIn(line, self.logbuf.getvalue())
                # Home after ok or any timeout (app may be up); none only after an error
                self.assertEqual(self.keys(), ["KEYCODE_HOME"])

    def test_wakefulness_parse(self):
        self.assertEqual(helper.wakefulness("x\n  mWakefulness=Asleep\n  mWakefulnessChanging=false"), "asleep")
        self.assertEqual(helper.wakefulness("mWakefulness=Dozing"), "dozing")
        self.assertIsNone(helper.wakefulness("nothing"))
        self.assertIsNone(helper.wakefulness(None))

    def test_dry_run_and_keepalive_never_wake(self):
        h = self.make({"power": "Asleep"}, dry_run=True)
        self.run_job(h, job_json())
        h.launch(helper.Job(job_json(jid=9)), h.tvs[1])
        self.assertEqual(self.adb_calls(), [])
        h2 = self.make({"power": "Asleep"}, rand=lambda: 0)
        h2.keepalive = helper.parse_keepalive(ka_cfg())
        h2.keepalive_tick()
        self.assertEqual(self.cmds(), ["connect", "get-state", "disconnect"])
        self.assertNotIn(POWER_ARGV, self.argv())


if __name__ == "__main__":
    unittest.main()
