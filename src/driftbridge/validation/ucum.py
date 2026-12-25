"""UCUM unit normalizer and pint-backed dimensional compatibility analyzer."""

from __future__ import annotations

import math
from enum import StrEnum

import pint
from pydantic import BaseModel

from driftbridge.core.models import ValueType
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError

# Canonical UCUM codes mapped to pint expressions in our industrial registry
_UCUM_TO_PINT: dict[str, str] = {
    "{units}/(8.h)": "unit_item / shift8h",
    "{units}/(4.h)": "unit_item / shift4h",
    "{units}/h": "unit_item / hour",
    "{units}/d": "unit_item / day",
    "{units}/min": "unit_item / minute",
    "{units}": "unit_item",
    "{unit}": "unit_item",
    "100.{unit}": "lot100",
    "kg": "kilogram",
    "g": "gram",
    "t": "metric_ton",
    "[lb_av]": "pound",
    "Cel": "degC",
    "[degF]": "degF",
    "K": "kelvin",
    "%": "percent",
    "1": "dimensionless",
    "s": "second",
    "min": "minute",
    "h": "hour",
    "d": "day",
    "W": "watt",
    "kW": "kilowatt",
    "MW": "megawatt",
    "kW.h": "kilowatt_hour",
    "W.h": "watt_hour",
    "N": "newton",
    "Pa": "pascal",
    "kPa": "kilopascal",
    "bar": "bar",
    "USD/{unit}": "USD / unit_item",
    "USD/(100.{unit})": "USD / lot100",
    "EUR/{unit}": "EUR / unit_item",
    "EUR/(100.{unit})": "EUR / lot100",
    "{nominal}": "__nominal__",
}


class UcumValidationMode(StrEnum):
    """Validation strictness mode selected by attested drift semantics."""

    EXACT = "EXACT"
    SIGN_FLIPPED = "SIGN_FLIPPED"
    DIMENSIONALITY_ONLY = "DIMENSIONALITY_ONLY"
    CATEGORICAL = "CATEGORICAL"


class UcumValidationResult(BaseModel):
    """Result of UCUM dimensional and probe-based transform verification."""

    valid: bool
    mode: UcumValidationMode
    source_unit: str
    target_unit: str
    dimensionality_match: bool
    numerical_match: bool
    expected_converted_probe: float | None = None
    actual_converted_probe: float | None = None
    message: str


