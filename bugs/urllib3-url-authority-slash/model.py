from typing import Literal
from urllib3.util import parse_url

checked = False
roundtrips = True

def parse(value: Literal["http://user:pass@example.com/a", "//user:pass@example.com/a"]) -> None:
    global checked, roundtrips
    checked = True
    first = parse_url(value)
    second = parse_url(first.url)
    roundtrips = (
        first.scheme == second.scheme
        and first.auth == second.auth
        and first.host == second.host
        and first.port == second.port
        and first.path == second.path
        and first.query == second.query
        and first.fragment == second.fragment
    )

def url_property_roundtrips() -> bool:
    return not checked or roundtrips
