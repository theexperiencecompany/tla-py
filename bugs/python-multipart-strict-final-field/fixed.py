from typing import Literal
from multipart.multipart import QuerystringParser

body = b"a=1&b=2"
status = "accepted"

def parse(value: Literal[b"a=1&b", b"a=1&b&c=2", b"a=1&b=2"]) -> None:
    global body, status
    body = value
    parser = QuerystringParser(strict_parsing=True)
    try:
        parser.write(value)
        parser.finalize()
        status = "accepted"
    except Exception:
        status = "rejected"

def strict_parsing_rules_hold() -> bool:
    return status == ("accepted" if body == b"a=1&b=2" else "rejected")
