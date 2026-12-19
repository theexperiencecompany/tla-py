from typing import Literal
from requests.utils import urldefragauth

seen = "init"
ok = True

def strip(value: Literal["example.com:8080/path", "example.com:8080/path#frag"]) -> None:
    global seen, ok
    seen = value
    ok = urldefragauth(value) == "example.com:8080/path"

def preserves_schemeless_url() -> bool:
    return ok
