"""Transactions, approvals and closure requests persistence."""


# ------------------------------------------------------------------ transactions
def create(cur, transaction_id, account_id, txn_type, amount, details_hash, initiated_by, remarks) -> None:
    cur.execute(
        "INSERT INTO transactions (transaction_id, account_id, transaction_type, amount, transaction_status, "
        "details_hash, initiated_by, remarks) VALUES (%s,%s,%s,%s,'PENDING',%s,%s,%s)",
        (transaction_id, account_id, txn_type, amount, details_hash, initiated_by, remarks))


_TXN_SELECT = ("SELECT t.*, a.account_number, a.customer_id FROM transactions t "
               "JOIN accounts a ON a.account_id = t.account_id ")


def get(cur, transaction_id: str, for_update: bool = False) -> dict | None:
    # FOR UPDATE with a JOIN would lock the account row too; lock the txn row only and join afterwards.
    if for_update:
        cur.execute("SELECT * FROM transactions WHERE transaction_id = %s FOR UPDATE", (transaction_id,))
        t = cur.fetchone()
        if t:
            cur.execute("SELECT account_number, customer_id FROM accounts WHERE account_id = %s", (t["account_id"],))
            t.update(cur.fetchone())
        return t
    cur.execute(_TXN_SELECT + "WHERE t.transaction_id = %s", (transaction_id,))
    return cur.fetchone()


def transition(cur, transaction_id: str, from_status: str, to_status: str, completed: bool = False) -> bool:
    """Compare-and-set status change. Returns False if the txn was not in `from_status`."""
    cur.execute("UPDATE transactions SET transaction_status = %s" + (", completed_at = NOW()" if completed else "")
                + " WHERE transaction_id = %s AND transaction_status = %s", (to_status, transaction_id, from_status))
    return cur.rowcount == 1


def complete(cur, transaction_id: str, previous_balance, new_balance) -> bool:
    cur.execute("UPDATE transactions SET previous_balance = %s, new_balance = %s, transaction_status = 'COMPLETED', "
                "completed_at = NOW() WHERE transaction_id = %s AND transaction_status = 'MANAGER_APPROVED'",
                (previous_balance, new_balance, transaction_id))
    return cur.rowcount == 1


def mark_failed(cur, transaction_id: str) -> None:
    cur.execute("UPDATE transactions SET transaction_status = 'FAILED', completed_at = NOW() "
                "WHERE transaction_id = %s AND transaction_status IN ('PENDING','CUSTOMER_APPROVED','MANAGER_APPROVED')",
                (transaction_id,))


def list_for_account(cur, account_id: int, limit: int, offset: int, status: str | None = None) -> list[dict]:
    sql = ("SELECT transaction_id, transaction_type, amount, previous_balance, new_balance, transaction_status, "
           "created_at, completed_at FROM transactions WHERE account_id = %s")
    params: list = [account_id]
    if status:
        sql += " AND transaction_status = %s"; params.append(status)
    sql += " ORDER BY created_at DESC, transaction_id DESC LIMIT %s OFFSET %s"
    cur.execute(sql, (*params, limit, offset))
    return cur.fetchall()


def count_open_for_account(cur, account_id: int) -> int:
    cur.execute("SELECT COUNT(*) AS n FROM transactions WHERE account_id = %s AND transaction_status IN "
                "('PENDING','CUSTOMER_APPROVED','MANAGER_APPROVED')", (account_id,))
    return cur.fetchone()["n"]


def list_by_status_for_customer(cur, customer_id: int, status: str) -> list[dict]:
    cur.execute(_TXN_SELECT + "WHERE a.customer_id = %s AND t.transaction_status = %s ORDER BY t.created_at",
                (customer_id, status))
    return cur.fetchall()


def list_by_status(cur, status: str) -> list[dict]:
    cur.execute(_TXN_SELECT + "WHERE t.transaction_status = %s ORDER BY t.created_at", (status,))
    return cur.fetchall()


# ------------------------------------------------------------------ approvals
def insert_approval(cur, transaction_id, approver_id, role, status, details_hash, remarks) -> None:
    cur.execute("INSERT INTO approvals (transaction_id, approver_id, approver_role, approval_status, details_hash, "
                "remarks) VALUES (%s,%s,%s,%s,%s,%s)",
                (transaction_id, approver_id, role, status, details_hash, remarks))


def list_approvals(cur, transaction_id: str) -> list[dict]:
    cur.execute("SELECT approval_id, transaction_id, approver_id, approver_role, approval_status, details_hash, "
                "remarks, approved_at FROM approvals WHERE transaction_id = %s ORDER BY approval_id", (transaction_id,))
    return cur.fetchall()


# ------------------------------------------------------------------ closure requests
def create_closure(cur, closure_id, account_id, requested_by, reason) -> None:
    cur.execute("INSERT INTO closure_requests (closure_id, account_id, requested_by, reason) VALUES (%s,%s,%s,%s)",
                (closure_id, account_id, requested_by, reason))


_CLS_SELECT = ("SELECT c.*, a.account_number, a.customer_id, a.balance FROM closure_requests c "
               "JOIN accounts a ON a.account_id = c.account_id ")


def get_closure(cur, closure_id: str, for_update: bool = False) -> dict | None:
    if for_update:
        cur.execute("SELECT * FROM closure_requests WHERE closure_id = %s FOR UPDATE", (closure_id,))
        c = cur.fetchone()
        if c:
            cur.execute("SELECT account_number, customer_id FROM accounts WHERE account_id = %s", (c["account_id"],))
            c.update(cur.fetchone())
        return c
    cur.execute(_CLS_SELECT + "WHERE c.closure_id = %s", (closure_id,))
    return cur.fetchone()


def open_closure_for_account(cur, account_id: int) -> dict | None:
    cur.execute("SELECT * FROM closure_requests WHERE account_id = %s AND status IN ('PENDING','APPROVED') LIMIT 1",
                (account_id,))
    return cur.fetchone()


def decide_closure(cur, closure_id, decided_by, approve: bool, remarks) -> bool:
    cur.execute("UPDATE closure_requests SET status = %s, decided_by = %s, decision_remarks = %s, "
                "decided_at = NOW(6) WHERE closure_id = %s AND status = 'PENDING'",
                ("APPROVED" if approve else "REJECTED", decided_by, remarks, closure_id))
    return cur.rowcount == 1


def set_closure_status(cur, closure_id: str, from_status: str, to_status: str) -> bool:
    cur.execute("UPDATE closure_requests SET status = %s, completed_at = NOW() "
                "WHERE closure_id = %s AND status = %s", (to_status, closure_id, from_status))
    return cur.rowcount == 1


def list_pending_closures(cur) -> list[dict]:
    cur.execute(_CLS_SELECT + "WHERE c.status = 'PENDING' ORDER BY c.created_at")
    return cur.fetchall()
