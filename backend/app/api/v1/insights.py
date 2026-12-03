from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.ai.base import LLMProvider
from app.api.deps import get_provider
from app.db.session import get_db
from app.schemas.ai_insight import InsightCreate, InsightRead
from app.services import insight_service
from app.services.incident_service import get_incident

router = APIRouter(prefix="/incidents/{incident_id}/insights", tags=["insights"])


@router.get("", response_model=list[InsightRead], summary="List insights for an incident")
def list_insights(
    incident_id: uuid.UUID, db: Session = Depends(get_db)
) -> list[InsightRead]:
    return [
        InsightRead.model_validate(item)
        for item in insight_service.list_insights(db, incident_id)
    ]


@router.post(
    "",
    response_model=InsightRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate (or regenerate) an insight",
)
def generate_insight(
    incident_id: uuid.UUID,
    payload: InsightCreate,
    response: Response,
    db: Session = Depends(get_db),
    provider: LLMProvider = Depends(get_provider),
) -> InsightRead:
    incident = get_incident(db, incident_id)
    insight, created = insight_service.generate_insight(db, incident, payload.kind, provider)
    if not created:
        # Regenerating replaces the existing row, so it is not a creation.
        response.status_code = status.HTTP_200_OK
    return InsightRead.model_validate(insight)


@router.get(
    "/{insight_id}", response_model=InsightRead, summary="Get one insight"
)
def get_insight(
    incident_id: uuid.UUID, insight_id: uuid.UUID, db: Session = Depends(get_db)
) -> InsightRead:
    return InsightRead.model_validate(
        insight_service.get_insight(db, incident_id, insight_id)
    )


@router.delete(
    "/{insight_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an insight",
)
def delete_insight(
    incident_id: uuid.UUID, insight_id: uuid.UUID, db: Session = Depends(get_db)
) -> Response:
    insight_service.delete_insight(db, incident_id, insight_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
