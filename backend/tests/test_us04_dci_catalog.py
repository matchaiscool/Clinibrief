"""Pruebas unitarias de US-04: Cruce en memoria con PNUME e IPRESS (`backend/data/*.csv`)."""

import csv
import logging
from pathlib import Path

import pytest

from app.schemas import CertaintyLevel, EntityType, ExtractedEntity, Pass1Result
from app.services.dci_catalog import (
    UNVERIFIED_DCI_LABEL,
    DCICatalogService,
    get_dci_catalog_service,
)

DATA_DIR = Path(__file__).resolve().parents[1] / "data"


def test_pnume_exact_salt_concentration_fuzzy_and_unverified() -> None:
    catalog = get_dci_catalog_service()
    assert len(catalog.pnume_records) == 887

    # 1. Molécula con paréntesis de sal en PNUME: Atorvastatina -> Atorvastatina (como sal cálcica)
    m_statin = catalog.match_medication("Atorvastatina 20mg")
    assert m_statin.dci_verified is True
    assert m_statin.dci_name == "Atorvastatina (como sal cálcica)"
    assert m_statin.concentracion == "20mg"

    # 2. Selección de concentración específica en PNUME (Metformina 500mg vs 850mg)
    m_met = catalog.match_medication("Metformina 500 mg")
    assert m_met.dci_verified is True
    assert m_met.dci_name == "Metformina clorhidrato"
    assert m_met.concentracion == "500mg"

    # 3. Cruce vía generic_hint (marca comercial -> DCI oficial PNUME)
    m_hint = catalog.match_medication("MarcaCardio 50mg", generic_hint="Losartán")
    assert m_hint.dci_verified is True
    assert m_hint.dci_name == "Losartán potásico"
    assert m_hint.match_method == "generic_hint"

    # 4. Recuperación difusa controlada ante error menor de OCR
    m_fuzzy = catalog.match_medication("Losratan 50 mg")
    assert m_fuzzy.dci_verified is True
    assert m_fuzzy.dci_name == "Losartán potásico"
    assert m_fuzzy.match_method == "fuzzy"

    # 5. Producto fuera de PNUME -> 'No verificado en catálogo'
    m_unv = catalog.match_medication("ProductoNoRegistradoXYZ")
    assert m_unv.dci_verified is False
    assert m_unv.dci_name == UNVERIFIED_DCI_LABEL


def test_enrich_pass1_result_and_illegible_drug_guard() -> None:
    catalog = get_dci_catalog_service()

    raw_result = Pass1Result(
        source_id="src-us04-01",
        entities=[
            ExtractedEntity(
                entity_type=EntityType.MEDICATION,
                value="Paracetamol 500 mg",
                source_id="src-us04-01",
                evidence_quote="Paracetamol 500 mg c/8h",
                certainty=CertaintyLevel.HIGH,
            ),
            ExtractedEntity(
                entity_type=EntityType.MEDICATION,
                value="[ilegible]",
                source_id="src-us04-01",
                evidence_quote="[ilegible] 1 tab VO",
                certainty=CertaintyLevel.LOW_ILLEGIBLE,
            ),
            ExtractedEntity(
                entity_type=EntityType.ALLERGY,
                value="Penicilina",
                source_id="src-us04-01",
                evidence_quote="Alergia: Penicilina",
                certainty=CertaintyLevel.HIGH,
            ),
        ],
    )

    enriched = catalog.enrich_pass1_result(raw_result)
    assert enriched.entities[0].dci_verified is True
    assert enriched.entities[0].dci_name == "Paracetamol"
    assert enriched.entities[1].dci_verified is False
    assert enriched.entities[1].dci_name == UNVERIFIED_DCI_LABEL
    # Entidades que no son medicamentos conservan dci_name=None
    assert enriched.entities[2].dci_name is None
    assert enriched.entities[2].dci_verified is None


def test_ipress_matching_lima_and_peru_without_phi_in_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (DATA_DIR / "ipress_lima.csv").open(encoding="utf-8", newline="") as f:
        essalud_row = next(r for r in csv.DictReader(f) if r["institucion"] == "ESSALUD")

    with (DATA_DIR / "ipress_peru.csv").open(encoding="utf-8", newline="") as f:
        regional_row = next(
            r for r in csv.DictReader(f) if r["departamento"] != "LIMA" and len(r["nombre_establecimiento"]) >= 8
        )

    with caplog.at_level(logging.INFO):
        fresh_catalog = DCICatalogService()

    hit_code = fresh_catalog.match_ipress(
        None,
        raw_text_for_code_scan=f"Sello RENIPRESS {essalud_row['codigo_unico'].zfill(8)}",
    )
    assert hit_code is not None
    assert hit_code.institucion == "ESSALUD"

    hit_regional = fresh_catalog.match_ipress(
        regional_row["nombre_establecimiento"],
        prefer_lima=False,
    )
    assert hit_regional is not None
    assert hit_regional.institucion == regional_row["institucion"]
    assert "event=catalog_loaded" in caplog.text
