import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.admin import router as admin_router
from app.api.ai import router as ai_router
from app.api.analytics import router as analytics_router
from app.api.growth import router as growth_router
from app.api.ai_actions import router as ai_actions_router, autopilot as template_autopilot_router
from app.api.onboarding import router as onboarding_router
from app.api.revenue_autopilot import router as revenue_autopilot_router
from app.api.review_engine import router as review_engine_router
from app.api.ai_coach import router as ai_coach_router
from app.api.auth import router as auth_router
from app.api.billing import payments as payments_router
from app.api.billing import router as billing_router
from app.api.broadcasts import router as broadcasts_router
from app.api.commerce import router as commerce_router
from app.api.contacts import router as contacts_router
from app.api.custom_replies import router as custom_replies_router
from app.api.developer import router as developer_router
from app.api.flows import router as flows_router
from app.api.followups import router as followups_router
from app.api.inbox import router as inbox_router
from app.api.integrations import hooks as hooks_router
from app.api.integrations import router as integrations_router
from app.api.meta_callbacks import router as meta_callbacks_router
from app.api.pipeline import router as pipeline_router
from app.api.public import router as public_router
from app.api.public_api import router as public_api_router
from app.api.segments import router as segments_router
from app.api.settings import router as settings_router
from app.api.site import router as site_router
from app.api.team import router as team_router
from app.api.team_hub import router as team_hub_router
from app.api.templates import router as templates_router
from app.api.voice import router as voice_router
from app.api.webhooks import router as webhooks_router
from app.api.whatsapp import router as whatsapp_router
from app.api.widgets import router as widgets_router
from app.api.workspace import router as workspace_router
from app.core.config import get_settings
from app.db import session as db_session
from app.services import outbound_webhooks, scheduler
from app.services.whatsapp import graph

settings = get_settings()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not settings.encryption_key:
        log.warning("ENCRYPTION_KEY is not set — connecting WhatsApp numbers / storing integration secrets will fail.")
    if settings.is_production and not settings.public_base_url:
        log.warning("PUBLIC_BASE_URL is not set — webhook URLs shown in the dashboard are derived from request headers.")
    scheduler.start()
    yield
    await scheduler.stop()
    await outbound_webhooks.drain()
    await graph.close_http()
    await db_session.engine.dispose()


app = FastAPI(
    title="WhatsApp Automation API", version="1.0.0", lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs", redoc_url=None, openapi_url=None if settings.is_production else "/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for r in (auth_router, contacts_router, followups_router, templates_router, broadcasts_router, flows_router, custom_replies_router, settings_router, workspace_router, whatsapp_router,
          inbox_router, segments_router, ai_router, widgets_router, developer_router, integrations_router, team_router, team_hub_router, analytics_router, growth_router, ai_actions_router, template_autopilot_router, onboarding_router, pipeline_router, billing_router, payments_router, commerce_router, admin_router, revenue_autopilot_router, review_engine_router, ai_coach_router, voice_router):
    app.include_router(r, prefix="/api")
# Public surfaces (no login): Meta webhooks, provider hooks, widget script/beacons, and the API-key REST API.
for r in (webhooks_router, meta_callbacks_router, hooks_router, public_router, public_api_router, site_router):
    app.include_router(r, prefix="/api")


@app.get("/api/health")
async def health():
    """Liveness + database reachability (Railway health check)."""
    try:
        async with db_session.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        return JSONResponse(status_code=503, content={"status": "degraded", "database": "unreachable"})
    return {"status": "ok"}
