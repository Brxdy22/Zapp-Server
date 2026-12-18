"""1.2.1-dev1: TV first-frame metric (Phase 3+4 item 4). The TV app's page posts one small report per open
(frontend ffmetric.js): POST /api/device/metric {eng, kind, ff, cls, zap?}, device token only (a web login,
admin or not, gets 401: only a paired TV measures). Body <= MAX_BODY bytes, every field checked (400 on bad).
Memory only: a ring of the last RING reports per device, dropped on revoke and on restart (no DB, no disk).
GET /api/devices adds `ff` per TV: [{kind, eng, n, p50, p90}] (ms, nearest rank), the Devices page shows one line.

Fields: eng native | web (which player drew the first frame), kind live | vod, ff = ms from open to first frame
(0..FF_MAX), cls = the app's buffer class hi | lo | '' (web: ''), zap (native, APK 1.5 stats.zap, optional) =
{keep: bool, pl, seg, vinit, ready: ms or -1}. Unknown keys = 400 (web and server ship together).
"""
import json
import time
from collections import deque

from starlette.responses import JSONResponse, Response

from .reqbody import capped

MAX_BODY = 512
RING = 100
FF_MAX = 120_000  # ms: a first frame later than 2 min is no zap number
GAP = 1.0  # s: at most one stored report per device per second (the page throttles to 1 per 2 s)
ENGS = ("native", "web")
KINDS = ("live", "vod")
CLS = ("hi", "lo", "")
ZAP_MS = ("pl", "seg", "vinit", "ready")
_NS = {"cache-control": "no-store"}


def _ms(v, lo=0):
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= FF_MAX


def clean(d):
    """A posted body (parsed JSON) -> the stored report dict, or None when anything is off."""
    if not isinstance(d, dict) or not set(d) <= {"eng", "kind", "ff", "cls", "zap"}:
        return None
    eng, kind, ff, cls = d.get("eng"), d.get("kind"), d.get("ff"), d.get("cls", "")
    if eng not in ENGS or kind not in KINDS or not _ms(ff) or cls not in CLS:
        return None
    out = {"eng": eng, "kind": kind, "ff": ff, "cls": cls}
    z = d.get("zap")
    if z is not None:
        if not isinstance(z, dict) or not set(z) <= {"keep", *ZAP_MS} or not isinstance(z.get("keep", False), bool):
            return None
        if not all(_ms(z[k], -1) for k in ZAP_MS if k in z):
            return None
        out["zap"] = {k: z[k] for k in ("keep", *ZAP_MS) if k in z}
    return out


def pct(vals, p):
    """Nearest-rank percentile of a sorted list (p 0..100); None when empty."""
    if not vals:
        return None
    k = max(1, -(-len(vals) * p // 100))  # ceil(n * p / 100), at least rank 1
    return vals[min(len(vals), k) - 1]


class Metrics:
    """In-memory rings, one per device id. Cheap: add is one deque append, summary sorts <= RING numbers."""

    def __init__(self):
        self.rings = {}  # did -> deque of reports
        self.last = {}  # did -> time of the last stored report

    def add(self, did, m, now) -> bool:
        if now - self.last.get(did, -1e9) < GAP:
            return False
        self.last[did] = now
        r = self.rings.get(did)
        if r is None:
            r = self.rings[did] = deque(maxlen=RING)
        r.append(m)
        return True

    def drop(self, did):
        self.rings.pop(did, None)
        self.last.pop(did, None)

    def summary(self, did):
        """[{kind, eng, n, p50, p90}] for this device (kind, then eng order), [] when nothing came in."""
        r = self.rings.get(did)
        if not r:
            return []
        g = {}
        for m in r:
            g.setdefault((m["kind"], m["eng"]), []).append(m["ff"])
        out = []
        for kind in KINDS:
            for eng in ENGS:
                v = g.get((kind, eng))
                if v:
                    v.sort()
                    out.append({"kind": kind, "eng": eng, "n": len(v), "p50": pct(v, 50), "p90": pct(v, 90)})
        return out


async def device_metric(request):
    """POST, device token only -> 204 (stored, or dropped by the 1 s gap); 401 without a device token; 400 bad body."""
    did = request.scope.get("state", {}).get("device")
    d = request.app.state.devices
    if did is None or did not in d.meta:
        return JSONResponse({"error": "device token needed"}, status_code=401, headers=_NS)
    if not request.headers.get("content-type", "").startswith("application/json"):
        return JSONResponse({"error": "JSON body needed"}, status_code=400, headers=_NS)  # no form CSRF
    raw = await capped(request, MAX_BODY)
    if raw is None:
        return JSONResponse({"error": "body too large"}, status_code=400, headers=_NS)
    try:
        m = clean(json.loads(raw or b"null"))
    except (ValueError, UnicodeDecodeError):
        m = None
    if m is None:
        return JSONResponse({"error": "bad metric"}, status_code=400, headers=_NS)
    d.metric.add(did, m, time.time())
    return Response(status_code=204, headers=_NS)


ROUTES = (("/api/device/metric", device_metric, ["POST"]),)
