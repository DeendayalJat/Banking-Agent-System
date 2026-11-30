"""Shared guard helpers used by all agents."""
from app.utils.exceptions import AccessDenied, NotFound

STAFF_ROLES = ("MANAGER", "ADMIN")


def require_role(user: dict, *roles: str) -> None:
    if user.get("role") not in roles:
        raise AccessDenied("You are not permitted to perform this operation")


def assert_owner(user: dict, account: dict | None) -> dict:
    """Customers may only touch accounts that belong to their own customer record.

    Non-owners get NotFound (not AccessDenied) so account numbers cannot be enumerated."""
    if not account or user.get("role") != "CUSTOMER" or not user.get("customer_id") \
            or account["customer_id"] != user["customer_id"]:
        raise NotFound("Account not found", "ACCOUNT_NOT_FOUND")
    return account
