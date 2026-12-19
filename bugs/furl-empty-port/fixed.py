from typing import Literal
from furl import furl

url = "http://example.com/"
ok = True

def parse(value: Literal["http://example.com/path", "http://example.com:/path"]) -> None:
    global url, ok
    try:
        parsed = furl(value)
        url = parsed.url
        ok = parsed.host == "example.com" and parsed.port == 80
    except ValueError:
        ok = False

def parses_url() -> bool:
    return ok
