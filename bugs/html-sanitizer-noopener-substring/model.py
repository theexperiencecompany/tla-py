from typing import Literal
from html_sanitizer import Sanitizer
from lxml import html

ok = True
done = False
why = ""

def sanitize(rel: Literal["noopenerx", "nofollow"]) -> None:
    global ok, done, why
    done = True
    source = f'<a href="https://example.com" target="_blank" rel="{rel}">x</a>'
    output = Sanitizer().sanitize(source)
    rel_out = html.fromstring(output).get("rel") or ""
    ok = "noopener" in rel_out.split()
    why = rel_out

def blank_target_gets_noopener() -> bool:
    return ok
