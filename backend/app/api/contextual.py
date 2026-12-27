from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.database.store import initialize_database
from app.integrations.google_oauth import LOCAL_DEMO_USER_ID
from app.services.suggestion_orchestration import (
    authorize_action_proposal,
    decide_suggestion,
    get_action_proposal,
    list_capabilities,
    submit_clarification,
)


router = APIRouter(prefix="/api/contextual", tags=["Contextual intelligence"])


class SuggestionDecision(BaseModel):
    decision: Literal["approved", "dismissed"]


class ClarificationRequest(BaseModel):
    answers: dict[str, str] = Field(min_length=1, max_length=10)


@router.get("/capabilities")
async def contextual_capabilities():
    return {"success": True, "capabilities": list_capabilities()}


@router.post("/suggestions/{suggestion_id}/decision")
async def contextual_suggestion_decision(suggestion_id: str, request: SuggestionDecision):
    initialize_database()
    try:
        result = decide_suggestion(suggestion_id, LOCAL_DEMO_USER_ID, request.decision)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    return {"success": True, **result}


@router.get("/action-proposals/{proposal_id}")
async def read_action_proposal(proposal_id: str):
    initialize_database()
    proposal = get_action_proposal(proposal_id, LOCAL_DEMO_USER_ID)
    if proposal is None:
        raise HTTPException(status_code=404, detail="Action proposal not found.")
    return {"success": True, "action_proposal": proposal}


@router.post("/action-proposals/{proposal_id}/clarification")
async def clarify_action_proposal(proposal_id: str, request: ClarificationRequest):
    initialize_database()
    try:
        proposal = submit_clarification(proposal_id, LOCAL_DEMO_USER_ID, request.answers)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if proposal is None:
        raise HTTPException(status_code=404, detail="Action proposal not found.")
    return {"success": True, "action_proposal": proposal}


@router.post("/action-proposals/{proposal_id}/authorize")
async def authorize_proposal(proposal_id: str):
    initialize_database()
    try:
        proposal = authorize_action_proposal(proposal_id, LOCAL_DEMO_USER_ID)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if proposal is None:
        raise HTTPException(status_code=404, detail="Action proposal not found.")
    return {"success": True, "action_proposal": proposal, "execution_started": False}
