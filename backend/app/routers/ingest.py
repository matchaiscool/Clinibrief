"""Endpoints de ingesta multimodal (US-01)."""

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from app.config import get_settings
from app.schemas import IngestResponse
from app.services.ingest import (
    IngestValidationError,
    process_document_upload,
    process_quick_text,
    process_voice_upload,
)
from app.storage import get_source_record, list_source_records

router = APIRouter(prefix="/api/ingest", tags=["ingest"])


class IngestDocumentResponse(IngestResponse):
    """Respuesta extendida con transcripcion cruda y modo de extraccion OCR."""

    raw_text: str
    ocr_mode: str


class SourceListItem(BaseModel):
    """Metadatos de documento almacenado sin texto clinico."""

    source_id: str
    source_type: str
    mime_type: str
    file_size_bytes: int
    ocr_mode: str
    created_at: str


class QuickTextRequest(BaseModel):
    """Entrada de apunte rapido en texto libre (US-02)."""

    text: str = Field(..., min_length=1, max_length=5000)


@router.post("/document", response_model=IngestDocumentResponse)
async def upload_document(file: UploadFile = File(...)) -> IngestDocumentResponse:
    """Recibe JPG, PNG o PDF, asigna source_id y ejecuta OCR/extraccion local."""
    settings = get_settings()
    content = await file.read()
    try:
        result = await process_document_upload(
            filename=file.filename,
            content=content,
            settings=settings,
        )
    except IngestValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return IngestDocumentResponse(**result)


@router.post("/voice", response_model=IngestDocumentResponse)
async def upload_voice_note(file: UploadFile = File(...)) -> IngestDocumentResponse:
    """Recibe nota de voz, asigna source_id y transcribe localmente (US-02)."""
    settings = get_settings()
    content = await file.read()
    try:
        result = process_voice_upload(
            filename=file.filename,
            content=content,
            settings=settings,
        )
    except IngestValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return IngestDocumentResponse(**result)


@router.post("/text", response_model=IngestDocumentResponse)
def submit_quick_text(payload: QuickTextRequest) -> IngestDocumentResponse:
    """Guarda apunte de texto libre literal vinculado a un source_id (US-02)."""
    settings = get_settings()
    try:
        result = process_quick_text(text=payload.text, settings=settings)
    except IngestValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    return IngestDocumentResponse(**result)


@router.get("/sources", response_model=list[SourceListItem])
def get_sources() -> list[SourceListItem]:
    """Lista las fuentes ingresadas en la sesion actual."""
    settings = get_settings()
    rows = list_source_records(settings.sqlite_path)
    return [SourceListItem(**row) for row in rows]


@router.get("/sources/{source_id}")
def get_source_detail(source_id: str) -> dict[str, object]:
    """Obtiene el texto crudo y metadatos de un source_id especifico."""
    settings = get_settings()
    record = get_source_record(settings.sqlite_path, source_id)
    if not record:
        raise HTTPException(status_code=404, detail="source_id no encontrado.")
    return record
