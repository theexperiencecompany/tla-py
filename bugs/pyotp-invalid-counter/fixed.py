from typing import Literal
from pyotp import parse_uri

status = "ok"

def parse(value: Literal["otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=-1", "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=18446744073709551616", "otpauth://hotp/Example:alice?secret=JBSWY3DPEHPK3PXP&counter=0"]) -> None:
    global status
    valid_counter = value.endswith("counter=0")
    try:
        parse_uri(value)
        status = "correct" if valid_counter else "wrong"
    except ValueError:
        status = "correct" if not valid_counter else "wrong"

def rejects_out_of_range_counter() -> bool:
    return status != "wrong"
