"""Endpoints REST de Épica 2: Extracción Gemma Pass 1 (US-03) y Catálogos PNUME/IPRESS (US-04)."""

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.schemas import Pass1Result
from app.services.dci_catalog import get_dci_catalog_service
from app.services.pass1_extractor import Pass1ExtractionError, Pass1ExtractorService

router = APIRouter(prefix="/api", tags=["epic-2"])


class Pass1ExtractRequest(BaseModel):
    """Solicitud de extracción atómica para un documento o transcripción ya ingresado."""

    source_id: str = Field(..., min_length=1, max_length=64)
    raw_text: str = Field(..., min_length=1)
    default_event_date: str | None = Field(
        default=None,
        description="Fecha ISO YYYY-MM-DD opcional asociada al documento fuente.",
    )


@router.post("/pass1/extract", response_model=Pass1Result)
def extract_pass1_entities(payload: Pass1ExtractRequest) -> Pass1Result:
    """Ejecuta Gemma Pass 1 (US-03) y normaliza fármacos contra PNUME (US-04)."""
    service = Pass1ExtractorService()
    try:
        return service.extract(
            source_id=payload.source_id,
            raw_text=payload.raw_text,
            default_event_date=payload.default_event_date,
        )
    except Pass1ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/catalog/dci/search")
def search_pnume_catalog(
    q: str = Query(..., min_length=2, description="Nombre o principio activo a buscar en PNUME"),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, object]:
    """Busca medicamentos oficiales en `pnume_medicamentos.csv` en milisegundos."""
    catalog = get_dci_catalog_service()
    matches = [rec.to_dict() for rec in catalog.search_pnume(q, limit=limit)]
    return {"count": len(matches), "results": matches}


@router.get("/catalog/ipress/search")
def search_ipress_catalog(
    q: str = Query(..., min_length=2, description="Nombre o código único RENIPRESS"),
    prefer_lima: bool = Query(default=True),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, object]:
    """Busca establecimientos de salud en `ipress_lima.csv` / `ipress_peru.csv`."""
    catalog = get_dci_catalog_service()
    matches = [
        rec.to_dict() for rec in catalog.search_ipress(q, prefer_lima=prefer_lima, limit=limit)
    ]
    return {"count": len(matches), "results": matches}
