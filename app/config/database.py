"""MySQL connectivity (mysql-connector-python): pooling, helpers, schema bootstrap."""
import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import mysql.connector
from mysql.connector import pooling

from app.config.settings import get_settings
from app.utils.exceptions import DatabaseError

logger = logging.getLogger(__name__)
SCHEMA_FILE = Path(__file__).resolve().parents[2] / "sql" / "schema.sql"

_pool: pooling.MySQLConnectionPool | None = None
_pool_lock = threading.Lock()


def _conn_kwargs(with_database: bool = True) -> dict:
    s = get_settings()
    kw = dict(host=s.mysql_host, port=s.mysql_port, user=s.mysql_user, password=s.mysql_password,
              charset="utf8mb4", autocommit=True, connection_timeout=10)
    if with_database:
        kw["database"] = s.mysql_database
    return kw


def get_pool() -> pooling.MySQLConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = pooling.MySQLConnectionPool(
                    pool_name="banking_pool", pool_size=get_settings().mysql_pool_size,
                    pool_reset_session=True, **_conn_kwargs())
    return _pool


@contextmanager
def _connection() -> Iterator:
    try:
        conn = get_pool().get_connection()
    except mysql.connector.Error as exc:
        logger.error("Could not obtain DB connection: %s", exc)
        raise DatabaseError("Database is currently unavailable") from exc
    try:
        yield conn
    finally:
        conn.close()  # returns to pool


@contextmanager
def cursor() -> Iterator:
    """Autocommit cursor for reads / single statements. Yields a dict cursor."""
    with _connection() as conn:
        cur = conn.cursor(dictionary=True)
        try:
            yield cur
        except mysql.connector.IntegrityError:
            raise  # callers translate constraint violations into business errors
        except mysql.connector.Error as exc:
            logger.error("DB error: %s", exc)
            raise DatabaseError() from exc
        finally:
            cur.close()


@contextmanager
def transaction() -> Iterator:
    """Explicit ACID transaction. Commits on success, rolls back on ANY exception."""
    with _connection() as conn:
        cur = conn.cursor(dictionary=True)
        try:
            conn.start_transaction()
            yield cur
            conn.commit()
        except mysql.connector.IntegrityError:
            conn.rollback()
            raise
        except mysql.connector.Error as exc:
            conn.rollback()
            logger.error("DB error (rolled back): %s", exc)
            raise DatabaseError() from exc
        except BaseException:
            conn.rollback()
            raise
        finally:
            cur.close()


@contextmanager
def named_lock(name: str, timeout: int = 10) -> Iterator[None]:
    """Cross-process mutex (MySQL GET_LOCK). Serialises approval resumes per workflow, even with many workers."""
    from app.utils.exceptions import Conflict
    with _connection() as conn:
        cur = conn.cursor()
        try:
            cur.execute("SELECT GET_LOCK(%s, %s)", (name[:64], timeout))
            if cur.fetchone()[0] != 1:
                raise Conflict("Another approval for this request is in progress, retry shortly", "LOCK_TIMEOUT")
            try:
                yield
            finally:
                cur.execute("SELECT RELEASE_LOCK(%s)", (name[:64],))
                cur.fetchone()
        except mysql.connector.Error as exc:
            logger.error("Named lock error: %s", exc)
            raise DatabaseError() from exc
        finally:
            cur.close()


def init_database() -> None:
    """Create the database (if permitted) and all tables. Idempotent."""
    s = get_settings()
    try:
        conn = mysql.connector.connect(**_conn_kwargs(with_database=False))
        try:
            cur = conn.cursor()
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{s.mysql_database}` "
                        "CHARACTER SET utf8mb4")   # server-default collation: keeps the LangGraph checkpoint tables consistent
            cur.close()
        finally:
            conn.close()
        sql = "\n".join(l for l in SCHEMA_FILE.read_text().splitlines() if not l.strip().startswith("--"))
        with cursor() as cur:
            for stmt in (p.strip() for p in sql.split(";")):
                if stmt:
                    cur.execute(stmt)
        logger.info("Database schema ready (%s)", s.mysql_database)
    except mysql.connector.Error as exc:
        logger.critical("Database initialisation failed: %s", exc)
        raise


def ping() -> bool:
    try:
        with cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            return cur.fetchone()["ok"] == 1
    except Exception:  # noqa: BLE001
        return False
