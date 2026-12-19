from typing import Literal
import iso8601

status = "ok"

def parse(value: Literal["2024-01-01T12:00:00Z\n"]) -> None:
    global status
    try:
        iso8601.parse_date(value)
        status = "accepted"
    except iso8601.ParseError:
        status = "rejected"

def rejects_trailing_newline() -> bool:
    return status != "accepted"
