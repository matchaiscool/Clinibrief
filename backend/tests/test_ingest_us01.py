"""Pruebas de US-01: validacion, almacenamiento local con source_id y OCR/PDF."""

import asyncio
from pathlib import Path
import pymupdf
import pytest

from app.config import Settings
from app.services.ingest import IngestValidationError, process_document_upload
from app.storage import get_source_record


def _make_settings(tmp_path: Path, *, mock_llm: bool = True, max_upload_mb: int = 10) -> Settings:
    return Settings(
        mock_llm=mock_llm,
        max_upload_mb=max_upload_mb,
        upload_dir=str(tmp_path / "uploads"),
        sqlite_path=str(tmp_path / "db" / "test.sqlite"),
    )


def test_upload_valid_png_assigns_source_id_and_persists(tmp_path: Path) -> None:
    """Una imagen PNG valida se guarda con source_id unico y texto OCR simulado."""
    settings = _make_settings(tmp_path, mock_llm=True)
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"0" * 32

    result = asyncio.run(
        process_document_upload(
            filename="receta_paciente_real.png",
            content=png_bytes,
            settings=settings,
        )
    )

    source_id = str(result["source_id"])
    assert source_id.startswith("src-")
    assert result["ocr_mode"] == "mock"
    assert (tmp_path / "uploads" / f"{source_id}.png").exists()
    assert not (tmp_path / "uploads" / "receta_paciente_real.png").exists()

    stored = get_source_record(settings.sqlite_path, source_id)
    assert stored is not None
    assert stored["source_id"] == source_id


def test_upload_valid_pdf_extracts_embedded_text(tmp_path: Path) -> None:
    """Un PDF valido con texto nativo extrae su contenido con PyMuPDF."""
    settings = _make_settings(tmp_path, mock_llm=False)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Hemoglobina 13.1 g/dL")
    pdf_bytes = doc.tobytes()
    doc.close()

    result = asyncio.run(
        process_document_upload(
            filename="laboratorio.pdf",
            content=pdf_bytes,
            settings=settings,
        )
    )

    assert result["ocr_mode"] == "pymupdf"
    assert "Hemoglobina 13.1 g/dL" in str(result["raw_text"])


def test_rejects_unsupported_extension_without_crashing(tmp_path: Path) -> None:
    """Formato no soportado devuelve error 415 claro."""
    settings = _make_settings(tmp_path)
    with pytest.raises(IngestValidationError) as exc_info:
        asyncio.run(
            process_document_upload(
                filename="notas.txt",
                content=b"texto cualquiera",
                settings=settings,
            )
        )
    assert exc_info.value.status_code == 415


def test_rejects_oversized_file(tmp_path: Path) -> None:
    """Archivo mayor al limite devuelve error 413 claro."""
    settings = _make_settings(tmp_path, max_upload_mb=1)
    oversized = b"%PDF-" + (b"0" * (1024 * 1024 + 10))
    with pytest.raises(IngestValidationError) as exc_info:
        asyncio.run(
            process_document_upload(
                filename="grande.pdf",
                content=oversized,
                settings=settings,
            )
        )
    assert exc_info.value.status_code == 413
