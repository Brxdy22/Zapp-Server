"""JSON response bodies encoded and gzipped once, served with an ETag."""
import gzip
import hashlib
import json

from starlette.responses import Response


class Body:
    __slots__ = ("raw", "gz", "etag", "pids")

    def __init__(self, obj):
        self.pids = ()  # optional: poster ids of the page, for server-side prefetch
        # Same encoding as Starlette's JSONResponse
        self.raw = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        self.gz = gzip.compress(self.raw, 6) if len(self.raw) >= 1024 else None
        self.etag = 'W/"' + hashlib.blake2b(self.raw, digest_size=12).hexdigest() + '"'

    def response(self, request, cc: str = "no-cache") -> Response:
        h = {"ETag": self.etag, "Cache-Control": cc, "Vary": "Accept-Encoding"}
        if self.etag in request.headers.get("if-none-match", ""):
            return Response(status_code=304, headers=h)
        if self.gz is not None and "gzip" in request.headers.get("accept-encoding", ""):
            h["Content-Encoding"] = "gzip"
            return Response(self.gz, media_type="application/json", headers=h)
        return Response(self.raw, media_type="application/json", headers=h)
