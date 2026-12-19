from typing import Literal
import email.utils

input_value = "a@example.com"
addresses = [("", "a@example.com")]

def parse(value: Literal["a@example.com,", "a@example.com"]) -> None:
    global input_value, addresses
    input_value = value
    addresses = email.utils.getaddresses([value])

def trailing_comma_address_survives() -> bool:
    return addresses == [("", "a@example.com")]
