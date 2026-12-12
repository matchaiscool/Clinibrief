"""US-03: Extracción atómica con Gemma Pass 1 + Validación Pydantic v2 + Cruce DCI (US-04).

Principios obligatorios (CONTRIBUTING.md §4 y reglas_desarrollo.md §3):
1. Inferencia estrictamente local vía `LLM_BASE_URL` (por defecto `http://llm-engine:11434` Ollama `gemma3:4b`).
2. Soporte determinista cuando `MOCK_LLM=true` para pruebas rápidas sin GPU/Ollama.
3. Regla anti-alucinación: toda `evidence_quote` debe existir literalmente en `raw_text`.
4. Regla `LOW_ILLEGIBLE`: ante trazos ilegibles o dudosos, marcar `LOW_ILLEGIBLE` y prohibido inferir dosis.
5. Cero PHI en logs: solo se registra `source_id`, estado y latencia con `log_source_event`.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings, get_settings
from app.privacy import get_safe_logger, log_source_event
from app.schemas import (
    CertaintyLevel,
    EntityType,
    ExtractedEntity,
    MedicationStatus,
    Pass1Result,
)
from app.services.dci_catalog import DCICatalogService, get_dci_catalog_service

_ILLEGIBLE_MARKERS = ("[ilegible]", "ilegible", "???", "[borroso]", "[dudoso]")
_NUMERIC_DOSE_RE = re.compile(
    r"\b(\d+(?:[.,]\d+)?)\s*(mg|mcg|g|ml|ui|%)\b",
    flags=re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_LATAM_DATE_RE = re.compile(r"\b(\d{2})/(\d{2})/(20\d{2})\b")
_FREQ_RE = re.compile(
    r"\b(?:c/\s*\d+\s*h(?:rs?)?|cada\s+\d+\s+horas?|cada\s+(?:manana|mañana|noche|dia|día)|en\s+ayunas)\b",
    flags=re.IGNORECASE,
)
_ALLERGY_RE = re.compile(
    r"alergi(?:a|co|ca)[^:.\n]*[:\s]+([A-Za-zÁÉÍÓÚáéíóúÑñ0-9\s-]{3,45})",
    flags=re.IGNORECASE,
)
_LAB_RE = re.compile(
    r"\b([A-Za-zÁÉÍÓÚáéíóúÑñ0-9\s()]{3,40}?)\s*:\s*(\d+(?:[.,]\d+)?\s*(?:%|mg/dL|g/dL|U/L|mmol/L))",
    flags=re.IGNORECASE,
)

PASS1_SYSTEM_PROMPT = (
    "Eres el motor clínico de extracción atómica (Pass 1) de ClinicBrief.\n"
    "REGLAS ESTRICTAS:\n"
    "1. NO diagnostiques, NO prescribas ni inventes valores ausentes.\n"
    "2. Extrae entidades con entity_type en: medication, dosage, frequency, allergy, lab_value, date, symptom.\n"
    "3. 'evidence_quote' DEBE ser una subcadena textual exacta copiada literalmente del texto de entrada.\n"
    "4. Si una dosis, concentración o palabra es dudosa, borrosa o dice '[ilegible]', asigna "
    "certainty='LOW_ILLEGIBLE' y NUNCA inventes números ni miligramos.\n"
    "5. Para 'medication': asigna medication_status ('active', 'previous' si fue suspendido, o 'unknown') y "
    "si es una marca comercial coloca su principio activo genérico en español en 'generic_hint'.\n"
    "6. Responde únicamente en JSON siguiendo el esquema solicitado."
)


class Pass1ExtractionError(Exception):
    """Error controlado durante la ejecución del Pase 1."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


class _LLMAtomicItem(BaseModel):
    """Ítem intermedio devuelto por Gemma antes de validación y cruce DCI."""

    model_config = ConfigDict(extra="ignore")

    entity_type: EntityType
    value: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)
    certainty: CertaintyLevel
    medication_status: MedicationStatus | None = None
    event_date: str | None = None
    generic_hint: str | None = None


