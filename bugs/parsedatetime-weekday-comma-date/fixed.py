from typing import Literal
import datetime
import parsedatetime

start = datetime.datetime(2020, 6, 15, 8, 0, 0)
day = 15
month = 6
input_kind = ""

def parse_date(kind: Literal["weekday-abbr", "weekday-full", "weekday-long-month", "weekday-no-comma"]) -> None:
    global day, month, input_kind
    input_kind = kind
    if kind == "weekday-abbr":
        text = "Mon, 15 Jun 2020"
    elif kind == "weekday-full":
        text = "Monday, 15 Jun 2020"
    elif kind == "weekday-long-month":
        text = "Mon, 15 June 2020"
    else:
        text = "Mon 15 Jun 2020"
    cal = parsedatetime.Calendar()
    result, _ = cal.parseDT(text, sourceTime=start)
    day = result.day
    month = result.month

def keeps_the_day() -> bool:
    return day == 15 and month == 6
