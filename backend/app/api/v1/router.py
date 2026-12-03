from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import incidents, notes

api_router = APIRouter()
api_router.include_router(incidents.router)
api_router.include_router(notes.router)
