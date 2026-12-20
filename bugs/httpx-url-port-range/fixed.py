from typing import Literal
from httpx import InvalidURL, URL

port = "80"
rejected = False

def parse(value: Literal["80", "65535", "65536", "99999", "-1"]) -> None:
    global port, rejected
    port = value
    try:
        URL("http://example.com:" + value)
        rejected = False
    except InvalidURL:
        rejected = True

def rejects_out_of_range_port() -> bool:
    return rejected or port in ("80", "65535")
