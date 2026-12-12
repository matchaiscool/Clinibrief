"""Pruebas unitarias de US-06: Alertas factuales deterministas por duplicidad de DCI."""

import csv
import logging
from pathlib import Path

import pytest

from app.schemas import CertaintyLevel, EntityType, ExtractedEntity, MedicationStatus, Pass1Result
from app.services.duplicity_alerts import (
    UNVERIFIED_DCI_LABEL,
    detect_dci_duplicates,
    detect_duplicates_from_pass1_results,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_detects_duplicate_active_dci_across_two_sources_and_ignores_previous(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (DATA_DIR / "pnume_medicamentos.csv").open(encoding="utf-8", newline="") as f:
        pnume_names = {r["principio_activo"] for r in csv.DictReader(f)}

    assert "Losartán potásico" in pnume_names
    assert "Enalapril maleato" in pnume_names

    entities = [
        ExtractedEntity(
            entity_type=EntityType.MEDICATION,
            value="Losartán 50 mg",
            source_id="src-minsa-01",
            evidence_quote="Losartán 50 mg c/12h",
            certainty=CertaintyLevel.HIGH,
            dci_name="Losartán potásico",
            dci_verified=True,
            medication_status=MedicationStatus.ACTIVE,
        ),
        ExtractedEntity(
            entity_type=EntityType.MEDICATION,
            value="MarcaCardio 50 mg",
            source_id="src-privado-02",
            evidence_quote="MarcaCardio 50 mg c/24h",
            certainty=CertaintyLevel.HIGH,
            dci_name="losartan potasico",
            dci_verified=True,
            medication_status=MedicationStatus.ACTIVE,
        ),
        # Medicamento previo suspendido: NO debe disparar duplicidad con uno activo
        ExtractedEntity(
            entity_type=EntityType.MEDICATION,
            value="Enalapril 10 mg",
            source_id="src-voz-03",
            evidence_quote="Suspendió Enalapril 10 mg",
            certainty=CertaintyLevel.HIGH,
            dci_name="Enalapril maleato",
            dci_verified=True,
            medication_status=MedicationStatus.PREVIOUS,
        ),
        ExtractedEntity(
            entity_type=EntityType.MEDICATION,
            value="Enalapril 10 mg",
            source_id="src-minsa-01",
            evidence_quote="Enalapril 10 mg",
            certainty=CertaintyLevel.HIGH,
            dci_name="Enalapril maleato",
            dci_verified=True,
            medication_status=MedicationStatus.ACTIVE,
        ),
        # No verificado en catálogo: nunca agrupa falsamente bajo 'No verificado en catálogo'
        ExtractedEntity(
            entity_type=EntityType.MEDICATION,
            value="Suplemento A",
            source_id="src-minsa-01",
            evidence_quote="Suplemento A",
            certainty=CertaintyLevel.HIGH,
            dci_name=UNVERIFIED_DCI_LABEL,
            dci_verified=False,
            medication_status=MedicationStatus.ACTIVE,
        ),
        ExtractedEntity(
            entity_type=EntityType.MEDICATION,
            value="Suplemento B",
            source_id="src-privado-02",
            evidence_quote="Suplemento B",
            certainty=CertaintyLevel.HIGH,
            dci_name=UNVERIFIED_DCI_LABEL,
            dci_verified=False,
            medication_status=MedicationStatus.ACTIVE,
        ),
    ]

    with caplog.at_level(logging.INFO):
        alerts = detect_dci_duplicates(entities)

    assert len(alerts) == 1
    alert = alerts[0]
    assert alert.dci_name == "Losartán potásico"
    assert alert.source_ids == ["src-minsa-01", "src-privado-02"]
    assert "duplicidad" in alert.message.lower()

    # Cero PHI en logs
    assert "MarcaCardio" not in caplog.text
    assert "Losartán" not in caplog.text
    assert "event=duplicity_check" in caplog.text


def test_detect_duplicates_from_pass1_results_wrapper() -> None:
    p1 = Pass1Result(
        source_id="src-a",
        entities=[
            ExtractedEntity(
                entity_type=EntityType.MEDICATION,
                value="Paracetamol 500 mg",
                source_id="src-a",
                evidence_quote="Paracetamol 500 mg c/8h",
                certainty=CertaintyLevel.HIGH,
                dci_name="Paracetamol",
                dci_verified=True,
                medication_status=MedicationStatus.ACTIVE,
            )
        ],
    )
    p2 = Pass1Result(
        source_id="src-b",
        entities=[
            ExtractedEntity(
                entity_type=EntityType.MEDICATION,
                value="Analgésico Comercial 500 mg",
                source_id="src-b",
                evidence_quote="Analgésico Comercial 500 mg c/8h",
                certainty=CertaintyLevel.HIGH,
                dci_name="Paracetamol",
                dci_verified=True,
                medication_status=MedicationStatus.ACTIVE,
            )
        ],
    )
    alerts = detect_duplicates_from_pass1_results([p1, p2])
    assert len(alerts) == 1
    assert alerts[0].dci_name == "Paracetamol"
    assert alerts[0].source_ids == ["src-a", "src-b"]
