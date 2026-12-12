"""Pruebas de trazabilidad de fuentes y exportacion PDF (US-07, US-08)."""

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import ClinicalSummary
from app.services.source_registry import SourceRegistry
from app.storage import save_source_record


def test_register_and_retrieve_text_source(tmp_path, monkeypatch) -> None:
    client = TestClient(app)
    payload = {
        "text": "Tomar Panadol 500 mg cada 8 horas",
        "source_type": "prescription_image",
        "source_id": "source-test-001",
    }
    created = client.post("/api/sources/text", json=payload)
    assert created.status_code == 200
    assert created.json()["source_id"] == "source-test-001"

    source = client.get(
        "/api/sources/source-test-001",
        params={"evidence_quote": "Panadol 500 mg"},
    )
    assert source.status_code == 200
    detail = source.json()
    assert detail["text"] == payload["text"]
    assert detail["highlight"]["found"] is True


def test_export_summary_as_pdf() -> None:
    client = TestClient(app)
    summary = ClinicalSummary.model_validate(
        {
            "generated_at": "2026-12-12T13:00:00-05:00",
            "allergies": [],
            "active_medications": [],
            "previous_medications": [],
            "timeline": [],
            "lab_results": [],
            "alerts": [],
        }
    )
    response = client.post("/api/pass2/export/pdf", json=summary.model_dump(mode="json"))
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")


def test_source_registry_reads_ingested_source_record(tmp_path) -> None:
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    database = tmp_path / "clinicbrief.sqlite"
    original_name = "src-db-test.png"
    (uploads / original_name).write_bytes(b"synthetic-image")
    save_source_record(
        str(database),
        source_id="src-db-test",
        source_type="prescription_image",
        stored_filename=original_name,
        mime_type="image/png",
        file_size_bytes=len(b"synthetic-image"),
        raw_text="Tomar losartán 50 mg cada día",
        ocr_mode="mock",
        created_at="2026-12-12T00:00:00+00:00",
    )
    registry = SourceRegistry(str(uploads), str(database))

    source = registry.get_source("src-db-test", "losartán 50 mg")
    original, metadata = registry.get_original_path("src-db-test")

    assert source["highlight"]["found"] is True
    assert source["text"] == "Tomar losartán 50 mg cada día"
    assert metadata["source_type"] == "prescription_image"
    assert original.read_bytes() == b"synthetic-image"
