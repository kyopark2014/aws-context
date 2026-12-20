"""FastAPI entry for AWS Context test UI."""

from __future__ import annotations

import logging
import os
import sys

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from application.api.routes_chat import router as chat_router
from application.api.routes_context import router as context_router

logging.basicConfig(
    level=logging.INFO,
    format="%(filename)s:%(lineno)d | %(message)s",
    handlers=[logging.StreamHandler(sys.stderr)],
)
logger = logging.getLogger("server")

_APPLICATION_DIR = os.path.dirname(os.path.abspath(__file__))
_WEB_DIST = os.path.join(_APPLICATION_DIR, "web", "dist")

app = FastAPI(title="AWS Context Test UI", version="1.0.0")
app.include_router(context_router)
app.include_router(chat_router)


if os.path.isdir(_WEB_DIST):
    assets_dir = os.path.join(_WEB_DIST, "assets")
    if os.path.isdir(assets_dir):
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    def spa_fallback(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        if full_path:
            web_root = os.path.realpath(_WEB_DIST)
            # os.path.join discards the prefix for absolute paths, and realpath
            # collapses ".." / follows symlinks, so containment is checked on
            # the resolved path.
            file_path = os.path.realpath(os.path.join(web_root, full_path))
            if file_path.startswith(web_root + os.sep) and os.path.isfile(file_path):
                return FileResponse(file_path)
        index_path = os.path.join(_WEB_DIST, "index.html")
        if os.path.isfile(index_path):
            return FileResponse(index_path)
        return HTMLResponse(
            "<h1>Frontend not built</h1>"
            "<p>Run <code>cd application/web && npm install && npm run build</code></p>",
            status_code=503,
        )
else:

    @app.get("/")
    def frontend_missing() -> HTMLResponse:
        return HTMLResponse(
            "<!doctype html><html lang='ko'><head><meta charset='UTF-8' />"
            "<title>AWS Context</title></head><body>"
            "<h1>Frontend not built</h1>"
            "<p>Run <code>cd application/web && npm install && npm run build</code>, "
            "then restart the server.</p>"
            "</body></html>",
            status_code=503,
        )
