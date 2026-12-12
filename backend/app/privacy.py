"""Utilidades de privacidad (Privacy-by-Design): logs sin PHI y purga segura."""

import logging
import shutil
from pathlib import Path


def get_safe_logger(name: str, level: str = "INFO") -> logging.Logger:
    """Crea un logger estandar. Prohibido pasar texto clinico, nombres o citas."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger


def log_source_event(
    logger: logging.Logger,
    event: str,
    source_id: str,
    status: str,
    duration_ms: float | None = None,
) -> None:
    """Registra eventos de pipeline sin incluir PHI ni evidence_quote."""
    suffix = f" duration_ms={duration_ms:.1f}" if duration_ms is not None else ""
    logger.info("event=%s source_id=%s status=%s%s", event, source_id, status, suffix)


def purge_session_storage(upload_dir: str, sqlite_path: str) -> dict[str, int]:
    """Elimina archivos subidos y base local para purgar datos de paciente."""
    removed_files = 0
    upload_path = Path(upload_dir)
    if upload_path.exists():
        for item in upload_path.iterdir():
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)
            removed_files += 1
    else:
        upload_path.mkdir(parents=True, exist_ok=True)

    db_path = Path(sqlite_path)
    removed_db = 0
    if db_path.exists():
        db_path.unlink(missing_ok=True)
        removed_db = 1
    db_path.parent.mkdir(parents=True, exist_ok=True)

    return {"removed_uploads": removed_files, "removed_db": removed_db}
