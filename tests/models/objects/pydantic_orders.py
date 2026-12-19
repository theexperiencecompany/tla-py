"""A Pydantic model as a parameter: its fields' constraints bound the values tla-py tries."""

import enum

from pydantic import BaseModel, Field


class Status(enum.StrEnum):
    OPEN = "open"
    SHIPPED = "shipped"


class Order(BaseModel):
    quantity: int = Field(ge=1, le=3)
    status: Status = Status.OPEN


shipped = 0


def ship(order: Order) -> None:
    global shipped
    if order.status == "open" and shipped < 4:
        shipped += order.quantity


def ship_bounded() -> bool:
    return shipped < 5
