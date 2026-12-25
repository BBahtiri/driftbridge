"""AST-sandboxed semantic transform evaluator (zero eval() usage)."""

from __future__ import annotations

import ast
import math

from driftbridge.core.models import ValueType

_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub)


class TransformEvaluationError(ValueError):
    """Raised when a mapping transform expression is unsafe, invalid, or divides by zero."""


class SafeTransformEvaluator:
    """Strict AST evaluator permitting only safe affine/rational expressions over variable `x`."""

    def validate(self, expr: str, value_type: ValueType = ValueType.NUMERIC) -> None:
        if not isinstance(expr, str) or not expr.strip():
            raise TransformEvaluationError("Transform expression must be a non-empty string.")

        stripped = expr.strip()
        if value_type == ValueType.CATEGORICAL:
            if stripped != "x":
                raise TransformEvaluationError(
                    f"Categorical mappings only support identity transform 'x', got {expr!r}."
                )
            return

        tree = self._parse(stripped)
        self._validate_node(tree)

    def evaluate(
        self,
        expr: str,
        x: float | str,
        value_type: ValueType = ValueType.NUMERIC,
    ) -> float | str:
        self.validate(expr, value_type=value_type)
        if value_type == ValueType.CATEGORICAL:
            if not isinstance(x, str):
                raise TransformEvaluationError(
                    f"Categorical transform requires str input, got {type(x).__name__}."
                )
            return x

        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise TransformEvaluationError(
                f"Numeric transform requires numeric input, got {type(x).__name__}."
            )
        x_val = float(x)
        if not math.isfinite(x_val):
            raise TransformEvaluationError(f"Non-finite input value: {x_val}.")

        tree = self._parse(expr.strip())
        result = self._eval_node(tree.body, x_val)
        if not math.isfinite(result):
            raise TransformEvaluationError(
                f"Transform expression {expr!r} produced non-finite value {result}."
            )
        return result

    def _parse(self, expr: str) -> ast.Expression:
        try:
            tree = ast.parse(expr, mode="eval")
        except SyntaxError as exc:
            raise TransformEvaluationError(f"Invalid transform syntax in {expr!r}: {exc}") from exc
        if not isinstance(tree, ast.Expression):
            raise TransformEvaluationError("Transform must be a single Python expression.")
        return tree

    def _validate_node(self, node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            self._validate_node(node.body)
            return
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise TransformEvaluationError(
                    f"Only int/float constants are allowed, got {node.value!r}."
                )
            if not math.isfinite(float(node.value)):
                raise TransformEvaluationError(f"Non-finite constant: {node.value!r}.")
            return
        if isinstance(node, ast.Name):
            if node.id != "x" or not isinstance(node.ctx, ast.Load):
                raise TransformEvaluationError(
                    f"Only variable 'x' is permitted in transform expressions, got {node.id!r}."
                )
            return
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, _ALLOWED_UNARYOPS):
                raise TransformEvaluationError(
                    f"Unsupported unary operator: {type(node.op).__name__}."
                )
            self._validate_node(node.operand)
            return
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, _ALLOWED_BINOPS):
                raise TransformEvaluationError(
                    f"Unsupported binary operator: {type(node.op).__name__}."
                )
            self._validate_node(node.left)
            self._validate_node(node.right)
            return
        raise TransformEvaluationError(
            f"Disallowed AST node in transform expression: {type(node).__name__}."
        )

    def _eval_node(self, node: ast.AST, x_val: float) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)  # type: ignore[arg-type]
        if isinstance(node, ast.Name):
            return x_val
        if isinstance(node, ast.UnaryOp):
            val = self._eval_node(node.operand, x_val)
            if isinstance(node.op, ast.UAdd):
                return +val
            return -val
        if isinstance(node, ast.BinOp):
            left = self._eval_node(node.left, x_val)
            right = self._eval_node(node.right, x_val)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if abs(right) < 1e-15:
                    raise TransformEvaluationError("Division by zero in transform evaluation.")
                return left / right
        raise TransformEvaluationError(f"Cannot evaluate AST node {type(node).__name__}.")
