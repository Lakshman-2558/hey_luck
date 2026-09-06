from contextlib import asynccontextmanager
from fastapi import FastAPI

from backend.api.routes import chat, health
from backend.core.logging import get_logger, setup_logging
from backend.services.reminder_service import ReminderService

setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan managing startup recovery and service teardown."""
    try:
        service = ReminderService.get_instance()
        missed = service.startup_recovery()
        if missed:
            logger.info("[STARTUP] Recovered %d missed reminders from offline downtime.", len(missed))
    except Exception as exc:
        logger.error("[STARTUP] Failed during reminder startup recovery: %s", exc)
    yield
    try:
        service = ReminderService.get_instance()
        service.stop_scheduler()
    except Exception as exc:
        logger.warning("[SHUTDOWN] Failed stopping reminder scheduler: %s", exc)


app = FastAPI(
    title="Hey Luck API",
    description="Phase 1 brain: stateless chat powered by Gemini.",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(health.router)
app.include_router(chat.router)

