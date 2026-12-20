from typing import Literal
from werkzeug.datastructures import Authorization

checked = False
same = True

def encode(scheme: Literal["basic", "Basic"]) -> None:
    global checked, same
    checked = True
    expected = Authorization("basic", {"username": "user", "password": "pass"}).to_header()
    actual = Authorization(scheme, {"username": "user", "password": "pass"}).to_header()
    same = actual == expected

def scheme_case_is_ignored() -> bool:
    return not checked or same
