"""zapp ASGI app: API + built frontend with SPA fallback."""
import contextlib

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.middleware.gzip import GZipMiddleware
from starlette.routing import Route

from . import config, db
from .channels import Channels
from .dispatcharr import Dispatcharr
from .guide import Guide
from .live import Live

cfg = config.load()


async def health(request):
    return JSONResponse({"ok": True, "name": "zapp"})


async def channels(request):
    try:
        return JSONResponse(await request.app.state.channels.get())
    except Exception:
        return JSONResponse({"error": "dispatcharr unavailable"}, status_code=502)


async def guide(request):
    try:
        hours = min(24, max(1, int(request.query_params.get("hours", 12))))
    except ValueError:
        hours = 12
    try:
        return JSONResponse(await request.app.state.guide.get(hours))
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


async def _uuid(request):
    ch = await request.app.state.channels.find(request.path_params["cid"])
    if not ch:
        raise HTTPException(404)
    return ch["uuid"]


async def live_playlist(request):
    body = await request.app.state.live.playlist(await _uuid(request))
    if body is None:
        return Response(status_code=502)
    return Response(
        body, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-cache"}
    )


async def live_segment(request):
    f = request.app.state.live.segment(await _uuid(request), request.path_params["seq"])
    if f is None:
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp2t")


missing_logos = set()


async def logo(request):
    lid = request.path_params["lid"]
    if lid in missing_logos:
        return Response(status_code=204)
    r = await request.app.state.dc.get(f"/api/channels/logos/{request.path_params['lid']}/cache/")
    if r.status_code != 200:
        missing_logos.add(lid)
        return Response(status_code=204)
    return Response(
        r.content, media_type=r.headers.get("content-type", "image/png"),
        headers={"Cache-Control": "public, max-age=86400"},
    )


async def spa(request):
    path = request.path_params.get("path", "")
    if path.startswith("api/"):
        raise HTTPException(404)
    root = cfg.dist_dir.resolve()
    target = (root / path).resolve()
    if path and target.is_file() and target.is_relative_to(root):
        return FileResponse(target)
    index = root / "index.html"
    if index.is_file():
        return FileResponse(index)
    return JSONResponse({"error": "frontend not built"}, status_code=503)


@contextlib.asynccontextmanager
async def lifespan(app):
    app.state.db = db.connect(cfg.data_dir)
    app.state.dc = Dispatcharr(cfg.dispatcharr_url, cfg.dispatcharr_user, cfg.dispatcharr_pass)
    app.state.channels = Channels(app.state.dc, app.state.db)
    app.state.guide = Guide(app.state.dc, app.state.channels, app.state.db)
    app.state.live = Live(app.state.dc, cfg.data_dir)
    try:
        yield
    finally:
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


def run():
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=cfg.port, proxy_headers=True)


if __name__ == "__main__":
    run()
