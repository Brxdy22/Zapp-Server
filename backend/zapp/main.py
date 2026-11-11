"""zapp ASGI app: API + built frontend with SPA fallback."""
import contextlib
import logging
import mimetypes

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Route

from . import config, db
from .body import Body
from .channels import Channels
from .dispatcharr import Dispatcharr
from .guide import Guide
from .live import Live
from .logos import Logos

cfg = config.load()


async def health(request):
    return JSONResponse({"ok": True, "name": "zapp"})


_channels_body = (None, None)  # (data, Body): encoded + gzipped once per refresh


async def channels(request):
    global _channels_body
    try:
        data = await request.app.state.channels.get()
        if _channels_body[0] is not data:
            _channels_body = (data, Body(data))
        return _channels_body[1].response(request)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)


async def guide(request):
    try:
        hours = min(24, max(1, int(request.query_params.get("hours", 12))))
    except ValueError:
        hours = 12
    try:
        return (await request.app.state.guide.body(hours)).response(request)
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)


async def favourites(request):
    rows = request.app.state.db.execute("SELECT channel_id FROM favourites ORDER BY rowid").fetchall()
    return JSONResponse([r[0] for r in rows])


async def favourite(request):
    conn = request.app.state.db
    cid = request.path_params["cid"]
    if request.method == "PUT":
        conn.execute("INSERT OR IGNORE INTO favourites (channel_id) VALUES (?)", (cid,))
    else:
        conn.execute("DELETE FROM favourites WHERE channel_id=?", (cid,))
    conn.commit()
    return Response(status_code=204)


async def _channel(request):
    ch = await request.app.state.channels.find(request.path_params["cid"])
    if not ch:
        raise HTTPException(404)
    return ch


def _vid(request):
    v = request.query_params.get("v", "")
    return v[:64] if v.isalnum() else None


async def live_playlist(request):
    ch = await _channel(request)
    body, why = await request.app.state.live.playlist(ch["uuid"], _vid(request), ch["name"])
    if body is None:
        return JSONResponse(why, status_code=502, headers={"Cache-Control": "no-store"})
    return Response(
        body, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-cache"}
    )


async def live_release(request):
    """Client stopped watching (zap, close, page hide). POST for sendBeacon."""
    vid = _vid(request)
    if vid:
        request.app.state.live.release((await _channel(request))["uuid"], vid)
    return Response(status_code=204)


async def live_segment(request):
    f = request.app.state.live.segment((await _channel(request))["uuid"], request.path_params["seq"])
    if f is None:
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp2t", headers={"Cache-Control": "public, max-age=60"})


LOGO_CC = "public, max-age=86400, stale-while-revalidate=604800"


async def logo(request):
    hit = await request.app.state.logos.get(request.path_params["lid"])
    if hit is None:
        return Response(status_code=204)
    return Response(hit[0], media_type=hit[1], headers={"Cache-Control": LOGO_CC})


def _static(request, target, cc):
    # Build step leaves target.gz next to big text files: send that as-is
    gz = target.with_name(target.name + ".gz")
    if "gzip" in request.headers.get("accept-encoding", "") and gz.is_file():
        mt = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        return FileResponse(
            gz, media_type=mt,
            headers={"Cache-Control": cc, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )
    return FileResponse(target, headers={"Cache-Control": cc})


async def spa(request):
    path = request.path_params.get("path", "")
    if path.startswith("api/"):
        raise HTTPException(404)
    root = cfg.dist_dir.resolve()
    target = (root / path).resolve()
    if path and target.is_file() and target.is_relative_to(root):
        # Vite puts content-hashed files in assets/: safe to cache forever
        cc = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        return _static(request, target, cc)
    index = root / "index.html"
    if index.is_file():
        return _static(request, index, "no-cache")
    return JSONResponse({"error": "frontend not built"}, status_code=503)


@contextlib.asynccontextmanager
async def lifespan(app):
    app.state.db = db.connect(cfg.data_dir)
    app.state.dc = Dispatcharr(cfg.dispatcharr_url, cfg.dispatcharr_user, cfg.dispatcharr_pass)
    app.state.channels = Channels(app.state.dc, app.state.db)
    app.state.guide = Guide(app.state.dc, app.state.channels, app.state.db)
    app.state.live = Live(app.state.dc, cfg.live_tmp)
    app.state.logos = Logos(app.state.dc, cfg.data_dir)
    try:
        yield
    finally:
        await app.state.guide.close()
        await app.state.live.close()
        await app.state.dc.close()
        app.state.db.close()


app = Starlette(
    routes=[
        Route("/api/health", health),
        Route("/api/channels", channels),
        Route("/api/guide", guide),
        Route("/api/favourites", favourites),
        Route("/api/favourites/{cid:int}", favourite, methods=["PUT", "DELETE"]),
        Route("/api/live/{cid:int}/index.m3u8", live_playlist),
        Route("/api/live/{cid:int}/{seq:int}.ts", live_segment),
        Route("/api/live/{cid:int}/release", live_release, methods=["POST"]),
        Route("/api/live/{cid:int}", live_release, methods=["DELETE"]),
        Route("/api/logo/{lid:int}", logo),
        Route("/{path:path}", spa),
    ],
    lifespan=lifespan,
)


# Gzip JSON and frontend assets, never video segments or logos.
_inner = app
_gzip = GZipMiddleware(_inner, minimum_size=1024)


async def app(scope, receive, send):  # noqa: F811
    path = scope.get("path", "") if scope["type"] == "http" else ""
    if path.startswith(("/api/live/", "/api/logo/")):
        return await _inner(scope, receive, send)
    return await _gzip(scope, receive, send)


class _NoLiveAccess(logging.Filter):
    """Drop access-log lines for playlist/segment polling (several per second)."""

    def filter(self, record):
        args = record.args
        return not (isinstance(args, tuple) and len(args) > 2 and str(args[2]).startswith("/api/live/"))


def run():
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").addFilter(_NoLiveAccess())
    uvicorn.run(app, host="0.0.0.0", port=cfg.port, proxy_headers=True)


if __name__ == "__main__":
    run()
