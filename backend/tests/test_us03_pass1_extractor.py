"""Pruebas unitarias e integración API de US-03: Gemma Pass 1 + Pydantic + Cruce DCI."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.config import Settings
from app.routers.epic2 import search_ipress_catalog, search_pnume_catalog
from app.schemas import CertaintyLevel, EntityType, MedicationStatus
from app.services.dci_catalog import UNVERIFIED_DCI_LABEL
from app.services.pass1_extractor import Pass1ExtractorService


def test_pass1_ollama_json_schema_low_illegible_and_zero_phi_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    captured_requests: list[dict[str, object]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "http://llm-engine:11434/api/chat"
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)

        llm_reply = {
            "entities": [
                {
                    "entity_type": "medication",
                    "value": "MarcaCardio 50mg",
                    "evidence_quote": "1) MarcaCardio 50mg VO c/12h",
                    "certainty": "HIGH",
                    "medication_status": "active",
                    "generic_hint": "Losartán",
                },
                {
                    "entity_type": "medication",
                    "value": "Gabapentina 300mg",
                    "evidence_quote": "2) Gabapentina [ilegible] mg VO noche",
                    "certainty": "LOW_ILLEGIBLE",
                    "medication_status": "active",
                },
                {
                    "entity_type": "medication",
                    "value": "NoExisteEnPNUME 10mg",
                    "evidence_quote": "3) NoExisteEnPNUME 10mg VO",
                    "certainty": "HIGH",
                },
                {
                    "entity_type": "allergy",
                    "value": "AlucinacionTotal",
                    "evidence_quote": "Cita inventada que jamas estuvo en el documento",
                    "certainty": "HIGH",
                },
            ]
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(llm_reply)}})

    settings = Settings(mock_llm=False, llm_base_url="http://llm-engine:11434", ollama_model="gemma3:4b")
    extractor = Pass1ExtractorService(
        settings=settings,
        http_transport=httpx.MockTransport(_handler),
    )

    raw_doc = (
        "Fecha: 2026-12-10 | 1) MarcaCardio 50mg VO c/12h. "
        "2) Gabapentina [ilegible] mg VO noche. "
        "3) NoExisteEnPNUME 10mg VO."
    )

    with caplog.at_level(logging.INFO):
        res = extractor.extract("src-rx-001", raw_doc)

    assert len(captured_requests) == 1
    assert "format" in captured_requests[0]
    assert res.source_id == "src-rx-001"

    # 1. La entidad alucinada fue filtrada
    assert all(e.value != "AlucinacionTotal" for e in res.entities)
    assert len(res.entities) == 3

    # 2. Cruce PNUME por generic_hint
    e_los = res.entities[0]
    assert e_los.dci_verified is True
    assert e_los.dci_name == "Losartán potásico"
    assert e_los.event_date == "2026-12-10"

    # 3. Regla crítica US-03: si es LOW_ILLEGIBLE, bloquea el '300mg' inventado por el modelo
    e_gaba = res.entities[1]
    assert e_gaba.certainty == CertaintyLevel.LOW_ILLEGIBLE
    assert "300" not in e_gaba.value
    assert "[ilegible]" in e_gaba.value
    assert e_gaba.dci_name == "Gabapentina"

    # 4. Medicamento fuera del PNUME lleva etiqueta explícita
    e_unv = res.entities[2]
    assert e_unv.dci_verified is False
    assert e_unv.dci_name == UNVERIFIED_DCI_LABEL

    # 5. Auditoría de privacidad: cero texto clínico ni citas en logs
    assert "MarcaCardio" not in caplog.text
    assert "Gabapentina" not in caplog.text
    assert "source_id=src-rx-001" in caplog.text


def test_pass1_mock_llm_mode_and_catalog_handlers() -> None:
    mock_service = Pass1ExtractorService(settings=Settings(mock_llm=True))
    res = mock_service.extract(
        "src-mock-02",
        "Fecha: 2026-12-11 | Rp/ Paracetamol 500 mg c/8h. Suspendió Enalapril 10 mg. Alergia: Ibuprofeno.",
    )
    meds = [e for e in res.entities if e.entity_type == EntityType.MEDICATION]
    assert any(m.dci_name == "Paracetamol" and m.medication_status == MedicationStatus.ACTIVE for m in meds)
    assert any(
        m.dci_name == "Enalapril maleato" and m.medication_status == MedicationStatus.PREVIOUS
        for m in meds
    )
    assert any(e.entity_type == EntityType.ALLERGY and "Ibuprofeno" in e.value for e in res.entities)

    dci_res = search_pnume_catalog(q="Losartan", limit=5)
    assert dci_res["count"] >= 1

    ipress_res = search_ipress_catalog(q="DOS DE MAYO", prefer_lima=True, limit=5)
    assert ipress_res["count"] >= 1
