---
category: correctness
library: requests-toolbelt
version: 1.0.0
stars: 1039
downloads: 221549290
verified: 2026-12-21
fix: "+3 −1"
engine: python
blocked: "tla-py can't check model.py with TLC: in __tlapy_requests_toolbelt_streaming_iterator_StreamingIterator____init__: tla-py can't translate the call to hasattr: hasattr is implemented in C, which tla-py models only for the calls it lists (line 74)"
found_by: roundtrip
---
# `StreamingIterator.read(2)` followed by `read()` returns `b""`, losing `b"llo"`

After a partial `read(size)` has pulled a chunk into the internal buffer, a subsequent `read()` with `size=-1` joins only the remaining iterator and ignores the buffered bytes. The buffered remainder of the upload is silently dropped.

## The bug
`StreamingIterator(5, iter([b"hello"]))` with `read(2)` returns `b"he"`; the following `read()` returns `b""` instead of `b"llo"`. Confirmed on requests-toolbelt 1.0.0. `read(-1)` also bypasses the iterator's string encoding, so a string-yielding iterator raises `TypeError` there while `read(5)` returns bytes.

## The model
The action reads a fixed number of bytes and then reads the rest; the invariant requires the concatenation of both reads to equal the five-byte stream. The source is [`requests_toolbelt/streaming_iterator.py`](https://github.com/requests/toolbelt/blob/bcd5f7be229e14089052be7e3b527ebcea0ae7b8/requests_toolbelt/streaming_iterator.py).

```python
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
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant all_bytes_are_returned is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <read_in_parts(1)>
  ok = False
  done = True
  why = "(b'h', b'')"

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
When `size == -1`, drain the internal buffer first and encode the remaining iterator chunks. `requests_toolbelt/streaming_iterator.py`
```diff
--- a/requests_toolbelt/streaming_iterator.py
+++ b/requests_toolbelt/streaming_iterator.py
@@ -113,2 +113,4 @@
         if size == -1:
-            return b''.join(self.iterator)
+            chunks = [self._buffer.read()]
+            chunks.extend(encode_with(c, self.encoding) for c in self.iterator)
+            return b''.join(chunks)
```
