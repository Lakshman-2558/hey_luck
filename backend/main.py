"""FastAPI Application entrypoint with Wi-Fi mobile client support."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import auth, browser, chat, devices, health, mcp, mobile, platform, security_routes, sessions, stream, visualizations, voice
from backend.core.config import get_settings
from backend.core.logging import get_logger, setup_logging
from backend.core.network import get_wifi_ip
from backend.memory.managers.chat_orchestrator import get_chat_orchestrator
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
    try:
        orchestrator = get_chat_orchestrator()
        reconciled = orchestrator.task_state_manager.reconcile_interrupted_tasks()
        if reconciled:
            logger.warning(
                "[STARTUP] Marked %d interrupted task(s) from prior run as failed (needs reconciliation).",
                len(reconciled),
            )
    except Exception as exc:
        logger.error("[STARTUP] Failed during task crash reconciliation: %s", exc)
    try:
        from backend.browser.session_manager import get_browser_session_manager
        br_reconciled = get_browser_session_manager().reconcile_interrupted_tasks()
        if br_reconciled:
            logger.info(
                "[STARTUP] Safely reconciled %d persisted browser session(s) for restart recovery.",
                len(br_reconciled),
            )
    except Exception as exc:
        logger.error("[STARTUP] Failed during browser session startup reconciliation: %s", exc)
    try:
        cfg = get_settings()
        if cfg.mcp_enabled:
            from backend.mcp.client import MCPClientManager
            orchestrator = get_chat_orchestrator()
            mcp_mgr = MCPClientManager.get_instance(registry=orchestrator._tool_registry)
            mcp_statuses = mcp_mgr.load_config_file(cfg.mcp_servers_config_path, connect_enabled=True)
            if mcp_statuses:
                logger.info("[STARTUP] Loaded %d MCP server config(s).", len(mcp_statuses))
    except Exception as exc:
        logger.error("[STARTUP] Failed loading MCP server configuration: %s", exc)
    yield
    try:
        from backend.mcp.client import MCPClientManager
        MCPClientManager.get_instance().shutdown()
    except Exception as exc:
        logger.warning("[SHUTDOWN] Failed shutting down MCP client manager: %s", exc)
    try:
        service = ReminderService.get_instance()
        service.stop_scheduler()
    except Exception as exc:
        logger.warning("[SHUTDOWN] Failed stopping reminder scheduler: %s", exc)


app = FastAPI(
    title="Hey Luck API",
    description="Hey Luck AI Assistant & Computer Agent API.",
    version="0.2.0",
    lifespan=lifespan,
)

# -----------------------------------------------------------------------------
# Scoped CORS Configuration for Wi-Fi Mobile Client (Rule 12 & Security)
# -----------------------------------------------------------------------------
settings = get_settings()
wifi_ip = get_wifi_ip()
allowed_origins = [
    "http://localhost",
    "http://localhost:8000",
    "http://localhost:5173",
    "http://127.0.0.1",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:5173",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
]
if wifi_ip and wifi_ip != "127.0.0.1":
    allowed_origins.extend([
        f"http://{wifi_ip}",
        f"http://{wifi_ip}:{settings.hey_luck_port}",
        f"http://{wifi_ip}:{settings.api_port}",
    ])

if settings.cors_origins:
    for origin in settings.cors_origins.split(","):
        clean_origin = origin.strip()
        if clean_origin and clean_origin not in allowed_origins:
            allowed_origins.append(clean_origin)

# Regex matching local private network subnets (RFC 1918)
LOCAL_NETWORK_ORIGIN_REGEX = (
    r"^https?://(localhost|127\.0\.0\.1|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})(:\d+)?$"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=LOCAL_NETWORK_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

# -----------------------------------------------------------------------------
# API Routers
# -----------------------------------------------------------------------------
app.include_router(health.router)
app.include_router(auth.router)
app.include_router(browser.router)
app.include_router(browser.extension_ws_router)
app.include_router(devices.router)
app.include_router(chat.router)
app.include_router(mcp.router)
app.include_router(sessions.router)
app.include_router(platform.router)
app.include_router(mobile.router)
app.include_router(security_routes.router)
app.include_router(stream.router)
app.include_router(visualizations.router)
app.include_router(voice.router)

# -----------------------------------------------------------------------------
# Desktop Web UI Bundle Mounting (served when frontend/desktop/dist is built)
# -----------------------------------------------------------------------------
DESKTOP_DIST_DIR = Path(__file__).resolve().parents[1] / "frontend" / "desktop" / "dist"
app.mount(
    "/assets",
    StaticFiles(directory=str(DESKTOP_DIST_DIR / "assets"), check_dir=False),
    name="desktop_assets",
)


@app.get("/desktop")
@app.get("/desktop/")
async def get_desktop_page():
    """Serves the compiled Hey Luck React desktop frontend when built."""
    index_path = DESKTOP_DIST_DIR / "index.html"
    if index_path.exists():
        return FileResponse(
            str(index_path),
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return JSONResponse(
        {"status": "error", "message": "Desktop frontend build not found. Run npm run build in frontend/desktop."},
        status_code=404,
    )


@app.get("/favicon.ico", include_in_schema=False)
async def get_favicon():
    """Serve desktop icon if present to avoid 404 noise in browser logs."""
    ico_path = Path(__file__).resolve().parents[1] / "frontend" / "desktop" / "src-tauri" / "icons" / "icon.ico"
    if ico_path.exists():
        return FileResponse(str(ico_path), media_type="image/x-icon")
    return JSONResponse({"status": "not_found"}, status_code=404)

# -----------------------------------------------------------------------------
# Mobile Client Web App Mounting
# -----------------------------------------------------------------------------
MOBILE_DIR = Path(__file__).resolve().parents[1] / "frontend" / "mobile"
if not MOBILE_DIR.exists():
    MOBILE_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/mobile/static", StaticFiles(directory=str(MOBILE_DIR)), name="mobile_static")


@app.get("/mobile")
async def get_mobile_page():
    """Serves the Hey Luck Mobile Web / PWA client."""
    index_path = MOBILE_DIR / "index.html"
    if index_path.exists():
        return FileResponse(
            str(index_path),
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Pragma": "no-cache",
                "Expires": "0",
            },
        )
    return JSONResponse(
        {"status": "error", "message": "Mobile client assets not found. Please build frontend/mobile."},
        status_code=404,
    )
