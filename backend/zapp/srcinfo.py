"""Which Dispatcharr source a live channel is on: {"n": 2, "m": 3} = its 2nd stream of 3 (dev65).

For the player's "Still trying" note (shown only after a slow cold start, then asked every few seconds while
it shows). n = place of the stream Dispatcharr plays now (/proxy/ts/status: stream_id) in the channel's
ordered stream list (/api/channels/channels/<id>/: streams); null when the channel is not running yet or the
stream is not in the list. Both answers are memoised briefly so several tiles / tabs share one call, and any
Dispatcharr error (403 for a non-admin account included) is just {} (the note shows no source line).
"""
import asyncio
import logging
import time

log = logging.getLogger("zapp.srcinfo")

STATUS_TTL = 3.0  # s: one /proxy/ts/status for every asker in this window
STREAMS_TTL = 60.0  # s: a channel's stream list
TIMEOUT = 5


def _ids(x) -> list:
    """Stream ids from a channel's "streams" (ints or {"id": ...} objects), order kept."""
    out = []
    for s in x if isinstance(x, list) else []:
        v = s.get("id") if isinstance(s, dict) else s
        if isinstance(v, int) and not isinstance(v, bool):
            out.append(v)
    return out


def place(streams: list, status: dict | None, uuid: str) -> dict:
    """{"n", "m"} from the stream ids and the proxy status answer (pure, tested)."""
    m = len(streams)
    if not m:
        return {}
    n = None
    for ch in (status or {}).get("channels") or []:
        if isinstance(ch, dict) and str(ch.get("channel_id")) == uuid:
            sid = ch.get("stream_id")
            try:
                n = streams.index(int(sid)) + 1
            except (TypeError, ValueError):
                n = None
            break
    return {"n": n, "m": m}


class SrcInfo:
    def __init__(self, dc):
        self.dc = dc
        self.status = (0.0, None)  # (fetched, answer)
        self.streams: dict[int, tuple[float, list]] = {}
        self.lock = asyncio.Lock()

    async def _status(self):
        async with self.lock:  # one fetch at a time; the rest read the fresh memo
            t, v = self.status
            if time.monotonic() - t < STATUS_TTL:
                return v
            r = await self.dc.get("/proxy/ts/status", timeout=TIMEOUT)
            v = r.json() if r.status_code == 200 else None
            self.status = (time.monotonic(), v)
            return v

    async def _streams(self, cid):
        hit = self.streams.get(cid)
        if hit and time.monotonic() - hit[0] < STREAMS_TTL:
            return hit[1]
        r = await self.dc.get(f"/api/channels/channels/{cid}/", timeout=TIMEOUT)
        ids = _ids(r.json().get("streams")) if r.status_code == 200 else []
        if len(self.streams) > 500:
            self.streams.clear()
        self.streams[cid] = (time.monotonic(), ids)
        return ids

    async def get(self, cid: int, uuid: str) -> dict:
        try:
            streams, status = await asyncio.gather(self._streams(cid), self._status())
            return place(streams, status, uuid)
        except Exception as e:  # never str(e)
            log.debug("source info %s: %s", cid, type(e).__name__)
            return {}
