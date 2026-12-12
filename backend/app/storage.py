"""Almacenamiento local ligero en SQLite para fuentes ingresadas (US-01 / US-02)."""

import sqlite3
from pathlib import Path


def _connect(sqlite_path: str) -> sqlite3.Connection:
    db_file = Path(sqlite_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS sources (
            source_id TEXT PRIMARY KEY,
            source_type TEXT NOT NULL,
            stored_filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            file_size_bytes INTEGER NOT NULL,
            raw_text TEXT NOT NULL,
            ocr_mode TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def save_source_record(
    sqlite_path: str,
    *,
    source_id: str,
    source_type: str,
    stored_filename: str,
    mime_type: str,
    file_size_bytes: int,
    raw_text: str,
    ocr_mode: str,
    created_at: str,
) -> None:
    """Guarda metadatos y texto crudo de una fuente vinculada a source_id."""
    with _connect(sqlite_path) as conn:
        conn.execute(
            """
            INSERT INTO sources (
                source_id, source_type, stored_filename, mime_type,
                file_size_bytes, raw_text, ocr_mode, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                source_id,
                source_type,
                stored_filename,
                mime_type,
                file_size_bytes,
                raw_text,
                ocr_mode,
                created_at,
            ),
        )
        conn.commit()


def get_source_record(sqlite_path: str, source_id: str) -> dict[str, object] | None:
    """Obtiene un registro por source_id."""
    with _connect(sqlite_path) as conn:
        row = conn.execute(
            "SELECT * FROM sources WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        return dict(row) if row else None


def list_source_records(sqlite_path: str) -> list[dict[str, object]]:
    """Lista fuentes almacenadas ordenadas de mas reciente a mas antigua."""
    with _connect(sqlite_path) as conn:
        rows = conn.execute(
            """
            SELECT source_id, source_type, mime_type, file_size_bytes, ocr_mode, created_at
            FROM sources
            ORDER BY created_at DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]
