from typing import Literal
from requests_toolbelt import StreamingIterator

ok = True
done = False
why = ""

def read_in_parts(size: Literal[1, 2, 5]) -> None:
    global ok, done, why
    done = True
    stream = StreamingIterator(5, iter([b"hello"]))
    first = stream.read(size)
    rest = stream.read()
    ok = first + rest == b"hello"
    why = repr((first, rest))

def all_bytes_are_returned() -> bool:
    return ok
