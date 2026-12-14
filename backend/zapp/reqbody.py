"""Request bodies read with a size cap checked before buffering: Content-Length first, then the stream is cut
as soon as it passes the limit (a huge body never sits in memory, logged in or not)."""


async def capped(request, limit):
    """The body bytes, or None when it is over limit bytes."""
    hd = getattr(request, "headers", None)
    cl = hd.get("content-length") if hd is not None else None
    if not hasattr(request, "stream"):  # a bare test request: body() only
        raw = await request.body()
        return raw if len(raw) <= limit else None
    if cl is not None:
        try:
            if int(cl) > limit:
                return None
        except ValueError:
            return None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)