class _LLMExtractionEnvelope(BaseModel):
    """Sobre JSON Schema enviado al campo `format` de Ollama (`gemma3`)."""

    model_config = ConfigDict(extra="ignore")

    entities: list[_LLMAtomicItem] = Field(default_factory=list)


def _extract_json_dict(raw_content: str) -> dict[str, Any]:
    cleaned = (raw_content or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("Respuesta sin objeto JSON válido.")
    return json.loads(cleaned[start : end + 1])


def _normalize_iso_date(text: str | None) -> str | None:
    if not text:
        return None
    iso_m = _ISO_DATE_RE.search(text)
    if iso_m:
        return iso_m.group(1)
    lat_m = _LATAM_DATE_RE.search(text)
    if lat_m:
        day, month, year = lat_m.groups()
        return f"{year}-{month}-{day}"
    return None


def _anchor_verbatim_quote(raw_text: str, candidate_quote: str, value: str) -> str | None:
    """Garantiza que `evidence_quote` sea una cita literal real dentro de `raw_text`."""
    quote = (candidate_quote or "").strip()
    if quote and quote in raw_text:
        return quote

    if quote:
        flex_pattern = re.sub(r"(\\\s)+", r"\\s+", re.escape(quote))
        hit = re.search(flex_pattern, raw_text, flags=re.IGNORECASE)
        if hit:
            return hit.group(0)

    clean_val = re.sub(r"\[[^\]]*\]", "", (value or "")).strip()
    if clean_val and len(clean_val) >= 3:
        for chunk in re.split(r"[\n|.;]+", raw_text):
            c_strip = chunk.strip()
            if clean_val.lower() in c_strip.lower() and c_strip in raw_text:
                return c_strip
        idx = raw_text.lower().find(clean_val.lower())
        if idx != -1:
            left = max(0, idx - 15)
            right = min(len(raw_text), idx + len(clean_val) + 35)
            return raw_text[left:right].strip()

    return None


def _has_illegible_marker(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _ILLEGIBLE_MARKERS)


def _strip_hallucinated_numbers_on_illegible(value: str, quote: str) -> str:
    """Regla US-03: si es `LOW_ILLEGIBLE`, elimina cualquier dosis numérica no presente en la cita."""
    quote_numbers = set(re.findall(r"\d+(?:[.,]\d+)?", quote))

    def _replace_if_invented(match: re.Match[str]) -> str:
        num = match.group(1)
        if num not in quote_numbers:
            return "[ilegible]"
        return match.group(0)

    sanitized = _NUMERIC_DOSE_RE.sub(_replace_if_invented, value).strip()
    return sanitized or "[ilegible]"


class Pass1ExtractorService:
    """Ejecuta Gemma Pass 1 (US-03) e integra normalización DCI contra PNUME (US-04)."""

    def __init__(
        self,
        settings: Settings | None = None,
        catalog: DCICatalogService | None = None,
        http_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.catalog = catalog or get_dci_catalog_service()
        self.logger = get_safe_logger("clinicbrief.pass1", self.settings.log_level)
        self._http_transport = http_transport

    def extract(
        self,
        source_id: str,
        raw_text: str,
        *,
        default_event_date: str | None = None,
    ) -> Pass1Result:
        """Procesa el texto de un `source_id` y devuelve `Pass1Result` validado."""
        t0 = time.perf_counter()
        cleaned_source_id = (source_id or "").strip()
        cleaned_text = (raw_text or "").strip()
        if not cleaned_source_id or not cleaned_text:
            raise Pass1ExtractionError("source_id y raw_text son obligatorios.", status_code=400)

        inferred_doc_date = _normalize_iso_date(default_event_date) or _normalize_iso_date(
            cleaned_text
        )

        try:
            if self.settings.mock_llm:
                raw_items = self._extract_deterministic_local(cleaned_text, inferred_doc_date)
            else:
                raw_items = self._extract_via_ollama_gemma(cleaned_text, inferred_doc_date)

            entities = self._validate_and_enrich_items(
                source_id=cleaned_source_id,
                raw_text=cleaned_text,
                items=raw_items,
                fallback_date=inferred_doc_date,
            )
            result = Pass1Result(source_id=cleaned_source_id, entities=entities)
        except Pass1ExtractionError:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            log_source_event(self.logger, "pass1_extract", cleaned_source_id, "error", duration_ms)
            raise
        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            log_source_event(self.logger, "pass1_extract", cleaned_source_id, "error", duration_ms)
            raise Pass1ExtractionError(
                "Error al procesar la extracción atómica en Pass 1.", status_code=502
            ) from exc

        duration_ms = (time.perf_counter() - t0) * 1000.0
        log_source_event(self.logger, "pass1_extract", cleaned_source_id, "ok", duration_ms)
        return result

    def _extract_via_ollama_gemma(
        self,
        raw_text: str,
        doc_date: str | None,
    ) -> list[_LLMAtomicItem]:
        """Invoca Gemma en `settings.llm_base_url` con JSON Schema estricto."""
        user_prompt = (
            f"Fecha referencial del documento: {doc_date or 'no especificada'}\n"
            "Extrae todas las entidades clínicas atómicas del siguiente texto:\n"
            f"{raw_text}"
        )
        request_body = {
            "model": self.settings.ollama_model,
            "stream": False,
            "format": _LLMExtractionEnvelope.model_json_schema(),
            "options": {"temperature": 0.0},
            "messages": [
                {"role": "system", "content": PASS1_SYSTEM_PROMPT},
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
            raise Pass1ExtractionError(
                "No se pudo conectar con el motor Gemma local en LLM_BASE_URL.",
                status_code=503,
            ) from exc

        content = (body.get("message") or {}).get("content") or body.get("response") or ""
        parsed_dict = _extract_json_dict(content)
        envelope = _LLMExtractionEnvelope.model_validate(parsed_dict)
        return envelope.entities

    def _validate_and_enrich_items(
        self,
        *,
        source_id: str,
        raw_text: str,
        items: list[_LLMAtomicItem],
        fallback_date: str | None,
    ) -> list[ExtractedEntity]:
        """Aplica guardas anti-alucinación, regla `LOW_ILLEGIBLE` y cruce PNUME (US-04)."""
        validated: list[ExtractedEntity] = []

        for item in items:
            quote = _anchor_verbatim_quote(raw_text, item.evidence_quote, item.value)
            if not quote:
                # Descartar entidad sin respaldo literal en el documento original
                continue

            certainty = item.certainty
            val = item.value.strip()

            if _has_illegible_marker(val) or (
                _has_illegible_marker(quote)
                and item.entity_type in {EntityType.MEDICATION, EntityType.DOSAGE}
            ):
                certainty = CertaintyLevel.LOW_ILLEGIBLE

            if certainty == CertaintyLevel.LOW_ILLEGIBLE:
                val = _strip_hallucinated_numbers_on_illegible(val, quote)

            med_status = (
                item.medication_status
                if item.entity_type == EntityType.MEDICATION
                else None
            )
            if item.entity_type == EntityType.MEDICATION and med_status is None:
                low_q = quote.lower()
                if any(w in low_q for w in ("suspend", "dejé", "deje", "dejó", "anterior")):
                    med_status = MedicationStatus.PREVIOUS
                else:
                    med_status = MedicationStatus.ACTIVE

            ev_date = _normalize_iso_date(item.event_date) or fallback_date

            entity = ExtractedEntity(
                entity_type=item.entity_type,
                value=val,
                source_id=source_id,
                evidence_quote=quote,
                certainty=certainty,
                medication_status=med_status,
                event_date=ev_date,
            )

            if entity.entity_type == EntityType.MEDICATION:
                entity = self.catalog.enrich_entity(entity, generic_hint=item.generic_hint)

            validated.append(entity)

        return validated

    def _extract_deterministic_local(
        self,
        raw_text: str,
        doc_date: str | None,
    ) -> list[_LLMAtomicItem]:
        """Extractor determinista basado en reglas cuando `MOCK_LLM=true` (cero datos sintéticos)."""
        items: list[_LLMAtomicItem] = []

        if doc_date:
            date_m = _ISO_DATE_RE.search(raw_text) or _LATAM_DATE_RE.search(raw_text)
            if date_m:
                items.append(
                    _LLMAtomicItem(
                        entity_type=EntityType.DATE,
                        value=doc_date,
                        evidence_quote=date_m.group(0),
                        certainty=CertaintyLevel.HIGH,
                        event_date=doc_date,
                    )
                )

        # Alergias explícitas
        for al_m in _ALLERGY_RE.finditer(raw_text):
            allergen = al_m.group(1).strip(" .,;-")
            if allergen:
                items.append(
                    _LLMAtomicItem(
                        entity_type=EntityType.ALLERGY,
                        value=allergen,
                        evidence_quote=al_m.group(0).strip(),
                        certainty=CertaintyLevel.HIGH,
                        event_date=doc_date,
                    )
                )

        # Valores de laboratorio con unidades
        for lab_m in _LAB_RE.finditer(raw_text):
            label = lab_m.group(1).strip()
            if label.lower() in {"fecha", "hora", "rp", "alergia", "edad"}:
                continue
            items.append(
                _LLMAtomicItem(
                    entity_type=EntityType.LAB_VALUE,
                    value=f"{label}: {lab_m.group(2).strip()}",
                    evidence_quote=lab_m.group(0).strip(),
                    certainty=CertaintyLevel.HIGH,
                    event_date=doc_date,
                )
            )

        # Segmentos de prescripción / medicamentos / dosis / frecuencias
        for segment in re.split(r"[\n|.;]+", raw_text):
            seg = segment.strip()
            if len(seg) < 4:
                continue
            low_seg = seg.lower()
            if low_seg.startswith("alergi"):
                continue

            is_illegible = _has_illegible_marker(seg)
            dose_m = _NUMERIC_DOSE_RE.search(seg)
            freq_m = _FREQ_RE.search(seg)

            # Candidato a línea de medicamento si tiene patrón farmacológico o coincide en PNUME
            first_words = re.sub(r"^\d+[).\-]\s*|^rp/\s*", "", seg, flags=re.IGNORECASE).strip()
            token_head = first_words.split()[0] if first_words else ""
            pnume_probe = (
                self.catalog.match_medication(first_words)
                if len(token_head) >= 3
                else None
            )

            if (pnume_probe and pnume_probe.dci_verified) or dose_m or is_illegible:
                if token_head and token_head.lower() not in {"fecha", "ipress", "renipress"}:
                    med_val = first_words.split("—")[0].split("-")[0].strip()[:80]
                    status = (
                        MedicationStatus.PREVIOUS
                        if any(w in low_seg for w in ("suspend", "dejé", "deje", "dejó"))
                        else MedicationStatus.ACTIVE
                    )
                    items.append(
                        _LLMAtomicItem(
                            entity_type=EntityType.MEDICATION,
                            value=med_val,
                            evidence_quote=seg,
                            certainty=(
                                CertaintyLevel.LOW_ILLEGIBLE
                                if is_illegible
                                else CertaintyLevel.HIGH
                            ),
                            medication_status=status,
                            event_date=doc_date,
                        )
                    )

            if dose_m:
                items.append(
                    _LLMAtomicItem(
                        entity_type=EntityType.DOSAGE,
                        value=dose_m.group(0),
                        evidence_quote=seg,
                        certainty=CertaintyLevel.HIGH,
                        event_date=doc_date,
                    )
                )
            if freq_m:
                items.append(
                    _LLMAtomicItem(
                        entity_type=EntityType.FREQUENCY,
                        value=freq_m.group(0),
                        evidence_quote=seg,
                        certainty=CertaintyLevel.HIGH,
                        event_date=doc_date,
                    )
                )

        return items
