"""US-05: Consolidación Clínica Factual de 1 Página (Gemma Pass 2 + Integración US-06).

Reglas clínicas y de privacidad (reglas_desarrollo.md §3 y CONTRIBUTING.md §4):
1. Redacción estrictamente descriptiva/factual: PROHIBIDO diagnosticar o emitir recomendaciones terapéuticas.
2. Consolida Alergias, Medicación Activa vs. Previa, Cronología de Eventos/Síntomas y Resultados de Laboratorio.
3. Conserva trazabilidad verificable (`source_id`, `evidence_quote`, `certainty`) y bloquea `source_id` inventados.
4. Ejecuta de forma determinista las alertas de duplicidad DCI (`US-06`) sobre la medicación activa consolidada.
5. Cero PHI en logs.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings, get_settings
from app.privacy import get_safe_logger
from app.schemas import (
    CertaintyLevel,
    ClinicalSummary,
    DuplicateAlert,
    EntityType,
    ExtractedEntity,
    MedicationStatus,
    Pass1Result,
)
from app.services.duplicity_alerts import detect_dci_duplicates

PASS2_SYSTEM_PROMPT = (
    "Eres el motor de consolidación clínica factual (Pass 2) de ClinicBrief.\n"
    "REGLAS OBLIGATORIAS:\n"
    "1. Redacción estrictamente descriptiva y factual. PROHIBIDO diagnosticar enfermedades, "
    "sugerir tratamientos o indicar cambios de medicación.\n"
    "2. Recibirás entidades extraídas en Pass 1 de múltiples documentos. Debes organizarlas en:\n"
    "   - allergies (unificando menciones repetidas sin perder trazabilidad),\n"
    "   - active_medications (fármacos en uso actual o incierto),\n"
    "   - previous_medications (fármacos suspendidos o previos),\n"
    "   - timeline (eventos y síntomas ordenados cronológicamente por event_date),\n"
    "   - lab_results (resultados de laboratorio recientes).\n"
    "3. PROHIBIDO inventar `source_id` o modificar `evidence_quote` o degradar/ocultar `LOW_ILLEGIBLE`.\n"
    "4. Responde únicamente en JSON cumpliendo el esquema."
)


class Pass2ConsolidationError(Exception):
    """Error controlado durante la consolidación de Pass 2."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class _Pass2LLMEnvelope(BaseModel):
    """Sobre JSON Schema enviado al campo `format` de Ollama para Gemma Pass 2."""

    model_config = ConfigDict(extra="ignore")

    allergies: list[ExtractedEntity] = Field(default_factory=list)
    active_medications: list[ExtractedEntity] = Field(default_factory=list)
    previous_medications: list[ExtractedEntity] = Field(default_factory=list)
    timeline: list[ExtractedEntity] = Field(default_factory=list)
    lab_results: list[ExtractedEntity] = Field(default_factory=list)


def _norm_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    no_accents = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(no_accents.lower().split())


