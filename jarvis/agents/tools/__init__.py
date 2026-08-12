"""
Math Tools — SymPy symbolic computation for the Math Agent.

Lazy-loaded: SymPy (~50MB) only imported on first call.
"""
import logging
from typing import Any

log = logging.getLogger(__name__)

_sympy = None


def _ensure_sympy():
    global _sympy
    if _sympy is None:
        try:
            import sympy
            _sympy = sympy
        except ImportError:
            raise ImportError("sympy not installed. Run: pip install sympy")
    return _sympy


def solve_equation(equation_str: str, variable: str = "x") -> dict:
    """
    Solve an equation symbolically.
    Input: "x**2 - 4 = 0" or "x**2 - 4" (assumes = 0)
    """
    sp = _ensure_sympy()
    var = sp.Symbol(variable)

    try:
        # Parse equation
        if "=" in equation_str:
            lhs, rhs = equation_str.split("=", 1)
            expr = sp.sympify(lhs.strip()) - sp.sympify(rhs.strip())
        else:
            expr = sp.sympify(equation_str.strip())
    except (sp.SympifyError, TypeError, ValueError) as e:
        return {"error": f"Could not parse expression: {e}"}

    solutions = sp.solve(expr, var)
    return {
        "equation": str(expr),
        "variable": variable,
        "solutions": [str(s) for s in solutions],
        "latex": sp.latex(expr),
        "solutions_latex": [sp.latex(s) for s in solutions],
    }


def simplify_expression(expr_str: str) -> dict:
    """Simplify a mathematical expression."""
    sp = _ensure_sympy()
    expr = sp.sympify(expr_str)
    simplified = sp.simplify(expr)
    return {
        "original": str(expr),
        "simplified": str(simplified),
        "latex": sp.latex(simplified),
    }


def differentiate(expr_str: str, variable: str = "x", order: int = 1) -> dict:
    """Compute derivative."""
    sp = _ensure_sympy()
    var = sp.Symbol(variable)
    expr = sp.sympify(expr_str)
    result = sp.diff(expr, var, order)
    return {
        "expression": str(expr),
        "derivative": str(result),
        "latex": sp.latex(result),
        "order": order,
        "variable": variable,
    }


def integrate(expr_str: str, variable: str = "x", limits: tuple | None = None) -> dict:
    """Compute integral (definite or indefinite)."""
    sp = _ensure_sympy()
    var = sp.Symbol(variable)
    try:
        expr = sp.sympify(expr_str)
    except (sp.SympifyError, TypeError, ValueError) as e:
        return {"error": f"Could not parse expression: {e}"}

    if limits:
        if not isinstance(limits, (tuple, list)) or len(limits) != 2:
            return {"error": "limits must be a (lower, upper) tuple"}
        result = sp.integrate(expr, (var, limits[0], limits[1]))
        kind = "definite"
    else:
        result = sp.integrate(expr, var)
        kind = "indefinite"

    return {
        "expression": str(expr),
        "integral": str(result),
        "latex": sp.latex(result),
        "kind": kind,
    }


def series_expand(expr_str: str, variable: str = "x", point: int = 0, order: int = 6) -> dict:
    """Taylor/Maclaurin series expansion (order capped at 20)."""
    sp = _ensure_sympy()
    var = sp.Symbol(variable)
    try:
        expr = sp.sympify(expr_str)
    except (sp.SympifyError, TypeError, ValueError) as e:
        return {"error": f"Could not parse expression: {e}"}
    order = min(order, 20)  # Prevent runaway expansion
    expansion = sp.series(expr, var, point, order)
    return {
        "expression": str(expr),
        "expansion": str(expansion),
        "latex": sp.latex(expansion),
        "point": point,
        "order": order,
    }


def matrix_operations(matrix_str: str, operation: str = "eigenvalues") -> dict:
    """Matrix operations: eigenvalues, determinant, inverse, etc."""
    sp = _ensure_sympy()
    M = sp.Matrix(sp.sympify(matrix_str))

    result: Any
    if operation == "eigenvalues":
        result = M.eigenvals()
    elif operation == "determinant":
        result = M.det()
    elif operation == "inverse":
        result = M.inv()
    elif operation == "rref":
        result = M.rref()
    elif operation == "rank":
        result = M.rank()
    else:
        result = f"Unknown operation: {operation}"

    return {
        "matrix": str(M),
        "operation": operation,
        "result": str(result),
        "latex": sp.latex(M),
    }


def verify_numerically(expr_str: str, expected_str: str, variable: str = "x", test_points: list | None = None) -> dict:
    """Verify an algebraic identity numerically at test points."""
    sp = _ensure_sympy()
    var = sp.Symbol(variable)
    expr = sp.sympify(expr_str)
    expected = sp.sympify(expected_str)

    if test_points is None:
        test_points = [0.1, 0.5, 1.0, 2.0, -1.0, 3.14]

    results = []
    all_match = True
    for pt in test_points:
        val_expr = float(expr.subs(var, pt))
        val_expected = float(expected.subs(var, pt))
        match = abs(val_expr - val_expected) < 1e-10
        if not match:
            all_match = False
        results.append({"point": pt, "expr": val_expr, "expected": val_expected, "match": match})

    return {
        "verified": all_match,
        "test_results": results,
    }
