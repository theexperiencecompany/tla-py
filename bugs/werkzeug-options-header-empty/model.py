from typing import Literal
from werkzeug.http import dump_options_header, parse_options_header

header = "text/html"
option_present = True

def roundtrip(value: Literal["text/html", ""]) -> None:
    global header, option_present
    header = value
    primary, options = parse_options_header(dump_options_header(value, {"a": "a"}))
    option_present = primary == value and options.get("a") == "a"

def option_survives_roundtrip() -> bool:
    return option_present
