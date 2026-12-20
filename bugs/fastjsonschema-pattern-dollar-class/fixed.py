from typing import Literal
import fastjsonschema

ok = True
done = False
why = ""

def validate(pattern: Literal["^[a-z$]+$", "^[a-z]+$"]) -> None:
    global ok, done, why
    done = True
    sample = "$" if pattern == "^[a-z$]+$" else "a"
    try:
        validator = fastjsonschema.compile({"type": "string", "pattern": pattern})
        validator(sample)
        ok = True
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def compiles_and_validates() -> bool:
    return ok
