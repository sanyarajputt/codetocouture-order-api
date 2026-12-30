from datetime import datetime
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, from_attributes=True)


class Customer(Strict):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class Item(Strict):
    product: str = Field(min_length=1, max_length=200)
    quantity: int = Field(gt=0, le=10_000, strict=True)
    price_paise: int = Field(ge=0, le=1_000_000_000, strict=True)


class OrderCreate(Strict):
    customer: Customer
    items: list[Item] = Field(min_length=1, max_length=100)


class OrderUpdate(Strict):
    customer: Customer | None = None
    items: list[Item] | None = Field(default=None, min_length=1, max_length=100)
    status: Literal["paid", "shipped"] | None = None

    @model_validator(mode="after")
    def not_empty(self):
        if not self.model_fields_set or any(getattr(self, f) is None for f in self.model_fields_set):
            raise ValueError("Send at least one field, and no null values")
        return self


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    customer: Customer
    items: list[Item]
    status: str
    total_paise: int
    created_at: datetime
    updated_at: datetime
