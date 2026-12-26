"""22 deterministic DriftBench-L5 v0.2 scenarios (16 repairable drifts, 2 quarantine-hold adversarial/offline, 4 negative controls)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from driftbridge.core.models import ImpactLevel, MappingRecord, ValueType


class StreamScenarioSpec(BaseModel):
    """Specification of one federated signal stream inside a DriftBench-L5 scenario."""

    mapping_id: str
    attribute_name: str
    initial_mapping: MappingRecord
    protocol: Literal["raw", "basyx_aas", "ngsi_ld", "samm_catenax"] = "raw"

    # Pre-drift ground-truth generation
    base_target_value: float | str
    noise_rel_std: float = 0.015
    raw_noise_rel_std: float = 0.0
    ref_noise_rel_std: float = 0.008
    pre_raw_scale: float = 1.0
    pre_raw_offset: float = 0.0
    reference_ratios: dict[str, float] = Field(default_factory=dict)

    # Post-drift supplier behavior (at t >= drift_step)
    post_raw_scale: float = 1.0
    post_raw_offset: float = 0.0
    creeping_drift_per_step: float = 0.0
    creeping_drift_max_mult: float | None = None
    post_target_scale: float = 1.0  # Changes only for genuine physical disruptions (S13, S14, S17, S18)!
    post_target_ramp_max: float | None = None
    post_model_version: str = "1.0.0"
    post_source_unit_tag: str | None = None
    post_context_iri: str | None = None
    samm_aspect_urn_pre: str | None = None
    samm_aspect_urn_post: str | None = None
    post_partner_metadata: dict[str, str] = Field(default_factory=dict)
    pre_partner_metadata: dict[str, str] = Field(default_factory=dict)


class DriftScenario(BaseModel):
    """Complete deterministic DriftBench-L5 v0.2 scenario definition."""

    scenario_id: str
    category: str
    description: str
    is_negative_control: bool = False
    expect_quarantine_hold: bool = False
    partner_offline: bool = False
    multi_hop_tiers: int = 2
    drift_step: int = 40
    total_steps: int = 120
    steward_review_delay_steps: int = 3
    seed: int = 42
    streams: list[StreamScenarioSpec]


def _build_v01_scenarios() -> list[DriftScenario]:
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
                    post_target_scale=0.125,
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                )
            ],
        ),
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


def _build_v02_hard_scenarios() -> list[DriftScenario]:
    cap_mapping = MappingRecord(
        mapping_id="supplier:capacity",
        source_iri="urn:supplier:submodel:capacity#value",
        target_iri="urn:assembler:planning#hourly_throughput",
        source_unit="{units}/(8.h)",
        target_unit="{units}/h",
        transform_expr="x / 8.0",
        impact_level=ImpactLevel.MEDIUM,
    )

    return [
        # S15: Byzantine / lying partner signs plausible but physically wrong unit ({units}/(4.h) instead of {units}/h)
        DriftScenario(
            scenario_id="S15_byzantine_lying_partner_attestation",
            category="byzantine_lying_partner",
            description=(
                "Supplier switches capacity 8h->1h, but partner A2A responder signs a FALSE attestation "
                "claiming {units}/(4.h). Safe_op shadow replay MUST reject it and hold ⊥."
            ),
            expect_quarantine_hold=True,
            seed=115,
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
                    post_partner_metadata={"unit": "{units}/(4.h)", "time_base": "4h"},  # LIE!
                )
            ],
        ),
        # S16: Gradual creeping drift (+1.0%/step up to 1.15 plateau) caught by CUSUM before corruption
        DriftScenario(
            scenario_id="S16_gradual_creeping_calibration_drift",
            category="gradual_creeping_drift",
            description="Slow +1%/step creeping aggregation bias reaching +15% while physical deliveries stay steady.",
            seed=116,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:power_kw",
                    attribute_name="power_kw",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:power_kw",
                        source_iri="urn:supplier:creeping_power",
                        target_iri="urn:assembler:power_kw",
                        source_unit="kW",
                        target_unit="kW",
                        transform_expr="x",
                        aggregation_window="15min_mean",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=100.0,
                    noise_rel_std=0.01,
                    ref_noise_rel_std=0.008,
                    pre_raw_scale=1.0,
                    post_raw_scale=1.0,
                    creeping_drift_per_step=0.01,
                    creeping_drift_max_mult=1.15,
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={
                        "unit": "kW",
                        "aggregation_window": "15min_mean",
                    },
                    post_partner_metadata={
                        "unit": "kW",
                        "aggregation_window": "rolling_max_drift",
                    },
                )
            ],
        ),
        # S17: Negative Control 3 — High-noise 70% physical outage
        DriftScenario(
            scenario_id="S17_high_noise_physical_outage_neg",
            category="negative_control_noisy_outage",
            description="Genuine 70% physical outage with noisy raw/reference sensors (adaptive floor MUST NOT false-alarm).",
            is_negative_control=True,
            seed=117,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:capacity",
                    attribute_name="capacity",
                    initial_mapping=cap_mapping,
                    base_target_value=100.0,
                    noise_rel_std=0.06,
                    raw_noise_rel_std=0.04,
                    ref_noise_rel_std=0.04,
                    pre_raw_scale=8.0,
                    post_raw_scale=8.0,
                    post_target_scale=0.30,
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                )
            ],
        ),
        # S18: Negative Control 4 — High-noise +50% physical demand surge
        DriftScenario(
            scenario_id="S18_high_noise_demand_surge_neg",
            category="negative_control_noisy_surge",
            description="Genuine +50% correlated physical demand surge under noisy sensors (MUST NOT false-alarm).",
            is_negative_control=True,
            seed=118,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:capacity",
                    attribute_name="capacity",
                    initial_mapping=cap_mapping,
                    base_target_value=100.0,
                    noise_rel_std=0.05,
                    raw_noise_rel_std=0.035,
                    ref_noise_rel_std=0.035,
                    pre_raw_scale=8.0,
                    post_raw_scale=8.0,
                    post_target_scale=1.50,
                    reference_ratios={"delivered_units": 0.95, "power_kw": 2.0},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                )
            ],
        ),
        # S19: Partner A2A responder offline / unreachable timeout -> graceful fail-closed ⊥
        DriftScenario(
            scenario_id="S19_partner_offline_timeout_graceful_bottom",
            category="partner_offline_timeout",
            description="Supplier switches capacity 8h->1h while A2A partner responder is offline; MUST hold ⊥ safely.",
            expect_quarantine_hold=True,
            partner_offline=True,
            seed=119,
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
        # S20: Unreferenced silent unit drift (zero physical reference signals -> SUSPECT -> ⊥ -> A2A repair)
        DriftScenario(
            scenario_id="S20_unreferenced_silent_unit_drift",
            category="unreferenced_silent_drift",
            description="Supplier shifts lead_time d->h with NO physical reference signals (SUSPECT -> ⊥ -> A2A repair).",
            seed=120,
            streams=[
                StreamScenarioSpec(
                    mapping_id="supplier:lead_time",
                    attribute_name="lead_time",
                    initial_mapping=MappingRecord(
                        mapping_id="supplier:lead_time",
                        source_iri="urn:supplier:unref_lead_time",
                        target_iri="urn:assembler:lead_time_h",
                        source_unit="d",
                        target_unit="h",
                        transform_expr="x * 24.0",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=48.0,
                    pre_raw_scale=1.0 / 24.0,
                    post_raw_scale=1.0,
                    reference_ratios={},  # No correlated reference signal!
                    pre_partner_metadata={"unit": "d", "time_base": "24h"},
                    post_partner_metadata={"unit": "h", "time_base": "1h"},
                )
            ],
        ),
        # S21: 3-tier cascading supply chain (Tier-2 -> Tier-1 -> OEM)
        DriftScenario(
            scenario_id="S21_multi_hop_cascading_federation",
            category="multi_hop_3tier_cascade",
            description="3-tier supply chain (Tier-2 -> Tier-1 -> OEM): algebraic ⊥ propagation prevents cascading OEM corruption.",
            multi_hop_tiers=3,
            seed=121,
            streams=[
                StreamScenarioSpec(
                    mapping_id="tier2:capacity->tier1:hourly_supply",
                    attribute_name="capacity",
                    initial_mapping=MappingRecord(
                        mapping_id="tier2:capacity->tier1:hourly_supply",
                        source_iri="urn:tier2:submodel:capacity#value",
                        target_iri="urn:tier1:planning#hourly_supply",
                        source_unit="{units}/(8.h)",
                        target_unit="{units}/h",
                        transform_expr="x / 8.0",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=100.0,
                    pre_raw_scale=8.0,
                    post_raw_scale=1.0,
                    reference_ratios={"tier2_delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "time_base": "8h"},
                    post_partner_metadata={"unit": "{units}/h", "time_base": "1h"},
                )
            ],
        ),
        # S22: Real Catena-X SAMM 2.2.0 Aspect JSON payload drift
        DriftScenario(
            scenario_id="S22_samm_real_aspect_payload_drift",
            category="catenax_samm_aspect",
            description="Real Catena-X SAMM 2.2.0 WeekBasedCapacityGroup aspect bumps v2.0.0->3.0.0 switching units 8h->1h.",
            seed=122,
            streams=[
                StreamScenarioSpec(
                    mapping_id="catenax:week_capacity",
                    attribute_name="maximumCapacity",
                    protocol="samm_catenax",
                    initial_mapping=MappingRecord(
                        mapping_id="catenax:week_capacity",
                        source_iri="urn:samm:io.catenax.week_based_capacity_group#maximumCapacity",
                        target_iri="urn:oem:planning#hourly_capacity",
                        source_model_version="2.0.0",
                        source_unit="{units}/(8.h)",
                        target_unit="{units}/h",
                        transform_expr="x / 8.0",
                        impact_level=ImpactLevel.MEDIUM,
                    ),
                    base_target_value=100.0,
                    pre_raw_scale=8.0,
                    post_raw_scale=1.0,
                    post_model_version="3.0.0",
                    post_source_unit_tag="{units}/h",
                    samm_aspect_urn_pre="urn:samm:io.catenax.week_based_capacity_group:2.0.0#WeekBasedCapacityGroup",
                    samm_aspect_urn_post="urn:samm:io.catenax.week_based_capacity_group:3.0.0#WeekBasedCapacityGroup",
                    reference_ratios={"delivered_units": 0.95},
                    pre_partner_metadata={"unit": "{units}/(8.h)", "model_version": "2.0.0"},
                    post_partner_metadata={"unit": "{units}/h", "model_version": "3.0.0"},
                )
            ],
        ),
    ]


V01_SCENARIOS: list[DriftScenario] = _build_v01_scenarios()
V02_HARD_SCENARIOS: list[DriftScenario] = _build_v02_hard_scenarios()
ALL_SCENARIOS: list[DriftScenario] = [*V01_SCENARIOS, *V02_HARD_SCENARIOS]
