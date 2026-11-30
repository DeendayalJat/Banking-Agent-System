"""Durable event queue (MySQL), run history, dead-letter queue and notifications.

Claiming uses SELECT ... FOR UPDATE SKIP LOCKED (MySQL 8.0.1+/MariaDB 10.6+), so any number of workers
or API processes can consume the same queue without ever double-claiming an event."""
import json

from app.config.database import cursor, transaction
from app.repositories import audit
from app.utils.exceptions import Conflict, NotFound


def _load(row: dict | None) -> dict | None:
    if row and isinstance(row.get("payload"), (str, bytes)):
        row["payload"] = json.loads(row["payload"])
    return row


# ------------------------------------------------------------------ enqueue / read
def enqueue(cur, source, event_id, event_type, payload: dict, payload_hash, max_attempts) -> int:
    cur.execute("INSERT INTO event_queue (source, event_id, event_type, payload, payload_hash, max_attempts) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (source, event_id, event_type, json.dumps(payload, separators=(",", ":")), payload_hash, max_attempts))
    return cur.lastrowid


def get_by_source_id(cur, source, event_id) -> dict | None:
    cur.execute("SELECT * FROM event_queue WHERE source = %s AND event_id = %s", (source, event_id))
    return _load(cur.fetchone())


def get(cur, event_pk: int) -> dict | None:
    cur.execute("SELECT * FROM event_queue WHERE event_pk = %s", (event_pk,))
    return _load(cur.fetchone())


def list_events(status: str | None, limit: int, offset: int) -> list[dict]:
    sql, params = "SELECT * FROM event_queue", []
    if status:
        sql += " WHERE status = %s"; params.append(status)
    with cursor() as cur:
        cur.execute(sql + " ORDER BY event_pk DESC LIMIT %s OFFSET %s", (*params, limit, offset))
        return [_load(r) for r in cur.fetchall()]


def list_runs(cur, event_pk: int) -> list[dict]:
    cur.execute("SELECT run_id, attempt, worker_id, status, error, result, started_at, finished_at "
                "FROM workflow_runs WHERE event_pk = %s ORDER BY run_id", (event_pk,))
    rows = cur.fetchall()
    for r in rows:
        if isinstance(r.get("result"), (str, bytes)):
            r["result"] = json.loads(r["result"])
    return rows


# ------------------------------------------------------------------ worker side
def claim_next(worker_id: str) -> dict | None:
    """Atomically claim one due event and open a run record."""
    with transaction() as cur:
        cur.execute("SELECT * FROM event_queue WHERE status = 'PENDING' AND next_attempt_at <= NOW(3) "
                    "ORDER BY next_attempt_at, event_pk LIMIT 1 FOR UPDATE SKIP LOCKED")
        row = cur.fetchone()
        if not row:
            return None
        cur.execute("UPDATE event_queue SET status = 'PROCESSING', locked_by = %s, locked_at = NOW(3), "
                    "attempts = attempts + 1 WHERE event_pk = %s", (worker_id, row["event_pk"]))
        row["attempts"] += 1
        cur.execute("INSERT INTO workflow_runs (event_pk, attempt, worker_id) VALUES (%s,%s,%s)",
                    (row["event_pk"], row["attempts"], worker_id))
        row["run_id"] = cur.lastrowid
        return _load(row)


def _finish_run(cur, run_id, status, error, result) -> None:
    cur.execute("UPDATE workflow_runs SET status = %s, error = %s, result = %s, finished_at = NOW(3) "
                "WHERE run_id = %s", (status, error, json.dumps(result, default=str) if result is not None else None,
                                      run_id))


def complete(event: dict, worker_id: str, result: dict | None) -> bool:
    with transaction() as cur:
        _finish_run(cur, event["run_id"], "SUCCEEDED", None, result)
        cur.execute("UPDATE event_queue SET status = 'COMPLETED', completed_at = NOW(3), last_error = NULL, "
                    "locked_by = NULL WHERE event_pk = %s AND status = 'PROCESSING' AND locked_by = %s",
                    (event["event_pk"], worker_id))
        return cur.rowcount == 1


def _insert_dlq(cur, event: dict, error: str) -> None:
    payload = event["payload"] if isinstance(event["payload"], dict) else json.loads(event["payload"])
    cur.execute("INSERT INTO dead_letter_events (event_pk, source, event_id, event_type, payload, attempts, last_error) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (event["event_pk"], event["source"], event["event_id"], event["event_type"],
                 json.dumps(payload, separators=(",", ":")), event["attempts"], error))


