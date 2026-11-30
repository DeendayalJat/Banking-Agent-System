import hashlib
import json
import logging
import re

import mysql.connector
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.agents.automation_agent import supported_types
from app.config.database import cursor, transaction
from app.config.settings import get_settings
from app.models.schemas import WebhookEvent
from app.repositories import events
from app.security import webhook
from app.utils.exceptions import BankingError, Conflict, ValidationFailed
from app.utils.helpers import api_response

router = APIRouter(prefix="/webhooks", tags=["Webhooks"])
logger = logging.getLogger(__name__)
SOURCE_RE = re.compile(r"^[a-z0-9][a-z0-9_\-]{1,49}$")


def _ingest(source: str, ev: WebhookEvent) -> JSONResponse:
    phash = hashlib.sha256(json.dumps({"t": ev.event_type, "d": ev.data}, sort_keys=True,
                                      separators=(",", ":")).encode()).hexdigest()
    try:
        with transaction() as cur:
            pk = events.enqueue(cur, source, ev.event_id, ev.event_type, ev.data, phash,
                                get_settings().event_max_attempts)
        logger.info("Webhook %s/%s queued as event %s (%s)", source, ev.event_id, pk, ev.event_type)
        return JSONResponse(api_response(True, "Event accepted", {"event_pk": pk, "status": "QUEUED",
                                                                   "duplicate": False}), status_code=202)
    except mysql.connector.IntegrityError:        # UNIQUE(source, event_id): a redelivery
        with cursor() as cur:
            ex = events.get_by_source_id(cur, source, ev.event_id)
        if ex is None:
            raise
        if ex["payload_hash"] != phash:
            raise Conflict("event_id was already used with a different payload", "EVENT_ID_REUSED")
        logger.info("Duplicate webhook %s/%s ignored (event %s is %s)", source, ev.event_id, ex["event_pk"], ex["status"])
        return JSONResponse(api_response(True, "Duplicate delivery ignored", {"event_pk": ex["event_pk"],
                                                                              "status": ex["status"], "duplicate": True}))


@router.post("/{source}", status_code=202)
async def receive_webhook(source: str, request: Request):
    """Authenticated (HMAC) webhook receiver. Persists the event, acknowledges immediately (202) and lets the
    worker execute the workflow asynchronously. Re-sending the same event_id is safe."""
    s = get_settings()
    if len(s.webhook_secret) < 16:
        raise BankingError("Webhooks are not configured on this server", "WEBHOOKS_DISABLED", 503)
    if not SOURCE_RE.match(source):
        raise ValidationFailed("Invalid webhook source", "INVALID_SOURCE")
    raw = await request.body()
    if len(raw) > s.webhook_max_body_bytes:
        raise BankingError("Payload too large", "PAYLOAD_TOO_LARGE", 413)
    webhook.verify(raw, request.headers)                       # 401 on bad/missing/stale signature
    try:
        ev = WebhookEvent.model_validate_json(raw)
    except ValidationError as exc:
        raise ValidationFailed("Invalid event: " + "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                                                              for e in exc.errors()[:5]), "INVALID_EVENT")
    if ev.event_type not in supported_types():
        raise ValidationFailed(f"Unsupported event_type. Supported: {', '.join(supported_types())}", "UNSUPPORTED_EVENT_TYPE")
    return await run_in_threadpool(_ingest, source, ev)
