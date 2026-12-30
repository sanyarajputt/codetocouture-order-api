import hashlib
import logging
import os
import secrets
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Security
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError
from . import services
from .database import get_db
from .models import IdempotencyKey, Order
from .schemas import OrderCreate, OrderOut, OrderUpdate


@asynccontextmanager
async def lifespan(app):
    if not os.getenv("API_KEY"):
        raise RuntimeError("API_KEY environment variable is required")
    yield


app = FastAPI(title="Order Management API", version="1.0.0", lifespan=lifespan)
log = logging.getLogger("orders")


def error(status: int, detail: str):
    return JSONResponse({"detail": detail}, status_code=status)


# get_db closes the session after a failure, which rolls the transaction back.
@app.exception_handler(StaleDataError)
def stale(request, exc):
    return error(409, "Order was changed by another request; reload and retry")


@app.exception_handler(IntegrityError)
def integrity(request, exc):
    return error(409, "Request conflicts with existing data")


@app.exception_handler(SQLAlchemyError)
def database_error(request, exc):
    log.error("Database error", exc_info=exc)
    return error(503, "Database error; please try again")


key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_key(key: str | None = Security(key_header)):
    if not key or not secrets.compare_digest(key.encode(), os.environ["API_KEY"].encode()):
        raise HTTPException(401, "Missing or invalid API key")


def find(order_id: int, db: Session, lock: bool = False) -> Order:
    order = db.get(Order, order_id, with_for_update=lock) if 0 < order_id < 2**31 else None
    if not order:
        raise HTTPException(404, "Order not found")
    return order


def commit_rule(db: Session, action, *args):
    try:
        action(*args)
    except services.RuleError as e:
        raise HTTPException(409, str(e))
    db.commit()


@app.get("/health")
def health():
    return {"status": "ok"}


def replay(db: Session, key: str, digest: str) -> Order | None:
    saved = db.get(IdempotencyKey, key)
    if not saved:
        return None
    if saved.request_hash != digest:
        raise HTTPException(422, "Idempotency-Key was already used with a different request")
    return find(saved.order_id, db)


@app.post("/orders", response_model=OrderOut, status_code=201, dependencies=[Depends(require_key)])
def create_order(
    data: OrderCreate,
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, min_length=1, max_length=255),
):
    digest = hashlib.sha256(data.model_dump_json().encode()).hexdigest()
    if idempotency_key and (original := replay(db, idempotency_key, digest)):
        return original
    order = services.build_order(data)
    db.add(order)
    try:
        if idempotency_key:
            db.flush()  # assigns order.id; order and key commit together
            db.add(IdempotencyKey(key=idempotency_key, request_hash=digest, order_id=order.id))
        db.commit()
    except IntegrityError:
        # A concurrent request with the same key committed first.
        db.rollback()
        if idempotency_key and (original := replay(db, idempotency_key, digest)):
            return original
        raise
    return order


@app.get("/orders", response_model=list[OrderOut], dependencies=[Depends(require_key)])
def list_orders(
    db: Session = Depends(get_db),
    status: Literal["pending", "paid", "shipped", "cancelled"] | None = None,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0, le=1_000_000),
):
    query = select(Order).order_by(Order.id.desc()).limit(limit).offset(offset)
    if status:
        query = query.where(Order.status == status)
    return db.scalars(query).all()


@app.get("/orders/{order_id}", response_model=OrderOut, dependencies=[Depends(require_key)])
def read_order(order_id: int, db: Session = Depends(get_db)):
    return find(order_id, db)


@app.patch("/orders/{order_id}", response_model=OrderOut, dependencies=[Depends(require_key)])
def update_order(order_id: int, data: OrderUpdate, db: Session = Depends(get_db)):
    order = find(order_id, db, lock=True)
    commit_rule(db, services.apply_update, order, data)
    return order


@app.post("/orders/{order_id}/cancel", response_model=OrderOut, dependencies=[Depends(require_key)])
def cancel_order(order_id: int, db: Session = Depends(get_db)):
    order = find(order_id, db, lock=True)
    commit_rule(db, services.change_status, order, "cancelled")
    return order
