"""Pruebas de trazabilidad de fuentes y exportacion PDF (US-07, US-08)."""

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import ClinicalSummary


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
