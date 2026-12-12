"""US-04: Normalización en memoria con Datos Abiertos del Perú (PNUME + RENIPRESS/IPRESS).

Lee exclusivamente los catálogos oficiales incluidos en `backend/data/`:
- `pnume_medicamentos.csv` (PNUME / DIGEMID - MINSA)
- `ipress_lima.csv` (RENIPRESS / SUSALUD - Lima)
- `ipress_peru.csv` (RENIPRESS / SUSALUD - Perú)

Cumple CONTRIBUTING.md §4.2: cero registro de PHI, nombres de pacientes o citas en logs.
"""

from __future__ import annotations

import csv
import re
import time
import unicodedata
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from rapidfuzz import fuzz, process

from app.config import get_settings
from app.privacy import get_safe_logger
from app.schemas import CertaintyLevel, EntityType, ExtractedEntity, Pass1Result

UNVERIFIED_DCI_LABEL = "No verificado en catálogo"

_BACKEND_DATA_DIR = Path(__file__).resolve().parents[2] / "data"

_DOSAGE_TAIL_RE = re.compile(
    r"\b\d+(?:[.,]\d+)?\s*(?:mg|mcg|g|ml|ui|%|mg/ml|mcg/ml|mg/5ml|ui/ml)\b.*$",
    flags=re.IGNORECASE,
)
_PAREN_COMO_RE = re.compile(r"\(\s*como\s+[^)]+\)", flags=re.IGNORECASE)
_BRACKET_TAG_RE = re.compile(r"\[[^\]]*\]")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9+\s]")
_WHITESPACE_RE = re.compile(r"\s+")
_RENIPRESS_CODE_RE = re.compile(r"\b(\d{8})\b")

_PHARMA_SALT_TOKENS = frozenset(
    {
        "potasico",
        "potasica",
        "sodico",
        "sodica",
        "clorhidrato",
        "maleato",
        "sulfato",
        "tartrato",
        "ditartrato",
        "fumarato",
        "besilato",
        "bisulfato",
        "calcico",
        "calcica",
        "bromuro",
        "bromhidrato",
        "fosfato",
        "acetato",
        "citrato",
        "mesilato",
        "succinato",
        "dipropionato",
        "diclorhidrato",
    }
)

_FACILITY_PREFIX_RE = re.compile(
    r"^(?:c\.?\s*s\.?|p\.?\s*s\.?|centro\s+de\s+salud|puesto\s+de\s+salud|"
    r"posta\s+de\s+salud|hospital\s+nacional|hospital|hosp\.?|policlinico)\s+",
    flags=re.IGNORECASE,
)


def normalize_text(value: str) -> str:
    """Normaliza tildes, mayúsculas y signos para comparación determinista."""
    decomposed = unicodedata.normalize("NFD", value)
    without_accents = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    cleaned = _NON_ALNUM_RE.sub(" ", without_accents.lower())
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _clean_medication_query(raw_value: str) -> str:
    cleaned = _BRACKET_TAG_RE.sub(" ", raw_value)
    cleaned = _DOSAGE_TAIL_RE.sub(" ", cleaned)
    return normalize_text(cleaned)


def _strip_salt_tokens(norm_name: str) -> str:
    tokens = [tok for tok in norm_name.split() if tok not in _PHARMA_SALT_TOKENS]
    candidate = " ".join(tokens).strip()
    return candidate if len(candidate) >= 4 else norm_name


def _compact_conc(text: str | None) -> str:
    return normalize_text(text or "").replace(" ", "")


def _resolve_catalog_file(configured_path: str, default_filename: str) -> Path:
    candidate = Path(configured_path)
    if candidate.exists():
        return candidate
    fallback = _BACKEND_DATA_DIR / default_filename
    if fallback.exists():
        return fallback
    raise FileNotFoundError(
        f"No se encontró el catálogo oficial '{default_filename}' ni en '{configured_path}' ni en '{fallback}'."
    )


@dataclass(frozen=True)
class PNUMERecord:
    principio_activo: str
    concentracion: str
    forma_farmaceutica: str
    grupo: str
    subgrupo: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass(frozen=True)
class DCIMatchResult:
    dci_name: str
    dci_verified: bool
    match_method: str
    match_score: float
    concentracion: str | None = None
    forma_farmaceutica: str | None = None
    grupo: str | None = None
    subgrupo: str | None = None


