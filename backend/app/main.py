
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api.agents import router as agents_router
from app.api.auth import router as auth_router
from app.api.browser_capture import router as browser_capture_router
from app.api.business import router as business_router
from app.api.dashboard import router as dashboard_router
from app.api.deals import router as deals_router
from app.api.command import router as command_router
from app.api.goals import router as goals_router
from app.api.desktop import router as desktop_router
from app.api.operator import router as operator_router
from app.api.lead_finder import router as lead_finder_router
from app.api.lead_hunter import router as lead_hunter_router
from app.api.first_emails import router as first_emails_router
from app.api.followups import router as followups_router
from app.api.decision_makers import router as decision_makers_router
from app.api.inbox import router as inbox_router
from app.api.integrations import router as integrations_router
from app.api.lead_scoring import router as lead_scoring_router
from app.api.leads import router as leads_router
from app.api.missions import router as missions_router
from app.api.onboarding import router as onboarding_router
from app.api.os_actions import router as os_actions_router
from app.api.outreach import router as outreach_router
from app.api.voice import router as voice_router
from app.api.focus import router as focus_router
from app.api.voice_os import router as voice_os_router
from app.db.schema import initialize_database
from app.services import auto_send, followup_service, lead_scoring_line
from app.services.agent_runtime import run_agent_scheduler
from app.services.agent_service import ensure_builtin_team
from app.services.operator_agent import recover_interrupted as recover_operator_tasks
from app.services.tunnel_service import stop as stop_tunnel
from app.services.lead_hunter_service import recover_interrupted as recover_lead_hunts
from app.services.prospecting_autopilot_service import run_due_autopilot_loop


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Apply additive schema updates before Harvey begins serving requests."""

    initialize_database()
    ensure_builtin_team()
    recover_operator_tasks()
    recover_lead_hunts()
    lead_scoring_line.resume()
    autopilot_task = asyncio.create_task(run_due_autopilot_loop())
    agents_task = asyncio.create_task(run_agent_scheduler())
    live_task = asyncio.create_task(followup_service.run_live_watch())    # emails sent from Outlook show up live
    first_task = asyncio.create_task(auto_send.run_loop())    # checked leads get their first email, when the owner switched it on
    try:
        yield
    finally:
        for task in (autopilot_task, agents_task, live_task, first_task):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        stop_tunnel()

app = FastAPI(
    title="Harvey",
    description="The Nova Tek's AI Business Operating System",
    version="0.1.0",
    lifespan=lifespan,
)

# The dashboard normally shares this origin. These local-only origins also
# support a temporary editor preview without exposing the API cross-site.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(agents_router)
app.include_router(auth_router)
app.include_router(browser_capture_router)
app.include_router(business_router)
app.include_router(dashboard_router)
app.include_router(desktop_router)
app.include_router(operator_router)
app.include_router(lead_hunter_router)
app.include_router(followups_router)
app.include_router(first_emails_router)
app.include_router(inbox_router)
app.include_router(decision_makers_router)
app.include_router(lead_scoring_router)
app.include_router(lead_finder_router)
app.include_router(deals_router)
app.include_router(goals_router)
app.include_router(command_router)
app.include_router(integrations_router)
app.include_router(leads_router)
app.include_router(missions_router)
app.include_router(onboarding_router)
app.include_router(os_actions_router)
app.include_router(outreach_router)
app.include_router(voice_router)
app.include_router(focus_router)
app.include_router(voice_os_router)


@app.get("/")
async def home():
    return {
        "agent": "Harvey",
        "company": "The Nova Tek",
        "status": "online",
        "message": "Harvey is ready to operate.",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "agent": "Harvey",
        "backend": "operational"
    }


FRONTEND_DIRECTORY = Path(__file__).resolve().parents[2] / "frontend"
app.mount(
    "/dashboard",
    StaticFiles(directory=FRONTEND_DIRECTORY, html=True),
    name="dashboard",
)
