from typing import Annotated

from fastapi import APIRouter, Depends, Request

from API.dependencies import authenticated_user, get_product_catalog
from Shop.orders import Checkout, Payment
from Users.schemas import UserProfile

router = APIRouter(prefix="/api/v1/orders", tags=["订单与模拟支付"])
User = Annotated[UserProfile, Depends(authenticated_user)]


@router.get("")
def list_orders(request: Request, user: User):
    return request.app.state.orders.list(user.id)


@router.post("")
def create_order(payload: Checkout, request: Request, user: User):
    return request.app.state.orders.create(user.id, payload, get_product_catalog(request))


@router.post("/{order_id}/simulate-payment")
def pay_order(order_id: str, payload: Payment, request: Request, user: User):
    return request.app.state.orders.transition(user.id, order_id, "paid", payload.method)


@router.post("/{order_id}/cancel")
def cancel_order(order_id: str, request: Request, user: User):
    return request.app.state.orders.transition(user.id, order_id, "cancelled")