def fail(event: dict, worker_id: str, error: str, delay_seconds: float, dead: bool) -> str:
    """Record a failed attempt: either schedule a retry (PENDING + next_attempt_at) or dead-letter the event."""
    error = error[:1000]
    with transaction() as cur:
        _finish_run(cur, event["run_id"], "FAILED", error, None)
        if dead:
            cur.execute("UPDATE event_queue SET status = 'DEAD', last_error = %s, locked_by = NULL "
                        "WHERE event_pk = %s AND status = 'PROCESSING' AND locked_by = %s",
                        (error, event["event_pk"], worker_id))
            if cur.rowcount != 1:
                return "LOST_LOCK"
            _insert_dlq(cur, event, error)
            return "DEAD"
        cur.execute("UPDATE event_queue SET status = 'PENDING', last_error = %s, locked_by = NULL, "
                    "next_attempt_at = DATE_ADD(NOW(3), INTERVAL %s MICROSECOND) "
                    "WHERE event_pk = %s AND status = 'PROCESSING' AND locked_by = %s",
                    (error, int(delay_seconds * 1_000_000), event["event_pk"], worker_id))
        return "RETRY" if cur.rowcount == 1 else "LOST_LOCK"


def recover_stale(visibility_seconds: int) -> int:
    """Crash recovery: PROCESSING events whose worker vanished go back to PENDING (or to the DLQ if out of attempts).
    Re-running is safe because every handler is idempotent."""
    with transaction() as cur:
        cur.execute("SELECT * FROM event_queue WHERE status = 'PROCESSING' AND "
                    "locked_at < DATE_SUB(NOW(3), INTERVAL %s SECOND) FOR UPDATE SKIP LOCKED", (visibility_seconds,))
        rows = [_load(r) for r in cur.fetchall()]
        for r in rows:
            err = "Worker crashed or timed out while processing"
            cur.execute("UPDATE workflow_runs SET status = 'FAILED', error = %s, finished_at = NOW(3) "
                        "WHERE event_pk = %s AND status = 'RUNNING'", (err, r["event_pk"]))
            if r["attempts"] >= r["max_attempts"]:
                cur.execute("UPDATE event_queue SET status = 'DEAD', last_error = %s, locked_by = NULL "
                            "WHERE event_pk = %s", (err, r["event_pk"]))
                _insert_dlq(cur, r, err)
            else:
                cur.execute("UPDATE event_queue SET status = 'PENDING', last_error = %s, locked_by = NULL "
                            "WHERE event_pk = %s", (err, r["event_pk"]))
        return len(rows)


# ------------------------------------------------------------------ dead-letter handling
def list_dead_letters(status: str, limit: int, offset: int) -> list[dict]:
    with cursor() as cur:
        cur.execute("SELECT * FROM dead_letter_events WHERE status = %s ORDER BY dlq_id DESC LIMIT %s OFFSET %s",
                    (status, limit, offset))
        return [_load(r) for r in cur.fetchall()]


def resolve_dead_letter(dlq_id: int, user_id: int, replay: bool, note: str | None) -> dict:
    with transaction() as cur:
        cur.execute("SELECT * FROM dead_letter_events WHERE dlq_id = %s FOR UPDATE", (dlq_id,))
        d = cur.fetchone()
        if not d:
            raise NotFound("Dead-letter entry not found", "DLQ_NOT_FOUND")
        if d["status"] != "OPEN":
            raise Conflict(f"Dead-letter entry is already {d['status']}", "DLQ_ALREADY_RESOLVED")
        if replay:
            cur.execute("UPDATE event_queue SET status = 'PENDING', attempts = 0, next_attempt_at = NOW(3), "
                        "locked_by = NULL, last_error = NULL WHERE event_pk = %s AND status = 'DEAD'", (d["event_pk"],))
            if cur.rowcount != 1:
                raise Conflict("Event is no longer dead", "EVENT_NOT_DEAD")
        cur.execute("UPDATE dead_letter_events SET status = %s, resolved_by = %s, resolved_at = NOW(3), "
                    "resolution_note = %s WHERE dlq_id = %s",
                    ("REPLAYED" if replay else "DISCARDED", user_id, note, dlq_id))
        audit.log(user_id, "DLQ_REPLAYED" if replay else "DLQ_DISCARDED", "EVENT", str(d["event_pk"]),
                  {"dlq_id": dlq_id, "note": note}, cur=cur)
        return {"dlq_id": dlq_id, "event_pk": d["event_pk"], "status": "REPLAYED" if replay else "DISCARDED"}


# ------------------------------------------------------------------ notifications (idempotent via dedupe_key)
def notify(cur, user_id: int, title: str, body: str, dedupe_key: str | None) -> bool:
    cur.execute("INSERT IGNORE INTO notifications (user_id, title, body, dedupe_key) VALUES (%s,%s,%s,%s)",
                (user_id, title[:150], body[:500], dedupe_key))
    return cur.rowcount == 1


def list_notifications(user_id: int, limit: int) -> list[dict]:
    with cursor() as cur:
        cur.execute("SELECT notification_id, title, body, created_at, read_at FROM notifications "
                    "WHERE user_id = %s ORDER BY notification_id DESC LIMIT %s", (user_id, limit))
        return cur.fetchall()


def mark_read(user_id: int, notification_id: int) -> bool:
    with cursor() as cur:
        cur.execute("UPDATE notifications SET read_at = COALESCE(read_at, NOW(3)) "
                    "WHERE notification_id = %s AND user_id = %s", (notification_id, user_id))
        return cur.rowcount == 1
