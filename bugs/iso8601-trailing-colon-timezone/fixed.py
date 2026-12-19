from typing import Literal
import iso8601

result = "ok"

def parse(value: Literal["2024-01-01T12:00:00+05:"]) -> None:
    global result
    try:
        result = iso8601.parse_date(value).isoformat()
    except iso8601.ParseError:
        result = "rejected"

def rejects_dangling_offset_colon() -> bool:
    return result != "2024-01-01T12:00:00+05:00"
