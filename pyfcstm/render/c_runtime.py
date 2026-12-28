"""
C runtime code-generation helpers for built-in native templates.

This module contains small, deterministic emitters used by the built-in
``c`` and ``c_poll`` templates. The helpers render lifecycle action,
transition-effect, and guard bodies with explicit runtime diagnostics around
DSL expression failures that would otherwise surface as native crashes or C
compile errors.

The module contains:

* :func:`render_c_reset_vars_body` - Render default persistent-variable setup.
* :func:`render_c_action_body` - Render operation statements as a fallible C body.
* :func:`render_c_condition_body` - Render a fallible C guard/condition body.

The generated code remains C99-only and uses only helpers already emitted by
``machine.c``; it does not add third-party runtime dependencies.

Example::

    >>> from pyfcstm.dsl.node import Integer, OperationAssignment
    >>> code = render_c_action_body(
    ...     [OperationAssignment("x", Integer("1"))],
    ...     {"x": "int"},
    ...     "DemoMachine",
    ...     "DEMO_MACHINE",
    ... )
    >>> "scope->x = 1;" in code
    True
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from typing import (
    Any,
    Callable,
    Container,
    Dict,
    FrozenSet,
    Iterable,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    Type,
    Union,
)

from ..dsl import node as dsl_nodes
from ..dsl.role import VariableRole
from ..model import IfBlock, Operation, OperationStatement
from ..utils import to_c_identifier, to_c_path_identifier


@dataclass(frozen=True)
class _ExprRenderResult:
    """
    Rendered C expression plus coarse DSL type metadata.

    :param text: C expression text.
    :type text: str
    :param value_type: Coarse DSL value type, such as ``"int"`` or ``"float"``.
    :type value_type: str, optional

    Example::

        >>> result = _ExprRenderResult("scope->x", "int")
        >>> result.text
        'scope->x'
    """

    text: str
    value_type: Optional[str]
    # Alternate form for a comparison or a conversion that needs the actual
    # operand type. Statically typed arithmetic remains scalar.
    selected: Optional[str] = None

    def as_scalar(self, names, selected=True):
        """Convert at the consumer, after computing any integral intermediate."""
        if selected and self.selected is not None:
            return "_%s_as_double(%s)" % (names.machine_class_name, self.selected)
        return self.text

    def number(self, names):
        """Return a numeric choice without forcing an integer through double."""
        if self.selected is not None:
            return self.selected
        kind = "int" if self.value_type == "int" else "float"
        return "_%s_number_%s(%s)" % (names.machine_class_name, kind, self.text)

    def integer_value(self):
        """Use the integer member after the operand type check succeeds."""
        return (
            "(%s).integer" % self.selected if self.selected is not None else self.text
        )


@dataclass(frozen=True)
class _CNames:
    """
    Generated C naming context.

    :param machine_class_name: Generated machine class prefix.
    :type machine_class_name: str
    :param machine_macro_name: Generated macro prefix.
    :type machine_macro_name: str

    Example::

        >>> names = _CNames("RootMachine", "ROOT_MACHINE")
        >>> names.failure
        'ROOT_MACHINE_FAILURE'
    """

    machine_class_name: str
    machine_macro_name: str
    readonly_roles: Mapping[str, str] = field(default_factory=dict)
    number_locals: FrozenSet[str] = frozenset()

    @property
    def success(self) -> str:
        """
        Return the generated success macro.

        :return: Success macro name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").success
            'DEMO_SUCCESS'
        """
        return "%s_SUCCESS" % self.machine_macro_name

    @property
    def failure(self) -> str:
        """
        Return the generated failure macro.

        :return: Failure macro name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").failure
            'DEMO_FAILURE'
        """
        return "%s_FAILURE" % self.machine_macro_name

    @property
    def set_error(self) -> str:
        """
        Return the generated internal error setter name.

        :return: Error-setter function name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").set_error
            '_Demo_set_error'
        """
        return "_%s_set_error" % self.machine_class_name

    @property
    def floormod_i64(self) -> str:
        """
        Return the generated integer floored-modulo helper name.

        :return: Helper function name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").floormod_i64
            '_Demo_floormod_i64'
        """
        return "_%s_floormod_i64" % self.machine_class_name

    @property
    def floormod_f64(self) -> str:
        """
        Return the generated float floored-modulo helper name.

        :return: Helper function name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").floormod_f64
            '_Demo_floormod_f64'
        """
        return "_%s_floormod_f64" % self.machine_class_name

    @property
    def cbrt_f64(self) -> str:
        """
        Return the generated real cube-root helper name.

        :return: Helper function name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").cbrt_f64
            '_Demo_cbrt_f64'
        """
        return "_%s_cbrt_f64" % self.machine_class_name

    @property
    def ipow_i64(self) -> str:
        """
        Return the generated exact integer-power helper name.

        :return: Helper function name.
        :rtype: str

        Example::

            >>> _CNames("Demo", "DEMO").ipow_i64
            '_Demo_ipow_i64'
        """
        return "_%s_ipow_i64" % self.machine_class_name


def render_c_mixed_comparison(machine_class_name: str) -> str:
    """Emit a comparison whose sign orders an integer against a floating value.

    :param machine_class_name: Public C machine type used to qualify local symbols.
    :return: C99 definition shared by the event and polling kernels.

    The result is compared with zero, so NaN stays unordered in either operand
    order. A target may have a narrower ``double`` than the host generator.
    """
    return (
        """/* Preserve the low bits of an integer outside the exact range of double. */
