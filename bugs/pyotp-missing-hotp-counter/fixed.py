from typing import Literal
from pyotp import parse_uri

uri = "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0"
status = "accepted"

def parse(value: Literal["otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0", "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP"]) -> None:
    global uri, status
    uri = value
    try:
        parse_uri(value)
        status = "accepted"
    except ValueError:
        status = "rejected"

def counter_is_required_for_hotp() -> bool:
    return status == ("accepted" if "counter=" in uri else "rejected")
