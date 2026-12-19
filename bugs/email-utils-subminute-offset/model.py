from typing import Literal
from datetime import datetime, timedelta, timezone
import email.utils

result = "rejected"

def format_offset(seconds: Literal[0, 30]) -> None:
    global result
    dt = datetime(2024, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(seconds=seconds)))
    try:
        result = email.utils.format_datetime(dt)
    except ValueError:
        result = "rejected"

def rfc2822_zone_is_whole_minutes() -> bool:
    if result == "rejected":
        return True
    zone = result.rsplit(" ", 1)[-1]
    return len(zone) == 5 and zone[0] in "+-" and zone[1:].isdigit()
