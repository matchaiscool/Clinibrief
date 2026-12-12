"""Pruebas de US-02: notas de voz y texto rapido vinculados a source_id."""

from pathlib import Path
import pytest

from app.config import Settings
from app.schemas import SourceType
from app.services.ingest import (
    IngestValidationError,
    process_quick_text,
    process_voice_upload,
)
from app.storage import get_source_record


def _make_settings(tmp_path: Path, *, mock_llm: bool = True) -> Settings:
    return Settings(
        mock_llm=mock_llm,
        max_upload_mb=10,
        upload_dir=str(tmp_path / "uploads"),
        sqlite_path=str(tmp_path / "db" / "test.sqlite"),
    )


def test_quick_text_saves_literal_transcript_with_source_id(tmp_path: Path) -> None:
    """Un apunte rapido guarda la transcripcion literal vinculada a source_id."""
    settings = _make_settings(tmp_path)
    note = "Amaneci con fiebre de 38.5 y tome paracetamol 500 mg"

    result = process_quick_text(text=f"  {note}  ", settings=settings)

    source_id = str(result["source_id"])
    assert source_id.startswith("src-")
    assert result["source_type"] == SourceType.QUICK_TEXT
    assert result["raw_text"] == note
    assert result["status"] == "queued_for_pass1"

    stored = get_source_record(settings.sqlite_path, source_id)
    assert stored is not None
    assert stored["raw_text"] == note


def test_quick_text_rejects_blank_input(tmp_path: Path) -> None:
    """Texto vacio o solo espacios devuelve error 400."""
    settings = _make_settings(tmp_path)
    with pytest.raises(IngestValidationError) as exc_info:
        process_quick_text(text="   ", settings=settings)
    assert exc_info.value.status_code == 400


def test_voice_upload_stores_audio_and_transcribes_in_mock_mode(tmp_path: Path) -> None:
    """Una nota de voz valida se guarda bajo source_id y genera transcripcion."""
    settings = _make_settings(tmp_path, mock_llm=True)
    result = process_voice_upload(
        filename="audio_paciente.webm",
        content=b"WEBM_FAKE_BYTES",
        settings=settings,
    )

    source_id = str(result["source_id"])
    assert result["source_type"] == SourceType.VOICE_NOTE
    assert result["ocr_mode"] == "mock_asr"
    assert (tmp_path / "uploads" / f"{source_id}.webm").exists()
    assert not (tmp_path / "uploads" / "audio_paciente.webm").exists()


def test_voice_upload_rejects_invalid_audio_extension(tmp_path: Path) -> None:
    """Formato de audio no soportado devuelve error 415."""
    settings = _make_settings(tmp_path)
    with pytest.raises(IngestValidationError) as exc_info:
        process_voice_upload(
            filename="virus.exe",
            content=b"MZ",
            settings=settings,
        )
    assert exc_info.value.status_code == 415
