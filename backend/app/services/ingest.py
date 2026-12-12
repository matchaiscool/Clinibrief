"""Servicio de ingesta multimodal y OCR local (US-01)."""

import base64
from datetime import datetime, timezone
from pathlib import Path
import time
import uuid
import fitz
import httpx

from app.config import Settings
from app.privacy import get_safe_logger, log_source_event
from app.schemas import SourceType
from app.storage import save_source_record

ALLOWED_EXTENSIONS: dict[str, tuple[SourceType, str]] = {
    ".jpg": (SourceType.PRESCRIPTION_IMAGE, "image/jpeg"),
    ".jpeg": (SourceType.PRESCRIPTION_IMAGE, "image/jpeg"),
    ".png": (SourceType.PRESCRIPTION_IMAGE, "image/png"),
    ".pdf": (SourceType.LAB_PDF, "application/pdf"),
}

OCR_TRANSCRIPTION_PROMPT = (
    "Transcribe literalmente todo el texto visible en esta imagen medica (receta o laboratorio). "
    "No interpretes, no diagnostiques ni inventes datos. "
    "Si una palabra o dosis es ilegible, escribe exactamente [ilegible]."
)


class IngestValidationError(Exception):
    """Error de validacion de archivo subido (formato o tamano)."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _validate_magic_bytes(ext: str, content: bytes) -> bool:
    if ext in (".jpg", ".jpeg"):
        return content.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".pdf":
        return content.startswith(b"%PDF-")
    return False


def validate_uploaded_file(filename: str | None, content: bytes, max_upload_mb: int) -> tuple[str, SourceType, str]:
    """Valida extension, magic bytes y tamano maximo del archivo."""
    if not filename:
        raise IngestValidationError("El archivo debe tener un nombre valido.", status_code=400)

    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise IngestValidationError(
            "Formato no soportado. Solo se permiten imagenes JPG, PNG o documentos PDF.",
            status_code=415,
        )

    if not content:
        raise IngestValidationError("El archivo esta vacio.", status_code=400)

    max_bytes = max_upload_mb * 1024 * 1024
    if len(content) > max_bytes:
        raise IngestValidationError(
            f"El archivo excede el tamano maximo permitido de {max_upload_mb} MB.",
            status_code=413,
        )

    if not _validate_magic_bytes(ext, content):
        raise IngestValidationError(
            "El contenido del archivo no coincide con un formato JPG, PNG o PDF valido.",
            status_code=415,
        )

    source_type, mime_type = ALLOWED_EXTENSIONS[ext]
    return ext, source_type, mime_type


async def _transcribe_image_with_ollama(image_bytes: bytes, settings: Settings) -> tuple[str, str]:
    """Transcribe una imagen localmente usando Ollama multimodal."""
    if settings.mock_llm:
        return (
            "[MOCK_OCR] Transcripcion simulada local para pruebas sin motor Ollama.",
            "mock",
        )

    encoded = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": settings.ollama_model,
        "stream": False,
        "options": {"temperature": 0.0},
        "messages": [
            {
                "role": "user",
                "content": OCR_TRANSCRIPTION_PROMPT,
                "images": [encoded],
            }
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=float(settings.llm_timeout_seconds)) as client:
            resp = await client.post(f"{settings.llm_base_url}/api/chat", json=payload)
            resp.raise_for_status()
            text = resp.json().get("message", {}).get("content", "").strip()
            return (text or "[ilegible]", "ollama_vision")
    except (httpx.HTTPError, ValueError, KeyError):
        return (
            "[OCR_LOCAL_PENDIENTE] Archivo almacenado localmente; motor Ollama no disponible.",
            "pending_llm",
        )


async def _extract_pdf_text(pdf_bytes: bytes, settings: Settings) -> tuple[str, str]:
    """Extrae texto nativo de PDF con PyMuPDF; si es escaneado, usa OCR multimodal."""
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        pages_text = [page.get_text("text").strip() for page in doc]
        combined = "\n\n".join(part for part in pages_text if part)
        if combined:
            return combined, "pymupdf"

        if settings.mock_llm:
            return "[MOCK_OCR] PDF escaneado simulado para pruebas sin motor Ollama.", "mock"

        ocr_chunks: list[str] = []
        ocr_mode = "ollama_vision"
        for page in doc[:3]:
            pix = page.get_pixmap(dpi=150)
            chunk, mode = await _transcribe_image_with_ollama(pix.tobytes("png"), settings)
            ocr_chunks.append(chunk)
            ocr_mode = mode
        return "\n\n".join(ocr_chunks), ocr_mode
    finally:
        doc.close()


async def process_document_upload(
    *,
    filename: str | None,
    content: bytes,
    settings: Settings,
) -> dict[str, object]:
    """Valida, almacena con source_id unico y ejecuta extraccion OCR/PDF local."""
    logger = get_safe_logger("clinicbrief.ingest", settings.log_level)
    start = time.perf_counter()

    ext, source_type, mime_type = validate_uploaded_file(
        filename=filename,
        content=content,
        max_upload_mb=settings.max_upload_mb,
    )

    source_id = f"src-{uuid.uuid4().hex[:12]}"
    stored_filename = f"{source_id}{ext}"
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / stored_filename).write_bytes(content)

    if source_type == SourceType.LAB_PDF:
        raw_text, ocr_mode = await _extract_pdf_text(content, settings)
    else:
        raw_text, ocr_mode = await _transcribe_image_with_ollama(content, settings)

    created_at = datetime.now(timezone.utc)
    save_source_record(
        settings.sqlite_path,
        source_id=source_id,
        source_type=source_type.value,
        stored_filename=stored_filename,
        mime_type=mime_type,
        file_size_bytes=len(content),
        raw_text=raw_text,
        ocr_mode=ocr_mode,
        created_at=created_at.isoformat(),
    )

    elapsed_ms = (time.perf_counter() - start) * 1000
    log_source_event(logger, "ingest_document", source_id, f"ok:{ocr_mode}", elapsed_ms)

    return {
        "source_id": source_id,
        "source_type": source_type,
        "raw_text": raw_text,
        "raw_text_char_count": len(raw_text),
        "ocr_mode": ocr_mode,
        "status": "ingested",
        "created_at": created_at,
    }
