from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from API.dependencies import authenticated_user
from API.middleware import PrivateResponseMiddleware
from API.routes.orders import router
from Shop.orders import Checkout, OrderStore


def test_order_store(tmp_path):
    store = OrderStore(tmp_path / "orders.sqlite3")
    store.initialize()
    product = SimpleNamespace(id="hn-123", name="商品", spec="1kg", price=1.23, min_order=10, unit="件")
    catalog = SimpleNamespace(get=lambda pid: product if pid == product.id else None)
    checkout = Checkout.model_validate({"requestId": "example", "items": [{"productId": "hn-123", "quantity": 2}],
                                        "expectedTotalCents": 2460})
    with pytest.raises(HTTPException) as wrong_price:
        store.create("owner", checkout.model_copy(update={"expectedTotalCents": 1}), catalog)
    assert wrong_price.value.status_code == 409
    order = store.create("owner", checkout, catalog)
    assert order["totalCents"] == 2460 and order["status"] == "pending"
    assert store.create("owner", checkout, catalog) == order
    assert store.list("other") == []
    with pytest.raises(HTTPException) as wrong_user:
        store.transition("other", order["id"], "paid", "wechat")
    assert wrong_user.value.status_code == 404
    paid = store.transition("owner", order["id"], "paid", "wechat")
    assert paid["simulation"] is True and paid["paymentId"].startswith("sim-")
    assert store.transition("owner", order["id"], "paid", "wechat") == paid
    with pytest.raises(HTTPException) as double_payment:
        store.transition("owner", order["id"], "paid", "alipay")
    assert double_payment.value.status_code == 409
    with pytest.raises(HTTPException):
        store.transition("owner", order["id"], "cancelled")
    next_order = store.create("owner", checkout.model_copy(update={"requestId": "example-2"}), catalog)
    assert store.transition("owner", next_order["id"], "cancelled")["status"] == "cancelled"
    with pytest.raises(HTTPException):
        store.transition("owner", next_order["id"], "paid", "alipay")
    assert len(OrderStore(store.path).list("owner")) == 2


def test_checkout_and_simulated_payment(tmp_path):
    app = FastAPI()
    app.add_middleware(PrivateResponseMiddleware)
    app.include_router(router)
    store = OrderStore(tmp_path / "orders.sqlite3")
    store.initialize()
    app.state.orders = store
    product = SimpleNamespace(id="hn-123", name="商品", spec="1kg", price=1.23, min_order=10, unit="件")
    app.state.product_catalog = SimpleNamespace(ensure_loaded=lambda: None,
                                                get=lambda pid: product if pid == product.id else None)
    current = {"id": "first"}

    def user():
        if not current["id"]:
            raise HTTPException(401)
        return SimpleNamespace(id=current["id"])

    app.dependency_overrides[authenticated_user] = user
    client = TestClient(app)
    path = "/api/v1/orders"
    payload = {"requestId": "checkout-1", "items": [{"productId": "hn-123", "quantity": 2}],
               "expectedTotalCents": 2460}
    assert client.post(path, json={**payload, "expectedTotalCents": 1}).status_code == 409
    result = client.post(path, json=payload)
    assert result.status_code == 200
    assert result.headers["Cache-Control"] == "no-store"
    order = result.json()
    assert order["totalCents"] == 2460 and order["status"] == "pending" and order["simulation"] is True
    assert client.post(path, json=payload).json() == order
    pay = f"{path}/{order['id']}/simulate-payment"
    cancel = f"{path}/{order['id']}/cancel"
    current["id"] = "other"
    assert client.get(path).json() == []
    assert client.post(pay, json={"method": "wechat"}).status_code == 404
    current["id"] = "first"
    assert client.post(pay, json={"method": "invalid"}).status_code == 422
    paid = client.post(pay, json={"method": "wechat"}).json()
    assert paid["status"] == "paid" and paid["paymentId"].startswith("sim-") and paid["paidAt"] > 0
    assert client.post(pay, json={"method": "wechat"}).json() == paid
    assert client.post(pay, json={"method": "alipay"}).status_code == 409
    assert client.post(cancel).status_code == 409
    second = client.post(path, json={**payload, "requestId": "checkout-2"}).json()
    assert client.post(f"{path}/{second['id']}/cancel").json()["status"] == "cancelled"
    assert client.post(f"{path}/{second['id']}/simulate-payment", json={"method": "alipay"}).status_code == 409
    assert len(OrderStore(store.path).list("first")) == 2
    current["id"] = ""
    assert client.get(path).status_code == 401
