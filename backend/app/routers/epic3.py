"""Endpoints REST de Épica 3: Consolidación Pass 2 (US-05) y Alertas de Duplicidad DCI (US-06)."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.schemas import ClinicalSummary, DuplicateAlert, Pass1Result
from app.services.duplicity_alerts import detect_duplicates_from_pass1_results
from app.services.pass2_consolidator import Pass2ConsolidationError, Pass2ConsolidatorService

router = APIRouter(prefix="/api", tags=["epic-3"])


class Pass2ConsolidateRequest(BaseModel):
    """Lista de resultados de Pass 1 (múltiples fuentes) a consolidar en 1 página."""

    pass1_results: list[Pass1Result] = Field(..., min_length=1)


@router.post("/pass2/consolidate", response_model=ClinicalSummary)
def consolidate_clinical_summary(payload: Pass2ConsolidateRequest) -> ClinicalSummary:
    """Consolida múltiples `Pass1Result` en una Ficha Clínica factual de 1 Página (US-05 + US-06)."""
    service = Pass2ConsolidatorService()
    try:
        return service.consolidate(payload.pass1_results)
    except Pass2ConsolidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.post("/alerts/duplicates", response_model=list[DuplicateAlert])
def check_dci_duplicates(payload: Pass2ConsolidateRequest) -> list[DuplicateAlert]:
    """Ejecuta directamente la regla determinista de duplicidad DCI (US-06)."""
    return detect_duplicates_from_pass1_results(payload.pass1_results)
