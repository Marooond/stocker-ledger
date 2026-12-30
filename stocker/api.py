"""The local website: JSON for the screens, and the built screens themselves."""
from __future__ import annotations

import asyncio
import contextlib
import mimetypes
from pathlib import Path

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from stocker import results
from stocker.claude.desk import MODELS
from stocker.lab import brief
from stocker.lab.plugins import POINTS
from stocker.portfolio import Refused
from stocker.service import HORIZONS, Service, public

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

        found = [s for s in svc.news if (not ticker or ticker in s["tickers"]) and (not category or in_category(s))]
        kept = {s["id"] for minor in (False, True) for s in [x for x in found if x["minor"] == minor][:200]}  # so gossip cannot crowd out the rest
        return {"stories": [public(s) for s in found if s["id"] in kept]}

    @app.get("/api/share/{ticker}")
    def share(ticker: str):
        known(ticker)
        ready()
        return svc.pages[ticker]

    @app.get("/api/log")
    def forecast_log(ticker: str | None = None):
        known(ticker)
        return with_conn(lambda c: svc.log_page(c, ticker))

    @app.get("/api/methods")
    def forecasting_methods():
        return with_conn(svc.methods_page)

    @app.get("/api/past/{ticker}")
    def past_forecasts(ticker: str):
        ready()
        known(ticker)
        return with_conn(lambda c: svc.past_page(c, ticker))

    @app.get("/api/sources")
    def sources():
        return with_conn(svc.sources_page)

    @app.get("/api/log.csv")
    def log_csv():
        text = with_conn(lambda c: results.to_csv(results.log_rows(c, svc.known)))
        return Response(text, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="stocker-forecast-log.csv"'})

    @app.get("/api/record")
    def track_record():
        return with_conn(svc.record_page)

    @app.get("/api/portfolio")
    def pretend_portfolio():
        ready()
        return with_conn(svc.portfolio_page)

    @app.post("/api/portfolio/{action}")
    def pretend_order(action: str, body: dict = Body(...)):
        ready()
        ticker, horizon, amount, order_id = (body.get(k) for k in ("ticker", "horizon", "amount", "id"))
        if action not in ("buy", "sell", "cancel"):
            raise HTTPException(404, "No such action")
        if action == "cancel":
            if type(order_id) is not int:
                raise HTTPException(422, "Which order?")
        else:
            if not isinstance(ticker, str):
                raise HTTPException(422, "Which share?")
            known(ticker)
        if action == "buy" and (horizon not in HORIZONS or not (amount is None or (type(amount) in (int, float) and 0 < amount < 1e9))):
            raise HTTPException(422, "Choose a timeframe and an amount in pounds")
        try:
            with_conn(lambda c: svc.order(c, action, ticker, horizon, amount, order_id))
        except Refused as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.post("/api/settings")
    def settings(body: dict = Body(...)):
        changes = {}
        for k, v in body.items():
            if k in ("cost_UK", "cost_US") and type(v) in (int, float) and 0 <= v <= 0.05:
                changes[k] = float(v)
            elif k == "auto_buy" and type(v) is bool:
                changes[k] = v
            else:
                raise HTTPException(422, "Costs must be between 0% and 5%")
        with_conn(lambda c: (svc.save_settings(c, changes), svc.rebuild(c, full=False)))
        return {"ok": True}

    @app.get("/api/alerts")
    def alerts():
        return with_conn(svc.alerts_page)

    @app.post("/api/alerts/seen")
    def alerts_seen():
        def mark(c):
            with c:
                c.execute("UPDATE alerts SET seen=1 WHERE seen=0")
        with_conn(mark)
        if svc.front:
            svc.front["unseen_alerts"] = 0
        return {"ok": True}

    @app.post("/api/refresh")
    def refresh_now():
        asked = svc.ask_now()
        if not background:
            with_conn(svc.rebuild)
        return {"ok": True, "asked": asked}

    # ---------- Claude through the user's own subscription ----------

    @app.get("/api/claude")
    def claude_page():
        return with_conn(svc.claude.page)

    @app.get("/api/claude/share/{ticker}")
    def claude_share(ticker: str):
        known(ticker)
        return with_conn(lambda c: svc.claude.share(c, ticker))

    @app.post("/api/claude/settings")
    def claude_settings(body: dict = Body(...)):
        for k, v in body.items():
            if not (k in ("on", "auto") and type(v) is bool or k == "model" and isinstance(v, str) and v in MODELS or k == "per_5h" and type(v) is int and 1 <= v <= 500):
                raise HTTPException(422, "Choose on or off, a model from the list, and 1 to 500 calls in five hours")
        with_conn(lambda c: svc.claude.change(c, body))
        return {"ok": True}

    @app.post("/api/claude/ask")
    def claude_ask(body: dict = Body(default={})):
        ticker = body.get("ticker")
        if ticker is not None and not isinstance(ticker, str):
            raise HTTPException(422, "Which share?")
        known(ticker)
        return {"ok": True, "asked": lab(lambda c: svc.claude.ask(c, ticker))}

    # ---------- the Algorithm Lab ----------

    def lab(f):
        try:
            return with_conn(f)
        except Refused as e:
            raise HTTPException(409, str(e)) from e

    @app.get("/api/lab")
    def lab_page():
        return lab(svc.lab.page)

    @app.get("/api/lab/job")
    def lab_job():
        return {"job": svc.lab.job}

    @app.get("/api/lab/brief")
    def lab_brief(point: str):
        if point not in POINTS:
            raise HTTPException(422, "Choose which step to change")
        return {"text": lab(lambda c: brief.for_point(c, svc.lab, point))}

    @app.get("/api/lab/algorithm")
    def lab_algorithm(name: str, version: str):
        return lab(lambda c: svc.lab.detail(c, name, version))

    @app.post("/api/lab/{action}")
    def lab_action(action: str, body: dict = Body(...)):
        name, version, more = (body.get(k) for k in ("name", "version", {"approve": "sha", "test": "period", "add": "text"}.get(action, "")))
        if action == "stop":
            svc.lab.stop.set()
            return {"ok": True}
        if action == "add":
            if not isinstance(more, str) or len(more) > 250_000:
                raise HTTPException(422, "Paste the text of the four files")
            return {"ok": True} | lab(lambda c: svc.lab.add(more))
        if not isinstance(name, str) or not isinstance(version, str) or (action == "approve" and not isinstance(more, str)):
            raise HTTPException(422, "Which algorithm?")
        if action == "approve":
            lab(lambda c: svc.lab.approve(c, name, version, more))
        elif action == "test":
            if more not in ("choosing", "final"):
                raise HTTPException(422, "Which period?")
            lab(lambda c: svc.lab.start_test(name, version, more))
        elif action in ("shadow", "activate", "retire"):
            with svc.building:  # not while the pages are being made with the old choice
                lab(lambda c: getattr(svc.lab, action)(c, name, version))
            if action != "shadow" and svc.front:
                with_conn(svc.rebuild)
        else:
            raise HTTPException(404, "No such action")
        return {"ok": True}

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        if not is_local(sock.headers.get("host", ""), sock.headers.get("origin")):
            await sock.close(1008)
            return
        await sock.accept()
        seen, tick = svc.version, 0
        try:
            while not svc.stop.is_set():
                await asyncio.sleep(0.25)
                if svc.tick_no != tick:
                    no = svc.tick_no
                    await sock.send_json({"type": "prices", "quotes": svc.ticks_since(tick)})
                    tick = no
                if svc.version != seen:
                    seen = svc.version
                    await sock.send_json({"type": "updated"})
        except (WebSocketDisconnect, RuntimeError):
            pass

    dist = ROOT / "web" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True))
    return app
