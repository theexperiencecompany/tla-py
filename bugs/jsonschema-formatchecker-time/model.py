from typing import Literal
from jsonschema import Draft7Validator, FormatChecker

done = False
agree = True
detail = ""

def check(value: Literal["12:30:00Z", "12:30:00"]) -> None:
    global done, agree, detail
    done = True
    default = FormatChecker().conforms(value, "time")
    draft7 = Draft7Validator.FORMAT_CHECKER.conforms(value, "time")
    agree = default == draft7
    detail = f"{value}: default={default}, draft7={draft7}"

def default_checker_agrees_with_draft7() -> bool:
    return not done or agree
