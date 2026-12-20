from typing import Literal
from passlib.utils.binary import compile_byte_translation

ok = True
done = False
why = ""

def translate(value_kind: Literal["int", "str", "bytes"]) -> None:
    global ok, done, why
    done = True
    value = {"int": 66, "str": "B", "bytes": b"B"}[value_kind]
    try:
        table = compile_byte_translation({65: value})
        ok = bytes(b"ABC").translate(table) == b"BBC"
        why = repr(bytes(b"ABC").translate(table))
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def documented_mapping_forms_work() -> bool:
    return ok
