"""Pruebas unitarias e integración de US-05: Consolidación Pass 2 (1 página) + Alertas US-06."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.config import Settings
from app.routers.epic3 import Pass2ConsolidateRequest, check_dci_duplicates
from app.schemas import CertaintyLevel, EntityType, ExtractedEntity, MedicationStatus, Pass1Result
from app.services.pass2_consolidator import Pass2ConsolidatorService


def _sample_pass1_inputs() -> list[Pass1Result]:
    return [
        Pass1Result(
            source_id="src-minsa-01",
            entities=[
                ExtractedEntity(
                    entity_type=EntityType.ALLERGY,
                    value="Penicilina",
                    source_id="src-minsa-01",
                    evidence_quote="Alergia: Penicilina",
                    certainty=CertaintyLevel.HIGH,
                    event_date="2026-11-18",
                ),
                ExtractedEntity(
                    entity_type=EntityType.MEDICATION,
                    value="Losartán 50 mg",
                    source_id="src-minsa-01",
                    evidence_quote="Losartán 50 mg c/12h",
                    certainty=CertaintyLevel.HIGH,
                    dci_name="Losartán potásico",
                    dci_verified=True,
                    medication_status=MedicationStatus.ACTIVE,
                    event_date="2026-11-18",
                ),
                ExtractedEntity(
                    entity_type=EntityType.MEDICATION,
                    value="Gabapentina [ilegible]",
                    source_id="src-minsa-01",
                    evidence_quote="Gabapentina [ilegible] mg noche",
                    certainty=CertaintyLevel.LOW_ILLEGIBLE,
                    dci_name="Gabapentina",
                    dci_verified=True,
                    medication_status=MedicationStatus.ACTIVE,
                    event_date="2026-11-18",
                ),
                ExtractedEntity(
                    entity_type=EntityType.SYMPTOM,
                    value="Control ambulatorio inicial",
                    source_id="src-minsa-01",
                    evidence_quote="Control ambulatorio inicial",
                    certainty=CertaintyLevel.HIGH,
                    event_date="2026-11-18",
                ),
            ],
        ),
        Pass1Result(
            source_id="src-priv-02",
            entities=[
                ExtractedEntity(
                    entity_type=EntityType.ALLERGY,
                    value="penicilina",
                    source_id="src-priv-02",
                    evidence_quote="Alérgico a penicilina",
                    certainty=CertaintyLevel.HIGH,
                    event_date="2026-12-10",
                ),
                ExtractedEntity(
                    entity_type=EntityType.MEDICATION,
                    value="MarcaCardio 50 mg",
                    source_id="src-priv-02",
                    evidence_quote="MarcaCardio 50 mg c/24h",
                    certainty=CertaintyLevel.HIGH,
                    dci_name="Losartán potásico",
                    dci_verified=True,
                    medication_status=MedicationStatus.ACTIVE,
                    event_date="2026-12-10",
                ),
                ExtractedEntity(
                    entity_type=EntityType.MEDICATION,
                    value="Enalapril 10 mg",
                    source_id="src-priv-02",
                    evidence_quote="Suspendió Enalapril 10 mg",
                    certainty=CertaintyLevel.HIGH,
                    dci_name="Enalapril maleato",
                    dci_verified=True,
                    medication_status=MedicationStatus.PREVIOUS,
                    event_date="2026-11-01",
                ),
                ExtractedEntity(
                    entity_type=EntityType.LAB_VALUE,
                    value="HbA1c: 7.8 %",
                    source_id="src-priv-02",
                    evidence_quote="HbA1c: 7.8 %",
                    certainty=CertaintyLevel.HIGH,
                    event_date="2026-12-05",
                ),
                ExtractedEntity(
                    entity_type=EntityType.SYMPTOM,
                    value="Mareos matutinos",
                    source_id="src-priv-02",
                    evidence_quote="Mareos matutinos hace 3 días",
                    certainty=CertaintyLevel.HIGH,
                    event_date="2026-12-10",
                ),
            ],
        ),
    ]


def test_pass2_ollama_json_schema_guards_low_illegible_and_hallucinated_source_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    inputs = _sample_pass1_inputs()
    captured: list[dict[str, object]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://llm-engine:11434/api/chat"
        captured.append(json.loads(request.content.decode("utf-8")))

        # El LLM intenta: (1) subir certeza de Gabapentina a HIGH, (2) inyectar un source_id inexistente,
        # y (3) desordenar la cronología. El consolidador debe corregir los 3 puntos.
        llm_out = {
            "allergies": [
                inputs[0].entities[0].model_dump(mode="json"),
                {
                    "entity_type": "allergy",
                    "value": "AlergiaInventada",
                    "source_id": "src-inexistente-999",
                    "evidence_quote": "Cita falsa",
                    "certainty": "HIGH",
                },
            ],
            "active_medications": [
                inputs[0].entities[1].model_dump(mode="json"),
                inputs[1].entities[1].model_dump(mode="json"),
                {
                    **inputs[0].entities[2].model_dump(mode="json"),
                    "certainty": "HIGH",
                },
            ],
            "previous_medications": [inputs[1].entities[2].model_dump(mode="json")],
            "lab_results": [inputs[1].entities[3].model_dump(mode="json")],
            "timeline": [
                inputs[1].entities[4].model_dump(mode="json"),
                inputs[0].entities[3].model_dump(mode="json"),
            ],
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(llm_out)}})

    service = Pass2ConsolidatorService(
        settings=Settings(mock_llm=False, llm_base_url="http://llm-engine:11434"),
        http_transport=httpx.MockTransport(_handler),
    )

    with caplog.at_level(logging.INFO):
        summary = service.consolidate(inputs)

    assert len(captured) == 1
    assert "format" in captured[0]

    # 1. Se filtró la alergia con source_id alucinado
    assert len(summary.allergies) == 1
    assert summary.allergies[0].source_id == "src-minsa-01"

    # 2. Se preservó LOW_ILLEGIBLE en Gabapentina aunque el LLM devolvió HIGH
    gaba = next(m for m in summary.active_medications if m.dci_name == "Gabapentina")
    assert gaba.certainty == CertaintyLevel.LOW_ILLEGIBLE

    # 3. Cronología ordenada ascendentemente
    assert [ev.event_date for ev in summary.timeline] == ["2026-11-18", "2026-12-10"]

    # 4. Alerta determinista US-06 generada automáticamente
    assert len(summary.alerts) == 1
    assert summary.alerts[0].dci_name == "Losartán potásico"
    assert summary.alerts[0].source_ids == ["src-minsa-01", "src-priv-02"]

    # 5. Cero PHI en logs
    assert "Penicilina" not in caplog.text
    assert "MarcaCardio" not in caplog.text
    assert "event=pass2_consolidate" in caplog.text


def test_pass2_mock_llm_deterministic_and_alerts_router_handler() -> None:
    inputs = _sample_pass1_inputs()
    service = Pass2ConsolidatorService(settings=Settings(mock_llm=True))
    summary = service.consolidate(inputs)

    assert len(summary.allergies) == 1
    assert len(summary.active_medications) == 3
    assert len(summary.previous_medications) == 1
    assert len(summary.lab_results) == 1
    assert [ev.event_date for ev in summary.timeline] == ["2026-11-18", "2026-12-10"]
    assert len(summary.alerts) == 1

    # Probar handler directo de US-06 en router epic3
    req = Pass2ConsolidateRequest(pass1_results=inputs)
    router_alerts = check_dci_duplicates(req)
    assert len(router_alerts) == 1
    assert router_alerts[0].dci_name == "Losartán potásico"
