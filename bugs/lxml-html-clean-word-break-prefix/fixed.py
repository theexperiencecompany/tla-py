from typing import Literal
from lxml import html
from lxml_html_clean import word_break_html

ok = True
done = False
why = ""

def wrap(text: Literal["abcdefgh abcdefghij", "abcdefghij abcdefgh", "abcdefghij"]) -> None:
    global ok, done, why
    done = True
    output = word_break_html("<p>" + text + "</p>", max_width=4)
    rendered = html.fromstring(output).text_content()
    chunks = [len(part) for word in rendered.split(" ") for part in word.split("\u200b")]
    ok = max(chunks) <= 4
    why = repr(rendered)

def every_chunk_fits(): return ok
