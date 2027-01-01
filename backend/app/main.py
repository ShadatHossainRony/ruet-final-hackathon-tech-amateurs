from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import get_settings
from app.db.session import engine
from app.errors import add_error_handlers
from app.events.router import router as events_router
from app.logs import setup_logging
from app.portal.health import router as health_router
from app.portal.router import router as portal_router

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    setup_logging(settings.log_level)
    yield
    await engine.dispose()


in_development = settings.app_env == "development"
app = FastAPI(
    title="Golden Hour",
    lifespan=lifespan,
    docs_url="/api/docs" if in_development else None,
    redoc_url=None,
    openapi_url="/api/openapi.json" if in_development else None,
)
add_error_handlers(app)
app.include_router(events_router)
app.include_router(health_router, prefix="/api")
app.include_router(portal_router, prefix="/api")
