import logging

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, get_current_user, require_roles
from app.config.database import cursor
from app.models.schemas import DiscardRequest
from app.repositories import events
from app.utils.exceptions import NotFound
from app.utils.helpers import api_response

router = APIRouter(tags=["Events & Notifications"])
logger = logging.getLogger(__name__)
admin = require_roles("ADMIN")


@router.get("/events/dead-letters")
def dead_letters(status: str = Query("OPEN", pattern="^(OPEN|REPLAYED|DISCARDED)$"), limit: int = Query(50, ge=1, le=200),
                 offset: int = Query(0, ge=0), user: CurrentUser = Depends(admin)):
    return api_response(True, "Dead-letter events", events.list_dead_letters(status, limit, offset))


@router.post("/events/dead-letters/{dlq_id}/replay")
def replay(dlq_id: int, user: CurrentUser = Depends(admin)):
    """Re-queue a dead event with a fresh attempt budget. Safe: handlers are idempotent."""
    return api_response(True, "Event re-queued", events.resolve_dead_letter(dlq_id, user.user_id, True, None))


@router.post("/events/dead-letters/{dlq_id}/discard")
def discard(dlq_id: int, body: DiscardRequest, user: CurrentUser = Depends(admin)):
    return api_response(True, "Dead-letter entry discarded", events.resolve_dead_letter(dlq_id, user.user_id, False, body.note))


@router.get("/events")
def list_events(status: str | None = Query(None, pattern="^(PENDING|PROCESSING|COMPLETED|DEAD)$"),
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), user: CurrentUser = Depends(admin)):
    return api_response(True, "Events", events.list_events(status, limit, offset))


@router.get("/events/{event_pk}")
def event_detail(event_pk: int, user: CurrentUser = Depends(admin)):
    with cursor() as cur:
        ev = events.get(cur, event_pk)
        if not ev:
            raise NotFound("Event not found", "EVENT_NOT_FOUND")
        ev["runs"] = events.list_runs(cur, event_pk)
    return api_response(True, "Event", ev)


@router.get("/notifications")
def my_notifications(limit: int = Query(50, ge=1, le=200), user: CurrentUser = Depends(get_current_user)):
    return api_response(True, "Notifications", events.list_notifications(user.user_id, limit))


@router.post("/notifications/{notification_id}/read")
def read_notification(notification_id: int, user: CurrentUser = Depends(get_current_user)):
    if not events.mark_read(user.user_id, notification_id):
        raise NotFound("Notification not found", "NOTIFICATION_NOT_FOUND")
    return api_response(True, "Marked as read")
