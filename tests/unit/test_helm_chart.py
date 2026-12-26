"""Validation tests for the production DriftBridge Kubernetes Helm v3 chart."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

CHART_DIR = Path(__file__).resolve().parents[2] / "deploy" / "helm" / "driftbridge"


def test_helm_chart_required_files_and_metadata_exist() -> None:
    required = [
        CHART_DIR / "Chart.yaml",
        CHART_DIR / "values.yaml",
        CHART_DIR / ".helmignore",
        CHART_DIR / "templates" / "_helpers.tpl",
        CHART_DIR / "templates" / "statefulset.yaml",
        CHART_DIR / "templates" / "service.yaml",
        CHART_DIR / "templates" / "secret.yaml",
        CHART_DIR / "templates" / "servicemonitor.yaml",
        CHART_DIR / "templates" / "NOTES.txt",
    ]
    for path in required:
        assert path.is_file(), f"Missing Helm chart file: {path}"

    chart_yaml = (CHART_DIR / "Chart.yaml").read_text(encoding="utf-8")
    assert "apiVersion: v2" in chart_yaml
    assert "name: driftbridge" in chart_yaml
    assert "appVersion: \"0.5.0\"" in chart_yaml


def test_helm_statefulset_enforces_persistence_probes_and_nonroot_security() -> None:
    sts = (CHART_DIR / "templates" / "statefulset.yaml").read_text(encoding="utf-8")
    values = (CHART_DIR / "values.yaml").read_text(encoding="utf-8")
    assert "kind: StatefulSet" in sts
    assert "volumeClaimTemplates:" in sts
    assert "mountPath: /data" in sts
    assert "DRIFTBRIDGE_DATA_DIR" in sts
    assert "path: /health" in sts
    assert "livenessProbe:" in sts
    assert "readinessProbe:" in sts
    assert ".Values.podSecurityContext" in sts
    assert ".Values.securityContext" in sts
    assert "runAsNonRoot: true" in values
    assert "allowPrivilegeEscalation: false" in values
    assert "secretKeyRef:" in sts


def test_helm_values_and_secret_avoid_hardcoded_production_tokens() -> None:
    values = (CHART_DIR / "values.yaml").read_text(encoding="utf-8")
    secret_tpl = (CHART_DIR / "templates" / "secret.yaml").read_text(encoding="utf-8")
    sm_tpl = (CHART_DIR / "templates" / "servicemonitor.yaml").read_text(encoding="utf-8")

    # No hardcoded live tokens or API keys shipped in default values.yaml
    assert "pilot-steward-token" not in values
    assert "sk-ant-" not in values
    assert "existingSecret:" in values
    assert "DRIFTBRIDGE_API_TOKENS" in secret_tpl
    assert "DRIFTBRIDGE_PARTNER_SECRET" in secret_tpl
    # Balanced Go template delimiters across templates
    for tpl in (CHART_DIR / "templates").glob("*.yaml"):
        text = tpl.read_text(encoding="utf-8")
        assert text.count("{{") == text.count("}}"), f"Unbalanced template braces in {tpl.name}"
    assert "path: /metrics" in sm_tpl


def test_helm_cli_lint_and_template_when_installed() -> None:
    helm_bin = shutil.which("helm")
    if helm_bin is None:
        return
    lint = subprocess.run(
        [helm_bin, "lint", str(CHART_DIR), "--set", "auth.existingSecret=test-secret"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert lint.returncode == 0, lint.stdout + lint.stderr
    rendered = subprocess.run(
        [
            helm_bin,
            "template",
            "driftbridge-test",
            str(CHART_DIR),
            "--set",
            "auth.existingSecret=test-secret",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    assert "kind: StatefulSet" in rendered.stdout
