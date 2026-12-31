"""FastAPI application initialization."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import router
from app.config import Settings
from app.scope_guard import get_scope_classifier


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        # Load the OpenAI client before the first chat, without invoking the model.
        get_scope_classifier()
    except Exception as error:
        # Keep /health available. Failed initialization is not cached.
        logging.getLogger(__name__).warning(
            "Scope classifier initialization failed: category=%s", type(error).__name__
        )
    try:
        yield
    finally:
        get_scope_classifier.cache_clear()


settings = Settings()
app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.include_router(router)
