from typing import Literal
import html5lib

status = "ok"
first = ""
second = ""

def round_trip(text: Literal["foo", "\n\nfoo"]) -> None:
    global status, first, second
    fragment = html5lib.parseFragment("<pre>" + text + "</pre>", treebuilder="etree")
    first = fragment[0].text or ""
    out = html5lib.serialize(fragment, tree="etree", omit_optional_tags=False)
    again = html5lib.parseFragment(out, treebuilder="etree")
    second = again[0].text or ""
    status = "ok" if first == second else "bad"

def keeps_text() -> bool:
    return status == "ok"
