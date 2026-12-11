"""JSON response bodies encoded and gzipped once, served with an ETag."""
import gzip
import hashlib
import json
import threading
from collections import OrderedDict

from starlette.responses import Response


class Body:
    __slots__ = ("raw", "gz", "etag", "pids", "pending")

    def __init__(self, obj):
        self.pids = ()  # optional: poster ids of the page, for server-side prefetch
        self.pending = False  # dev135: title page body still filling (TMDB / episode list): never browser-cached
        # Same encoding as Starlette's JSONResponse
        self.raw = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        self.gz = gzip.compress(self.raw, 6) if len(self.raw) >= 1024 else None
        self.etag = 'W/"' + hashlib.blake2b(self.raw, digest_size=12).hexdigest() + '"'

    def response(self, request, cc: str = "no-cache", extra: dict | None = None, tag: str = "") -> Response:
        """extra: more headers (304 too); tag: folded into the ETag (dev97 guide DVR markers beside the body)."""
        et = self.etag if not tag else f'{self.etag[:-1]}-{tag}"'
        h = {"ETag": et, "Cache-Control": cc, "Vary": "Accept-Encoding"}
        if extra:
            h.update(extra)
        if et in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers=h)
        if self.gz is not None and "gzip" in request.headers.get("accept-encoding", ""):
            h["Content-Encoding"] = "gzip"
            return Response(self.gz, media_type="application/json", headers=h)
        return Response(self.raw, media_type="application/json", headers=h)


class Lru(OrderedDict):
    """Small LRU memo (dict API): get() refreshes, put() evicts the oldest past `cap` instead of
    dropping everything. Locked: filled from worker threads (catalog read pool) and the event loop."""

    def __init__(self, cap: int):
        super().__init__()
        self.cap = cap
        self.lock = threading.RLock()  # re-entrant: callers may hold it around several ops

    def get(self, k, default=None):
        with self.lock:
            v = super().get(k, default)
            if v is not default:
                self.move_to_end(k)
            return v

    def put(self, k, v):
        with self.lock:
            self[k] = v
            self.move_to_end(k)
            while len(self) > self.cap:
                self.popitem(last=False)
        return v

    def clear(self):
        with self.lock:
            super().clear()
