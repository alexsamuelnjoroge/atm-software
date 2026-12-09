"""Application factory. Run with:

    uvicorn atm_platform.main:create_app --factory --reload
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from . import __version__
from .alerts import evaluate_alerts
from .auth import purge_expired_sessions
from .auth_routes import router as auth_router
from .config import Settings
from .db import Base, make_engine, utcnow
from .models import User
from .routes import router

logger = logging.getLogger("atm_platform")


def _run_alert_check(app: FastAPI) -> None:
    with app.state.sessionmaker() as session:
        now = utcnow()
        result = evaluate_alerts(session, app.state.settings, now)
        purge_expired_sessions(session, app.state.settings, now)
    if result.opened or result.resolved:
        logger.info("Alerts: %d opened, %d updated, %d resolved", result.opened, result.updated, result.resolved)


async def _alert_loop(app: FastAPI, interval: int) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(_run_alert_check, app)
        except Exception:  # keep the loop alive; the next run may succeed
            logger.exception("Alert evaluation failed")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    engine = make_engine(settings.database_url)
    # Schema migrations (Alembic) come before the first pilot; create_all is fine for now.
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as session:
        if session.scalar(select(User.id).limit(1)) is None:
            logger.warning(
                "No users yet. Create the first admin with: "
                "atm-manage create-user --email you@example.com --name 'Your Name' --role admin"
            )

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        task = None
        if settings.alert_check_interval_seconds > 0:
            task = asyncio.create_task(_alert_loop(app, settings.alert_check_interval_seconds))
        yield
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        engine.dispose()

    app = FastAPI(title="ATM Platform", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.sessionmaker = sessionmaker(engine, expire_on_commit=False)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router)
    app.include_router(router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
