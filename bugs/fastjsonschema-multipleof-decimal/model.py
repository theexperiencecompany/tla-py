from decimal import Decimal
from typing import Literal
import fastjsonschema

ok = True
done = False
why = ""

def validate(kind: Literal["decimal_fraction", "float_fraction", "decimal_integer"]) -> None:
    global ok, done, why
    done = True
    if kind == "decimal_fraction":
        schema, value = {"type": "number", "multipleOf": 0.1}, Decimal("0.3")
    elif kind == "float_fraction":
        schema, value = {"type": "number", "multipleOf": 0.1}, 0.3
    else:
        schema, value = {"type": "number", "multipleOf": 3}, Decimal("3")
    try:
        fastjsonschema.validate(schema, value)
        ok = True
    except fastjsonschema.JsonSchemaException:
        ok = False
    except Exception as exc:
        ok = False
        why = f"{type(exc).__name__}: {exc}"

def valid_decimal_is_accepted() -> bool:
    return ok
