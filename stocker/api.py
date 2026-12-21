"""The local website: JSON for the screens, and the built screens themselves."""
from __future__ import annotations

import asyncio
import contextlib
import mimetypes
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from stocker.service import Service

ROOT = Path(__file__).resolve().parent.parent
LOCAL = {"127.0.0.1", "localhost"}
mimetypes.add_type("text/javascript", ".js")  # some Windows computers report the wrong type


def is_local(host: str, origin: str | None) -> bool:
    """Stops other websites from reaching the app through the browser."""
    return host.rsplit(":", 1)[0] in LOCAL and (not origin or origin == f"http://{host}")


def create_app(service: Service | None = None, background: bool = True) -> FastAPI:
    svc = service or Service(ROOT / "data" / "stocker.db")

    @contextlib.asynccontextmanager
    async def life(app):
        if background:
            await asyncio.to_thread(svc.start)
        yield
        await asyncio.to_thread(svc.close)

    app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not is_local(request.headers.get("host", ""), request.headers.get("origin")):
            return JSONResponse({"detail": "This app only answers this computer"}, 403)
        r = await call_next(request)
        r.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path == "/" or request.url.path.startswith("/api"):
            r.headers["Cache-Control"] = "no-store"
        return r

    def with_conn(f):
        conn = svc.connect()
        try:
            return f(conn)
        finally:
            conn.close()

    def ready():
        if not svc.front:
            raise HTTPException(503, "The app is still starting")

    def known(ticker: str | None):
        if ticker is not None and ticker not in svc.shares:
            raise HTTPException(404, "This share is not followed")

    @app.get("/api/overview")
    def overview():
        ready()
        return svc.front

    @app.get("/api/news")
    def news(category: str | None = None, ticker: str | None = None):
        ready()
        known(ticker)

        def in_category(s):
            return category in s["categories"] or any(svc.shares[t]["category"] == category for t in s["tickers"] if t in svc.shares)

        return {"stories": [s for s in svc.news if (not ticker or ticker in s["tickers"]) and (not category or in_category(s))][:200]}

    @app.get("/api/share/{ticker}")
    def share(ticker: str):
        known(ticker)
        ready()
        return svc.pages[ticker]

    @app.get("/api/log")
    def forecast_log(ticker: str | None = None):
        known(ticker)
        return with_conn(lambda c: svc.log_page(c, ticker))

    @app.get("/api/sources")
    def sources():
        return with_conn(svc.sources_page)

    @app.post("/api/refresh")
    def refresh_now():
        with_conn(svc.rebuild)
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        if not is_local(sock.headers.get("host", ""), sock.headers.get("origin")):
            await sock.close(1008)
            return
        await sock.accept()
        seen = svc.version
        try:
            while not svc.stop.is_set():
                await asyncio.sleep(1)
                if svc.version != seen:
                    seen = svc.version
                    await sock.send_json({"type": "updated"})
        except (WebSocketDisconnect, RuntimeError):
            pass

    dist = ROOT / "web" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
