from typing import Literal
from furl import furl

host = "example.com"

def parse(value: Literal["http://example.com/", "http://exa mple.com/", "http://exa\\mple.com/"]) -> None:
    global host
    try:
        host = furl(value).host
    except ValueError:
        host = "rejected"

def host_characters_valid() -> bool:
    return host == "rejected" or (bool(host) and " " not in host and "\\" not in host)
