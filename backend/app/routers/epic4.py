"""Endpoints REST de Épica 4: trazabilidad de fuentes e impresión/exportacion (US-07, US-08)."""

from io import BytesIO

import fitz
from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.config import get_settings
from app.schemas import ClinicalSummary
from app.services.source_registry import SourceRegistry

router = APIRouter(prefix="/api", tags=["epic-4"])
settings = get_settings()
sources = SourceRegistry(settings.upload_dir, settings.sqlite_path)


class RegisterTextRequest(BaseModel):
    text: str = Field(..., min_length=1)
    source_type: str = "quick_text"
    source_id: str | None = Field(default=None, max_length=64)


@router.post("/sources/text")
def register_text_source(payload: RegisterTextRequest) -> dict[str, object]:
    return sources.register_text(
        text=payload.text,
        source_type=payload.source_type,
        source_id=payload.source_id,
    )


@router.post("/sources/upload")
async def register_uploaded_source(
    file: UploadFile = File(...),
    source_type: str | None = Form(default=None),
    source_id: str | None = Form(default=None),
) -> dict[str, object]:
    content = await file.read(settings.max_upload_mb * 1024 * 1024)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        return {"status": "error", "detail": "El archivo excede el limite permitido"}
    return sources.register_upload(
        filename=file.filename or "source",
        content=content,
        source_type=source_type,
        source_id=source_id,
    )


@router.get("/sources/{source_id}")
def get_source(source_id: str, evidence_quote: str | None = None) -> dict[str, object]:
    return sources.get_source(source_id, evidence_quote)


@router.get("/sources/{source_id}/file")
def get_source_file(source_id: str) -> FileResponse:
    original, metadata = sources.get_original_path(source_id)
    return FileResponse(
        path=original,
        filename=str(metadata["original_filename"]),
    )


def _escape_pdf_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


@router.post("/pass2/export/pdf")
def export_summary_pdf(summary: ClinicalSummary) -> Response:
    document = fitz.open()
    page = document.new_page(width=595, height=842)
    margin = 36
    y = margin

    def insert(text: str, size: float = 10, bold: bool = False) -> None:
        nonlocal y
        if y > 790:
            page.insert_text((margin, y), "Pagina adicional", fontsize=8)
            y = margin
        page.insert_text(
            (margin, y),
            text,
            fontsize=size,
            fontname="Helvetica-Bold" if bold else "Helvetica",
            color=(0.078, 0.157, 0.235),
        )
        y += size * 1.45

    insert("ClinicBrief - Resumen clinico", 16, True)
    insert(f"Generado: {summary.generated_at.isoformat()}", 8)
    y += 6

    if summary.alerts:
        insert("ALERTAS", 11, True)
        for alert in summary.alerts:
            insert(f"- {alert.dci_name}: {alert.message}", 9)

    def section(title: str, items: list) -> None:
        insert(title, 11, True)
        if not items:
            insert("- Sin registros", 9)
            return
        for item in items:
            insert(f"- {item.value}", 9)
            insert(f"  Fuente: {item.source_id}", 7)

    section("Alergias", summary.allergies)
    section("Medicacion activa", summary.active_medications)
    section("Medicacion previa", summary.previous_medications)
    section("Cronologia", summary.timeline)
    section("Resultados de laboratorio", summary.lab_results)

    pdf_bytes = BytesIO()
    document.save(pdf_bytes)
    document.close()
    pdf_bytes.seek(0)
    return Response(
        content=pdf_bytes.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="clinicbrief-summary.pdf"'},
    )


@router.post("/export/pdf")
def export_summary_pdf_alias(summary: ClinicalSummary) -> Response:
    return export_summary_pdf(summary)
