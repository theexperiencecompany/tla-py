from typing import Literal
import locale
import httpdate

locale.setlocale(locale.LC_TIME, "fr_FR.UTF-8")
formatted = "Sun, 06 Nov 1994 08:49:37 GMT"
seen = False

def format_time(stamp: Literal[784111777]) -> None:
    global formatted, seen
    seen = True
    formatted = httpdate.unixtime_to_httpdate(stamp)

def valid_httpdate() -> bool:
    return httpdate.is_valid_httpdate(formatted) and formatted.isascii()
