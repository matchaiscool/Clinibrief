"""Pruebas de Fase 0: contratos Pydantic, fixture sintetico y purga de privacidad."""

import json
from pathlib import Path

from app.privacy import purge_session_storage
from app.schemas import CertaintyLevel, ClinicalSummary


def test_synthetic_summary_matches_contract() -> None:
    """Valida que el fixture sintetico cumple exactamente con ClinicalSummary."""
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "synthetic" / "sample_summary.json"
    if not fixture.exists():
        fixture = Path("/app/fixtures/synthetic/sample_summary.json")
    data = json.loads(fixture.read_text(encoding="utf-8"))
    summary = ClinicalSummary.model_validate(data)
    assert len(summary.alerts) == 1
    assert any(m.certainty == CertaintyLevel.LOW_ILLEGIBLE for m in summary.active_medications)


def test_purge_session_storage_removes_temp_data(tmp_path: Path) -> None:
    """Valida eliminacion de uploads y base sqlite al purgar sesion."""
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "receta_sintetica.jpg").write_bytes(b"fake")
    db_file = tmp_path / "db" / "clinicbrief.sqlite"
    db_file.parent.mkdir()
    db_file.write_bytes(b"sqlite")

    result = purge_session_storage(str(uploads), str(db_file))
    assert result["removed_uploads"] == 1
    assert result["removed_db"] == 1
    assert not db_file.exists()
    assert list(uploads.iterdir()) == []
