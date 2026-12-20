from typing import Literal
from werkzeug.datastructures import Authorization

checked = False
header = ""

def encode(password: Literal["absent", "empty"]) -> None:
    global checked, header
    checked = True
    if password == "absent":
        header = Authorization("basic", {"username": "user"}).to_header()
    else:
        header = Authorization("basic", {"username": "user", "password": ""}).to_header()

def missing_password_is_empty() -> bool:
    return not checked or header == "Basic dXNlcjo="
