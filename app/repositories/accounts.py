"""Customers + accounts persistence. Every function takes an explicit cursor so callers control the transaction."""


def find_customer_by_email_or_phone(cur, email: str, phone: str) -> dict | None:
    cur.execute("SELECT * FROM customers WHERE email = %s OR phone = %s LIMIT 1", (email, phone))
    return cur.fetchone()


def get_customer(cur, customer_id: int) -> dict | None:
    cur.execute("SELECT * FROM customers WHERE customer_id = %s", (customer_id,))
    return cur.fetchone()


def create_customer(cur, full_name: str, email: str, phone: str) -> int:
    cur.execute("INSERT INTO customers (full_name, email, phone) VALUES (%s,%s,%s)", (full_name, email, phone))
    return cur.lastrowid


def link_user_to_customer(cur, user_id: int, customer_id: int) -> bool:
    cur.execute("UPDATE users SET customer_id = %s WHERE user_id = %s AND customer_id IS NULL",
                (customer_id, user_id))
    return cur.rowcount == 1


def create_account(cur, account_number: str, customer_id: int, account_type: str) -> int:
    cur.execute("INSERT INTO accounts (account_number, customer_id, account_type) VALUES (%s,%s,%s)",
                (account_number, customer_id, account_type))
    return cur.lastrowid


def get_by_number(cur, account_number: str, for_update: bool = False) -> dict | None:
    cur.execute("SELECT * FROM accounts WHERE account_number = %s" + (" FOR UPDATE" if for_update else ""),
                (account_number,))
    return cur.fetchone()


def get_by_id(cur, account_id: int, for_update: bool = False) -> dict | None:
    cur.execute("SELECT * FROM accounts WHERE account_id = %s" + (" FOR UPDATE" if for_update else ""),
                (account_id,))
    return cur.fetchone()


def active_account_of_type(cur, customer_id: int, account_type: str) -> dict | None:
    cur.execute("SELECT * FROM accounts WHERE customer_id = %s AND account_type = %s "
                "AND account_status <> 'CLOSED' LIMIT 1", (customer_id, account_type))
    return cur.fetchone()


def set_balance(cur, account_id: int, new_balance) -> None:
    cur.execute("UPDATE accounts SET balance = %s WHERE account_id = %s", (new_balance, account_id))


def close_account(cur, account_id: int) -> bool:
    cur.execute("UPDATE accounts SET account_status = 'CLOSED' WHERE account_id = %s AND account_status = 'ACTIVE'",
                (account_id,))
    return cur.rowcount == 1
