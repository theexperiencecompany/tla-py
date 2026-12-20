from typing import Literal
import bitmath

expected = ""
result = ""

def best_prefix(unit: Literal["Mib", "Kib", "Mb", "kb"]) -> None:
    global expected, result
    expected = "1.0 " + unit
    result = str(getattr(bitmath, unit)(1.0).best_prefix())

def keeps_exact_scale() -> bool:
    return result == expected
