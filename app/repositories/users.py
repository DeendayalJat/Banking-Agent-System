import mysql.connector

from app.config.database import cursor
from app.utils.exceptions import Conflict


def create(username: str, password_hash: str, role: str = "CUSTOMER") -> int:
    try:
        with cursor() as cur:
            cur.execute("INSERT INTO users (username, password_hash, role) VALUES (%s,%s,%s)",
                        (username, password_hash, role))
            return cur.lastrowid
    except mysql.connector.IntegrityError:
        raise Conflict("Username is already taken", "USERNAME_TAKEN")


def get_by_username(username: str) -> dict | None:
    with cursor() as cur:
        cur.execute("SELECT * FROM users WHERE username = %s", (username,))
        return cur.fetchone()


def get_by_id(user_id: int, cur=None) -> dict | None:
    if cur is not None:
        cur.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
        return cur.fetchone()
    with cursor() as c:
        c.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
        return c.fetchone()
