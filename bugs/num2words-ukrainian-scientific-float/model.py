from typing import Literal
from num2words import num2words

value = 1.0
status = "ok"

def convert(number: Literal[1e-5, 1e-7, 1e21, 0.1, 1.5]) -> None:
    global value, status
    value = number
    try:
        text = num2words(number, lang="uk")
        status = "ok" if text else "empty"
    except Exception:
        status = "crashed"

def converts_float() -> bool:
    return status == "ok"
