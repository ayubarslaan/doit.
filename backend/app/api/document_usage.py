from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from pydantic import BaseModel, Field

from app.services.document_usage import UsageLimitError, reserve_document
from app.services.document_processing import get_document, poll_document, submit_parse

router = APIRouter(prefix="/api/documents", tags=["Document usage"])


class ReserveRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=100)
    content_base64: str = Field(min_length=1)
    page_count: int = Field(ge=1)
    operation: str
    confirmed: bool = False


@router.post("/reserve")
async def reserve(request: ReserveRequest):
    import base64
    import binascii
    try:
        content = base64.b64decode(request.content_base64, validate=True)
        return reserve_document(session_id=request.session_id, data=content,
                                pages=request.page_count, operation=request.operation,
                                confirmed=request.confirmed)
    except (UsageLimitError, binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/parse")
async def parse_document(session_id: str = Form(...), page_count: int = Form(...),
                         confirmed: bool = Form(False), file: UploadFile = File(...),
                         language: str = Form("en-IN")):
    if not confirmed:
        raise HTTPException(400, "Explicit confirmation is required.")
    if file.content_type != "application/pdf" or not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Parse currently accepts PDF files only.")
    content = await file.read()
    try:
        # Vendor's documented Parse cap is 20 pages. Reject before creating a paid reservation.
        if page_count > 20:
            raise UsageLimitError("Sarvam Parse supports up to 20 pages per job.")
        reservation = reserve_document(session_id=session_id, data=content, pages=page_count,
                                       operation="parse", confirmed=True)
        return submit_parse(reservation_id=reservation["reservation_id"], data=content,
                            filename=file.filename or "document.pdf", mime_type=file.content_type,
                            language=language)
    except UsageLimitError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, "Sarvam API key is unavailable.") from exc


@router.get("/{document_id}")
async def document_status(document_id: str):
    try:
        return poll_document(document_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
