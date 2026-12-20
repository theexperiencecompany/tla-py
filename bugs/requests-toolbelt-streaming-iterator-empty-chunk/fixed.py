from typing import Literal
from requests_toolbelt import StreamingIterator

ok = True
done = False
why = ""

def read_once(kind: Literal["plain", "empty_first"]) -> None:
    global ok, done, why
    done = True
    chunks = [b"hello"] if kind == "plain" else [b"", b"hello"]
    got = StreamingIterator(5, iter(chunks)).read(5)
    ok = got == b"hello"
    why = repr(got)

def one_read_returns_all_bytes() -> bool:
    return ok
