"""Server-side checkout records. This store never calls a payment provider."""
from contextlib import contextmanager
from decimal import Decimal, ROUND_HALF_UP
import json
from pathlib import Path
import sqlite3
import time
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field


class CheckoutLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    productId: str = Field(pattern=r"^hn-[0-9]+$")
    quantity: int = Field(ge=1, le=99, strict=True)


class Checkout(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requestId: str = Field(pattern=r"^[a-z0-9-]{1,80}$")
    items: list[CheckoutLine] = Field(min_length=1, max_length=200)
    expectedTotalCents: int = Field(ge=0, strict=True)


class Payment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["wechat", "alipay"]


class OrderStore:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS orders (
                    id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                    request_id TEXT NOT NULL, request_body TEXT NOT NULL,
                    created_at INTEGER NOT NULL, items TEXT NOT NULL,
                    total_cents INTEGER NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('pending','paid','cancelled')),
                    payment_method TEXT, payment_id TEXT UNIQUE, paid_at INTEGER,
                    UNIQUE(user_id, request_id)
                );
                CREATE INDEX IF NOT EXISTS orders_user_created ON orders(user_id, created_at DESC);
            """)

    @staticmethod
    def format(row):
        return dict(id=row["id"], createdAt=row["created_at"], items=json.loads(row["items"]),
                    totalCents=row["total_cents"], status=row["status"], currency="CNY",
                    simulation=True, paymentMethod=row["payment_method"],
                    paymentId=row["payment_id"], paidAt=row["paid_at"])

    def list(self, user_id):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC, id DESC",
                              (user_id,)).fetchall()
            return [self.format(row) for row in rows]

    def create(self, user_id, checkout, catalog):
        body = checkout.model_dump_json()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT * FROM orders WHERE user_id=? AND request_id=?",
                                  (user_id, checkout.requestId)).fetchone()
            if existing:
                if body != existing["request_body"]:
                    raise HTTPException(409, "下单请求已使用，请重新核对订单")
                return self.format(existing)
            if len({line.productId for line in checkout.items}) != len(checkout.items):
                raise HTTPException(422, "购物车中存在重复商品")
            items = []
            for line in checkout.items:
                product = catalog.get(line.productId)
                if product is None:
                    raise HTTPException(409, "商品已下架，请刷新购物车")
                cents = int((Decimal(str(product.price)) * Decimal(str(product.min_order)) * 100)
                            .quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                items.append(dict(productId=product.id, name=product.name, spec=product.spec,
                                  batchLabel=f"每批 {product.min_order:g}{product.unit}",
                                  batchPriceCents=cents, quantity=line.quantity))
            total = sum(item["batchPriceCents"] * item["quantity"] for item in items)
            if total != checkout.expectedTotalCents:
                raise HTTPException(409, "商品报价已变化，请刷新购物车后重新核对")
            if not 0 < total <= 9_007_199_254_740_991:
                raise HTTPException(422, "订单金额无效")
            order_id = uuid.uuid4().hex
            db.execute("""INSERT INTO orders(id,user_id,request_id,request_body,created_at,items,total_cents,status)
                          VALUES(?,?,?,?,?,?,?,'pending')""",
                       (order_id, user_id, checkout.requestId, body, int(time.time()*1000),
                        json.dumps(items, ensure_ascii=False), total))
            return self.format(db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone())

    def transition(self, user_id, order_id, target, method=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user_id)).fetchone()
            if not row:
                raise HTTPException(404, "订单不存在")
            if row["status"] == target and (target != "paid" or method == row["payment_method"]):
                return self.format(row)
            if row["status"] != "pending":
                raise HTTPException(409, "订单状态已变化，请刷新订单")
            if target == "paid":
                db.execute("UPDATE orders SET status='paid',payment_method=?,payment_id=?,paid_at=? WHERE id=?",
                           (method, "sim-" + uuid.uuid4().hex, int(time.time()*1000), order_id))
            else:
                db.execute("UPDATE orders SET status='cancelled' WHERE id=?", (order_id,))
            return self.format(db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone())
