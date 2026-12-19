from typing import Literal
from email_validator import validate_email

address = "@example.com"
has_ascii_email = True

def check(value: Literal["@example.com", "a@example.com"]) -> None:
    global address, has_ascii_email
    result = validate_email(value, allow_empty_local=True, check_deliverability=False)
    address = value
    has_ascii_email = result.ascii_email is not None

def ascii_email_present() -> bool:
    return has_ascii_email
