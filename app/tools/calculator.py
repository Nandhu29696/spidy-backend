"""Safe arithmetic evaluator — deliberately not `eval()` (§10.4: no home-made
security shortcuts; this isn't cryptography but the same "don't wing it on
anything that executes untrusted input" discipline applies). Parses the
expression with `ast` and only walks a small, explicit allow-list of numeric
operator nodes — anything else (names, calls, attributes, comprehensions,
imports, …) is rejected before any evaluation happens.
"""

import ast
import operator

from sqlalchemy.ext.asyncio import AsyncSession

from app.tools.base import SimpleToolSpec, ToolContext, ToolResult

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_MAX_EXPRESSION_LENGTH = 200
_MAX_EXPONENT = 12  # bounds ** so a hostile "9**9**9" can't hang the process


class UnsafeExpressionError(ValueError):
    pass


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise UnsafeExpressionError("Only numeric literals are allowed")
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
            raise UnsafeExpressionError("Exponent too large")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise UnsafeExpressionError(f"Disallowed expression: {ast.dump(node)}")


def safe_eval_arithmetic(expression: str) -> float:
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        raise UnsafeExpressionError("Expression too long")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise UnsafeExpressionError("Could not parse expression") from exc
    try:
        return _eval_node(tree.body)
    except ZeroDivisionError as exc:
        raise UnsafeExpressionError("Division by zero") from exc


async def _handle(args: dict, context: ToolContext, db: AsyncSession) -> ToolResult:
    expression = args.get("expression", "")
    try:
        result = safe_eval_arithmetic(expression)
    except UnsafeExpressionError as exc:
        return ToolResult(ok=False, data={"error": str(exc)}, spoken_hint="I couldn't work that out.")

    return ToolResult(
        ok=True,
        data={"expression": expression, "result": result},
        spoken_hint=f"{expression} is {result:g}.",
    )


CALCULATOR_TOOL = SimpleToolSpec(
    tool_id="calculator",
    description="Evaluate a numeric arithmetic expression, e.g. '27% of 4000' should be sent as '4000 * 0.27'.",
    input_schema={
        "type": "object",
        "properties": {"expression": {"type": "string", "description": "A plain arithmetic expression"}},
        "required": ["expression"],
    },
    risk_level=0,
    handler=_handle,
)
