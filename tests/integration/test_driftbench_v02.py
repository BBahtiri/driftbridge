"""Integration tests for DriftBench-L5 v0.2 (22 scenarios, Byzantine, 3-tier, multi-seed, latency)."""

from __future__ import annotations

from driftbridge.benchmark.runner import DriftBenchRunner
from driftbridge.benchmark.scenarios import ALL_SCENARIOS, V01_SCENARIOS


def test_v02_has_22_scenarios_with_4_negative_controls_and_2_quarantine_holds() -> None:
    assert len(V01_SCENARIOS) == 14
    assert len(ALL_SCENARIOS) == 22
    negatives = [s for s in ALL_SCENARIOS if s.is_negative_control]
    holds = [s for s in ALL_SCENARIOS if s.expect_quarantine_hold]
    assert len(negatives) == 4
    assert len(holds) == 2
    assert {s.scenario_id for s in holds} == {
        "S15_byzantine_lying_partner_attestation",
        "S19_partner_offline_timeout_graceful_bottom",
    }


def test_v02_adversarial_and_hard_scenarios_handled_safely_by_driftbridge() -> None:
    hard_scenarios = ALL_SCENARIOS[14:]  # S15..S22
    runner = DriftBenchRunner(scenarios=hard_scenarios)
    report = runner.run_all(strategies=["static_mapping", "unconstrained_llm_repair", "driftbridge_neuro_symbolic"])

    by_id = {
        r.scenario_id: r
        for r in report.results
        if r.strategy == "driftbridge_neuro_symbolic"
    }

    # S15 Byzantine lying partner: REJECTED lying attestation, 0 unsafe promotions, 0 corrupted plans
    s15 = by_id["S15_byzantine_lying_partner_attestation"]
    assert s15.detected is True
    assert s15.repaired is False
    assert s15.unsafe_promotions == 0
    assert s15.corrupted_plans == 0
    assert s15.quarantined_steps >= 70

    # S16 Gradual creeping drift: caught by CUSUM within 20 steps
    s16 = by_id["S16_gradual_creeping_calibration_drift"]
    assert s16.detected is True
    assert s16.ttd_steps is not None and s16.ttd_steps <= 20
    assert s16.repaired is True

    # S17 & S18 Noisy physical negative controls: ZERO false alarms
    assert by_id["S17_high_noise_physical_outage_neg"].false_alarm is False
    assert by_id["S18_high_noise_demand_surge_neg"].false_alarm is False

    # S19 Partner offline timeout: graceful fail-closed ⊥, 0 corrupted plans, 0 crashes
    s19 = by_id["S19_partner_offline_timeout_graceful_bottom"]
    assert s19.detected is True
    assert s19.corrupted_plans == 0
    assert s19.unsafe_promotions == 0
    assert s19.quarantined_steps >= 75

    # S20 Unreferenced silent unit drift: SUSPECT -> ⊥ -> A2A repair -> 0 corrupted plans
    s20 = by_id["S20_unreferenced_silent_unit_drift"]
    assert s20.detected is True
    assert s20.repaired is True
    assert s20.corrupted_plans == 0

    # S21 3-tier cascading supply chain: ⊥ stops cascade to OEM -> 0 OEM corrupted plans
    s21 = by_id["S21_multi_hop_cascading_federation"]
    assert s21.detected is True
    assert s21.repaired is True
    assert s21.corrupted_plans == 0

    # S22 Real Catena-X SAMM 2.2.0 aspect payload drift: TTD=0, repaired, 0 corrupted plans
    s22 = by_id["S22_samm_real_aspect_payload_drift"]
    assert s22.detected is True
    assert s22.ttd_steps == 0
    assert s22.repaired is True
    assert s22.corrupted_plans == 0


def test_v02_multiseed_runner_produces_confidence_intervals_and_latency_stats() -> None:
    subset = [ALL_SCENARIOS[0], ALL_SCENARIOS[12], ALL_SCENARIOS[16]]  # S01, S13, S17
    runner = DriftBenchRunner(scenarios=subset)
    report = runner.run_all(strategies=["driftbridge_neuro_symbolic"], seeds=3)

    assert report.seeds_per_scenario == 3
    assert len(report.results) == 9  # 3 scenarios x 3 seeds
    summary = report.summaries[0]
    assert summary.p50_step_ms >= 0.0
    assert summary.p99_step_ms >= summary.p50_step_ms
    assert summary.corrupted_plans_std >= 0.0
    md = runner.render_markdown(report)
    assert "p99 Step (ms)" in md
    assert "Seeds per scenario" in md
