from typing import Literal
from werkzeug.datastructures import LanguageAccept

checked = False
best = ""

def match(order: Literal["eng-first", "en-US-first"]) -> None:
    global checked, best
    checked = True
    if order == "eng-first":
        options = ["eng", "en-US"]
    else:
        options = ["en-US", "eng"]
    best = LanguageAccept([("en", 1.0)]).best_match(options)

def selects_supported_language() -> bool:
    return not checked or best == "en-US"
