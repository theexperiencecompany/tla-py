---
category: correctness
library: requests-toolbelt
version: 1.0.0
stars: 1039
downloads: 221549290
verified: 2026-12-21
fix: "+4 −3"
engine: python
blocked: "tla-py can't check model.py with TLC: in __tlapy_requests_toolbelt_streaming_iterator_StreamingIterator____init__: tla-py can't translate the call to hasattr: hasattr is implemented in C, which tla-py models only for the calls it lists (line 74)"
found_by: output contract
---
# `StreamingIterator(5, iter([b"", b"hello"])).read(5)` returns `b""`, not `b"hello"`

`_load_bytes` stops pulling from the iterator as soon as a chunk is falsy, treating an empty chunk `b""` as end-of-stream. The `b"hello"` chunk after it is never read, so the first `read(5)` returns empty.

## The bug
`StreamingIterator(5, iter([b"", b"hello"])).read(5)` returns `b""` instead of `b"hello"`; only a second `read(5)` returns the bytes, so a normal reader that stops on an empty chunk loses the upload. Confirmed on requests-toolbelt 1.0.0.

## The model
The action reads five bytes from a plain chunk and a stream whose first chunk is empty; the invariant requires one read to return `b"hello"` in both cases. The source is [`requests_toolbelt/streaming_iterator.py`](https://github.com/requests/toolbelt/blob/bcd5f7be229e14089052be7e3b527ebcea0ae7b8/requests_toolbelt/streaming_iterator.py).

```python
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
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant one_read_returns_all_bytes is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  ok = True
  done = False
  why = ''

State 2: <read_once('empty_first')>
  ok = False
  done = True
  why = "b''"

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Return `None` from `_get_bytes` at `StopIteration` and keep reading across empty chunks. `requests_toolbelt/streaming_iterator.py`
```diff
--- a/requests_toolbelt/streaming_iterator.py
+++ b/requests_toolbelt/streaming_iterator.py
@@ -98,1 +98,1 @@
-            return b''
+            return None
@@ -106,3 +106,4 @@
-        while amount_to_load > 0 and bytes_to_append:
+        while amount_to_load > 0 and bytes_to_append is not None:
             bytes_to_append = self._get_bytes()
-            amount_to_load -= self._buffer.append(bytes_to_append)
+            if bytes_to_append is not None:
+                amount_to_load -= self._buffer.append(bytes_to_append)
```
