from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ContractError(ValueError):
    """A batch/event contract failed validation."""


class BaseEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    schema_version: Literal[1]
    event_type: str
    order_id: str = Field(min_length=1, max_length=128)
    event_ts: datetime
    promised_delivery_date: date

    @field_validator("event_ts", mode="before")
    @classmethod
    def timestamp_has_no_timezone_claim(cls, value: object) -> object:
        # Olist timestamps have no reliable timezone. Reject fabricated offsets.
        if isinstance(value, str) and (value.endswith("Z") or "+" in value[10:]):
            raise ValueError("event_ts must be a timezone-naive source timestamp")
        return value

    @field_validator("event_ts")
    @classmethod
    def timestamp_is_naive(cls, value: datetime) -> datetime:
        if value.tzinfo is not None:
            raise ValueError("historical timestamp must be timezone-naive")
        return value


class OrderPlaced(BaseEvent):
    event_type: Literal["order_placed"]
    customer_state: str | None = Field(default=None, max_length=8)
    seller_state: str | None = Field(default=None, max_length=8)
    items_count: int = Field(ge=1, le=999)
    seller_count: int = Field(ge=1, le=999)
    order_value_brl: float = Field(ge=0, le=999999999999, allow_inf_nan=False)
    freight_brl: float = Field(ge=0, le=999999999999, allow_inf_nan=False)
    product_category_primary: str | None = Field(default=None, max_length=128)

    @field_validator("order_value_brl", "freight_brl", mode="before")
    @classmethod
    def exact_cents(cls, value: object) -> object:
        try:
            amount = Decimal(str(value))
            if not amount.is_finite() or amount != amount.quantize(Decimal("0.01")):
                raise ValueError
        except (InvalidOperation, ValueError, OverflowError):
            raise ValueError("BRL requires finite, exact cents") from None
        return value


class DeliveryOutcome(BaseEvent):
    event_type: Literal["delivery_outcome"]
    delivered_date: date
    final_order_status: Literal["delivered"]


def parse_event(payload: dict) -> OrderPlaced | DeliveryOutcome:
    if not isinstance(payload, dict):
        raise ContractError("event must be a JSON object")
    kind = payload.get("event_type")
    if kind == "order_placed":
        return OrderPlaced.model_validate(payload)
    if kind == "delivery_outcome":
        return DeliveryOutcome.model_validate(payload)
    raise ContractError("unsupported event_type")
