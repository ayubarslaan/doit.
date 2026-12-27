from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, field_validator

from app.database import recommendation_store, store


router = APIRouter(
    prefix="/api/recommendations",
    tags=["Recommendations"],
)


RecommendationStatus = Literal[
    "pending",
    "approved",
    "deferred",
    "dismissed",
    "completed",
]


class DeferRecommendationRequest(BaseModel):
    until: datetime

    @field_validator("until")
    @classmethod
    def validate_until(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Deferral timestamp must include a timezone.")

        return value


def get_existing_recommendation(recommendation_id: str):
    store.initialize_database()

    recommendation = recommendation_store.get_recommendation(
        recommendation_id
    )

    if recommendation is None:
        raise HTTPException(
            status_code=404,
            detail="Recommendation not found.",
        )

    return recommendation


@router.get("/")
async def list_recommendations(
    status: RecommendationStatus | None = Query(default=None),
):
    store.initialize_database()

    recommendations = recommendation_store.list_recommendations(
        status=status
    )

    return {
        "success": True,
        "recommendations": recommendations,
    }


@router.post("/{recommendation_id}/approve")
async def approve_recommendation(recommendation_id: str):
    get_existing_recommendation(recommendation_id)

    recommendation = recommendation_store.approve_recommendation(
        recommendation_id
    )

    if recommendation is None:
        raise HTTPException(
            status_code=409,
            detail="Recommendation cannot be approved in its current state.",
        )

    return {
        "success": True,
        "recommendation": recommendation,
    }


@router.post("/{recommendation_id}/dismiss")
async def dismiss_recommendation(recommendation_id: str):
    get_existing_recommendation(recommendation_id)

    recommendation = recommendation_store.dismiss_recommendation(
        recommendation_id
    )

    if recommendation is None:
        raise HTTPException(
            status_code=409,
            detail="Recommendation cannot be dismissed in its current state.",
        )

    return {
        "success": True,
        "recommendation": recommendation,
    }


@router.post("/{recommendation_id}/defer")
async def defer_recommendation(
    recommendation_id: str,
    request: DeferRecommendationRequest,
):
    get_existing_recommendation(recommendation_id)

    try:
        recommendation = recommendation_store.defer_recommendation(
            recommendation_id,
            request.until,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if recommendation is None:
        raise HTTPException(
            status_code=409,
            detail="Recommendation cannot be deferred in its current state.",
        )

    return {
        "success": True,
        "recommendation": recommendation,
    }