def _extract_json_dict(raw_content: str) -> dict[str, Any]:
    cleaned = (raw_content or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("La salida de Gemma Pass 2 no contiene un objeto JSON válido.")
    return json.loads(cleaned[start : end + 1])


def _timeline_sort_key(entity: ExtractedEntity) -> str:
    if entity.event_date and re.match(r"^\d{4}-\d{2}-\d{2}$", entity.event_date):
        return entity.event_date
    return "9999-99-99"


class Pass2ConsolidatorService:
    """Consolida múltiples `Pass1Result` en una Ficha Clínica de 1 Página (`ClinicalSummary`)."""

    def __init__(
        self,
        settings: Settings | None = None,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.logger = get_safe_logger("clinicbrief.pass2", self.settings.log_level)
        self._http_transport = http_transport

    def consolidate(self, pass1_results: list[Pass1Result]) -> ClinicalSummary:
        """Consolida entidades de Pass 1 en `ClinicalSummary` con alertas deterministas US-06."""
        t0 = time.perf_counter()
        if not pass1_results:
            raise Pass2ConsolidationError(
                "Se requiere al menos un Pass1Result para consolidar la ficha clínica.",
                status_code=400,
            )

        valid_source_ids = {res.source_id for res in pass1_results}
        all_entities: list[ExtractedEntity] = []
        for res in pass1_results:
            for ent in res.entities:
                all_entities.append(ent)
                valid_source_ids.add(ent.source_id)

        try:
            if self.settings.mock_llm:
                envelope = self._consolidate_deterministic(all_entities)
            else:
                envelope = self._consolidate_via_ollama_gemma(pass1_results)

            summary = self._sanitize_and_build_summary(
                envelope=envelope,
                valid_source_ids=valid_source_ids,
                raw_entities=all_entities,
            )
        except Pass2ConsolidationError:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            self.logger.info(
                "event=pass2_consolidate status=error sources=%d duration_ms=%.1f",
                len(pass1_results),
                duration_ms,
            )
            raise
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            self.logger.info(
                "event=pass2_consolidate status=error sources=%d duration_ms=%.1f",
                len(pass1_results),
                duration_ms,
            )
            raise Pass2ConsolidationError(
                "Error al consolidar la ficha clínica en Pass 2.",
                status_code=502,
            ) from exc

        duration_ms = (time.perf_counter() - t0) * 1000.0
        self.logger.info(
            "event=pass2_consolidate status=ok sources=%d active_meds=%d alerts=%d duration_ms=%.1f",
            len(pass1_results),
            len(summary.active_medications),
            len(summary.alerts),
            duration_ms,
        )
        return summary

    def _consolidate_via_ollama_gemma(
        self,
        pass1_results: list[Pass1Result],
    ) -> _Pass2LLMEnvelope:
        """Invoca Gemma local (`LLM_BASE_URL`) con JSON Schema para consolidación Pass 2."""
        serialized = [res.model_dump(mode="json") for res in pass1_results]
        user_prompt = (
            "Consolida las siguientes entidades extraídas en Pass 1 en una ficha clínica factual "
            "de 1 página sin diagnosticar ni inventar datos:\n"
            f"{json.dumps(serialized, ensure_ascii=False)}"
        )

        request_body = {
            "model": self.settings.ollama_model,
            "stream": False,
            "format": _Pass2LLMEnvelope.model_json_schema(),
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": PASS2_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }

        url = f"{self.settings.llm_base_url.rstrip('/')}/api/chat"
        try:
            with httpx.Client(
                timeout=float(self.settings.llm_timeout_seconds),
                transport=self._http_transport,
            ) as client:
                response = client.post(url, json=request_body)
                response.raise_for_status()
                body = response.json()
        except httpx.HTTPError as exc:
            raise Pass2ConsolidationError(
                "No se pudo conectar con el motor Gemma local en LLM_BASE_URL.",
                status_code=503,
            ) from exc

        content = (body.get("message") or {}).get("content") or body.get("response") or ""
        parsed = _extract_json_dict(content)
        return _Pass2LLMEnvelope.model_validate(parsed)

    @staticmethod
    def _consolidate_deterministic(entities: list[ExtractedEntity]) -> _Pass2LLMEnvelope:
        """Consolidador determinista en memoria cuando `MOCK_LLM=true`."""
        allergies: list[ExtractedEntity] = []
        seen_allergies: set[str] = set()
        active_meds: list[ExtractedEntity] = []
        previous_meds: list[ExtractedEntity] = []
        labs: list[ExtractedEntity] = []
        timeline: list[ExtractedEntity] = []

        for ent in entities:
            if ent.entity_type == EntityType.ALLERGY:
                key = _norm_key(ent.value)
                if key not in seen_allergies:
                    seen_allergies.add(key)
                    allergies.append(ent)
            elif ent.entity_type == EntityType.MEDICATION:
                if ent.medication_status == MedicationStatus.PREVIOUS:
                    previous_meds.append(ent)
                else:
                    active_meds.append(
                        ent.model_copy(
                            update={"medication_status": ent.medication_status or MedicationStatus.ACTIVE}
                        )
                    )
            elif ent.entity_type == EntityType.LAB_VALUE:
                labs.append(ent)
            elif ent.entity_type in {EntityType.SYMPTOM, EntityType.DATE}:
                timeline.append(ent)

        timeline.sort(key=_timeline_sort_key)
        return _Pass2LLMEnvelope(
            allergies=allergies,
            active_medications=active_meds,
            previous_medications=previous_meds,
            timeline=timeline,
            lab_results=labs,
        )

    @staticmethod
    def _sanitize_and_build_summary(
        *,
        envelope: _Pass2LLMEnvelope,
        valid_source_ids: set[str],
        raw_entities: list[ExtractedEntity],
    ) -> ClinicalSummary:
        """Aplica integridad referencial de `source_id`, orden cronológico y alertas US-06."""
        # Mapa para impedir que el LLM degrade/altere certeza LOW_ILLEGIBLE de una cita original
        illegible_quotes = {
            (e.source_id, e.evidence_quote)
            for e in raw_entities
            if e.certainty == CertaintyLevel.LOW_ILLEGIBLE
        }

        def _filter_valid(items: list[ExtractedEntity]) -> list[ExtractedEntity]:
            clean: list[ExtractedEntity] = []
            for item in items:
                if item.source_id not in valid_source_ids:
                    continue
                if (item.source_id, item.evidence_quote) in illegible_quotes:
                    item = item.model_copy(update={"certainty": CertaintyLevel.LOW_ILLEGIBLE})
                clean.append(item)
            return clean

        allergies = _filter_valid(envelope.allergies)
        active_meds = _filter_valid(envelope.active_medications)
        previous_meds = _filter_valid(envelope.previous_medications)
        labs = _filter_valid(envelope.lab_results)
        timeline = sorted(_filter_valid(envelope.timeline), key=_timeline_sort_key)

        # Regla US-06 siempre determinista sobre la medicación activa consolidada
        alerts: list[DuplicateAlert] = detect_dci_duplicates(active_meds)

        return ClinicalSummary(
            generated_at=datetime.now(timezone.utc),
            allergies=allergies,
            active_medications=active_meds,
            previous_medications=previous_meds,
            timeline=timeline,
            lab_results=labs,
            alerts=alerts,
        )
