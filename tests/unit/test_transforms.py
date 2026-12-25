"""Unit tests for AST-sandboxed SafeTransformEvaluator (Task 1)."""

from __future__ import annotations

import pytest

from driftbridge.core.models import ValueType
from driftbridge.core.transforms import SafeTransformEvaluator, TransformEvaluationError


def test_affine_and_categorical_transforms_evaluate_accurately() -> None:
    evaluator = SafeTransformEvaluator()

    assert evaluator.evaluate("x / 8.0", 800.0) == pytest.approx(100.0)
    assert evaluator.evaluate("(x - 32.0) * 5.0 / 9.0", 212.0) == pytest.approx(100.0)
    assert evaluator.evaluate("-x", 15.0) == pytest.approx(-15.0)
    assert evaluator.evaluate("+x * 100.0", 0.85) == pytest.approx(85.0)
    assert evaluator.evaluate("x", "CNC_MILLING", value_type=ValueType.CATEGORICAL) == "CNC_MILLING"


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('echo hi')",
        "x.__class__.__mro__",
        "10 ** 1000",
        "y + 1",
        "abs(x)",
        "(lambda v: v)(x)",
        "[x for _ in range(5)]",
        "",
    ],
)
def test_transform_rejects_unsafe_ast_and_divzero(expr: str) -> None:
    evaluator = SafeTransformEvaluator()
    with pytest.raises(TransformEvaluationError):
        evaluator.validate(expr)

    with pytest.raises(TransformEvaluationError):
        evaluator.evaluate("x / 0", 100.0)

    with pytest.raises(TransformEvaluationError):
        evaluator.evaluate("x / (x - x)", 50.0)

    with pytest.raises(TransformEvaluationError):
        evaluator.validate("x + 1", value_type=ValueType.CATEGORICAL)
