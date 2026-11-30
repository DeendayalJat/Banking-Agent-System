"""Pydantic request models (input validation at the API boundary)."""
import re
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

ACCOUNT_NUMBER = r"^\d{12}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterRequest(_Strict):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(min_length=8, max_length=72)
    role: Literal["CUSTOMER", "MANAGER", "ADMIN"] = "CUSTOMER"   # staff roles require an ADMIN token

    @field_validator("password")
    @classmethod
    def strong(cls, v: str) -> str:
        if not (re.search(r"[A-Za-z]", v) and re.search(r"\d", v)):
            raise ValueError("Password must contain letters and digits")
        if len(v.encode()) > 72:
            raise ValueError("Password too long")
        return v


class LoginRequest(_Strict):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=72)


class AccountCreateRequest(_Strict):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    phone: str = Field(pattern=r"^\+?[0-9 \-()]{7,20}$")
    account_type: Literal["SAVINGS", "CURRENT"]


class TransactionRequest(_Strict):
    account_number: str = Field(pattern=ACCOUNT_NUMBER)
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    remarks: str | None = Field(default=None, max_length=255)


class ApprovalRequest(_Strict):
    approve: bool
    details_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$",
                              description="details_hash returned with the transaction; binds the approval to it")
    remarks: str | None = Field(default=None, max_length=255)


class ClosureApprovalRequest(_Strict):
    approve: bool
    remarks: str | None = Field(default=None, max_length=255)


class ClassifyRequest(_Strict):
    message: str = Field(min_length=1, max_length=1000)


class WebhookEvent(_Strict):
    event_id: str = Field(pattern=r"^[A-Za-z0-9_.:\-]{1,100}$", description="Unique per source: the idempotency key")
    event_type: str = Field(pattern=r"^[a-z][a-z_]*(\.[a-z_]+)+$", max_length=80)
    data: dict


class DiscardRequest(_Strict):
    note: str = Field(min_length=1, max_length=255)
