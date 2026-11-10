"""zapp ASGI app: API + built frontend with SPA fallback."""
import contextlib

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from . import config, db

cfg = config.load()


async def health(request):
    return JSONResponse({"ok": True, "name": "zapp"})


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
    try:
        yield
    finally:
        app.state.db.close()


app = Starlette(
    routes=[
        Route("/api/health", health),
        Route("/{path:path}", spa),
    ],
    lifespan=lifespan,
)


def run():
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=cfg.port, proxy_headers=True)


if __name__ == "__main__":
    run()
