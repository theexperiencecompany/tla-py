from typing import Literal
import httpdate

text = "Sun, 06 Nov 1994 08:49:37 GMT"
accepted = True

def inspect(date: Literal["Sun, 06 Nov ١٩٩٤ 08:49:37 GMT"]) -> None:
    global text, accepted
    text = date
    accepted = httpdate.is_valid_httpdate(date)

def digits_must_be_ascii() -> bool:
    return accepted == text.isascii()