@dataclass(frozen=True)
class IPRESSRecord:
    codigo_unico: str
    nombre_establecimiento: str
    institucion: str
    categoria: str
    tipo: str
    departamento: str
    provincia: str
    distrito: str
    estado: str
    condicion: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class DCICatalogService:
    """Índice en memoria de los catálogos oficiales PNUME e IPRESS del Perú."""

    def __init__(
        self,
        dci_csv_path: Path | None = None,
        ipress_lima_csv_path: Path | None = None,
        ipress_peru_csv_path: Path | None = None,
    ) -> None:
        settings = get_settings()
        logger = get_safe_logger("clinicbrief.dci_catalog", settings.log_level)
        t0 = time.perf_counter()

        resolved_dci = dci_csv_path or _resolve_catalog_file(
            settings.dci_catalog_path, "pnume_medicamentos.csv"
        )
        resolved_lima = ipress_lima_csv_path or _resolve_catalog_file(
            settings.ipress_catalog_path, "ipress_lima.csv"
        )
        resolved_peru = ipress_peru_csv_path or _resolve_catalog_file(
            str(resolved_lima.parent / "ipress_peru.csv"), "ipress_peru.csv"
        )

        self.pnume_records: list[PNUMERecord] = []
        self._pnume_by_key: dict[str, list[PNUMERecord]] = {}
        self._pnume_keys: list[str] = []

        self.ipress_by_code: dict[str, IPRESSRecord] = {}
        self._ipress_lima_names: dict[str, IPRESSRecord] = {}
        self._ipress_peru_names: dict[str, IPRESSRecord] = {}
        self._lima_keys: list[str] = []
        self._peru_keys: list[str] = []

        self._load_pnume(resolved_dci)
        self._load_ipress(resolved_peru, is_lima=False)
        self._load_ipress(resolved_lima, is_lima=True)

        duration_ms = (time.perf_counter() - t0) * 1000.0
        logger.info(
            "event=catalog_loaded status=ok pnume_rows=%d ipress_total=%d duration_ms=%.1f",
            len(self.pnume_records),
            len(self.ipress_by_code),
            duration_ms,
        )

    def _load_pnume(self, csv_path: Path) -> None:
        with csv_path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                rec = PNUMERecord(
                    principio_activo=(row.get("principio_activo") or "").strip(),
                    concentracion=(row.get("concentracion") or "").strip(),
                    forma_farmaceutica=(row.get("forma_farmaceutica") or "").strip(),
                    grupo=(row.get("grupo") or "").strip(),
                    subgrupo=(row.get("subgrupo") or "").strip(),
                )
                if not rec.principio_activo:
                    continue
                self.pnume_records.append(rec)

                full_norm = normalize_text(rec.principio_activo)
                no_paren = normalize_text(_PAREN_COMO_RE.sub(" ", rec.principio_activo))
                base_mol = _strip_salt_tokens(no_paren)

                for key in {full_norm, no_paren, base_mol}:
                    if len(key) >= 3:
                        self._pnume_by_key.setdefault(key, []).append(rec)

        self._pnume_keys = sorted(self._pnume_by_key.keys())

    def _load_ipress(self, csv_path: Path, *, is_lima: bool) -> None:
        name_index = self._ipress_lima_names if is_lima else self._ipress_peru_names
        with csv_path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                raw_code = (row.get("codigo_unico") or "").strip()
                name = (row.get("nombre_establecimiento") or "").strip()
                if not raw_code or not name:
                    continue
                code = raw_code.zfill(8)
                rec = IPRESSRecord(
                    codigo_unico=code,
                    nombre_establecimiento=name,
                    institucion=(row.get("institucion") or "").strip(),
                    categoria=(row.get("categoria") or "").strip(),
                    tipo=(row.get("tipo") or "").strip(),
                    departamento=(row.get("departamento") or "").strip(),
                    provincia=(row.get("provincia") or "").strip(),
                    distrito=(row.get("distrito") or "").strip(),
                    estado=(row.get("estado") or "").strip(),
                    condicion=(row.get("condicion") or "").strip(),
                )
                if code not in self.ipress_by_code or is_lima:
                    self.ipress_by_code[code] = rec

                norm_name = normalize_text(name)
                if len(norm_name) >= 3:
                    prev = name_index.get(norm_name)
                    if prev is None or (
                        prev.condicion != "EN FUNCIONAMIENTO"
                        and rec.condicion == "EN FUNCIONAMIENTO"
                    ):
                        name_index[norm_name] = rec

        if is_lima:
            self._lima_keys = sorted(self._ipress_lima_names.keys())
        else:
            self._peru_keys = sorted(self._ipress_peru_names.keys())

    @staticmethod
    def _pick_presentation(candidates: list[PNUMERecord], raw_Context: str) -> PNUMERecord:
        desired = _compact_conc(raw_Context)
        if desired:
            for rec in candidates:
                rc = _compact_conc(rec.concentracion)
                if rc and rc in desired:
                    return rec
        for rec in candidates:
            if rec.forma_farmaceutica.startswith("TAB"):
                return rec
        return candidates[0]

    def match_medication(
        self,
        raw_value: str,
        *,
        generic_hint: str | None = None,
        fuzzy_threshold: float = 85.0,
    ) -> DCIMatchResult:
        """Cruza el nombre extraído contra `pnume_medicamentos.csv` (US-04)."""
        raw_q = _clean_medication_query(raw_value)
        hint_q = _clean_medication_query(generic_hint) if generic_hint else ""

        if len(raw_q) < 3 and len(hint_q) < 3:
            return DCIMatchResult(
                dci_name=UNVERIFIED_DCI_LABEL,
                dci_verified=False,
                match_method="unverified",
                match_score=0.0,
            )

        # 1. Búsqueda exacta por nombre o molécula base sin sal
        for q in (raw_q, _strip_salt_tokens(raw_q)):
            if q and q in self._pnume_by_key:
                chosen = self._pick_presentation(self._pnume_by_key[q], raw_value)
                return DCIMatchResult(
                    dci_name=chosen.principio_activo,
                    dci_verified=True,
                    match_method="exact",
                    match_score=100.0,
                    concentracion=chosen.concentracion or None,
                    forma_farmaceutica=chosen.forma_farmaceutica or None,
                    grupo=chosen.grupo or None,
                    subgrupo=chosen.subgrupo or None,
                )

        # 2. Búsqueda por principio activo candidato (`generic_hint` desde Gemma Pass 1)
        for hq in (hint_q, _strip_salt_tokens(hint_q)):
            if hq and hq in self._pnume_by_key:
                chosen = self._pick_presentation(self._pnume_by_key[hq], raw_value)
                return DCIMatchResult(
                    dci_name=chosen.principio_activo,
                    dci_verified=True,
                    match_method="generic_hint",
                    match_score=100.0,
                    concentracion=chosen.concentracion or None,
                    forma_farmaceutica=chosen.forma_farmaceutica or None,
                    grupo=chosen.grupo or None,
                    subgrupo=chosen.subgrupo or None,
                )

        # 3. Similitud controlada con rapidfuzz para errores menores de OCR
        best_q = raw_q if len(raw_q) >= 4 else hint_q
        if len(best_q) >= 4 and self._pnume_keys:
            cutoff = fuzzy_threshold if len(best_q) >= 7 else max(fuzzy_threshold, 90.0)
            hit = process.extractOne(
                best_q,
                self._pnume_keys,
                scorer=fuzz.WRatio,
                score_cutoff=cutoff,
            )
            if hit is not None:
                matched_key, score, _ = hit
                chosen = self._pick_presentation(self._pnume_by_key[matched_key], raw_value)
                return DCIMatchResult(
                    dci_name=chosen.principio_activo,
                    dci_verified=True,
                    match_method="fuzzy",
                    match_score=round(float(score), 1),
                    concentracion=chosen.concentracion or None,
                    forma_farmaceutica=chosen.forma_farmaceutica or None,
                    grupo=chosen.grupo or None,
                    subgrupo=chosen.subgrupo or None,
                )

        return DCIMatchResult(
            dci_name=UNVERIFIED_DCI_LABEL,
            dci_verified=False,
            match_method="unverified",
            match_score=0.0,
        )

    def enrich_entity(
        self,
        entity: ExtractedEntity,
        *,
        generic_hint: str | None = None,
    ) -> ExtractedEntity:
        """Adjunta `dci_name` oficial o `'No verificado en catálogo'` a una `ExtractedEntity`."""
        if entity.entity_type != EntityType.MEDICATION:
            return entity

        # Si el nombre mismo del fármaco es ilegible, no forzar cruce
        cleaned_name = _clean_medication_query(entity.value)
        if entity.certainty == CertaintyLevel.LOW_ILLEGIBLE and len(cleaned_name) < 3:
            return entity.model_copy(
                update={
                    "dci_name": UNVERIFIED_DCI_LABEL,
                    "dci_verified": False,
                }
            )

        match = self.match_medication(entity.value, generic_hint=generic_hint)
        return entity.model_copy(
            update={
                "dci_name": match.dci_name,
                "dci_verified": match.dci_verified,
            }
        )

    def enrich_pass1_result(
        self,
        result: Pass1Result,
        *,
        generic_hints: dict[int, str] | None = None,
    ) -> Pass1Result:
        """Enriquece todas las entidades `medication` de un `Pass1Result`."""
        hints = generic_hints or {}
        enriched = [
            self.enrich_entity(ent, generic_hint=hints.get(idx))
            for idx, ent in enumerate(result.entities)
        ]
        return Pass1Result(source_id=result.source_id, entities=enriched)

    def match_ipress(
        self,
        institution_query: str | None = None,
        *,
        raw_text_for_code_scan: str | None = None,
        prefer_lima: bool = True,
        fuzzy_threshold: float = 88.0,
    ) -> IPRESSRecord | None:
        """Identifica un establecimiento en `ipress_lima.csv` / `ipress_peru.csv`."""
        for blob in (institution_query, raw_text_for_code_scan):
            if blob:
                for code in _RENIPRESS_CODE_RE.findall(blob):
                    padded = code.zfill(8)
                    if padded in self.ipress_by_code:
                        return self.ipress_by_code[padded]

        if not institution_query:
            return None

        full_q = normalize_text(institution_query)
        if len(full_q) < 3:
            return None

        stripped_q = normalize_text(_FACILITY_PREFIX_RE.sub("", institution_query))
        queries = [q for q in (full_q, stripped_q) if len(q) >= 4]
        if not queries:
            return None

        indexes = (
            [
                (self._ipress_lima_names, self._lima_keys),
                (self._ipress_peru_names, self._peru_keys),
            ]
            if prefer_lima
            else [
                (self._ipress_peru_names, self._peru_keys),
                (self._ipress_lima_names, self._lima_keys),
            ]
        )

        for name_map, _ in indexes:
            for q in queries:
                if q in name_map:
                    return name_map[q]

        for name_map, keys in indexes:
            if not keys:
                continue
            hit = process.extractOne(
                full_q,
                keys,
                scorer=fuzz.WRatio,
                score_cutoff=fuzzy_threshold,
            )
            if hit is not None:
                return name_map[hit[0]]

        return None

    def search_pnume(self, query: str, *, limit: int = 10) -> list[PNUMERecord]:
        """Búsqueda interactiva sobre `pnume_medicamentos.csv`."""
        q = _clean_medication_query(query) or normalize_text(query)
        if len(q) < 2:
            return []
        hits = process.extract(q, self._pnume_keys, scorer=fuzz.WRatio, limit=limit, score_cutoff=70.0)
        results: list[PNUMERecord] = []
        seen: set[tuple[str, str, str]] = set()
        for key, _, _ in hits:
            for rec in self._pnume_by_key[key]:
                sig = (rec.principio_activo, rec.concentracion, rec.forma_farmaceutica)
                if sig not in seen:
                    seen.add(sig)
                    results.append(rec)
                    if len(results) >= limit:
                        return results
        return results

    def search_ipress(self, query: str, *, prefer_lima: bool = True, limit: int = 10) -> list[IPRESSRecord]:
        """Búsqueda interactiva sobre `ipress_lima.csv` / `ipress_peru.csv`."""
        raw = (query or "").strip()
        if raw.isdigit() and raw.zfill(8) in self.ipress_by_code:
            return [self.ipress_by_code[raw.zfill(8)]]

        q = normalize_text(raw)
        if len(q) < 3:
            return []
        name_map = self._ipress_lima_names if prefer_lima else self._ipress_peru_names
        keys = self._lima_keys if prefer_lima else self._peru_keys
        hits = process.extract(q, keys, scorer=fuzz.WRatio, limit=limit, score_cutoff=75.0)
        return [name_map[key] for key, _, _ in hits]


@lru_cache(maxsize=1)
def get_dci_catalog_service() -> DCICatalogService:
    """Retorna la instancia cacheada en memoria de `DCICatalogService`."""
    return DCICatalogService()
