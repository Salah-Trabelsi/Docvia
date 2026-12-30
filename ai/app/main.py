"""FastAPI application initialization."""

from fastapi import FastAPI

from app.api import router
from app.config import Settings

settings = Settings()
app = FastAPI(title=settings.app_name)
app.include_router(router)
