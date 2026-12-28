from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from packline import __version__
from packline.api import base_views, datasets, pipelines
from packline.config import Settings
from packline.db import Database
from packline.errors import PacklineError
from packline.storage import Storage


def create_app(settings: Settings | None = None) -> FastAPI:
    """Application factory: ``uvicorn --factory packline.main:create_app``."""
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.database = Database(settings.database_url)
        app.state.storage = Storage(settings.data_dir, app.state.database.engine)
        app.state.database.create_tables()
        yield
        app.state.database.dispose()

    app = FastAPI(
        title="Packline",
        description="Dataset packages in, versioned base views out.",
        version=__version__,
        lifespan=lifespan,
    )
    app.add_exception_handler(PacklineError, _handle_error)
    app.include_router(datasets.router)
    app.include_router(pipelines.router)
    app.include_router(base_views.router)

    @app.get("/health", tags=["health"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app


def _handle_error(_request: Request, exc: PacklineError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message, "details": exc.details}},
    )
