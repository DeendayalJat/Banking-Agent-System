"""Agent 1 - Account Creation."""
import logging
import re

import mysql.connector

from app.agents.common import require_role
from app.config.database import transaction
from app.repositories import accounts, audit
from app.utils.exceptions import Conflict, ValidationFailed
from app.utils.helpers import generate_account_number

logger = logging.getLogger(__name__)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9]{7,15}$")
NAME_RE = re.compile(r"^[A-Za-z][A-Za-z .'\-]{1,148}$")
ACCOUNT_TYPES = ("SAVINGS", "CURRENT")


class AccountCreationAgent:
    def validate(self, payload: dict) -> dict:
        name = str(payload.get("full_name", "")).strip()
        email = str(payload.get("email", "")).strip().lower()
        phone = re.sub(r"[ \-()]", "", str(payload.get("phone", "")))
        acc_type = str(payload.get("account_type", "")).upper()
        if not NAME_RE.match(name):
            raise ValidationFailed("Invalid full name", "INVALID_NAME")
        if not EMAIL_RE.match(email) or len(email) > 255:
            raise ValidationFailed("Invalid email address", "INVALID_EMAIL")
        if not PHONE_RE.match(phone):
            raise ValidationFailed("Invalid phone number (7-15 digits, optional leading +)", "INVALID_PHONE")
        if acc_type not in ACCOUNT_TYPES:
            raise ValidationFailed(f"Account type must be one of {ACCOUNT_TYPES}", "INVALID_ACCOUNT_TYPE")
        return {"full_name": name, "email": email, "phone": phone, "account_type": acc_type}

    def run(self, user: dict, payload: dict) -> dict:
        require_role(user, "CUSTOMER")
        data = self.validate(payload)

        with transaction() as cur:
            customer_id = user.get("customer_id")
            if customer_id:
                customer = accounts.get_customer(cur, customer_id)
            else:
                # duplicate-customer check
                if accounts.find_customer_by_email_or_phone(cur, data["email"], data["phone"]):
                    raise Conflict("A customer with these contact details already exists", "CUSTOMER_EXISTS")
                customer_id = accounts.create_customer(cur, data["full_name"], data["email"], data["phone"])
                if not accounts.link_user_to_customer(cur, user["user_id"], customer_id):
                    raise Conflict("This login is already linked to a customer", "USER_ALREADY_LINKED")
                customer = accounts.get_customer(cur, customer_id)
                audit.log(user["user_id"], "CUSTOMER_CREATED", "CUSTOMER", str(customer_id), None, cur=cur)

            if accounts.active_account_of_type(cur, customer_id, data["account_type"]):
                raise Conflict(f"You already have an open {data['account_type']} account", "ACCOUNT_EXISTS")

            for _ in range(10):  # unique account number (DB UNIQUE constraint is the final arbiter)
                number = generate_account_number()
                try:
                    account_id = accounts.create_account(cur, number, customer_id, data["account_type"])
                    break
                except mysql.connector.IntegrityError as exc:
                    if "uq_accounts_number" not in str(exc):
                        raise
            else:
                raise Conflict("Could not allocate an account number, please retry", "ACCOUNT_NUMBER_COLLISION")

            audit.log(user["user_id"], "ACCOUNT_CREATED", "ACCOUNT", number,
                      {"account_type": data["account_type"], "customer_id": customer_id}, cur=cur)

        logger.info("Account %s created for customer %s", number, customer_id)
        return {"account_id": account_id, "account_number": number, "account_type": data["account_type"],
                "account_status": "ACTIVE", "balance": "0.00",
                "customer": {"customer_id": customer_id, "full_name": customer["full_name"]}}
