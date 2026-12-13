"""Test-only routes for the end-to-end suite.

This router is mounted only when ``E2E_MODE=1``. Without it the paths do not
exist at all, so a normal deployment answers them with the same 404 as any
unknown URL. ``create_app`` also refuses to start with ``E2E_MODE`` in
production, so a stray environment variable cannot expose a data wipe.
"""

from __future__ import annotations

import random

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.seed import seed_incidents

#: Same dataset as the demo seed, so the suite sees what a visitor sees.
E2E_SEED_COUNT = 50
E2E_RNG_SEED = 1337

router = APIRouter(prefix="/__e2e__", tags=["e2e (test only)"])


class ResetResult(BaseModel):
    incidents: int
    notes: int


@router.post("/reset", response_model=ResetResult, summary="Wipe and reseed (E2E_MODE only)")
def reset_database(db: Session = Depends(get_db)) -> ResetResult:
    incidents, notes, _skipped = seed_incidents(
        db, count=E2E_SEED_COUNT, reset=True, rng=random.Random(E2E_RNG_SEED)
    )
    return ResetResult(incidents=incidents, notes=notes)
