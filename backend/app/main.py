"""API base de ClinicBrief (Fase 0: salud, privacidad y contratos)."""

import json
from pathlib import Path
import httpx
from fastapi import FastAPI

from app.config import get_settings
from app.privacy import get_safe_logger, purge_session_storage
from app.routers.ingest import router as ingest_router
from app.routers.epic2 import router as epic2_router
from app.routers.epic3 import router as epic3_router
from app.routers.epic4 import router as epic4_router
from app.schemas import ClinicalSummary

settings = get_settings()
logger = get_safe_logger("clinicbrief.api", settings.log_level)

app = FastAPI(
    title="ClinicBrief Local API",
    version="0.1.0",
    description="API local privacy-first para prototipado de ClinicBrief (US-01 a US-08).",
)
app.include_router(ingest_router)
app.include_router(epic2_router)
app.include_router(epic3_router)
app.include_router(epic4_router)


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Verifica estado del backend y conectividad interna con Ollama."""
    llm_status = "mock" if settings.mock_llm else "unreachable"
    if not settings.mock_llm:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{settings.llm_base_url}/api/tags")
                if resp.status_code == 200:
                    models = [m.get("name", "") for m in resp.json().get("models", [])]
                    has_model = any(
                        m == settings.ollama_model or m == f"{settings.ollama_model}:latest"
                        for m in models
                    )
                    llm_status = "ready" if has_model else "model_pending"
        except httpx.HTTPError:
            llm_status = "unreachable"

    return {
        "status": "ok",
        "privacy_mode": "local_only",
        "mock_llm": str(settings.mock_llm).lower(),
        "ollama_model": settings.ollama_model,
        "llm_status": llm_status,
    }


@app.delete("/api/session")
def purge_session() -> dict[str, object]:
    """Elimina archivos temporales y BD local de la sesion actual."""
    result = purge_session_storage(settings.upload_dir, settings.sqlite_path)
    logger.info("event=session_purge status=ok removed_uploads=%s", result["removed_uploads"])
    return {"status": "purged", **result}


@app.get("/api/contracts/sample", response_model=ClinicalSummary)
def get_synthetic_sample() -> ClinicalSummary:
    """Retorna un resumen sintetico para probar UI/integracion antes de conectar Pass 2."""
    sample_path = Path("/app/fixtures/synthetic/sample_summary.json")
    data = json.loads(sample_path.read_text(encoding="utf-8"))
    return ClinicalSummary.model_validate(data)
