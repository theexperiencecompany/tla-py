from typing import Literal
from boltons.strutils import singularize

word = ""
result = ""
expected = ""

def singular(choice: Literal["movies", "cookies", "ties"]) -> None:
    global word, result, expected
    word = choice
    expected = {"movies": "movie", "cookies": "cookie", "ties": "tie"}[choice]
    result = singularize(choice)

def keeps_final_e() -> bool:
    return not word or result == expected
