from typing import Literal
from boltons.strutils import slugify

text = ""
result = b""

def slug(choice: Literal["a—b", "Hello\u00a0World", "café"]) -> None:
    global text, result
    text = choice
    result = slugify(choice, ascii=True)

def ascii_slug_only_safe_chars() -> bool:
    return not text or all(chr(byte).isalnum() or chr(byte) == "_" for byte in result)
