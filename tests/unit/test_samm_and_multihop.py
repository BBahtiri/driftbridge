"""Unit tests for Catena-X SAMM 2.2.0 Aspect adapter, dataset loader, and 3-tier cascade (Step 2)."""

from __future__ import annotations

from pathlib import Path

from driftbridge.adapters.samm_catenax import SammAspectAdapter
from driftbridge.benchmark.datasets import load_telemetry_csv_or_synthetic
from driftbridge.core.models import MappingStatus
from driftbridge.core.sentinel import UnknownSemanticValue, is_unknown


def test_samm_aspect_adapter_parses_catenax_urn_and_quarantines() -> None:
    adapter = SammAspectAdapter()
    payload = adapter.build_aspect_payload(
        aspect_urn="urn:samm:io.catenax.week_based_capacity_group:2.0.0#WeekBasedCapacityGroup",
        property_name="maximumCapacity",
        value=800.0,
        unit="{units}/(8.h)",
        catenax_id="urn:uuid:bpn-supplier-001",
    )
    assert payload["sammVersion"] == "2.0.0"
    assert payload["aspectUrn"].startswith("urn:samm:io.catenax.")

    obs = adapter.extract_observation(
        payload,
        property_name="maximumCapacity",
        mapping_id="catenax:capacity",
        reference_signals={"delivered_units": 95.0},
    )
    assert obs.raw_value == 800.0
    assert obs.source_model_version == "2.0.0"
    assert obs.source_unit == "{units}/(8.h)"
    assert obs.source_iri == "urn:samm:io.catenax.week_based_capacity_group#maximumCapacity"

    wrapped_ok = adapter.wrap_translated_aspect(payload, "maximumCapacity", 100.0, target_unit="{units}/h")
    assert wrapped_ok["properties"]["maximumCapacity"]["value"] == 100.0
    assert wrapped_ok["semanticStatus"] == "ACTIVE"

    sentinel = UnknownSemanticValue(
        mapping_id="catenax:capacity",
        status=MappingStatus.QUARANTINED,
        reason="SAMM aspect version bumped to 3.0.0",
    )
    wrapped_q = adapter.wrap_translated_aspect(payload, "maximumCapacity", sentinel, target_unit="{units}/h")
    assert wrapped_q["semanticStatus"] == "QUARANTINED_BOTTOM"
    assert wrapped_q["properties"]["maximumCapacity"]["value"]["symbol"] == "⊥"
    assert is_unknown(sentinel)


def test_dataset_loader_reads_local_csv_and_falls_back_cleanly(tmp_path: Path) -> None:
    # Fallback when external CC-BY-NC dataset is not downloaded locally
    fallback = load_telemetry_csv_or_synthetic(csv_path=None, steps=30, seed=7)
    assert len(fallback) == 30
    assert all("target" in row and "ref_power_kw" in row for row in fallback)

    # Real CSV ingestion (e.g., BATS / Brick / plant historian export)
    csv_file = tmp_path / "plant_telemetry.csv"
    csv_file.write_text(
        "timestamp,target,ref_power_kw\n"
        "2026-12-25T12:00:00Z,101.2,202.4\n"
        "2026-12-25T12:01:00Z,99.5,199.0\n",
        encoding="utf-8",
    )
    loaded = load_telemetry_csv_or_synthetic(csv_path=csv_file, steps=2, seed=7)
    assert len(loaded) == 2
    assert loaded[0]["target"] == 101.2
    assert loaded[1]["ref_power_kw"] == 199.0
