"""US-06: Detección determinista de alertas factuales por duplicidad de DCI.

Reglas clínicas y de privacidad (reglas_desarrollo.md §3 y CONTRIBUTING.md §4):
1. Detecta >= 2 medicamentos activos (no `previous`) con el mismo principio activo DCI
   verificado (`dci_verified=True`) y enlaza todos los `source_id` involucrados.
2. Mensaje estrictamente factual y objetivo: prohibido diagnosticar o indicar suspender/ajustar dosis.
3. Cero PHI en logs: solo registra conteos de alertas y latencia en milisegundos.
"""

from __future__ import annotations

import time
import unicodedata

from app.config import get_settings
from app.privacy import get_safe_logger
from app.schemas import (
    DuplicateAlert,
    EntityType,
    ExtractedEntity,
    MedicationStatus,
    Pass1Result,
)

UNVERIFIED_DCI_LABEL = "No verificado en catálogo"


def _canonical_dci_key(dci_name: str) -> str:
    decomposed = unicodedata.normalize("NFD", dci_name)
    no_accents = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(no_accents.lower().split())


def detect_dci_duplicates(entities: list[ExtractedEntity]) -> list[DuplicateAlert]:
    """Detecta duplicidades de principio activo DCI entre registros activos (US-06)."""
    settings = get_settings()
    logger = get_safe_logger("clinicbrief.duplicity", settings.log_level)
    t0 = time.perf_counter()

    grouped: dict[str, list[ExtractedEntity]] = {}
    canonical_display: dict[str, str] = {}

    for entity in entities:
        if entity.entity_type != EntityType.MEDICATION:
            continue
        if entity.medication_status == MedicationStatus.PREVIOUS:
            continue
        if not entity.dci_verified or not entity.dci_name:
            continue
        dci_clean = entity.dci_name.strip()
        if not dci_clean or dci_clean == UNVERIFIED_DCI_LABEL:
            continue

        key = _canonical_dci_key(dci_clean)
        grouped.setdefault(key, []).append(entity)
        canonical_display.setdefault(key, dci_clean)

    alerts: list[DuplicateAlert] = []
    for key, meds in grouped.items():
        if len(meds) < 2:
            continue

        distinct_source_ids: list[str] = []
        for med in meds:
            if med.source_id not in distinct_source_ids:
                distinct_source_ids.append(med.source_id)

        # Si dos marcas distintas del mismo DCI aparecen en la misma fuente, también se preserva trazabilidad
        source_ids = (
            distinct_source_ids
            if len(distinct_source_ids) >= 2
            else [med.source_id for med in meds]
        )
        dci_label = canonical_display[key]
        sources_count = len(distinct_source_ids)

        if sources_count >= 2:
            message = (
                f"Posible duplicidad terapéutica factual: se registran {len(meds)} medicamentos "
                f"activos con el mismo principio activo DCI ({dci_label}) en {sources_count} fuentes distintas."
            )
        else:
            message = (
                f"Posible duplicidad terapéutica factual: se registran {len(meds)} entradas activas "
                f"con el mismo principio activo DCI ({dci_label}) en el mismo documento fuente."
            )

        alerts.append(
            DuplicateAlert(
                dci_name=dci_label,
                message=message,
                source_ids=source_ids,
            )
        )

    duration_ms = (time.perf_counter() - t0) * 1000.0
    logger.info(
        "event=duplicity_check status=ok input_entities=%d alerts_count=%d duration_ms=%.1f",
        len(entities),
        len(alerts),
        duration_ms,
    )
    return alerts


def detect_duplicates_from_pass1_results(results: list[Pass1Result]) -> list[DuplicateAlert]:
    """Ejecuta `detect_dci_duplicates` sobre la unión de múltiples `Pass1Result`."""
    all_entities: list[ExtractedEntity] = []
    for res in results:
        all_entities.extend(res.entities)
    return detect_dci_duplicates(all_entities)
