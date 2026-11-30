import logging
from collections import deque
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from app.api.deps import CurrentUser, require_roles
from app.config import database
from app.config.settings import get_settings
from app.graph.checkpoints import checkpoints
from app.models.schemas import ClassifyRequest
from app.graph.nodes import classify_message
from app.repositories import audit
from app.utils.helpers import api_response

router = APIRouter(tags=["System"])
logger = logging.getLogger(__name__)


@router.get("/health")
def health():
    db_ok = database.ping()
    cp_ok = checkpoints.saver is not None
    ok = db_ok and cp_ok
    body = api_response(ok, "healthy" if ok else "degraded",
                        {"database": "up" if db_ok else "down", "checkpointer": "up" if cp_ok else "down",
                         "model": get_settings().gemini_model})
    return JSONResponse(body, status_code=200 if ok else 503)


@router.get("/logs")
def logs(source: str = Query("audit", pattern="^(audit|app)$"), limit: int = Query(50, ge=1, le=500),
         offset: int = Query(0, ge=0), entity_type: str | None = Query(None, max_length=40),
         user: CurrentUser = Depends(require_roles("ADMIN"))):
    """ADMIN only. source=audit -> audit_logs table; source=app -> tail of the application log file."""
    if source == "audit":
        return api_response(True, "Audit logs", audit.list_logs(limit, offset, entity_type))
    path = Path(get_settings().log_file)
    lines = list(deque(path.open(encoding="utf-8", errors="replace"), maxlen=limit)) if path.exists() else []
    return api_response(True, "Application log tail", [l.rstrip("\n") for l in lines])


@router.post("/agent/classify", tags=["Agent"])
def classify(body: ClassifyRequest, user: CurrentUser = Depends(require_roles("CUSTOMER", "MANAGER", "ADMIN"))):
    """Optional helper: Gemini maps free text to an intent label. It only SUGGESTS an intent - it executes nothing."""
    return api_response(True, "Intent classified", {"intent": classify_message(body.message)})
