import pytest

from app.tools.calculator import UnsafeExpressionError, safe_eval_arithmetic


def test_basic_arithmetic() -> None:
    assert safe_eval_arithmetic("2 + 3 * 4") == 14
    assert safe_eval_arithmetic("4000 * 0.27") == pytest.approx(1080.0)
    assert safe_eval_arithmetic("(2 + 3) * 4") == 20
    assert safe_eval_arithmetic("-5 + 2") == -3


def test_division_by_zero_rejected() -> None:
    with pytest.raises(UnsafeExpressionError):
        safe_eval_arithmetic("1 / 0")


def test_large_exponent_rejected() -> None:
    with pytest.raises(UnsafeExpressionError):
        safe_eval_arithmetic("9 ** 9 ** 9")


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo pwned')",
        "().__class__.__bases__[0]",
        "open('/etc/passwd').read()",
        "[x for x in range(10)]",
        "1; 2",
        "a + 1",
    ],
)
def test_non_arithmetic_input_rejected(expression: str) -> None:
    with pytest.raises(UnsafeExpressionError):
        safe_eval_arithmetic(expression)
