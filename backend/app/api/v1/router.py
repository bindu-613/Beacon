from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import incidents, insights, notes

api_router = APIRouter()
api_router.include_router(incidents.router)
api_router.include_router(notes.router)
api_router.include_router(insights.router)
