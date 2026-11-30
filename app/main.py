import logging
import time
from pathlib import Path
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import (account_routes, approval_routes, auth_routes, event_routes, system_routes,
                     transaction_routes, webhook_routes)
from app.automation.worker import EventWorker
from app.config import database
from app.config.settings import get_settings
from app.graph import workflow
from app.graph.checkpoints import checkpoints
from app.security.bootstrap import seed_staff_users
from app.utils.exceptions import BankingError
from app.utils.helpers import api_response
from app.utils.logging_config import setup_logging

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_for_runtime()
    database.init_database()
    seed_staff_users()
    workflow.init_graph(checkpoints.start())
    worker = app.state.event_worker = EventWorker()
    worker.start()          # no-op when EVENT_WORKER_ENABLED=false
    logger.info("%s started (env=%s, model=%s, checkpoints=%s)", settings.app_name, settings.environment,
                settings.gemini_model, settings.checkpoint_backend)
    try:
        yield
    finally:
        worker.stop()       # stop consuming BEFORE the checkpointer goes away
        checkpoints.stop()
        logger.info("Shutdown complete")


app = FastAPI(title=get_settings().app_name, version="1.0.0", lifespan=lifespan,
              description="LangGraph + Gemini banking agents with mandatory dual human approval.")

for r in (auth_routes.router, account_routes.router, transaction_routes.router, approval_routes.router,
          system_routes.router, webhook_routes.router, event_routes.router):
    app.include_router(r)


app.mount("/ui", StaticFiles(directory=Path(__file__).resolve().parents[1] / "frontend", html=True), name="ui")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/ui/")


@app.middleware("http")
async def access_log(request: Request, call_next):
    rid = uuid.uuid4().hex[:12]
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:  # noqa: BLE001
        logger.exception("[%s] unhandled error on %s %s", rid, request.method, request.url.path)
        raise
    logger.info("[%s] %s %s -> %s (%.0f ms)", rid, request.method, request.url.path, response.status_code,
                (time.perf_counter() - start) * 1000)
    response.headers["X-Request-ID"] = rid
    return response


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    err = {"code": code, "message": message}
    if details:
        err["details"] = details
    return JSONResponse(api_response(False, message, None, err), status_code=status)


@app.exception_handler(BankingError)
async def banking_error_handler(_: Request, exc: BankingError):
    return _error(exc.http_status, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
async def validation_handler(_: Request, exc: RequestValidationError):
    details = [{"field": ".".join(str(p) for p in e["loc"] if p != "body"), "issue": e["msg"]} for e in exc.errors()]
    return _error(422, "VALIDATION_ERROR", "Request validation failed", details)


@app.exception_handler(StarletteHTTPException)
async def http_handler(_: Request, exc: StarletteHTTPException):
    return _error(exc.status_code, "HTTP_ERROR", str(exc.detail))


@app.exception_handler(Exception)
async def unhandled_handler(_: Request, exc: Exception):
    logger.exception("Unhandled exception")
    return _error(500, "INTERNAL_ERROR", "An unexpected error occurred")
