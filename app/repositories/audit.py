import json
from typing import Any

from app.config.database import cursor


def log(user_id: int | None, action: str, entity_type: str, entity_id: str | None,
        details: dict | None = None, cur=None) -> None:
    """Write an audit record. Pass `cur` to make it part of the caller's DB transaction."""
    sql = ("INSERT INTO audit_logs (user_id, action, entity_type, entity_id, details) VALUES (%s,%s,%s,%s,%s)")
    params = (user_id, action, entity_type, entity_id, json.dumps(details, default=str) if details else None)
    if cur is not None:
        cur.execute(sql, params)
    else:
        with cursor() as c:
            c.execute(sql, params)


def list_logs(limit: int = 50, offset: int = 0, entity_type: str | None = None,
              user_id: int | None = None) -> list[dict[str, Any]]:
    where, params = [], []
    if entity_type:
        where.append("entity_type = %s"); params.append(entity_type)
    if user_id:
        where.append("user_id = %s"); params.append(user_id)
    sql = "SELECT * FROM audit_logs" + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY audit_id DESC LIMIT %s OFFSET %s"
    with cursor() as cur:
        cur.execute(sql, (*params, limit, offset))
        rows = cur.fetchall()
    for r in rows:
        if isinstance(r.get("details"), (str, bytes)):
            r["details"] = json.loads(r["details"])
    return rows
