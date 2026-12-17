"""Веб-сервер: API и статические файлы."""

import asyncio
import json
import logging
import threading
from contextlib import asynccontextmanager, suppress

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config
from .accounts import Accounts, ActionError
from .analytics import Analytics
from .collector import Collector
from .db import Database, QueryError
from .market import MarketWriter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

db = Database(config.DB_PATH)
analytics = Analytics(db)
accounts = Accounts(db)
collector = Collector(MarketWriter(db))
console_slots = threading.BoundedSemaphore(3)
COOKIE = "visitor"


@asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(collector.run())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


app = FastAPI(title="NFT Market Analyzer", lifespan=lifespan)


@app.exception_handler(ActionError)
@app.exception_handler(QueryError)
async def known_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=400)


# ---------- рынок ----------

@app.get("/api/overview")
def overview():
    return {**analytics.overview(), "mode": collector.mode, "connected": collector.connected}


@app.get("/api/deals")
def deals(max_price: int = 10**9, min_lots: int = 3, min_sales: int = 3, sort: str = "profit"):
    return analytics.deals(min(max_price, 10**12), min(min_lots, 10**6), min(min_sales, 10**6), sort)


@app.get("/api/feed")
def feed(kind: str = ""):
    return analytics.feed(kind=kind)


@app.get("/api/activity")
def activity():
    return analytics.activity()


@app.get("/api/collections")
def collections(search: str = ""):
    return analytics.collections(search[:50])


@app.get("/api/collections/{collection_id}")
def collection(collection_id: int):
    info = analytics.collection(collection_id) if abs(collection_id) < 2**63 else None
    if info is None:
        raise HTTPException(404, "Коллекция не найдена")
    return info


@app.get("/api/stream")
async def stream(request: Request):
    """Server-Sent Events: новые события рынка и выполненные SQL-запросы."""
    async def generate():
        last_event = (await asyncio.to_thread(db.one, "SELECT MAX(id) AS id FROM events"))["id"] or 0
        last_sql = 0
        while not await request.is_disconnected():
            events = await asyncio.to_thread(analytics.feed, last_event)
            if events:
                last_event = events[0]["id"]
            queries = [q for q in list(db.journal) if q["id"] > last_sql][-40:]
            if queries:
                last_sql = queries[-1]["id"]
            yield f"data: {json.dumps({'events': events, 'queries': queries}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(1.5)
    return StreamingResponse(generate(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------- посетитель ----------

class AlertIn(BaseModel):
    collection_id: int = Field(gt=0, lt=2**63)
    max_price_cents: int = Field(gt=0, lt=10**10)


class ActiveIn(BaseModel):
    active: bool


def current_user(request: Request, response: Response) -> dict:
    """Находит посетителя по cookie, а при первом действии заводит нового."""
    user = accounts.find(request.cookies.get(COOKIE))
    if user is None:
        token, user = accounts.create()
        response.set_cookie(COOKIE, token, max_age=30 * 86400, httponly=True, samesite="lax",
                            secure=request.url.scheme == "https")
    return user


@app.get("/api/me")
def me(request: Request):
    user = accounts.find(request.cookies.get(COOKIE))
    if user is None:
        return {"balance_cents": 10_000, "watchlist": [], "alerts": [], "notifications": [], "positions": []}
    uid = user["id"]
    return {"balance_cents": user["balance_cents"], "watchlist": accounts.watched(uid),
            "alerts": accounts.alerts(uid), "notifications": accounts.notifications(uid),
            "positions": accounts.positions(uid)}


@app.delete("/api/me", status_code=204)
def reset(request: Request, response: Response):
    user = accounts.find(request.cookies.get(COOKIE))
    if user:
        accounts.delete(user["id"])
    response.delete_cookie(COOKIE)


@app.put("/api/watchlist/{collection_id}", status_code=204)
def watch(collection_id: int, user=Depends(current_user)):
    accounts.watch(user["id"], collection_id)


@app.delete("/api/watchlist/{collection_id}", status_code=204)
def unwatch(collection_id: int, user=Depends(current_user)):
    accounts.unwatch(user["id"], collection_id)


@app.post("/api/alerts", status_code=204)
def add_alert(body: AlertIn, user=Depends(current_user)):
    accounts.add_alert(user["id"], body.collection_id, body.max_price_cents)


@app.patch("/api/alerts/{alert_id}", status_code=204)
def toggle_alert(alert_id: int, body: ActiveIn, user=Depends(current_user)):
    accounts.set_alert_active(user["id"], alert_id, body.active)


@app.delete("/api/alerts/{alert_id}", status_code=204)
def delete_alert(alert_id: int, user=Depends(current_user)):
    accounts.delete_alert(user["id"], alert_id)


@app.post("/api/lots/{lot_id}/buy")
def buy(lot_id: int, user=Depends(current_user)):
    return accounts.buy(user["id"], lot_id)


@app.post("/api/positions/{position_id}/sell")
def sell(position_id: int, user=Depends(current_user)):
    return accounts.sell(user["id"], position_id)


# ---------- база данных ----------

class ConsoleIn(BaseModel):
    sql: str = Field(min_length=1, max_length=5000)


@app.get("/api/db/schema")
def schema():
    return analytics.schema()


@app.get("/api/db/audit")
def audit():
    return analytics.audit()


@app.post("/api/db/benchmark")
def benchmark():
    return analytics.index_benchmark()


@app.post("/api/db/query")
def run_query(body: ConsoleIn):
    if not console_slots.acquire(blocking=False):
        raise HTTPException(429, "Консоль занята, повторите через пару секунд")
    try:
        return db.console(body.sql)
    finally:
        console_slots.release()


app.mount("/", StaticFiles(directory=config.ROOT / "static", html=True))
