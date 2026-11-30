"""Queue consumer with retry (exponential backoff + jitter), permanent-vs-transient classification,
orphan recovery and dead-lettering."""
import logging
import os
import random
import socket
import threading
import time
import uuid

from app.config.settings import get_settings
from app.graph.automation_workflow import run as run_event_workflow
from app.repositories import events
from app.utils.exceptions import BankingError

logger = logging.getLogger(__name__)


def is_transient(exc: Exception) -> bool:
    """Business/validation errors (4xx) will fail identically every time => dead-letter at once.
    Database outages, 5xx and unexpected errors may heal => retry."""
    return exc.http_status >= 500 if isinstance(exc, BankingError) else True


def retry_delay(attempt: int) -> float:
    s = get_settings()
    delay = min(s.event_retry_cap_seconds, s.event_retry_base_seconds * (2 ** max(attempt - 1, 0)))
    return delay * random.uniform(0.5, 1.0)          # jitter avoids thundering herds


class EventWorker:
    def __init__(self) -> None:
        self.worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"[:64]
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if not get_settings().event_worker_enabled:
            logger.info("Event worker disabled (EVENT_WORKER_ENABLED=false)")
            return
        self._thread = threading.Thread(target=self._loop, name="event-worker", daemon=True)
        self._thread.start()
        logger.info("Event worker %s started", self.worker_id)

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)
            logger.info("Event worker stopped")

    def _loop(self) -> None:
        s, last_recovery = get_settings(), 0.0
        while not self._stop.is_set():
            busy = False
            try:
                if time.monotonic() - last_recovery > 30:
                    last_recovery = time.monotonic()
                    n = events.recover_stale(s.event_visibility_timeout_seconds)
                    if n:
                        logger.warning("Recovered %d orphaned event(s)", n)
                busy = self.run_once()
            except Exception:  # noqa: BLE001  the loop must survive DB blips
                logger.exception("Event worker loop error")
            if not busy:
                self._stop.wait(s.event_poll_seconds)

    def run_once(self) -> bool:
        """Claim and process one due event. Returns False when the queue has nothing due."""
        event = events.claim_next(self.worker_id)
        if not event:
            return False
        self._process(event)
        return True

    def _process(self, event: dict) -> None:
        tag = f"event {event['event_pk']} ({event['event_type']}, attempt {event['attempts']}/{event['max_attempts']})"
        try:
            result = run_event_workflow(event)
        except Exception as exc:  # noqa: BLE001
            transient = is_transient(exc)
            dead = (not transient) or event["attempts"] >= event["max_attempts"]
            delay = 0.0 if dead else retry_delay(event["attempts"])
            outcome = events.fail(event, self.worker_id, f"{type(exc).__name__}: {exc}", delay, dead)
            if outcome == "DEAD":
                logger.error("%s -> DEAD-LETTERED (%s): %s", tag, "retries exhausted" if transient else "permanent error", exc)
            else:
                logger.warning("%s failed (%s); outcome=%s, retry in %.1fs", tag, exc, outcome, delay)
            return
        if events.complete(event, self.worker_id, result):
            logger.info("%s -> COMPLETED", tag)
        else:
            logger.warning("%s finished but its lock was lost (another worker took over); result discarded", tag)
