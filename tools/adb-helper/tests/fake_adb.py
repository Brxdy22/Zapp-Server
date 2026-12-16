#!/usr/bin/env python3
"""Fake adb for tests. Driven by a JSON scenario file (env FAKE_ADB_SCENARIO).

Every call is appended as one JSON line to FAKE_ADB_LOG. Sequences in the scenario
advance one step per call (last value repeats); counters live in FAKE_ADB_STATE.
Never talks to any device or network.
"""
import json
import os
import sys


def main():
    sc_path = os.environ["FAKE_ADB_SCENARIO"]
    with open(sc_path) as f:
        sc = json.load(f)
    state_path = os.environ["FAKE_ADB_STATE"]
    try:
        with open(state_path) as f:
            counts = json.load(f)
    except (OSError, ValueError):
        counts = {}

    def nxt(key, default):
        seq = sc.get(key, default)
        if not isinstance(seq, list):
            return seq
        i = counts.get(key, 0)
        counts[key] = i + 1
        return seq[min(i, len(seq) - 1)]

    args = sys.argv[1:]
    serial = None
    if args[:1] == ["-s"]:
        serial, args = args[1], args[2:]
    entry = {"serial": serial, "args": args}
    cmd = args[0] if args else ""
    rc = 0
    out, err = "", ""
    if cmd == "version":
        out = "Android Debug Bridge version 1.0.41 (fake)\n"
    elif cmd == "connect":
        v = nxt("connect", "ok")
        target = args[1]
        if v == "ok":
            out = "connected to %s\n" % target
        elif v == "refused":
            out = "failed to connect to '%s': Connection refused\n" % target
        elif v == "auth":
            out = "failed to authenticate to %s\n" % target
        elif v == "already":
            out = "already connected to %s\n" % target
        elif v == "hang":  # log first: the helper kills us on its timeout
            import time
            with open(state_path, "w") as f:
                json.dump(counts, f)
            with open(os.environ["FAKE_ADB_LOG"], "a") as f:
                f.write(json.dumps(entry) + "\n")
            time.sleep(float(sc.get("hang_s", 5)))
            sys.exit(1)
        elif v == "noroute":
            out = "failed to connect to '%s': No route to host\n" % target
        else:
            out = "failed to connect to '%s': Connection timed out\n" % target
    elif cmd == "get-state":
        v = nxt("get_state", "device")
        if v == "device":
            out = "device\n"
        elif v == "unauthorized":
            err, rc = "error: device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set\n", 1
        else:
            err, rc = "error: device offline\n", 1
    elif cmd == "shell" and args[1:3] == ["dumpsys", "media_session"]:
        v = nxt("media", "idle")
        if v == "playing":
            out = "  Sessions Stack:\n    state=PlaybackState {state=3, position=1000, speed=1.0}\n"
        elif v == "playing_word":
            out = "    state=PLAYING\n"
        elif v == "fail":
            err, rc = "cmd failed\n", 1
        else:
            out = "  Sessions Stack:\n    state=PlaybackState {state=2, position=0, speed=0.0}\n"
    elif cmd == "shell" and args[1:3] == ["dumpsys", "package"]:
        out = "Packages:\n    versionCode=110 minSdk=21\n    versionName=%s\n" % sc.get("version_name", "1.1-dev9")
    elif cmd == "shell" and args[1:3] == ["am", "broadcast"]:
        v = nxt("broadcast", "completed")
        if v == "completed":
            out = "Broadcasting: Intent { flg=0x400000 }\nBroadcast completed: result=0\n"
        elif v == "denied":
            out = "Broadcasting: Intent { flg=0x400000 }\n"
            err, rc = ("Security exception: Permission Denial: not allowed to send broadcast "
                       "%s from pid=1, uid=2000\n" % args[-1]), 255
        elif v == "hang":  # log first: the helper kills us on its timeout
            import time
            with open(state_path, "w") as f:
                json.dump(counts, f)
            with open(os.environ["FAKE_ADB_LOG"], "a") as f:
                f.write(json.dumps(entry) + "\n")
            time.sleep(float(sc.get("hang_s", 5)))
            sys.exit(1)
        else:
            err, rc = "error: closed\n", 1
    elif cmd == "shell" and args[1:3] == ["am", "start"]:
        v = nxt("start", "ok")
        comp = args[args.index("-n") + 1] if "-n" in args else "?"
        if v == "ok":
            out = ("Starting: Intent { act=android.intent.action.MAIN cmp=%s }\nStatus: ok\nLaunchState: COLD\n"
                   "Activity: %s\nTotalTime: 1234\nWaitTime: 1240\nComplete\n" % (comp, comp))
        elif v == "ok_waitonly":
            out = "Starting: Intent { cmp=%s }\nStatus: ok\nWaitTime: 77\nComplete\n" % comp
        elif v == "ok_bare":
            out = "Starting: Intent { cmp=%s }\n" % comp
        elif v == "status_timeout":
            out = "Starting: Intent { cmp=%s }\nStatus: timeout\nComplete\n" % comp
        elif v == "hang":
            out, rc = "timeout", 124  # never really: the helper's run() maps its own timeout like this
        elif v == "missing":
            out = "Starting: Intent { cmp=%s }\n" % comp
            err = "Error type 3\nError: Activity class {%s} does not exist.\n" % comp
        else:
            err, rc = "error: closed\n", 1
    elif cmd == "shell" and args[1:3] == ["dumpsys", "power"]:
        v = nxt("power", "Awake")
        if v == "fail":
            err, rc = "cmd failed\n", 1
        elif v == "none":
            out = "POWER MANAGER (dumpsys power)\n"
        else:
            out = "POWER MANAGER (dumpsys power)\n  mWakefulness=%s\n  mWakefulnessChanging=false\n" % v
    elif cmd == "shell" and args[1:3] == ["input", "keyevent"]:
        v = nxt("key_" + args[3].replace("KEYCODE_", "").lower(), nxt("key", "ok"))
        if v != "ok":
            err, rc = "error: closed\n", 1
    elif cmd == "shell":
        out = ""
    elif cmd == "install":
        path = args[-1]
        entry["apk_exists"] = os.path.exists(path)
        entry["apk_size"] = os.path.getsize(path) if os.path.exists(path) else None
        v = nxt("install", "Success")
        out = "Performing Streamed Install\n%s\n" % v
        rc = 0 if v == "Success" else 1
    elif cmd in ("disconnect", "kill-server"):
        out = "disconnected\n" if cmd == "disconnect" else ""
    else:
        err, rc = "unknown command\n", 1
    with open(state_path, "w") as f:
        json.dump(counts, f)
    with open(os.environ["FAKE_ADB_LOG"], "a") as f:
        f.write(json.dumps(entry) + "\n")
    sys.stdout.write(out)
    sys.stderr.write(err)
    sys.exit(rc)


if __name__ == "__main__":
    main()
