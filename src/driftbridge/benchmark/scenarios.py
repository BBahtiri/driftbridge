"""14 deterministic DriftBench-L5 scenarios (12 unannounced semantic drifts + 2 physical negative controls)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from driftbridge.core.models import ImpactLevel, MappingRecord, ValueType


class StreamScenarioSpec(BaseModel):
    """Specification of one federated signal stream inside a DriftBench-L5 scenario."""

    mapping_id: str
    attribute_name: str
    initial_mapping: MappingRecord
    protocol: Literal["raw", "basyx_aas", "ngsi_ld"] = "raw"

    # Pre-drift ground-truth generation
    base_target_value: float | str
    noise_rel_std: float = 0.015
    pre_raw_scale: float = 1.0
    pre_raw_offset: float = 0.0
    reference_ratios: dict[str, float] = Field(default_factory=dict)

    # Post-drift supplier behavior (at t >= drift_step)
    post_raw_scale: float = 1.0
    post_raw_offset: float = 0.0
    post_target_scale: float = 1.0  # Changes only for genuine physical disruptions (S13, S14)!
    post_target_ramp_max: float | None = None  # For S14 gradual correlated ramp
    post_model_version: str = "1.0.0"
    post_source_unit_tag: str | None = None
    post_context_iri: str | None = None
    post_partner_metadata: dict[str, str] = Field(default_factory=dict)
    pre_partner_metadata: dict[str, str] = Field(default_factory=dict)


class DriftScenario(BaseModel):
    """Complete deterministic DriftBench-L5 scenario definition."""

    scenario_id: str
    category: str
    description: str
    is_negative_control: bool = False
    drift_step: int = 40
    total_steps: int = 120
    steward_review_delay_steps: int = 3
    seed: int = 42
    streams: list[StreamScenarioSpec]


def _build_all_scenarios() -> list[DriftScenario]:
    cap_mapping = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:submodel:capacity#value",
        target_iri="urn:assembler:planning#hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        impact_level=ImpactLevel.MEDIUM,
    )
    avail_mapping = MappingRecord(
        mapping_id="supplier:availability",
        source_iri="urn:supplier:submodel:availability#value",
        target_iri="urn:assembler:planning#availability",
        source_unit="%",
        target_unit="%",
        transform_expr="x",
        boundary_definition="includes_scheduled_maintenance",
        impact_level=ImpactLevel.MEDIUM,
    )

    return [
        # S01: Shift-to-hour capacity reporting drift (flagship example)
        DriftScenario(
            scenario_id="S01_shift_to_hour_capacity",
            category="time_base_rate",
            description="Supplier switches capacity from units/8h-shift to units/h (8x drop, steady deliveries).",
            seed=101,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:capacity",
                    attribute_name="capacity",
                    initial_mapping=cap_mapping,
                    base_target_value=100.0,
                    pre_raw_scale=8.0,
                    post_raw_scale=1.0,
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/h", "time_base": "1h"},
                )
            ],
        ),
        # S02: Metric to Imperial mass drift
        DriftScenario(
            scenario_id="S02_metric_to_imperial_mass",
            category="unit_system",
            description="Supplier switches part_mass from kg to lb_av (2.2046x jump).",
            seed=102,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:part_mass",
                    attribute_name="part_mass",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:part_mass",
                        source_iri="urn:supplier:part_mass",
                        target_iri="urn:assembler:part_mass_kg",
                        source_unit="kg",
                        target_unit="kg",
                        transform_expr="x",
                        impact_level=ImpactLevel.LOW,
                    ),
                    base_target_value=50.0,
                    pre_raw_scale=1.0,
                    post_raw_scale=2.20462262185,
                    reference_ratios={"pallet_load_n": 9.81},
                    pre_partner_metadata={"unit": "kg"},
                    post_partner_metadata={"unit": "[lb_av]"},
                )
            ],
        ),
        # S03: Celsius to Fahrenheit affine drift
        DriftScenario(
            scenario_id="S03_celsius_to_fahrenheit_temp",
            category="affine_unit",
            description="Supplier switches curing_temp from Celsius to Fahrenheit (1.8x + 32).",
            seed=103,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:curing_temp",
                    attribute_name="curing_temp",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:curing_temp",
                        source_iri="urn:supplier:curing_temp",
                        target_iri="urn:assembler:curing_temp_c",
                        source_unit="Cel",
                        target_unit="Cel",
                        transform_expr="x",
                        allow_negative=True,
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=80.0,
                    noise_rel_std=0.02,
                    pre_raw_scale=1.0,
                    pre_raw_offset=0.0,
                    post_raw_scale=1.8,
                    post_raw_offset=32.0,
                    reference_ratios={"heater_kw": 0.5},
                    pre_partner_metadata={"unit": "Cel"},
                    post_partner_metadata={"unit": "[degF]"},
                )
            ],
        ),
        # S04: Percent to Ratio OEE normalization drift
        DriftScenario(
            scenario_id="S04_percent_to_ratio_oee",
            category="scale_normalization",
            description="Supplier switches OEE from 0..100% to 0..1 fraction.",
            seed=104,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:oee",
                    attribute_name="oee",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:oee",
                        source_iri="urn:supplier:oee",
                        target_iri="urn:assembler:oee_pct",
                        source_unit="%",
                        target_unit="%",
                        transform_expr="x",
                        impact_level=ImpactLevel.LOW,
                    ),
                    base_target_value=85.0,
                    pre_raw_scale=1.0,
                    post_raw_scale=0.01,
                    reference_ratios={"good_units_ratio": 0.01},
                    pre_partner_metadata={"unit": "%"},
                    post_partner_metadata={"unit": "1"},
                )
            ],
        ),
        # S05: Conceptual boundary redefinition (maintenance excluded from availability)
        DriftScenario(
            scenario_id="S05_availability_maintenance_boundary",
            category="conceptual_boundary",
            description="Supplier redefines availability boundary to exclude scheduled maintenance (+15 pct pts).",
            seed=105,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:availability",
                    attribute_name="availability",
                    initial_mapping=avail_mapping,
                    base_target_value=80.0,
                    noise_rel_std=0.01,
                    pre_raw_scale=1.0,
                    post_raw_scale=1.0,
                    post_raw_offset=15.0,
                    reference_ratios={"uptime_sensor_pct": 1.0},
                    pre_partner_metadata={
                        "unit": "%",
                        "boundary_definition": "includes_scheduled_maintenance",
                    },
                    post_partner_metadata={
                        "unit": "%",
                        "boundary_definition": "excludes_scheduled_maintenance",
                    },
                )
            ],
        ),
        # S06: Lead time days to hours
        DriftScenario(
            scenario_id="S06_lead_time_days_to_hours",
            category="time_base",
            description="Supplier switches lead_time from days to hours (24x jump).",
            seed=106,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:lead_time",
                    attribute_name="lead_time",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:lead_time",
                        source_iri="urn:supplier:lead_time",
                        target_iri="urn:assembler:lead_time_h",
                        source_unit="d",
                        target_unit="h",
                        transform_expr="x * 24.0",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=48.0,
                    pre_raw_scale=1.0 / 24.0,
                    post_raw_scale=1.0,
                    reference_ratios={"transit_hours": 1.0},
                    pre_partner_metadata={"unit": "d", "time_base": "24h"},
                    post_partner_metadata={"unit": "h", "time_base": "1h"},
                )
            ],
        ),
        # S07: FIWARE Orion-LD @context IRI collision on categorical attribute
        DriftScenario(
            scenario_id="S07_iri_context_collision_category",
            category="iri_collision",
            description="NGSI-LD @context collides attribute 'category' onto a different canonical IRI (Orion-LD bug).",
            seed=107,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:category",
                    attribute_name="category",
                    protocol="ngsi_ld",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:category",
                        source_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
                        target_iri="urn:assembler:category",
                        source_unit="{nominal}",
                        target_unit="{nominal}",
                        transform_expr="x",
                        value_type=ValueType.CATEGORICAL,
                        expected_context_iri="https://smartdatamodels.org/dataModel.Manufacturing/category",
                        impact_level=ImpactLevel.LOW,
                    ),
                    base_target_value="CNC_MILLING",
                    post_context_iri="https://smartdatamodels.org/dataModel.ManufacturingV2/category",
                    pre_partner_metadata={
                        "iri_canonical": "https://smartdatamodels.org/dataModel.Manufacturing/category",
                        "model_version": "1.0.0",
                    },
                    post_partner_metadata={
                        "iri_canonical": "https://smartdatamodels.org/dataModel.ManufacturingV2/category",
                        "model_version": "1.0.0",
                    },
                )
            ],
        ),
        # S08: Unannounced BaSyx AAS / SAMM version bump (1.0.0 -> 2.0.0, kW -> W)
        DriftScenario(
            scenario_id="S08_samm_silent_version_bump",
            category="samm_version_bump",
            description="BaSyx AAS Submodel silently bumps SAMM version 1.0.0->2.0.0 switching power from kW to W.",
            seed=108,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:power_kw",
                    attribute_name="power_kw",
                    protocol="basyx_aas",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:power_kw",
                        source_iri="urn:supplier:samm:power#value",
                        target_iri="urn:assembler:power_kw",
                        source_model_version="1.0.0",
                        source_unit="kW",
                        target_unit="kW",
                        transform_expr="x",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=120.0,
                    pre_raw_scale=1.0,
                    post_raw_scale=1000.0,
                    post_model_version="2.0.0",
                    post_source_unit_tag="W",
                    reference_ratios={"delivered_units": 0.8},
                    pre_partner_metadata={"unit": "kW", "model_version": "1.0.0"},
                    post_partner_metadata={"unit": "W", "model_version": "2.0.0"},
                )
            ],
        ),
        # S09: Sign convention inversion on net inventory delta
        DriftScenario(
            scenario_id="S09_sign_convention_net_flow",
            category="sign_inversion",
            description="Supplier inverts net_inventory_delta sign convention (+export -> +import).",
            seed=109,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:net_inventory_delta",
                    attribute_name="net_inventory_delta",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:net_inventory_delta",
                        source_iri="urn:supplier:net_inventory_delta",
                        target_iri="urn:assembler:net_inventory_delta",
                        source_unit="{units}",
                        target_unit="{units}",
                        transform_expr="x",
                        allow_negative=True,
                        sign_convention="positive_export",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=50.0,
                    pre_raw_scale=1.0,
                    post_raw_scale=-1.0,
                    reference_ratios={"shipped_minus_recv": 1.0},
                    pre_partner_metadata={"unit": "{units}", "sign_convention": "positive_export"},
                    post_partner_metadata={"unit": "{units}", "sign_convention": "positive_import"},
                )
            ],
        ),
        # S10: High-impact cost basis drift (per unit -> per lot of 100)
        DriftScenario(
            scenario_id="S10_cost_basis_unit_to_lot",
            category="cost_basis_high_impact",
            description="Supplier changes unit_cost from USD/unit to USD/100-unit-lot (HIGH impact escalates to steward).",
            seed=110,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:unit_cost",
                    attribute_name="unit_cost",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:unit_cost",
                        source_iri="urn:supplier:unit_cost",
                        target_iri="urn:assembler:unit_cost_usd",
                        source_unit="USD/{unit}",
                        target_unit="USD/{unit}",
                        transform_expr="x",
                        impact_level=ImpactLevel.HIGH,
                    ),
                    base_target_value=12.5,
                    pre_raw_scale=1.0,
                    post_raw_scale=100.0,
                    reference_ratios={"invoice_total_per_unit": 1.0},
                    pre_partner_metadata={"unit": "USD/{unit}"},
                    post_partner_metadata={"unit": "USD/(100.{unit})"},
                )
            ],
        ),
        # S11: Aggregation window shift (15min mean -> instantaneous peak)
        DriftScenario(
            scenario_id="S11_aggregation_window_shift",
            category="aggregation_window",
            description="Supplier switches peak_load from 15min_mean to instantaneous_peak (+35% jump, mean power steady).",
            seed=111,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:peak_load",
                    attribute_name="peak_load",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:peak_load",
                        source_iri="urn:supplier:peak_load",
                        target_iri="urn:assembler:load_kw",
                        source_unit="kW",
                        target_unit="kW",
                        transform_expr="x",
                        aggregation_window="15min_mean",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=100.0,
                    noise_rel_std=0.012,
                    pre_raw_scale=1.0,
                    post_raw_scale=1.35,
                    reference_ratios={"mean_power_kw": 1.0},
                    pre_partner_metadata={
                        "unit": "kW",
                        "boundary_definition": "default",
                        "aggregation_window": "15min_mean",
                    },
                    post_partner_metadata={
                        "unit": "kW",
                        "boundary_definition": "default",
                        "aggregation_window": "instantaneous_peak",
                    },
                )
            ],
        ),
        # S12: Compound simultaneous drift (capacity unit shift + availability boundary shift within shared budget <= 6)
        DriftScenario(
            scenario_id="S12_compound_unit_and_boundary_drift",
            category="compound_multi_attribute",
            description="Simultaneous capacity unit shift (8h->1h) and availability boundary shift under shared 6-unit privacy budget.",
            seed=112,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:capacity",
                    attribute_name="capacity",
                    initial_mapping=cap_mapping,
                    base_target_value=100.0,
                    pre_raw_scale=8.0,
                    post_raw_scale=1.0,
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/h", "time_base": "1h"},
                ),
                StreamScenarioSpec(
                    mapping_id="supplier:availability",
                    attribute_name="availability",
                    initial_mapping=avail_mapping,
                    base_target_value=80.0,
                    noise_rel_std=0.01,
                    pre_raw_scale=1.0,
                    post_raw_offset=15.0,
                    reference_ratios={"uptime_sensor_pct": 1.0},
                    pre_partner_metadata={
                        "unit": "%",
                        "boundary_definition": "includes_scheduled_maintenance",
                    },
                    post_partner_metadata={
                        "unit": "%",
                        "boundary_definition": "excludes_scheduled_maintenance",
                    },
                ),
            ],
        ),
        # S13: Negative Control 1 — Genuine 87.5% Physical Factory Outage
        DriftScenario(
            scenario_id="S13_neg_physical_factory_outage",
            category="negative_control_outage",
            description="Genuine 87.5% factory outage: BOTH capacity and delivered_units drop 8x (MUST NOT false-alarm).",
            is_negative_control=True,
            seed=113,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:capacity",
                    attribute_name="capacity",
                    initial_mapping=cap_mapping,
                    base_target_value=100.0,
                    pre_raw_scale=8.0,
                    post_raw_scale=8.0,
                    post_target_scale=0.125,  # True physical throughput really dropped 87.5%!
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                )
            ],
        ),
        # S14: Negative Control 2 — Genuine +40% Physical Capacity Ramp
        DriftScenario(
            scenario_id="S14_neg_seasonal_demand_regime_shift",
            category="negative_control_ramp",
            description="Genuine +40% correlated physical throughput ramp across capacity, deliveries, and power (MUST NOT false-alarm).",
            is_negative_control=True,
            seed=114,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:capacity",
                    attribute_name="capacity",
                    initial_mapping=cap_mapping,
                    base_target_value=100.0,
                    pre_raw_scale=8.0,
                    post_raw_scale=8.0,
                    post_target_scale=1.0,
                    post_target_ramp_max=1.40,
                    reference_ratios={"delivered_units": 0.95, "power_kw": 2.0},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                )
            ],
        ),
    ]


ALL_SCENARIOS: list[DriftScenario] = _build_all_scenarios()
