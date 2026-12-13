"""FastAPI application factory and Uvicorn entrypoint for SignalSense AI."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.endpoints.health import root_router
from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.lifecycle import lifespan
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware


def create_app(settings: Settings | None = None) -> FastAPI:
    """Construct and configure an isolated FastAPI application instance."""
    app_settings = settings or get_settings()

    application = FastAPI(
        title=app_settings.api_title,
        description=(
            "Incident-aware telemetry intelligence, cost optimisation, and policy-control API "
            "for SignalSense AI."
        ),
        version=app_settings.app_version,
        debug=app_settings.debug,
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    application.state.settings = app_settings

    application.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins,
        allow_credentials=app_settings.cors_allow_credentials,
        allow_methods=app_settings.cors_allow_methods,
        allow_headers=app_settings.cors_allow_headers,
        expose_headers=[REQUEST_ID_HEADER],
    )
    application.add_middleware(RequestContextMiddleware)

    register_exception_handlers(application)

    application.include_router(root_router)
    application.include_router(api_v1_router, prefix=app_settings.api_v1_prefix)

    return application


app = create_app()