class UcumValidator:
    """Validates and synthesizes unit-preserving affine transforms over UCUM codes."""

    def __init__(self) -> None:
        self._ureg = pint.UnitRegistry()
        self._ureg.define("unit_item = [item_count]")
        self._ureg.define("shift8h = 8 * hour")
        self._ureg.define("shift4h = 4 * hour")
        self._ureg.define("lot100 = 100 * unit_item")
        self._ureg.define("USD = [currency_usd]")
        self._ureg.define("EUR = [currency_eur]")
        self._evaluator = SafeTransformEvaluator()

    def is_known_unit(self, ucum_code: str) -> bool:
        return ucum_code in _UCUM_TO_PINT

    def _convert_probe(self, value: float, source_unit: str, target_unit: str) -> float:
        src_pint = _UCUM_TO_PINT[source_unit]
        tgt_pint = _UCUM_TO_PINT[target_unit]
        qty = self._ureg.Quantity(value, src_pint)
        converted = qty.to(tgt_pint)
        return float(converted.magnitude)

    def _check_dimensionality(self, source_unit: str, target_unit: str) -> bool:
        src_pint = _UCUM_TO_PINT[source_unit]
        tgt_pint = _UCUM_TO_PINT[target_unit]
        if src_pint == "__nominal__" or tgt_pint == "__nominal__":
            return src_pint == tgt_pint
        try:
            _ = self._convert_probe(10.0, source_unit, target_unit)
            return True
        except pint.DimensionalityError:
            return False

    def validate_mapping_transform(
        self,
        source_unit: str,
        target_unit: str,
        transform_expr: str,
        mode: UcumValidationMode = UcumValidationMode.EXACT,
        rel_tol: float = 1e-3,
    ) -> UcumValidationResult:
        if not self.is_known_unit(source_unit) or not self.is_known_unit(target_unit):
            return UcumValidationResult(
                valid=False,
                mode=mode,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=False,
                numerical_match=False,
                message=f"Unknown UCUM unit code: source={source_unit!r}, target={target_unit!r}.",
            )

        if mode == UcumValidationMode.CATEGORICAL or source_unit == "{nominal}" or target_unit == "{nominal}":
            both_nominal = source_unit == "{nominal}" and target_unit == "{nominal}"
            try:
                self._evaluator.validate(transform_expr, value_type=ValueType.CATEGORICAL)
                expr_ok = True
            except TransformEvaluationError:
                expr_ok = False
            ok = both_nominal and expr_ok
            return UcumValidationResult(
                valid=ok,
                mode=UcumValidationMode.CATEGORICAL,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=both_nominal,
                numerical_match=ok,
                message="Categorical identity mapping valid."
                if ok
                else f"Invalid categorical mapping ({source_unit!r} -> {target_unit!r}, expr={transform_expr!r}).",
            )

        try:
            self._evaluator.validate(transform_expr, value_type=ValueType.NUMERIC)
        except TransformEvaluationError as exc:
            return UcumValidationResult(
                valid=False,
                mode=mode,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=False,
                numerical_match=False,
                message=f"Unsafe or invalid transform expression: {exc}",
            )

        if not self._evaluator.is_affine(transform_expr):
            return UcumValidationResult(
                valid=False,
                mode=mode,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=False,
                numerical_match=False,
                message=(
                    f"Non-affine transform expression rejected by UCUM gate: {transform_expr!r} "
                    "(only degree <= 1 affine expressions with constant divisors are permitted)."
                ),
            )

        dim_ok = self._check_dimensionality(source_unit, target_unit)
        if not dim_ok:
            return UcumValidationResult(
                valid=False,
                mode=mode,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=False,
                numerical_match=False,
                message=f"Dimensionality mismatch between {source_unit!r} and {target_unit!r}.",
            )

        # Evaluate 4 non-collinear probe points to verify affine scale & offset accurately
        probes = (-7.5, 0.0, 10.0, 100.0)
        expected_vals: list[float] = []
        actual_vals: list[float] = []
        try:
            for p in probes:
                exp = self._convert_probe(p, source_unit, target_unit)
                if mode == UcumValidationMode.SIGN_FLIPPED:
                    exp = -exp
                act = float(self._evaluator.evaluate(transform_expr, p, value_type=ValueType.NUMERIC))
                expected_vals.append(exp)
                actual_vals.append(act)
        except TransformEvaluationError as exc:
            return UcumValidationResult(
                valid=False,
                mode=mode,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=True,
                numerical_match=False,
                message=f"Transform failed on UCUM probe evaluation: {exc}",
            )

        numerical_ok = all(
            math.isclose(act, exp, rel_tol=rel_tol, abs_tol=1e-6)
            for act, exp in zip(actual_vals, expected_vals, strict=True)
        )

        if mode == UcumValidationMode.DIMENSIONALITY_ONLY:
            return UcumValidationResult(
                valid=True,
                mode=mode,
                source_unit=source_unit,
                target_unit=target_unit,
                dimensionality_match=True,
                numerical_match=numerical_ok,
                expected_converted_probe=expected_vals[-1],
                actual_converted_probe=actual_vals[-1],
                message=(
                    "Dimensionally compatible boundary/aggregation transform "
                    "(non-exact unit ratio; escalates to human approval)."
                ),
            )

        return UcumValidationResult(
            valid=numerical_ok,
            mode=mode,
            source_unit=source_unit,
            target_unit=target_unit,
            dimensionality_match=True,
            numerical_match=numerical_ok,
            expected_converted_probe=expected_vals[-1],
            actual_converted_probe=actual_vals[-1],
            message="UCUM dimensional and numerical probe validation passed."
            if numerical_ok
            else (
                f"UCUM numerical mismatch for {source_unit} -> {target_unit}: "
                f"expected {expected_vals[-1]:.6g}, got {actual_vals[-1]:.6g} from {transform_expr!r}."
            ),
        )

    def synthesize_transform(self, source_unit: str, target_unit: str) -> str | None:
        """Synthesize a canonical safe affine transform expression converting source_unit -> target_unit."""
        if not self.is_known_unit(source_unit) or not self.is_known_unit(target_unit):
            return None
        if source_unit == target_unit:
            return "x"
        if source_unit == "{nominal}" or target_unit == "{nominal}":
            return None
        if not self._check_dimensionality(source_unit, target_unit):
            return None

        y0 = self._convert_probe(0.0, source_unit, target_unit)
        y1 = self._convert_probe(1.0, source_unit, target_unit)
        slope = y1 - y0
        intercept = y0

        if math.isclose(intercept, 0.0, abs_tol=1e-9):
            if math.isclose(slope, 1.0, rel_tol=1e-9):
                return "x"
            inv = 1.0 / slope if abs(slope) > 1e-12 else 0.0
            if inv > 1.0 and math.isclose(inv, round(inv), rel_tol=1e-9):
                return f"x / {float(round(inv))}"
            if slope > 1.0 and math.isclose(slope, round(slope), rel_tol=1e-9):
                return f"x * {float(round(slope))}"
            return f"x * {slope:.10g}"

        # Special clean form for common affine conversions like °F <-> °C
        if source_unit == "[degF]" and target_unit == "Cel":
            return "(x - 32.0) * 5.0 / 9.0"
        if source_unit == "Cel" and target_unit == "[degF]":
            return "x * 1.8 + 32.0"

        sign = "+" if intercept >= 0 else "-"
        return f"x * {slope:.10g} {sign} {abs(intercept):.10g}"
