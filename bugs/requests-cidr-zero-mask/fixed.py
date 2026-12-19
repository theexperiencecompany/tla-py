from typing import Literal
from requests.utils import is_valid_cidr

seen = "192.168.1.0/24"
valid = True

def check(cidr: Literal["0.0.0.0/0", "192.168.1.0/24"]) -> None:
    global seen, valid
    seen = cidr
    valid = is_valid_cidr(cidr)

def accepts_valid_cidr() -> bool:
    return valid