static PYFCSTM_GENERATED_UNUSED double _%s_compare_i64_f64(
    PYFCSTM_GENERATED_INT64 integer, double real)
{
    PYFCSTM_GENERATED_INT64 whole;
    /* Only cast values in [-2^63, 2^63). This also handles infinity and NaN. */
    if (!(real >= -9223372036854775808.0 && real < 9223372036854775808.0)) {
        return -real;
    }
#if FLT_RADIX == 2 && DBL_MANT_DIG < 63
    {
        const PYFCSTM_GENERATED_INT64 limit = (PYFCSTM_GENERATED_INT64)1 << DBL_MANT_DIG;
        if (integer >= -limit && integer <= limit) {
            return (double)integer - real;
        }
    }
#endif
    whole = (PYFCSTM_GENERATED_INT64)real;
    if (integer != whole) {
        return integer < whole ? -1.0 : 1.0;
    }
    /* The integral part of a finite double converts back exactly. */
    return (double)whole - real;
}"""
        % machine_class_name
    )


OperationalNode = Union[OperationStatement, dsl_nodes.OperationalStatement]


#: Functions whose DSL result is an integer.  The C value is an int64 cast of the
#: rounded double, guarded by the checks in :func:`_emit_expr_checks`.
_INTEGRAL_RESULT_FUNCTIONS = {"floor", "ceil", "round", "trunc"}

_COMPARISONS = {"<", "<=", "==", "!=", ">=", ">"}
_INT_OPERATORS = {"<<", ">>", "&", "^", "|"}

#: C condition, over the argument ``x``, under which a function's argument is
#: outside the domain Python's math module accepts.  The runtime raises
#: "math domain error" there; the C library would return NaN or an infinity.
_MATH_DOMAIN_CHECKS = {
    "sqrt": "(%(x)s) < 0",
    "log": "(%(x)s) <= 0",
    "log10": "(%(x)s) <= 0",
    "log2": "(%(x)s) <= 0",
    "log1p": "(%(x)s) <= -1",
    "asin": "(%(x)s) < -1 || (%(x)s) > 1",
    "acos": "(%(x)s) < -1 || (%(x)s) > 1",
    "acosh": "(%(x)s) < 1",
    "atanh": "(%(x)s) <= -1 || (%(x)s) >= 1",
}

#: Functions whose argument must be finite.  ``x == x && x - x != 0`` holds
#: exactly for an infinity, and needs neither C99 ``isinf`` nor C++11.
_FINITE_ARGUMENT_FUNCTIONS = {"sin", "cos", "tan"}

_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1

#: Operators the static int64 folder evaluates.  Within int64 they agree with
#: C, so their values come from the operator catalog.
_CONSTANT_FOLD_OPERATORS = {"+", "-", "*", "&", "^", "|"}


def _host_arithmetic_message(
    compute: Callable[[], Any], expected: Type[BaseException] = ZeroDivisionError
) -> str:
    """
    Return the host CPython diagnostic text for a failing arithmetic operation.

    Generated runtimes must reproduce :class:`pyfcstm.simulate.SimulationRuntime`
    diagnostics verbatim, and the simulator embeds the interpreter's own
    :exc:`ZeroDivisionError` text. That text is not stable across the supported
    range: integer modulo by zero reads ``'integer division or modulo by zero'``
    up to CPython 3.10, ``'integer modulo by zero'`` in 3.11, and ``'division by
    zero'`` in the newest interpreters, which also shortened the zero-base power
    text to ``'zero to a negative power'``. Asking the host for the wording keeps
    a generated artifact aligned with the simulator that runs beside it instead
    of freezing one interpreter's phrasing.

    .. note::
       A generated artifact's diagnostic strings therefore depend on the
       interpreter that generated it. That is the intended trade: the alternative
       is a frozen literal that is wrong on most supported versions.

    :param compute: Zero-argument callable performing the failing operation.
    :type compute: typing.Callable[[], typing.Any]
    :param expected: Exception class the operation fails with, defaults to
        :exc:`ZeroDivisionError`.
    :type expected: typing.Type[BaseException], optional
    :return: Diagnostic text reported by the host interpreter.
    :rtype: str
    :raises RuntimeError: If the operation unexpectedly succeeds.

    Example::

        >>> message = _host_arithmetic_message(lambda: 7 % 0)
        >>> isinstance(message, str) and message != ""
        True
    """
    try:
        compute()
    except expected as err:
        # The only expected failure: every caller passes an operation whose
        # operands make it fail with the class named by ``expected``.
        return str(err)
    # Anything else propagates and surfaces the bug.
    raise RuntimeError("expected arithmetic operation to fail on this interpreter")


_INTEGER_MODULO_BY_ZERO_MESSAGE = _host_arithmetic_message(lambda: 7 % 0)
_FLOAT_MODULO_BY_ZERO_MESSAGE = _host_arithmetic_message(lambda: 7.0 % 0.0)
_DIVISION_BY_ZERO_MESSAGE = _host_arithmetic_message(lambda: 7 / 0)
_FLOAT_DIVISION_BY_ZERO_MESSAGE = _host_arithmetic_message(lambda: 7.0 / 0.0)
_ZERO_BASE_NEGATIVE_POWER_MESSAGE = _host_arithmetic_message(lambda: 0**-1)
_NAN_TO_INTEGER_MESSAGE = _host_arithmetic_message(
    lambda: math.floor(float("nan")), ValueError
)


def _static_int_literal(expr: dsl_nodes.Expr) -> Optional[int]:
    """
    Return the integer value of a constant integer expression.

    The C emitter uses this to decide whether a power's exponent is known to be a
    non-negative integer at generation time, which selects between the exact
    integer-power helper and the ``double`` :c:func:`pow` form, and whether the
    zero-base check is reachable at all.

    Literals, their signs, and ``+ - * & ^ |`` over them are folded. Folding the
    additive and multiplicative forms is not a convenience: an exponent written
    as ``3 ** (30 + 4)`` is exactly as statically known as ``3 ** 34``, and
    treating it as unknown routes an exact integer power through ``pow()``, which
    silently returns a different number. Nothing else is folded -- no division,
    no nested power, no variables -- because a wider constant evaluator would
    duplicate reasoning that belongs in the inspect/verify layers.

    Every intermediate result must fit ``int64``. The generated C evaluates the
    same expression in ``int64`` arithmetic, so a fold that overflowed would
    claim a value the generated code does not compute: ``(INT64_MAX * 2) -
    INT64_MAX`` folds to ``INT64_MAX`` in Python but wraps in C.

    :param expr: Expression to inspect.
    :type expr: pyfcstm.dsl.node.Expr
    :return: Constant integer value, or ``None`` when the expression is not a
        constant integer.
    :rtype: int, optional

    Example::

        >>> _static_int_literal(dsl_nodes.Integer("3"))
        3
        >>> _static_int_literal(dsl_nodes.UnaryOp("-", dsl_nodes.Integer("1")))
        -1
        >>> _static_int_literal(
        ...     dsl_nodes.BinaryOp(dsl_nodes.Integer("30"), "+", dsl_nodes.Integer("4"))
        ... )
        34
        >>> _static_int_literal(dsl_nodes.Float("3.0")) is None
        True
    """
    expr = _coerce_expr(expr)
    if isinstance(expr, dsl_nodes.Paren):
        return _static_int_literal(expr.expr)
    if isinstance(expr, dsl_nodes.UnaryOp) and expr.op in {"+", "-"}:
        inner = _static_int_literal(expr.expr)
        if inner is None:
            # ``-9223372036854775808`` is the one signed int64 value whose
            # magnitude cannot itself fit in int64.  Its unary-minus syntax is
            # nevertheless the normal spelling of INT64_MIN, so retain it as a
            # constant when deciding whether a shift count must be masked.  Do
            # not widen this to arithmetic expressions: their intermediate C
            # evaluation would already overflow before the unary minus applies.
            magnitude = _coerce_expr(expr.expr)
            while True:
                if isinstance(magnitude, dsl_nodes.Paren):
                    magnitude = _coerce_expr(magnitude.expr)
                elif isinstance(magnitude, dsl_nodes.UnaryOp) and magnitude.op == "+":
                    magnitude = _coerce_expr(magnitude.expr)
                else:
                    break
            if (
                expr.op == "-"
                and isinstance(magnitude, (dsl_nodes.Integer, dsl_nodes.HexInt))
                and magnitude.value == _INT64_MAX + 1
            ):
                return _INT64_MIN
            return None
        value = -inner if expr.op == "-" else inner
        return value if _INT64_MIN <= value <= _INT64_MAX else None
    if isinstance(expr, (dsl_nodes.Integer, dsl_nodes.HexInt)):
        # A leaf wider than int64 is range-checked like a fold result: the
        # generated C cannot hold it, so claiming its value would be a lie.
        if not _INT64_MIN <= expr.value <= _INT64_MAX:
            return None
        return expr.value
    if isinstance(expr, dsl_nodes.BinaryOp) and expr.op in _CONSTANT_FOLD_OPERATORS:
        left = _static_int_literal(expr.expr1)
        right = _static_int_literal(expr.expr2)
        if left is None or right is None:
            return None
        # Imported here because the catalog loads Z3, which code generation
        # does not need.
        from ..semantics.catalog import lookup

        value = lookup(expr.op).concrete(left, right)
        if not _INT64_MIN <= value <= _INT64_MAX:
            return None
        return value
    return None


def _quote_c_string(value: str) -> str:
    """
    Quote a string for generated C source.

    :param value: Text to quote.
    :type value: str
    :return: C string literal text.
    :rtype: str

    Example::

        >>> _quote_c_string("a'b")
        '"a\\'b"'
    """
    return json.dumps(value)


def _line(lines: List[str], indent: str, level: int, text: str) -> None:
    lines.append("%s%s" % (indent * level, text))


def _normalise_var_types(var_types: Mapping[str, Any]) -> Dict[str, str]:
    """
    Convert model define metadata to a name/type mapping.

    :param var_types: Mapping of variable names to type strings or define objects.
    :type var_types: typing.Mapping[str, typing.Any]
    :return: Normalized variable type map.
    :rtype: dict

    Example::

        >>> _normalise_var_types({"x": "int"})
        {'x': 'int'}
    """
    result = {}
    for name, value in var_types.items():
        if isinstance(value, str):
            result[name] = value
        elif hasattr(value, "type"):
            result[name] = str(value.type)
        else:
            result[name] = str(value)
    return result


def _coerce_expr(expr: Any) -> dsl_nodes.Expr:
    if isinstance(expr, dsl_nodes.Expr):
        return expr
    if hasattr(expr, "to_ast_node"):
        return expr.to_ast_node()
    raise TypeError("Unsupported C expression node: %r" % (type(expr),))


def _coerce_statement(statement: OperationalNode) -> dsl_nodes.OperationalStatement:
    if isinstance(statement, dsl_nodes.OperationalStatement):
        return statement
    if isinstance(statement, (Operation, IfBlock)):
        return statement.to_ast_node()
    if hasattr(statement, "to_ast_node"):
        node = statement.to_ast_node()
        if isinstance(node, dsl_nodes.OperationalStatement):
            return node
    raise TypeError("Unsupported C operation statement: %r" % (type(statement),))


def _merge_types(type_a: Optional[str], type_b: Optional[str]) -> Optional[str]:
    known = {type_a, type_b} - {None}
    if not known:
        return None
    if "float" in known:
        return "float"
    if known == {"int"}:
        return "int"
    return next(iter(known))


def _infer_expr_type(
    expr: dsl_nodes.Expr, known_types: Mapping[str, str]
) -> Optional[str]:
    if isinstance(expr, (dsl_nodes.Integer, dsl_nodes.HexInt, dsl_nodes.Boolean)):
        return "int"
    if isinstance(expr, (dsl_nodes.Float, dsl_nodes.Constant)):
        return "float"
    if isinstance(expr, dsl_nodes.Name):
        kind = known_types.get(expr.name)
        return "float" if kind == "number" else kind
    if isinstance(expr, dsl_nodes.Paren):
        return _infer_expr_type(expr.expr, known_types)
    if isinstance(expr, dsl_nodes.UnaryOp):
        return _infer_expr_type(expr.expr, known_types)
    if isinstance(expr, dsl_nodes.UFunc):
        # Function result types come from the operator catalog the runtime
        # evaluates with; imported here because the catalog loads Z3.
        from ..semantics.catalog import coarse_result_type

        return coarse_result_type(expr.func, _infer_expr_type(expr.expr, known_types))
    if isinstance(expr, dsl_nodes.BinaryOp):
        if expr.op in _INT_OPERATORS:
            return "int"
        if expr.op in {
            "&&",
            "||",
            "=>",
            "xor",
            "iff",
            "==",
            "!=",
            "<",
            "<=",
            ">",
            ">=",
        }:
            return "int"
        if expr.op == "/":
            return "float"
        if expr.op == "**":
            # Python keeps `int ** int` an int only while the exponent is a
            # non-negative integer; `2 ** -1` is the float 0.5. A variable
            # exponent is undecidable here, so it falls back to float and the
            # runtime writeback guard performs the integer-ness check.
            exponent = _static_int_literal(expr.expr2)
            if (
                exponent is not None
                and exponent >= 0
                and _infer_expr_type(expr.expr1, known_types) == "int"
            ):
                return "int"
            return "float"
        return _merge_types(
            _infer_expr_type(expr.expr1, known_types),
            _infer_expr_type(expr.expr2, known_types),
        )
    if isinstance(expr, dsl_nodes.ConditionalOp):
        return _merge_types(
            _infer_expr_type(expr.value_true, known_types),
            _infer_expr_type(expr.value_false, known_types),
        )
    return None


def _is_static_zero(expr: dsl_nodes.Expr) -> bool:
    """
    Return whether an expression is syntactically a zero literal.

    The C runtime emitter uses this narrow check to keep generated code
    compileable on toolchains that reject constant division or modulo by zero at
    compile time. It deliberately does not fold arbitrary expressions: broader
    arithmetic reasoning belongs in the inspect/verify layers, while code
    generation only needs to mask denominator literals that are already guarded
    by generated runtime diagnostics.

    :param expr: Expression to inspect.
    :type expr: pyfcstm.dsl.node.Expr
    :return: ``True`` when the expression is a parenthesized or signed zero
        literal.
    :rtype: bool

    Example::

        >>> _is_static_zero(dsl_nodes.Integer("0"))
        True
        >>> _is_static_zero(dsl_nodes.BinaryOp(dsl_nodes.Integer("1"), "-", dsl_nodes.Integer("1")))
        False
    """
    expr = _coerce_expr(expr)
    if isinstance(expr, dsl_nodes.Paren):
        return _is_static_zero(expr.expr)
    if isinstance(expr, dsl_nodes.UnaryOp) and expr.op in {"+", "-"}:
        return _is_static_zero(expr.expr)
    if isinstance(expr, (dsl_nodes.Integer, dsl_nodes.HexInt)):
        return expr.value == 0
    if isinstance(expr, dsl_nodes.Float):
        return expr.value == 0.0
    return False


def _is_static_negative(expr: dsl_nodes.Expr) -> bool:
    """
    Return whether an expression folds to a negative integer constant.

    The C runtime emitter uses this narrow check to keep generated code
    compileable: a negative shift count is undefined behaviour in C
    (C11 6.5.7p3), which ``-Wshift-count-negative`` reports and the
    ``-Werror`` command in the generated README turns into a hard failure.
    This reuses :func:`_static_int_literal`, whose deliberately small folder
    accepts parentheses, unary signs, and ``+ - * & ^ |`` over int64 literals.  A
    computed constant such as ``0 - 1`` therefore receives the same compile-
    safe placeholder as a unary negative literal, while variables and other
    expressions remain runtime-checked.

    :param expr: Expression to inspect.
    :type expr: pyfcstm.dsl.node.Expr
    :return: ``True`` when the expression folds to a negative integer.
    :rtype: bool

    Example::

        >>> from pyfcstm.dsl import node as dsl_nodes
        >>> _is_static_negative(dsl_nodes.UnaryOp("-", dsl_nodes.Integer("1")))
        True
        >>> _is_static_negative(dsl_nodes.UnaryOp("-", dsl_nodes.UnaryOp("-", dsl_nodes.Integer("1"))))
        False
        >>> _is_static_negative(dsl_nodes.Integer("1"))
        False
        >>> _is_static_negative(dsl_nodes.BinaryOp(dsl_nodes.Integer("0"), "-", dsl_nodes.Integer("1")))
        True
    """
    value = _static_int_literal(expr)
    return value is not None and value < 0


def _safe_static_zero_result(value_type: Optional[str]) -> str:
    """
    Return a harmless placeholder for a statically failing expression.

    :param value_type: Coarse DSL value type of the expression being replaced.
    :type value_type: str, optional
    :return: C literal with the requested coarse type.
    :rtype: str

    Example::

        >>> _safe_static_zero_result("float")
        '0.0'
        >>> _safe_static_zero_result("int")
        '0'
    """
    if value_type == "float":
        return "0.0"
    return "0"


def readonly_value_identifier(name: str) -> str:
    """Encode a read-only value name without merging distinct DSL identifiers.

    Ordinary C/C++ identifiers remain readable. Keywords, significant
    underscores and the reserved escape prefix use the existing lossless
    path encoding.

    :param name: Original input or parameter name.
    :return: Collision-free C/C++ field and getter suffix.
    """
    if to_c_identifier(name) == name and not name.startswith(("_", "v_")):
        return name
    return "v_" + to_c_path_identifier([name])


def _readonly_roles(var_defines: Mapping[str, Any]) -> Dict[str, str]:
    """Map read-only model declarations to their generated getter prefixes."""
    prefixes = {
        VariableRole.INPUT: "input",
        VariableRole.PARAM: "param",
    }
    return {
        name: prefixes[define.role]
        for name, define in var_defines.items()
        if getattr(define, "role", None) in prefixes
    }


def _selected_operation(expr, left, right):
    """Identify operations that can still produce an integer or a double."""
    if expr.op == "**":
        # A runtime exponent may be negative, so the result type is dynamic
        # even if both operands are statically integral.
        if (
            left.selected is None
            and right.selected is None
            and (
                left.value_type != "int"
                or right.value_type != "int"
                or _static_int_literal(expr.expr2) is not None
            )
        ):
            return None
        return "power"
    if left.selected is None and right.selected is None:
        return None
    if expr.op == "%" and not _is_static_zero(expr.expr2):
        return "mod"
    return {"+": "add", "-": "subtract", "*": "multiply"}.get(expr.op)


def _render_expr(
    expr: dsl_nodes.Expr,
    known_types: Mapping[str, str],
    names: _CNames,
    state_names: Optional[Iterable[str]] = None,
) -> _ExprRenderResult:
    expr = _coerce_expr(expr)
    state_name_set = set(state_names if state_names is not None else known_types.keys())
    if isinstance(expr, dsl_nodes.Integer):
        return _ExprRenderResult(repr(expr.value), "int")
    if isinstance(expr, dsl_nodes.HexInt):
        # Hexadecimal constants may acquire an unsigned type even within
        # int64 (for example 0x8000 on AVR). Decimal constants stay signed.
        return _ExprRenderResult(str(expr.value), "int")
    if isinstance(expr, dsl_nodes.Float):
        return _ExprRenderResult(repr(expr.value), "float")
    if isinstance(expr, dsl_nodes.Boolean):
        return _ExprRenderResult("1" if expr.value else "0", "int")
    if isinstance(expr, dsl_nodes.Constant):
        return _ExprRenderResult(repr(expr.value), "float")
    if isinstance(expr, dsl_nodes.Name):
        if expr.name in names.readonly_roles:
            return _ExprRenderResult(
                "%s_get_%s_%s(machine)"
                % (
                    names.machine_class_name,
                    names.readonly_roles[expr.name],
                    readonly_value_identifier(expr.name),
                ),
                known_types.get(expr.name),
            )
        if expr.name in known_types:
            kind = known_types[expr.name]
            text = _action_reference(expr.name, state_name_set)
            if kind == "number":
                return _ExprRenderResult(
                    "_%s_as_double(%s)" % (names.machine_class_name, text),
                    "float",
                    text,
                )
            if expr.name in names.number_locals:
                # A later assignment can need a different member. Before it,
                # a known integer must still work with integer-only operators.
                text += ".integer" if kind == "int" else ".real"
            return _ExprRenderResult(text, kind)
        return _ExprRenderResult(to_c_identifier(expr.name), None)
    if isinstance(expr, dsl_nodes.Paren):
        inner = _render_expr(expr.expr, known_types, names, state_name_set)
        return _ExprRenderResult("(%s)" % inner.text, inner.value_type, inner.selected)
    if isinstance(expr, dsl_nodes.UnaryOp):
        if expr.op == "-" and _static_int_literal(expr) == _INT64_MIN:
            # A minus sign is an operator. The positive token 2**63 is
            # already too large before that operator can run in strict C99.
            return _ExprRenderResult("(-9223372036854775807 - 1)", "int")
        inner = _render_expr(expr.expr, known_types, names, state_name_set)
        op = "!" if expr.op == "not" else expr.op
        if (
            op == "-"
            and inner.value_type == "int"
            and not isinstance(
                expr.expr, (dsl_nodes.Integer, dsl_nodes.HexInt, dsl_nodes.Name)
            )
        ):
            # A mask or a conditional can yield INT_MIN in the target's int.
            # Widen before negating it, even if the consumer is already int64.
            return _ExprRenderResult(
                "(-(%s)(%s))" % (_c_type("int"), inner.text), "int"
            )
        selected = inner.selected if op == "+" else None
        if op == "-" and inner.selected is not None:
            selected = "_%s_number_subtract(_%s_number_int(0), %s)" % (
                names.machine_class_name,
                names.machine_class_name,
                inner.selected,
            )
        return _ExprRenderResult(
            "(%s%s)" % (op, inner.text), _infer_expr_type(expr, known_types), selected
        )
    if isinstance(expr, dsl_nodes.UFunc):
        inner = _render_expr(expr.expr, known_types, names, state_name_set)
        argument = inner.as_scalar(names)
        if expr.func == "sign":
            # NaN is neither zero nor positive, so its sign is -1.
            text = "((%s) == 0 ? 0 : ((%s) > 0 ? 1 : -1))" % (argument, argument)
        elif expr.func == "abs":
            text = (
                "fabs(%s)" % inner.text
                if inner.value_type == "float"
                else "_%s_abs_i64(%s)" % (names.machine_class_name, inner.text)
            )
        elif expr.func == "cbrt":
            # libm cbrt is not correctly rounded everywhere; the helper is the
            # simulator's algorithm, exact on perfect cubes.
            text = "%s(%s)" % (names.cbrt_f64, argument)
        elif expr.func in _INTEGRAL_RESULT_FUNCTIONS and inner.value_type == "int":
            # An integer argument is its own rounding, so no double round-trip
            # can move it outside the int64 range.
            text = "(%s)" % inner.text
        elif expr.func in _INTEGRAL_RESULT_FUNCTIONS and inner.selected is not None:
            text = "_%s_number_%s(%s)" % (
                names.machine_class_name,
                expr.func,
                inner.selected,
            )
        elif expr.func in _INTEGRAL_RESULT_FUNCTIONS:
            # The DSL result is an integer, so the double is cast after the
            # checks in _emit_expr_checks have rejected NaN and out-of-range
            # values.  C's round() would break ties away from zero, which is why
            # _integral_value_text uses nearbyint() for round.
            text = "((%s) %s)" % (
                _c_type("int"),
                _integral_value_text(expr.func, inner.text),
            )
        else:
            text = "%s(%s)" % (expr.func, argument)
        selected = None
        if expr.func == "abs" and inner.selected is not None:
            selected = "_%s_number_abs(%s)" % (names.machine_class_name, inner.selected)
        return _ExprRenderResult(text, _infer_expr_type(expr, known_types), selected)
    if isinstance(expr, dsl_nodes.BinaryOp):
        left = _render_expr(expr.expr1, known_types, names, state_name_set)
        right = _render_expr(expr.expr2, known_types, names, state_name_set)
        value_type = _infer_expr_type(expr, known_types)
        if expr.op in {"/", "%"} and _is_static_zero(expr.expr2):
            text = _safe_static_zero_result(value_type)
        elif expr.op in {"<<", ">>"} and _is_static_negative(expr.expr2):
            # Same reason as the static zero denominator above: a negative shift
            # count is undefined in C and toolchains reject it at compile time
            # (``-Wshift-count-negative``, fatal under the ``-Werror`` command in
            # the generated README).  The generated runtime diagnostic emitted by
            # ``_emit_expr_checks`` already fails the cycle before this
            # placeholder can be reached.
            text = _safe_static_zero_result(value_type)
        elif expr.op in _INT_OPERATORS:
            if any(
                x.value_type == "float" and x.selected is None for x in (left, right)
            ):
                # The selected arm returns a diagnostic during preflight. C
                # still type-checks both arms. Keep references to any local
                # operands so strict builds do not flag them as write-only.
                text = "((void)(%s), (void)(%s), 0)" % (left.text, right.text)
            elif expr.op in {"<<", ">>"}:
                # C promotes the left operand independently of the destination.
                # Even `1 << width` must use the machine's full integer width.
                direction = "left" if expr.op == "<<" else "right"
                text = "_%s_shift_%s(%s, %s)" % (
                    names.machine_class_name,
                    direction,
                    left.integer_value(),
                    right.integer_value(),
                )
            else:
                text = "((%s) %s (%s))" % (
                    left.integer_value(),
                    expr.op,
                    right.integer_value(),
                )
        elif expr.op == "**":
            # `value_type` already encodes Python's rule: int only when the
            # exponent is a statically non-negative integer and the base is an
            # int. `pow()` would lose the low bits of any exact integer result
            # wider than the double mantissa, so that case uses exact integer
            # exponentiation instead.
            if value_type == "int":
                text = "%s(%s, %s)" % (names.ipow_i64, left.text, right.text)
            else:
                text = "pow(%s, %s)" % (left.text, right.text)
        elif expr.op == "%":
            # DSL modulo is floored like Python's, so neither C `%` nor `fmod`
            # can be used directly: both truncate and take the sign of the
            # dividend instead of the divisor.
            helper = names.floormod_f64 if value_type == "float" else names.floormod_i64
            text = "%s(%s, %s)" % (helper, left.text, right.text)
        elif expr.op == "/":
            text = "((double)(((double)(%s)) / (%s)))" % (
                left.as_scalar(names),
                right.as_scalar(names),
            )
        elif expr.op == "=>":
            text = "((!(%s)) || (%s))" % (left.text, right.text)
        elif expr.op == "xor":
            text = "((%s) != (%s))" % (left.text, right.text)
        elif expr.op == "iff":
            text = "((%s) == (%s))" % (left.text, right.text)
        elif expr.op in _COMPARISONS and (
            left.selected is not None or right.selected is not None
        ):
            text = "(_%s_compare_numbers(%s, %s) %s 0.0)" % (
                names.machine_class_name,
                left.number(names),
                right.number(names),
                expr.op,
            )
        elif expr.op in _COMPARISONS and {left.value_type, right.value_type} == {
            "int",
            "float",
        }:
            integer, real = (left, right) if left.value_type == "int" else (right, left)
            order = "_%s_compare_i64_f64(%s, %s)" % (
                names.machine_class_name,
                integer.text,
                real.text,
            )
            lhs, rhs = (order, "0.0") if integer is left else ("0.0", order)
            text = "(%s %s %s)" % (lhs, expr.op, rhs)
        elif (
            value_type == "int"
            and expr.op in {"+", "-", "*"}
            and not isinstance(expr.expr1, dsl_nodes.Name)
            and not isinstance(expr.expr2, dsl_nodes.Name)
        ):
            # An integer variable, input or local already promotes its peer.
            # Two literals, conditionals or sign results can instead compute
            # in 16- or 32-bit int before reaching a write or comparison.
            text = "(((%s)(%s)) %s (%s))" % (
                _c_type("int"),
                left.text,
                expr.op,
                right.text,
            )
        else:
            text = "((%s) %s (%s))" % (left.text, expr.op, right.text)
            if value_type == "float" and expr.op in {"+", "-", "*"}:
                # As for division above, round each operation to double before
                # its parent consumes it. C99 allows extra precision (e.g. x87)
                # until an explicit cast. An overflowing product subtracted
                # from itself must give NaN, even if it fits an x87 register.
                text = "((double)%s)" % text
        operation = _selected_operation(expr, left, right)
        selected = None
        if operation is not None:
            selected = "_%s_number_%s(%s, %s)" % (
                names.machine_class_name,
                operation,
                left.number(names),
                right.number(names),
            )
        return _ExprRenderResult(text, value_type, selected)
    if isinstance(expr, dsl_nodes.ConditionalOp):
        cond = _render_expr(expr.cond, known_types, names, state_name_set)
        value_true = _render_expr(expr.value_true, known_types, names, state_name_set)
        value_false = _render_expr(expr.value_false, known_types, names, state_name_set)
        text = "((%s) ? (%s) : (%s))" % (cond.text, value_true.text, value_false.text)
        selected = None
        if (
            value_true.selected is not None
            or value_false.selected is not None
            or {value_true.value_type, value_false.value_type} == {"int", "float"}
        ):
            selected = "((%s) ? %s : %s)" % (
                cond.text,
                value_true.number(names),
                value_false.number(names),
            )
        return _ExprRenderResult(text, _infer_expr_type(expr, known_types), selected)
    raise TypeError("Unsupported C expression node: %r" % (type(expr),))


def _python_type_name(value_type: Optional[str]) -> str:
    if value_type == "float":
        return "float"
    return "int"


def _zero_division_message(
    operator_text: str, value_type: Optional[str], right_text: str
) -> str:
    if operator_text == "%":
        if value_type == "float":
            return _FLOAT_MODULO_BY_ZERO_MESSAGE
        return _INTEGER_MODULO_BY_ZERO_MESSAGE
    if value_type == "float" or "." in right_text:
        return _FLOAT_DIVISION_BY_ZERO_MESSAGE
    return _DIVISION_BY_ZERO_MESSAGE


def _emit_error_kind(lines: List[str], indent: str, level: int, kind: str) -> None:
    # Opt-in metadata for embedders. Never infer a category by parsing a
    # diagnostic, whose wording can differ between Python versions.
    _line(lines, indent, level, "#ifdef PYFCSTM_EXPRESSION_ERROR")
    _line(lines, indent, level, "PYFCSTM_EXPRESSION_ERROR(machine, %s);" % kind)
    _line(lines, indent, level, "#endif")


def _emit_error(
    lines: List[str], names: _CNames, indent: str, level: int, message: str, kind: str
) -> None:
    _emit_error_kind(lines, indent, level, kind)
    _line(
        lines,
        indent,
        level,
        "%s(machine, %s);" % (names.set_error, _quote_c_string(message)),
    )
    _line(lines, indent, level, "return %s;" % names.failure)


def _check_integer_operands(lines, left, right, op, names, usage, indent, level):
    """Report the selected types before applying an integer-only operator."""
    operands = (left, right)
    for pair in (("float", "float"), ("float", "int"), ("int", "float")):
        if any(
            x.selected is None and _python_type_name(x.value_type) != kind
            for x, kind in zip(operands, pair)
        ):
            continue
        conditions = [
            "%s(%s).integral" % ("!" if kind == "float" else "", x.selected)
            for x, kind in zip(operands, pair)
            if x.selected is not None
        ]
        if conditions:
            _line(lines, indent, level, "if (%s) {" % " && ".join(conditions))
        message = (
            "%s evaluation failed: unsupported operand type(s) for %s: '%s' and '%s'"
            % (usage, op, pair[0], pair[1])
        )
        _emit_error(
            lines,
            names,
            indent,
            level + int(bool(conditions)),
            message,
            "INVALID_OPERAND",
        )
        if conditions:
            _line(lines, indent, level, "}")
    return not any(x.selected is None and x.value_type == "float" for x in operands)


def _emit_expr_checks(
    lines: List[str],
    expr: dsl_nodes.Expr,
    known_types: Mapping[str, str],
    state_names: Iterable[str],
    names: _CNames,
    usage: str,
    indent: str,
    level: int,
    selected: bool = False,
) -> None:
    """Emit lazy diagnostics without suppressing the enclosing assignment.

    A statically invalid operand can sit in the untaken arm of a choice.
    The selected arm exits on error. Both arms must still be valid C, and
    later statements need the declaration even when the value always fails.
    """
    # The messages are the runtime's own; imported here because the catalog
    # loads Z3, which code generation does not need.
    from ..semantics.catalog import COMPLEX_POWER_MESSAGE, MATH_DOMAIN_MESSAGE

    expr = _coerce_expr(expr)
    state_name_set = set(state_names)
    if isinstance(expr, dsl_nodes.Paren):
        return _emit_expr_checks(
            lines,
            expr.expr,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level,
            selected,
        )
    if isinstance(expr, dsl_nodes.UnaryOp):
        return _emit_expr_checks(
            lines,
            expr.expr,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level,
            selected and expr.op in ("+", "-"),
        )
    if isinstance(expr, dsl_nodes.UFunc):
        _emit_expr_checks(
            lines,
            expr.expr,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level,
            selected or expr.func != "abs",
        )
        argument = _render_expr(expr.expr, known_types, names, state_name_set)
        value = argument.as_scalar(names)
        if expr.func in _INTEGRAL_RESULT_FUNCTIONS and argument.selected is not None:
            # The integer alternative returns unchanged. Its unused real field
            # is zero, so only the floating alternative can fail these checks.
            value = "(%s).real" % argument.selected
        domain = _MATH_DOMAIN_CHECKS.get(expr.func)
        if expr.func in _FINITE_ARGUMENT_FUNCTIONS and argument.value_type != "int":
            domain = "(%(x)s) == (%(x)s) && ((%(x)s) - (%(x)s)) != 0"
        if expr.func in _INTEGRAL_RESULT_FUNCTIONS and argument.value_type != "int":
            # NaN has no integer value.  The catalog keeps Python's conversion
            # wording for it, so the generated runtime reports the same text.
            _line(lines, indent, level, "if ((%s) != (%s)) {" % (value, value))
            _emit_error(
                lines,
                names,
                indent,
                level + 1,
                "%s evaluation failed: %s" % (usage, _NAN_TO_INTEGER_MESSAGE),
                "MATH_DOMAIN",
            )
            _line(lines, indent, level, "}")
        if domain is not None:
            _line(lines, indent, level, "if (%s) {" % (domain % {"x": value}))
            _emit_error(
                lines,
                names,
                indent,
                level + 1,
                "%s evaluation failed: %s" % (usage, MATH_DOMAIN_MESSAGE),
                "MATH_DOMAIN",
            )
            _line(lines, indent, level, "}")
        if expr.func in _INTEGRAL_RESULT_FUNCTIONS and argument.value_type != "int":
            _emit_integral_range_check(
                lines,
                _integral_value_text(expr.func, value),
                usage,
                names,
                indent,
                level,
            )
        return
    if isinstance(expr, dsl_nodes.ConditionalOp):
        cond = _render_expr(expr.cond, known_types, names, state_name_set).text
        _emit_expr_checks(
            lines, expr.cond, known_types, state_name_set, names, usage, indent, level
        )
        _line(lines, indent, level, "if (%s) {" % cond)
        _emit_expr_checks(
            lines,
            expr.value_true,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level + 1,
            selected,
        )
        _line(lines, indent, level, "} else {")
        _emit_expr_checks(
            lines,
            expr.value_false,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level + 1,
            selected,
        )
        _line(lines, indent, level, "}")
        return
    if isinstance(expr, dsl_nodes.BinaryOp):
        left = _render_expr(expr.expr1, known_types, names, state_name_set)
        right = _render_expr(expr.expr2, known_types, names, state_name_set)
        if expr.op in {"&&", "=>", "||"}:
            # Implication only needs its consequent when the premise holds.
            _emit_expr_checks(
                lines,
                expr.expr1,
                known_types,
                state_name_set,
                names,
                usage,
                indent,
                level,
            )
            test = "!(%s)" % left.text if expr.op == "||" else left.text
            _line(lines, indent, level, "if (%s) {" % test)
            _emit_expr_checks(
                lines,
                expr.expr2,
                known_types,
                state_name_set,
                names,
                usage,
                indent,
                level + 1,
            )
            _line(lines, indent, level, "}")
            return

        # Keep preflight and execution in the same numeric domain. In particular,
        # rounding a selected integer before subtracting a large offset can turn
        # a nonzero divisor into zero, or hide an actual zero divisor.
        exact = (
            expr.op in _COMPARISONS
            or expr.op in _INT_OPERATORS
            or expr.op == "/"
            or (selected and _selected_operation(expr, left, right) is not None)
        )
        _emit_expr_checks(
            lines,
            expr.expr1,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level,
            exact,
        )
        _emit_expr_checks(
            lines,
            expr.expr2,
            known_types,
            state_name_set,
            names,
            usage,
            indent,
            level,
            exact,
        )
        if expr.op in {"/", "%"}:
            _line(
                lines, indent, level, "if ((%s) == 0) {" % right.as_scalar(names, exact)
            )
            kind = "DIVISION_BY_ZERO" if expr.op == "/" else "MODULO_BY_ZERO"
            if exact and (left.selected is not None or right.selected is not None):
                _line(
                    lines,
                    indent,
                    level + 1,
                    "if ((%s).integral && (%s).integral) {"
                    % (left.number(names), right.number(names)),
                )
                _emit_error(
                    lines,
                    names,
                    indent,
                    level + 2,
                    "%s evaluation failed: %s"
                    % (usage, _zero_division_message(expr.op, "int", "0")),
                    kind,
                )
                _line(lines, indent, level + 1, "}")
            _emit_error(
                lines,
                names,
                indent,
                level + 1,
                "%s evaluation failed: %s"
                % (
                    usage,
                    _zero_division_message(
                        expr.op,
                        _merge_types(left.value_type, right.value_type),
                        right.text,
                    ),
                ),
                kind,
            )
            _line(lines, indent, level, "}")
        if expr.op == "**":
            base = left.as_scalar(names, exact)
            power = right.as_scalar(names, exact)
            # Python raises ZeroDivisionError for a zero base with a negative
            # exponent, while evaluating the operator and independently of the
            # writeback target type. A float target never reaches the int
            # writeback guard, so the check has to live here. Skip it when the
            # exponent is a statically non-negative literal, where the condition
            # is dead code.
            exponent = _static_int_literal(expr.expr2)
            if exponent is None or exponent < 0:
                _line(
                    lines,
                    indent,
                    level,
                    "if ((%s) < 0 && (%s) == 0) {" % (power, base),
                )
                _emit_error(
                    lines,
                    names,
                    indent,
                    level + 1,
                    "%s evaluation failed: %s"
                    % (usage, _ZERO_BASE_NEGATIVE_POWER_MESSAGE),
                    "ZERO_NEGATIVE_POWER",
                )
                _line(lines, indent, level, "}")
            if right.value_type != "int":
                # A negative base raised to a non-integral exponent has a
                # complex result, which FCSTM rejects; pow() would return NaN.
                # An int exponent never produces one.
                _line(
                    lines,
                    indent,
                    level,
                    "if ((%s) < 0 && (%s) != floor(%s)) {" % (base, power, power),
                )
                _emit_error(
                    lines,
                    names,
                    indent,
                    level + 1,
                    "%s evaluation failed: %s" % (usage, COMPLEX_POWER_MESSAGE),
                    "COMPLEX_RESULT",
                )
                _line(lines, indent, level, "}")
        if expr.op in _INT_OPERATORS:
            if not _check_integer_operands(
                lines, left, right, expr.op, names, usage, indent, level
            ):
                return
        if expr.op in {"<<", ">>"}:
            # Invalid types take precedence over a negative count. A negative
            # count would be undefined in C (C11 6.5.7p3).
            if _is_static_negative(expr.expr2):
                # Do not emit the count even in a guard: INT64_MIN is valid DSL
                # syntax but its positive magnitude is not a signed C literal.
                # A static negative count always fails, so the check can be
                # unconditional and keeps strict C99/C++98 output compileable.
                _emit_error(
                    lines,
                    names,
                    indent,
                    level,
                    "%s evaluation failed: negative shift count" % usage,
                    "NEGATIVE_SHIFT_COUNT",
                )
            else:
                _line(lines, indent, level, "if ((%s) < 0) {" % right.integer_value())
                _emit_error(
                    lines,
                    names,
                    indent,
                    level + 1,
                    "%s evaluation failed: negative shift count" % usage,
                    "NEGATIVE_SHIFT_COUNT",
                )
                _line(lines, indent, level, "}")


def _action_reference(name: str, state_vars: Container[str]) -> str:
    """Keep DSL temporaries distinct from parameters and generated loop variables."""
    if name in state_vars:
        return "scope->%s" % to_c_identifier(name)
    # DSL identifiers already consist of ASCII identifier characters. Prefix
    # the original spelling so even a C keyword and its escaped form (e.g.
    # auto and auto_) remain distinct. Use the same rule for reads and writes.
    return "pyfcstm_local_" + name


def _c_type(value_type: Optional[str]) -> str:
    if value_type == "int":
        return "PYFCSTM_GENERATED_INT64"
    return "double"


def _integral_value_text(func: str, argument: str) -> str:
    """
    Return the C double whose integer value is ``func(argument)``.

    ``round`` breaks ties to even like the simulator, so it uses
    ``nearbyint``; the ``+ 0.0`` turns Python's zero, which is ``-0.0`` for
    ``nearbyint(-0.5)``, back into ``+0.0``.

    :param func: Rounding function name.
    :type func: str
    :param argument: C text of the double argument.
    :type argument: str
    :return: C text of the rounded double.
    :rtype: str
    """
    if func == "round":
        return "(nearbyint(%s) + 0.0)" % argument
    return "%s(%s)" % (func, argument)


def _emit_integral_range_check(
    lines: List[str],
    value: str,
    usage: str,
    names: _CNames,
    indent: str,
    level: int,
) -> None:
    """Reject a rounded double outside the int64 range before the integer cast."""
    _line(
        lines,
        indent,
        level,
        "if (!(%s >= -9223372036854775808.0 && %s < 9223372036854775808.0)) {"
        % (value, value),
    )
    _emit_error(
        lines,
        names,
        indent,
        level + 1,
        "%s evaluation failed: integer result is outside signed 64-bit range" % usage,
        "OVERFLOW_ERROR",
    )
    _line(lines, indent, level, "}")


def _emit_non_finite_writeback_check(
    lines: List[str],
    value: str,
    variable_name: str,
    source: str,
    names: _CNames,
    indent: str,
    level: int,
) -> None:
    """
    Reject NaN and infinities before an int writeback, with the simulator's text.

    The simulator reports the value as ``nan``, ``inf`` or ``-inf``, so each
    case has its own static message; a runtime formatted value could not match
    the simulator's wording.  NaN is the only value unequal to itself, and
    ``v - v`` is zero for every finite value and NaN for an infinity.
    """
    detail = "%s for variable '%s' declared int must be finite, got %%s" % (
        source,
        variable_name,
    )
    _line(lines, indent, level, "if (%s != %s) {" % (value, value))
    _emit_error(lines, names, indent, level + 1, detail % "nan", "WRITEBACK_NON_FINITE")
    _line(
        lines,
        indent,
        level,
        "} else if (%s - %s != 0 && %s > 0) {" % (value, value, value),
    )
    _emit_error(lines, names, indent, level + 1, detail % "inf", "WRITEBACK_NON_FINITE")
    _line(lines, indent, level, "} else if (%s - %s != 0) {" % (value, value))
    _emit_error(
        lines, names, indent, level + 1, detail % "-inf", "WRITEBACK_NON_FINITE"
    )
    _line(lines, indent, level, "}")


def _emit_int64_range_check(
    lines: List[str],
    value: str,
    variable_name: str,
    names: _CNames,
    indent: str,
    level: int,
) -> None:
    """Reject non-finite or out-of-range floats before any integer cast."""
    _line(
        lines,
        indent,
        level,
        "if (!(%s >= -9223372036854775808.0 && %s < 9223372036854775808.0)) {"
        % (value, value),
    )
    _emit_error(
        lines,
        names,
        indent,
        level + 1,
        "Variable '%s' is int type, value is outside signed 64-bit range"
        % variable_name,
        "OVERFLOW_ERROR",
    )
    _line(lines, indent, level, "}")


def _number_locals(statements, state_types, names):
    """Find action temporaries that can carry either an integer or a float.

    C needs fixed storage at the first assignment, before a later branch
    may change the type. A temporary has no declared DSL conversion, so it
    must retain the chosen value even if its source is overwritten later.
    """
    types = {}

    def visit(block):
        for item in block:
            if isinstance(item, dsl_nodes.OperationIf):
                for branch in item.branches:
                    visit(branch.statements)
            elif item.name not in state_types:
                expr = _render_expr(
                    item.expr, {**state_types, **types}, names, state_types.keys()
                )
                previous = types.get(item.name, expr.value_type)
                if expr.selected is not None or previous != expr.value_type:
                    types[item.name] = "number"
                else:
                    types[item.name] = expr.value_type

    visit(statements)
    return frozenset(name for name, kind in types.items() if kind == "number")


def _render_statement_sequence(
    statements: Sequence[dsl_nodes.OperationalStatement],
    state_types: Mapping[str, str],
    visible_types: Mapping[str, str],
    names: _CNames,
    indent: str,
    level: int,
) -> Tuple[List[str], Dict[str, str]]:
    lines: List[str] = []
    current_types = dict(visible_types)
    for statement in statements:
        known_types = {**state_types, **current_types}
        if isinstance(statement, dsl_nodes.OperationAssignment):
            target = _action_reference(statement.name, state_types)
            expr = _render_expr(statement.expr, known_types, names, state_types.keys())
            tagged = statement.name in names.number_locals
            selected = expr.selected is not None and (
                tagged or statement.name in state_types
            )
            _emit_expr_checks(
                lines,
                statement.expr,
                known_types,
                state_types.keys(),
                names,
                "operation assignment to '%s'" % statement.name,
                indent,
                level,
                selected,
            )
            if statement.name not in state_types:
                inferred_type = "number" if selected else expr.value_type
                if statement.name not in current_types:
                    storage = (
                        "_%sNumber" % names.machine_class_name
                        if tagged
                        else _c_type(inferred_type)
                    )
                    _line(
                        lines,
                        indent,
                        level,
                        "%s %s;" % (storage, target),
                    )
                if inferred_type is not None:
                    current_types[statement.name] = inferred_type
                if tagged:
                    _line(
                        lines, indent, level, "%s = %s;" % (target, expr.number(names))
                    )
                    continue
            if state_types.get(statement.name) == "int" and expr.value_type == "float":
                temp_name = "__pyfcstm_value_%d" % len(lines)
                value = expr.text
                converted = "(PYFCSTM_GENERATED_INT64)%s" % temp_name
                if selected:
                    # number_int initializes its inactive real field to zero,
                    # so the existing floating checks are harmless on that path.
                    saved = "__pyfcstm_number_%d" % len(lines)
                    _line(
                        lines,
                        indent,
                        level,
                        "_%sNumber %s = %s;"
                        % (names.machine_class_name, saved, expr.selected),
                    )
                    value = saved + ".real"
                    converted = "%s.integral ? %s.integer : %s" % (
                        saved,
                        saved,
                        converted,
                    )
                _line(lines, indent, level, "double %s = %s;" % (temp_name, value))
                _emit_non_finite_writeback_check(
                    lines,
                    temp_name,
                    statement.name,
                    "operation block writeback",
                    names,
                    indent,
                    level,
                )
                _emit_int64_range_check(
                    lines, temp_name, statement.name, names, indent, level
                )
                _line(
                    lines,
                    indent,
                    level,
                    "if (%s != (double)((PYFCSTM_GENERATED_INT64)%s)) {"
                    % (temp_name, temp_name),
                )
                _line(
                    lines,
                    indent,
                    level + 1,
                    (
                        "%s(machine, "
                        "\"Variable '%s' is int type, cannot assign float %%.15g; "
                        'non-integer float from operation block writeback", '
                        "%s);"
                    )
                    % (names.set_error, statement.name, temp_name),
                )
                _emit_error_kind(lines, indent, level + 1, "WRITEBACK_NON_INTEGRAL")
                _line(lines, indent, level + 1, "return %s;" % names.failure)
                _line(lines, indent, level, "}")
                _line(
                    lines,
                    indent,
                    level,
                    "%s = %s;" % (target, converted),
                )
                continue
            _line(
                lines,
                indent,
                level,
                "%s = %s;" % (target, expr.as_scalar(names, selected)),
            )
            continue

        if isinstance(statement, dsl_nodes.OperationIf):
            changed_types = set()

            def emit_branch_body(
                branch: dsl_nodes.OperationIfBranch, body_level: int
            ) -> None:
                """Emit one branch body with simulator-compatible local scope."""
                body, outgoing = _render_statement_sequence(
                    tuple(branch.statements),
                    state_types,
                    dict(current_types),
                    names,
                    indent,
                    body_level,
                )
                for name in current_types.keys() & names.number_locals:
                    if outgoing[name] != current_types[name]:
                        changed_types.add(name)
                if body:
                    lines.extend(body)
                else:
                    _line(lines, indent, body_level, "/* no-op */")

            def emit_branch_chain(index: int, chain_level: int) -> None:
                """Nest later branch checks so earlier matched branches stay lazy."""
                branch = statement.branches[index]
                if branch.condition is None:
                    emit_branch_body(branch, chain_level)
                    return

                branch_known = {**state_types, **current_types}
                _emit_expr_checks(
                    lines,
                    branch.condition,
                    branch_known,
                    state_types.keys(),
                    names,
                    "if-block condition",
                    indent,
                    chain_level,
                )
                _line(
                    lines,
                    indent,
                    chain_level,
                    "if (%s) {"
                    % _render_expr(
                        branch.condition, branch_known, names, state_types.keys()
                    ).text,
                )
                emit_branch_body(branch, chain_level + 1)
                if index + 1 < len(statement.branches):
                    _line(lines, indent, chain_level, "} else {")
                    emit_branch_chain(index + 1, chain_level + 1)
                    _line(lines, indent, chain_level, "}")
                else:
                    _line(lines, indent, chain_level, "}")

            emit_branch_chain(0, level)
            for name in changed_types:
                current_types[name] = "number"
            continue

        raise TypeError("Unsupported C operation statement: %r" % (type(statement),))
    return lines, current_types


def render_c_action_body(
    statements: Iterable[OperationalNode],
    var_types: Mapping[str, Any],
    machine_class_name: str,
    machine_macro_name: str,
    indent: str = "    ",
) -> str:
    """
    Render a fallible generated C body for operation statements.

    :param statements: Operation statements from an action or transition effect.
    :type statements: typing.Iterable[typing.Union[pyfcstm.model.OperationStatement, pyfcstm.dsl.node.OperationalStatement]]
    :param var_types: Persistent variable type mapping or model defines mapping.
    :type var_types: typing.Mapping[str, typing.Any]
    :param machine_class_name: Generated machine class name, such as
        ``"RootMachine"``.
    :type machine_class_name: str
    :param machine_macro_name: Generated macro prefix, such as
        ``"ROOT_MACHINE"``.
    :type machine_macro_name: str
    :param indent: Indentation unit used for generated C code, defaults to four
        spaces.
    :type indent: str, optional
    :return: C statements ending in a generated success or failure return.
    :rtype: str

    Example::

        >>> from pyfcstm.dsl.node import Integer, OperationAssignment
        >>> body = render_c_action_body(
        ...     [OperationAssignment("x", Integer("1"))], {"x": "int"}, "M", "M"
        ... )
        >>> body.strip().endswith("return M_SUCCESS;")
        True
    """
    state_types = _normalise_var_types(var_types)
    nodes = tuple(_coerce_statement(statement) for statement in statements)
    names = _CNames(machine_class_name, machine_macro_name, _readonly_roles(var_types))
    number_locals = _number_locals(nodes, state_types, names)
    if number_locals:
        names = replace(names, number_locals=number_locals)
    lines = [
        "%s(void)machine;" % indent,
        "%s(void)scope;" % indent,
    ]
    body, _ = _render_statement_sequence(nodes, state_types, {}, names, indent, 1)
    lines.extend(body)
    lines.append("%sreturn %s;" % (indent, names.success))
    return "\n".join(lines)


def render_c_reset_vars_body(
    var_defines: Mapping[str, Any],
    machine_class_name: str,
    machine_macro_name: str,
    indent: str = "    ",
    parameters: bool = False,
    initial_options: bool = False,
) -> str:
    """
    Render C statements for default persistent-variable initialization.

    The emitted body evaluates ``def`` initializers in declaration order and
    applies the same persistent ``int`` writeback boundary used by operation
    blocks. Integer defaults therefore accept integer-valued floats but report a
    generated runtime error for non-integer floats instead of relying on C's
    implicit narrowing conversion.

    :param var_defines: Model variable definitions keyed by DSL variable name.
    :type var_defines: typing.Mapping[str, typing.Any]
    :param machine_class_name: Generated machine class name.
    :type machine_class_name: str
    :param machine_macro_name: Generated macro prefix.
    :type machine_macro_name: str
    :param indent: Indentation unit used for generated C code, defaults to four
        spaces.
    :type indent: str, optional
    :param parameters: Initialize static parameters instead of persistent variables.
    :type parameters: bool
    :param initial_options: Read presence flags and values from an ``options`` pointer.
    :type initial_options: bool
    :return: C statements ending in a generated success return.
    :rtype: str

    Example::

        >>> body = render_c_reset_vars_body({}, "Demo", "DEMO")
        >>> body.strip().endswith("return DEMO_SUCCESS;")
        True
    """
    state_types = _normalise_var_types(var_defines)
    names = _CNames(
        machine_class_name, machine_macro_name, _readonly_roles(var_defines)
    )
    lines = [
        "%s(void)machine;" % indent,
        "%s(void)scope;" % indent,
    ]
    storage = "parameters" if parameters else "vars"
    for name, define in var_defines.items():
        readonly_role = names.readonly_roles.get(name)
        if parameters:
            if readonly_role != "param":
                continue
        elif readonly_role is not None:
            continue
        member = (
            readonly_value_identifier(name) if parameters else to_c_identifier(name)
        )
        target = "scope->%s" % member
        level = 1
        if initial_options:
            _line(
                lines,
                indent,
                1,
                "if (options != NULL && options->%s_present.%s) {" % (storage, member),
            )
            _line(lines, indent, 2, "%s = options->%s.%s;" % (target, storage, member))
            _line(lines, indent, 1, "} else {")
            level = 2
        expr = _render_expr(define.init, state_types, names, state_types.keys())
        _emit_expr_checks(
            lines,
            define.init,
            state_types,
            state_types.keys(),
            names,
            "variable '%s' initializer" % name,
            indent,
            level,
        )
        if state_types.get(name) == "int" and expr.value_type == "float":
            temp_name = "__pyfcstm_init_%d" % len(lines)
            _line(lines, indent, level, "double %s = %s;" % (temp_name, expr.text))
            _emit_non_finite_writeback_check(
                lines,
                temp_name,
                name,
                "variable '%s' initializer" % name,
                names,
                indent,
                level,
            )
            _emit_int64_range_check(lines, temp_name, name, names, indent, level)
            _line(
                lines,
                indent,
                level,
                "if (%s != (double)((PYFCSTM_GENERATED_INT64)%s)) {"
                % (temp_name, temp_name),
            )
            _line(
                lines,
                indent,
                level + 1,
                "%s(machine, \"Variable '%s' is int type, cannot assign float %%.15g; non-integer float from variable '%s' initializer\", %s);"
                % (names.set_error, name, name, temp_name),
            )
            _emit_error_kind(lines, indent, level + 1, "WRITEBACK_NON_INTEGRAL")
            _line(lines, indent, level + 1, "return %s;" % names.failure)
            _line(lines, indent, level, "}")
            _line(
                lines,
                indent,
                level,
                "%s = (PYFCSTM_GENERATED_INT64)%s;" % (target, temp_name),
            )
        else:
            _line(lines, indent, level, "%s = %s;" % (target, expr.text))
        if initial_options:
            _line(lines, indent, 1, "}")
    lines.append("%sreturn %s;" % (indent, names.success))
    return "\n".join(lines)


def render_c_condition_body(
    expr: Any,
    var_types: Mapping[str, Any],
    machine_class_name: str,
    machine_macro_name: str,
    usage: str,
    result_name: str = "result",
    indent: str = "    ",
) -> str:
    """
    Render a fallible generated C body for a boolean condition.

    :param expr: Guard or condition expression.
    :type expr: typing.Any
    :param var_types: Persistent variable type mapping or model defines mapping.
    :type var_types: typing.Mapping[str, typing.Any]
    :param machine_class_name: Generated machine class name.
    :type machine_class_name: str
    :param machine_macro_name: Generated macro prefix.
    :type machine_macro_name: str
    :param usage: Diagnostic usage prefix, for example
        ``"transition guard"``.
    :type usage: str
    :param result_name: Pointer variable receiving the truth value, defaults to
        ``"result"``.
    :type result_name: str, optional
    :param indent: Indentation unit used for generated C code, defaults to four
        spaces.
    :type indent: str, optional
    :return: C condition body ending in generated success or failure return.
    :rtype: str

    Example::

        >>> from pyfcstm.dsl.node import Integer
        >>> body = render_c_condition_body(Integer("1"), {}, "M", "M", "guard")
        >>> "*result = !!(1);" in body
        True
    """
    state_types = _normalise_var_types(var_types)
    expr_node = _coerce_expr(expr)
    names = _CNames(machine_class_name, machine_macro_name, _readonly_roles(var_types))
    lines = [
        "%s(void)machine;" % indent,
        "%s(void)scope;" % indent,
    ]
    _emit_expr_checks(
        lines, expr_node, state_types, state_types.keys(), names, usage, indent, 1
    )
    rendered = _render_expr(expr_node, state_types, names, state_types.keys())
    lines.append("%s*%s = !!(%s);" % (indent, result_name, rendered.text))
    lines.append("%sreturn %s;" % (indent, names.success))
    return "\n".join(lines)
