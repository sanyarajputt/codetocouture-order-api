import os
# Tests drop all tables, so never point TEST_DATABASE_URL at real data.
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite:///./test.db")
os.environ["API_KEY"] = "test-key"

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError
from app.database import Base, SessionLocal, engine
from app.models import Order
from app.main import app

AUTH = {"X-API-Key": "test-key"}
ORDER = {"customer": {"name": "Asha", "email": "asha@example.com"},
         "items": [{"product": "Silk scarf", "quantity": 2, "price_paise": 149900}]}


@pytest.fixture
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c


def create(client):
    return client.post("/orders", json=ORDER, headers=AUTH).json()["id"]


def test_create_and_read(client):
    body = client.get(f"/orders/{create(client)}", headers=AUTH).json()
    assert body["status"] == "pending"
    assert body["total_paise"] == 299800


def test_writes_need_key(client):
    oid = create(client)
    assert client.post("/orders", json=ORDER).status_code == 401
    assert client.patch(f"/orders/{oid}", json={"status": "paid"}).status_code == 401
    assert client.post(f"/orders/{oid}/cancel", headers={"X-API-Key": "no"}).status_code == 401


@pytest.mark.parametrize("bad", [
    {**ORDER, "items": []},
    {**ORDER, "customer": {"name": " ", "email": "a@b.co"}},
    {**ORDER, "items": [{"product": "x", "quantity": 0, "price_paise": 1}]},
    {**ORDER, "items": [{"product": "x", "quantity": 1, "price_paise": -1}]},
    {**ORDER, "status": "paid"},
])
def test_validation(client, bad):
    assert client.post("/orders", json=bad, headers=AUTH).status_code == 422


def test_update_items(client):
    oid = create(client)
    r = client.patch(f"/orders/{oid}", headers=AUTH,
                     json={"items": [{"product": "Bag", "quantity": 1, "price_paise": 500}]})
    assert r.status_code == 200 and r.json()["total_paise"] == 500


def test_status_flow(client):
    oid = create(client)
    url = f"/orders/{oid}"
    assert client.patch(url, json={"status": "shipped"}, headers=AUTH).status_code == 409
    assert client.patch(url, json={"status": "paid"}, headers=AUTH).status_code == 200
    assert client.patch(url, json={"items": ORDER["items"]}, headers=AUTH).status_code == 409
    assert client.patch(url, json={"status": "shipped"}, headers=AUTH).status_code == 200
    assert client.post(url + "/cancel", headers=AUTH).status_code == 409


def test_cancel(client):
    oid = create(client)
    assert client.post(f"/orders/{oid}/cancel", headers=AUTH).json()["status"] == "cancelled"
    assert client.post(f"/orders/{oid}/cancel", headers=AUTH).status_code == 409


def test_missing_order(client):
    assert client.get("/orders/999", headers=AUTH).status_code == 404


def test_reads_need_key(client):
    oid = create(client)
    for headers in ({}, {"X-API-Key": ""}, {"X-API-Key": "wrong"}):
        assert client.get("/orders", headers=headers).status_code == 401
        assert client.get(f"/orders/{oid}", headers=headers).status_code == 401


def test_list_pagination_and_filter(client):
    first, second = create(client), create(client)
    client.post(f"/orders/{first}/cancel", headers=AUTH)
    ids = lambda q: [o["id"] for o in client.get("/orders" + q, headers=AUTH).json()]
    assert ids("") == [second, first]
    assert ids("?limit=1&offset=1") == [first]
    assert ids("?status=cancelled") == [first]
    assert client.get("/orders?limit=101", headers=AUTH).status_code == 422


def test_idempotency(client):
    headers = {**AUTH, "Idempotency-Key": "abc"}
    first = client.post("/orders", json=ORDER, headers=headers)
    again = client.post("/orders", json=ORDER, headers=headers)
    assert first.json()["id"] == again.json()["id"]
    changed = {**ORDER, "customer": {"name": "Ravi", "email": "r@example.com"}}
    assert client.post("/orders", json=changed, headers=headers).status_code == 422
    assert len(client.get("/orders", headers=AUTH).json()) == 1


def test_concurrent_same_key(client):
    headers = {**AUTH, "Idempotency-Key": "race"}
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: client.post("/orders", json=ORDER, headers=headers), range(8)))
    assert {r.status_code for r in results} == {201}
    assert len({r.json()["id"] for r in results}) == 1
    assert len(client.get("/orders", headers=AUTH).json()) == 1


def test_stale_update_rejected(client):
    oid = create(client)
    with SessionLocal() as a, SessionLocal() as b:
        one, two = a.get(Order, oid), b.get(Order, oid)
        one.status = "paid"
        a.commit()
        two.status = "cancelled"
        with pytest.raises(StaleDataError):
            b.commit()


def test_database_failure(client, monkeypatch):
    def fail(self):
        raise OperationalError("insert", {}, Exception("down"))

    with monkeypatch.context() as m:
        m.setattr(Session, "commit", fail)
        assert client.post("/orders", json=ORDER, headers=AUTH).status_code == 503
    assert client.get("/orders", headers=AUTH).json() == []


@pytest.mark.parametrize("oid,code", [("abc", 422), ("0", 404), ("-1", 404), ("99999999999", 404)])
def test_invalid_ids(client, oid, code):
    assert client.get(f"/orders/{oid}", headers=AUTH).status_code == code


@pytest.mark.parametrize("body", [{}, {"status": None}, {"items": []}, {"total_paise": 1}])
def test_bad_patch(client, body):
    assert client.patch(f"/orders/{create(client)}", json=body, headers=AUTH).status_code == 422
