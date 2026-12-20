from typing import Literal
import datetime
import parsedatetime

start = datetime.datetime(2020, 6, 15, 8, 0, 0)
hour = 8
expected_hour = 8

def parse_hours(word: Literal["eleven", "twelve", "thirteen"]) -> None:
    global hour, expected_hour
    if word == "eleven":
        expected_hour = 19
    elif word == "twelve":
        expected_hour = 20
    else:
        expected_hour = 21
    cal = parsedatetime.Calendar()
    result, _ = cal.parseDT(word + " hours", sourceTime=start)
    hour = result.hour

def adds_the_hours() -> bool:
    return hour == expected_hour
