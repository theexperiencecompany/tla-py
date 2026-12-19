from typing import Literal
import httpdate

text = "Sun, 06 Nov 1994 08:49:37 GMT"
accepted = True

def inspect(date: Literal["Sun, 06 Nov 1994 08:49:37 GMT", "Sun, 06 Nov 1994 08:49:37 GMT\n"]) -> None:
    global text, accepted
    text = date
    accepted = httpdate.is_valid_httpdate(date)

def accepted_iff_no_trailing_newline() -> bool:
    return accepted == (text == "Sun, 06 Nov 1994 08:49:37 GMT")
