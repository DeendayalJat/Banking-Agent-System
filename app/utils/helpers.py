"""Small pure helpers: money parsing, ids, hashing, serialisation, response envelope."""
import hashlib
import re
import secrets
import uuid
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.config.settings import get_settings
from app.utils.exceptions import ValidationFailed

TWO_PLACES = Decimal("0.01")
ACCOUNT_NUMBER_RE = re.compile(r"^\d{12}$")


def parse_amount(value: Any) -> Decimal:
    """Parse and validate a monetary amount (positive, <= 2 decimals, <= configured max)."""
    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise ValidationFailed("Amount must be a valid number", "INVALID_AMOUNT")
    if not amount.is_finite():
        raise ValidationFailed("Amount must be a valid number", "INVALID_AMOUNT")
    if amount <= 0:
        raise ValidationFailed("Amount must be greater than zero", "INVALID_AMOUNT")
    if amount != amount.quantize(TWO_PLACES):
        raise ValidationFailed("Amount cannot have more than 2 decimal places", "INVALID_AMOUNT")
    if amount > get_settings().max_transaction_amount:
        raise ValidationFailed(f"Amount exceeds the per-transaction limit of {get_settings().max_transaction_amount}",
                               "AMOUNT_LIMIT_EXCEEDED")
    return amount.quantize(TWO_PLACES)


def validate_account_number(value: Any) -> str:
    if not isinstance(value, str) or not ACCOUNT_NUMBER_RE.match(value):
        raise ValidationFailed("Account number must be exactly 12 digits", "INVALID_ACCOUNT_NUMBER")
    return value


def new_transaction_id() -> str:
    return "TXN-" + uuid.uuid4().hex[:24].upper()


def new_closure_id() -> str:
    return "CLS-" + uuid.uuid4().hex[:24].upper()


def new_request_id() -> str:
    return "REQ-" + uuid.uuid4().hex[:24].upper()


def generate_account_number() -> str:
    """12 digits, cryptographically random, never starting with 0. Uniqueness enforced by DB constraint."""
    return str(secrets.randbelow(9) + 1) + "".join(str(secrets.randbelow(10)) for _ in range(11))


def compute_details_hash(transaction_id: str, account_number: str, txn_type: str, amount: Decimal) -> str:
    raw = f"{transaction_id}|{account_number}|{txn_type}|{Decimal(amount).quantize(TWO_PLACES)}"
    return hashlib.sha256(raw.encode()).hexdigest()


def clean(obj: Any) -> Any:
    """Make DB rows JSON friendly: Decimal -> str (never float for money), datetime -> ISO string."""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, Decimal):
        return format(obj.quantize(TWO_PLACES), "f")
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    return obj


def api_response(success: bool, message: str, data: Any = None, error: dict | None = None) -> dict:
    return {"success": success, "message": message, "data": clean(data), "error": error}
