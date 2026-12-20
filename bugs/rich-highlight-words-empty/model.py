from typing import Literal
from rich.text import Text

kind = ""
count = 0
spans = 0

def highlight(choice: Literal["empty", "empty_string", "normal"]) -> None:
    global kind, count, spans
    kind = choice
    text = Text("hello")
    if choice == "empty":
        words = []
    elif choice == "empty_string":
        words = [""]
    else:
        words = ["hello"]
    count = text.highlight_words(words, style="red")
    spans = len(text.spans)

def nothing_highlighted() -> bool:
    return kind == "normal" or (count == 0 and spans == 0)
