"""Esquemas Pydantic v2 compartidos para ClinicBrief (US-01 a US-08)."""

from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field


class SourceType(str, Enum):
    """Tipo de fuente multimodal ingresada (US-01, US-02)."""

    PRESCRIPTION_IMAGE = "prescription_image"
    LAB_PDF = "lab_pdf"
    VOICE_NOTE = "voice_note"
    QUICK_TEXT = "quick_text"


class EntityType(str, Enum):
    """Tipos de entidad clinica atomica extraida en Pass 1 (US-03)."""

    MEDICATION = "medication"
    DOSAGE = "dosage"
    FREQUENCY = "frequency"
    ALLERGY = "allergy"
    LAB_VALUE = "lab_value"
    DATE = "date"
    SYMPTOM = "symptom"


class CertaintyLevel(str, Enum):
    """Nivel de legibilidad/certeza obligatorio (US-03)."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW_ILLEGIBLE = "LOW_ILLEGIBLE"


class MedicationStatus(str, Enum):
    """Estado de medicacion en consolidacion Pass 2 (US-05)."""

    ACTIVE = "active"
    PREVIOUS = "previous"
    UNKNOWN = "unknown"


class IngestResponse(BaseModel):
    """Respuesta estandar tras ingesta multimodal o nota rapida (US-01, US-02)."""

    source_id: str = Field(..., description="Identificador unico de la fuente")
    source_type: SourceType
    raw_text_char_count: int = Field(ge=0)
    status: str = "ingested"
    created_at: datetime


class ExtractedEntity(BaseModel):
    """Entidad clinica atomica validada con trazabilidad exacta (US-03, US-04)."""

    entity_type: EntityType
    value: str = Field(..., min_length=1)
    source_id: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1, description="Cita textual exacta de la fuente")
    certainty: CertaintyLevel
    dci_name: str | None = Field(
        default=None,
        description="Nombre generico oficial DCI o 'No verificado en catálogo' para medicamentos",
    )
    dci_verified: bool | None = Field(
        default=None,
        description="True si coincide con el catalogo CSV local; False si no verificado",
    )
    medication_status: MedicationStatus | None = None
    event_date: str | None = None


class Pass1Result(BaseModel):
    """Salida estructurada estricta del Pass 1 de Gemma (US-03)."""

    source_id: str
    entities: list[ExtractedEntity] = Field(default_factory=list)


class DuplicateAlert(BaseModel):
    """Alerta factual objetiva por duplicidad de principio activo DCI (US-06)."""

    dci_name: str
    message: str
    source_ids: list[str] = Field(default_factory=list)


class ClinicalSummary(BaseModel):
    """Resumen clinico consolidado de 1 pagina estrictamente descriptivo (US-05, US-06)."""

    generated_at: datetime
    allergies: list[ExtractedEntity] = Field(default_factory=list)
    active_medications: list[ExtractedEntity] = Field(default_factory=list)
    previous_medications: list[ExtractedEntity] = Field(default_factory=list)
    timeline: list[ExtractedEntity] = Field(default_factory=list)
    lab_results: list[ExtractedEntity] = Field(default_factory=list)
    alerts: list[DuplicateAlert] = Field(default_factory=list)
