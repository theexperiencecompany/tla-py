from typing import Literal
from babel.numbers import format_decimal

formatted = ""

def render(pattern: Literal["#,##0;(#,##0)", "#,##0;(#,##0);0", "#,##0;(#,##0);zero"], value: Literal[-1, 0, 1]) -> None:
    global formatted
    formatted = format_decimal(value, format=pattern, locale="en_US")

def no_pattern_text_in_output() -> bool:
    return ";" not in formatted
