"""Durable LangGraph checkpointing in MySQL (langgraph-checkpoint-mysql / PyMySQLSaver).

Paused (awaiting-approval) workflows survive API restarts because their full state lives in MySQL."""
import logging
from contextlib import ExitStack
from urllib.parse import quote_plus

from app.config.settings import get_settings

logger = logging.getLogger(__name__)


class CheckpointManager:
    def __init__(self) -> None:
        self._stack = ExitStack()
        self.saver = None

    def start(self):
        s = get_settings()
        if s.checkpoint_backend == "memory":
            from langgraph.checkpoint.memory import InMemorySaver
            logger.warning("Using IN-MEMORY checkpoints: pending approvals are LOST on restart (dev only)")
            self.saver = InMemorySaver()
            return self.saver
        from langgraph.checkpoint.mysql.pymysql import PyMySQLSaver
        uri = (f"mysql://{quote_plus(s.mysql_user)}:{quote_plus(s.mysql_password)}"
               f"@{s.mysql_host}:{s.mysql_port}/{s.mysql_database}")
        self.saver = self._stack.enter_context(PyMySQLSaver.from_conn_string(uri))
        self.saver.setup()   # creates checkpoint tables if missing
        logger.info("MySQL checkpointer ready")
        return self.saver

    def stop(self) -> None:
        self._stack.close()
        self.saver = None


checkpoints = CheckpointManager()
