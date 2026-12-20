from typing import Literal
import importlib

status = "ok"

def pad(spec: Literal[">10", "<10"]) -> None:
    global status
    Markup = importlib.import_module("markupsafe").Markup
    try:
        Markup("{0:{1}}").format(1, spec)
        status = "rendered"
    except Exception:
        status = "crashed"

def renders() -> bool:
    return status != "crashed"
