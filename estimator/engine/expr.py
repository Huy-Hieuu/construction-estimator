"""Safe formula evaluator for rule sets. No eval(): the AST is walked by hand.

Supported: numbers, strings, booleans, + - * / // % **, comparisons, and/or/not,
`a if cond else b`, names, `collection.field` (a list of per-item values) and a
fixed set of functions. Anything else is rejected when the rule set is loaded.
"""

from __future__ import annotations

import ast
import math
import operator
from collections.abc import Callable, Mapping
from typing import Any

from estimator.engine.units import convert

FUNCTIONS: dict[str, Callable[..., Any]] = {
    "ceil": math.ceil, "floor": math.floor, "round": round, "abs": abs, "sqrt": math.sqrt,
    "min": min, "max": max, "sum": sum, "count": len, "convert": convert,
}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Gt: operator.gt, ast.GtE: operator.ge}
_UNARY = {ast.USub: operator.neg, ast.UAdd: operator.pos, ast.Not: operator.not_}
_MAX_POWER = 64


class ExprError(ValueError):
    pass


class Expr:
    def __init__(self, source: str):
        self.source = source
        try:
            self._tree = ast.parse(source.strip(), mode="eval").body
        except SyntaxError as e:
            raise ExprError(f"syntax error in '{source}': {e.msg}") from None
        self.names: set[str] = set()
        self._check(self._tree)

    def _check(self, node: ast.AST) -> None:
        match node:
            case ast.Constant(value=v) if isinstance(v, int | float | str | bool):
                pass
            case ast.Name(id=name):
                self.names.add(name)
            case ast.Attribute(value=ast.Name(id=base), attr=attr) if not attr.startswith("_"):
                self.names.add(f"{base}.{attr}")
            case ast.BinOp(op=op, left=left, right=right) if type(op) in _BIN:
                self._check(left)
                self._check(right)
            case ast.UnaryOp(op=op, operand=operand) if type(op) in _UNARY:
                self._check(operand)
            case ast.BoolOp(values=values):
                for v in values:
                    self._check(v)
            case ast.Compare(left=left, ops=ops, comparators=comps) if all(type(o) in _CMP for o in ops):
                for v in [left, *comps]:
                    self._check(v)
            case ast.IfExp(test=test, body=body, orelse=orelse):
                for v in (test, body, orelse):
                    self._check(v)
            case ast.Call(func=ast.Name(id=fn), args=args, keywords=[]) if fn in FUNCTIONS:
                for a in args:
                    self._check(a)
            case _:
                raise ExprError(f"not allowed in formula '{self.source}': {ast.unparse(node)}")

    def evaluate(self, env: Mapping[str, Any]) -> Any:
        try:
            return self._eval(self._tree, env)
        except ExprError:
            raise
        except KeyError as e:
            raise ExprError(f"'{self.source}': undefined name {e}") from None
        except (ArithmeticError, TypeError, ValueError) as e:
            raise ExprError(f"'{self.source}': {e}") from None

    def _eval(self, node: ast.AST, env: Mapping[str, Any]) -> Any:
        match node:
            case ast.Constant(value=v):
                return v
            case ast.Name(id=name):
                return env[name]
            case ast.Attribute(value=ast.Name(id=base), attr=attr):
                return env[f"{base}.{attr}"]
            case ast.BinOp(op=op, left=left, right=right):
                a, b = self._eval(left, env), self._eval(right, env)
                # Arithmetic is on numbers only: no string repetition, no huge integer powers.
                if not all(isinstance(v, int | float) for v in (a, b)):
                    raise ExprError(f"'{self.source}': arithmetic on a non-number")
                if isinstance(op, ast.Pow):
                    if abs(b) > _MAX_POWER:
                        raise ExprError(f"'{self.source}': exponent {b} too large")
                    result = float(a) ** b
                    if isinstance(result, complex):
                        raise ExprError(f"'{self.source}': power of a negative number has no real value")
                    return result
                return _BIN[type(op)](a, b)
            case ast.UnaryOp(op=op, operand=operand):
                return _UNARY[type(op)](self._eval(operand, env))
            case ast.BoolOp(op=ast.And(), values=values):
                result = True
                for v in values:
                    result = self._eval(v, env)
                    if not result:
                        return result
                return result
            case ast.BoolOp(values=values):
                result = False
                for v in values:
                    result = self._eval(v, env)
                    if result:
                        return result
                return result
            case ast.Compare(left=left, ops=ops, comparators=comps):
                a = self._eval(left, env)
                for op, c in zip(ops, comps, strict=True):
                    b = self._eval(c, env)
                    if not _CMP[type(op)](a, b):
                        return False
                    a = b
                return True
            case ast.IfExp(test=test, body=body, orelse=orelse):
                return self._eval(body if self._eval(test, env) else orelse, env)
            case ast.Call(func=ast.Name(id=fn), args=args):
                return FUNCTIONS[fn](*[self._eval(a, env) for a in args])
        raise ExprError(f"unsupported node in '{self.source}'")  # unreachable after _check
