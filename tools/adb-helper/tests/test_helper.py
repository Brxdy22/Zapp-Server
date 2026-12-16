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
NOW = 1_800_000_000.0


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

    def make(self, scenario=None, tvs=None, dry_run=False, clock=None):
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
                          log=helper.Logger(self.logbuf), dry_run=dry_run)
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
        # never key events / wake
        for c in calls:
            self.assertNotIn("input", c["args"])
            self.assertNotIn("keyevent", " ".join(c["args"]))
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
                self.assertEqual(set(tv), {"device_id", "reachable", "last_adb_ok", "kind"})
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


if __name__ == "__main__":
    unittest.main()
