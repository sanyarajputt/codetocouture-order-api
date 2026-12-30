"""Core business rules, independent of HTTP."""
from .models import LineItem, Order, now
from .schemas import OrderCreate, OrderUpdate

TRANSITIONS = {"pending": {"paid", "cancelled"}, "paid": {"shipped", "cancelled"},
               "shipped": set(), "cancelled": set()}


class RuleError(Exception):
    pass


def change_status(order: Order, new: str):
    if new not in TRANSITIONS[order.status]:
        raise RuleError(f"Cannot change status from '{order.status}' to '{new}'")
    order.status = new


def build_order(data: OrderCreate) -> Order:
    return Order(customer_name=data.customer.name, customer_email=data.customer.email,
                 status="pending", items=[LineItem(**i.model_dump()) for i in data.items])


def apply_update(order: Order, data: OrderUpdate):
    if order.status in ("shipped", "cancelled"):
        raise RuleError(f"A {order.status} order cannot be updated")
    if (data.customer or data.items) and order.status != "pending":
        raise RuleError("Customer and items can only change while the order is pending")
    if data.customer:
        order.customer_name = data.customer.name
        order.customer_email = data.customer.email
    if data.items:
        order.items = [LineItem(**i.model_dump()) for i in data.items]
    if data.status:
        change_status(order, data.status)
    order.updated_at = now()
