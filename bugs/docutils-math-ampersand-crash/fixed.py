from typing import Literal
import docutils.core

status = "ok"

def render(math: Literal["x + y", "x & y"]) -> None:
    global status
    try:
        docutils.core.publish_string(
            ".. math:: " + math + "\n",
            writer_name="html5",
            settings_overrides={"output_encoding": "unicode"},
        )
        status = "rendered"
    except Exception:
        status = "crashed"

def does_not_crash() -> bool:
    return status != "crashed"
