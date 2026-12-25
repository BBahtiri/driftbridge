"""Unit tests for UCUM dimensional analysis and W3C SHACL validation gate (Task 3)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from driftbridge.core.models import ImpactLevel, MappingRecord, MappingStatus, ValueType
from driftbridge.validation.shacl_gate import ShaclValidator
from driftbridge.validation.ucum import UcumValidationMode, UcumValidator


@pytest.mark.parametrize(
    ("source_unit", "target_unit", "expr"),
    [
        ("{units}/(8.h)", "{units}/h", "x / 8.0"),
        ("{units}/h", "{units}/h", "x"),
        ("[lb_av]", "kg", "x * 0.45359237"),
        ("kg", "[lb_av]", "x * 2.20462262185"),
        ("[degF]", "Cel", "(x - 32.0) * 5.0 / 9.0"),
        ("Cel", "[degF]", "x * 1.8 + 32.0"),
        ("1", "%", "x * 100.0"),
        ("%", "1", "x / 100.0"),
        ("d", "h", "x * 24.0"),
        ("h", "d", "x / 24.0"),
        ("W", "kW", "x / 1000.0"),
        ("USD/(100.{unit})", "USD/{unit}", "x / 100.0"),
    ],
)
def test_ucum_validates_exact_unit_and_affine_transforms(
    source_unit: str,
    target_unit: str,
    expr: str,
) -> None:
    validator = UcumValidator()
    assert validator.is_known_unit(source_unit)
    assert validator.is_known_unit(target_unit)

    res = validator.validate_mapping_transform(source_unit, target_unit, expr)
    assert res.valid is True, res.message
    assert res.dimensionality_match is True
    assert res.numerical_match is True

    synthesized = validator.synthesize_transform(source_unit, target_unit)
    assert synthesized is not None
    res_synth = validator.validate_mapping_transform(source_unit, target_unit, synthesized)
    assert res_synth.valid is True, res_synth.message


def test_ucum_supports_sign_flipped_dimensionality_only_and_categorical_modes() -> None:
    validator = UcumValidator()

    # S09 sign flip fails EXACT, passes SIGN_FLIPPED
    exact_neg = validator.validate_mapping_transform("{units}", "{units}", "-x")
    assert exact_neg.valid is False

    flipped = validator.validate_mapping_transform(
        "{units}",
        "{units}",
        "-x",
        mode=UcumValidationMode.SIGN_FLIPPED,
    )
    assert flipped.valid is True
    assert flipped.dimensionality_match is True
    assert flipped.numerical_match is True

    # S05 / S11 boundary or aggregation shift passes DIMENSIONALITY_ONLY with numerical_match=False
    boundary = validator.validate_mapping_transform(
        "%",
        "%",
        "x - 15.0",
        mode=UcumValidationMode.DIMENSIONALITY_ONLY,
    )
    assert boundary.valid is True
    assert boundary.dimensionality_match is True
    assert boundary.numerical_match is False

    # S07 categorical passes CATEGORICAL with identity transform
    cat = validator.validate_mapping_transform(
        "{nominal}",
        "{nominal}",
        "x",
        mode=UcumValidationMode.CATEGORICAL,
    )
    assert cat.valid is True
    assert cat.dimensionality_match is True
    assert cat.numerical_match is True


def test_ucum_rejects_dimensional_mismatch_and_wrong_factor() -> None:
    validator = UcumValidator()

    dim_bad = validator.validate_mapping_transform("kg", "h", "x")
    assert dim_bad.valid is False
    assert dim_bad.dimensionality_match is False

    factor_bad = validator.validate_mapping_transform("{units}/(8.h)", "{units}/h", "x / 4.0")
    assert factor_bad.valid is False
    assert factor_bad.dimensionality_match is True
    assert factor_bad.numerical_match is False

    unknown_unit = validator.validate_mapping_transform("furlongs_per_fortnight", "kg", "x")
    assert unknown_unit.valid is False


def test_shacl_accepts_valid_mapping_and_rejects_repaired_active_without_evidence() -> None:
    shacl = ShaclValidator()

    v1 = MappingRecord(
        mapping_id="supplier:capacity->assembler:hourly_throughput",
        version=1,
        source_iri="urn:supplier:capacity",
        target_iri="urn:assembler:hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        status=MappingStatus.ACTIVE,
        impact_level=ImpactLevel.MEDIUM,
        created_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
        created_by="architect@assembler.example",
    )
    res_v1 = shacl.validate_mapping(v1)
    assert res_v1.conforms is True, res_v1.report_text
    assert res_v1.violation_count == 0

    # Repaired v2 ACTIVE mapping WITH evidence_score & attestation_id passes SHACL
    v2_good = v1.model_copy(
        update={
            "version": 2,
            "source_unit": "{units}/h",
            "transform_expr": "x",
            "evidence_score": 0.93,
            "attestation_id": "att-12345",
            "previous_version_iri": v1.resource_iri,
        }
    )
    res_v2_good = shacl.validate_mapping(v2_good)
    assert res_v2_good.conforms is True, res_v2_good.report_text

    # Repaired v2 ACTIVE mapping MISSING attestation_id or evidence_score MUST FAIL SHACL
    v2_bad = v1.model_copy(
        update={
            "version": 2,
            "source_unit": "{units}/h",
            "transform_expr": "x",
            "evidence_score": None,
            "attestation_id": None,
        }
    )
    res_v2_bad = shacl.validate_mapping(v2_bad)
    assert res_v2_bad.conforms is False
    assert res_v2_bad.violation_count >= 1

    # Categorical mapping conforms cleanly too
    cat_rec = MappingRecord(
        mapping_id="supplier:category->assembler:category",
        version=1,
        source_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
        target_iri="urn:assembler:category",
        source_unit="{nominal}",
        target_unit="{nominal}",
        transform_expr="x",
        value_type=ValueType.CATEGORICAL,
        created_at=datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC),
        created_by="architect@assembler.example",
    )
    assert shacl.validate_mapping(cat_rec).conforms is True
