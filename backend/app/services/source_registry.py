"""Registro local de fuentes para trazabilidad View Source (US-07)."""

import json
import re
import uuid
from pathlib import Path

from fastapi import HTTPException

from app.storage import get_source_record

SOURCE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
ALLOWED_EXTENSIONS = {
    ".jpg": "prescription_image",
    ".jpeg": "prescription_image",
    ".png": "prescription_image",
    ".pdf": "lab_pdf",
    ".wav": "voice_note",
    ".mp3": "voice_note",
    ".m4a": "voice_note",
    ".txt": "quick_text",
}


class SourceRegistry:
    def __init__(self, upload_dir: str, sqlite_path: str | None = None) -> None:
        self.upload_dir = Path(upload_dir)
        self.sqlite_path = sqlite_path
        self.upload_dir.mkdir(parents=True, exist_ok=True)

    def _validate_source_id(self, source_id: str) -> str:
        if not SOURCE_ID_PATTERN.fullmatch(source_id):
            raise HTTPException(status_code=400, detail="source_id invalido")
        return source_id

    def _source_dir(self, source_id: str) -> Path:
        return self.upload_dir / self._validate_source_id(source_id)

    def register_text(
        self,
        text: str,
        source_type: str = "quick_text",
        source_id: str | None = None,
    ) -> dict[str, object]:
        if not text.strip():
            raise HTTPException(status_code=400, detail="El texto no puede estar vacio")
        resolved_id = self._validate_source_id(source_id) if source_id else uuid.uuid4().hex
        source_dir = self._source_dir(resolved_id)
        source_dir.mkdir(parents=True, exist_ok=True)
        (source_dir / "source.txt").write_text(text, encoding="utf-8")
        metadata = {
            "source_id": resolved_id,
            "source_type": source_type,
            "raw_text_char_count": len(text),
            "original_filename": "source.txt",
        }
        (source_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False),
            encoding="utf-8",
        )
        return metadata

    def register_upload(
        self,
        filename: str,
        content: bytes,
        source_type: str | None = None,
        source_id: str | None = None,
    ) -> dict[str, object]:
        if not content:
            raise HTTPException(status_code=400, detail="El archivo esta vacio")
        suffix = Path(filename).suffix.lower()
        resolved_type = source_type or ALLOWED_EXTENSIONS.get(suffix)
        if resolved_type is None:
            raise HTTPException(status_code=415, detail="Formato de fuente no permitido")
        resolved_id = self._validate_source_id(source_id) if source_id else uuid.uuid4().hex
        source_dir = self._source_dir(resolved_id)
        source_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(filename).name
        (source_dir / safe_name).write_bytes(content)
        metadata = {
            "source_id": resolved_id,
            "source_type": resolved_type,
            "raw_text_char_count": 0,
            "original_filename": safe_name,
            "file_extension": suffix,
        }
        (source_dir / "metadata.json").write_text(
            json.dumps(metadata, ensure_ascii=False),
            encoding="utf-8",
        )
        return metadata

    def get_source(self, source_id: str, evidence_quote: str | None = None) -> dict[str, object]:
        record = get_source_record(self.sqlite_path, source_id) if self.sqlite_path else None
        if record:
            text = str(record["raw_text"])
            start = text.find(evidence_quote.strip()) if evidence_quote and evidence_quote.strip() else -1
            highlight = None
            if evidence_quote:
                quote = evidence_quote.strip()
                highlight = {
                    "quote": evidence_quote,
                    "found": start >= 0,
                    "start": start if start >= 0 else None,
                    "end": start + len(quote) if start >= 0 else None,
                }
            return {
                "source_id": source_id,
                "source_type": record["source_type"],
                "text": text or None,
                "highlight": highlight,
                "original_filename": record["stored_filename"],
                "mime_type": record["mime_type"],
            }

        source_dir = self._source_dir(source_id)
        metadata_path = source_dir / "metadata.json"
        if not metadata_path.exists():
            raise HTTPException(status_code=404, detail="Fuente no encontrada")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        text = ""
        text_path = source_dir / "source.txt"
        if text_path.exists():
            text = text_path.read_text(encoding="utf-8")

        highlight = None
        if evidence_quote:
            normalized = evidence_quote.strip()
            start = text.find(normalized) if normalized else -1
            highlight = {
                "quote": evidence_quote,
                "found": start >= 0,
                "start": start if start >= 0 else None,
                "end": start + len(normalized) if start >= 0 else None,
            }
        return {**metadata, "text": text or None, "highlight": highlight}

    def get_original_path(self, source_id: str) -> tuple[Path, dict[str, object]]:
        record = get_source_record(self.sqlite_path, source_id) if self.sqlite_path else None
        if record:
            original = self.upload_dir / str(record["stored_filename"])
            if not original.is_file():
                raise HTTPException(status_code=404, detail="Archivo original no disponible")
            return original, {
                "source_id": source_id,
                "source_type": record["source_type"],
                "original_filename": record["stored_filename"],
                "mime_type": record["mime_type"],
            }

        source_dir = self._source_dir(source_id)
        metadata_path = source_dir / "metadata.json"
        if not metadata_path.exists():
            raise HTTPException(status_code=404, detail="Fuente no encontrada")
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        original = source_dir / str(metadata["original_filename"])
        if not original.exists():
            raise HTTPException(status_code=404, detail="Archivo original no disponible")
        return original, metadata
