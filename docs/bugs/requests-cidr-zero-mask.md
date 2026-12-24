---
library: requests
version: 2.34.2
stars: 54895
downloads: 1494662656
verified: 2026-12-20
fix: "+1 −1"
category: correctness
logo: python
featured: true
engine: python
blocked: "tla-py can't translate the call to is_valid_cidr (line 10)"
issue: psf/requests#7665
---
# `requests.utils.is_valid_cidr` rejects the valid `/0` network mask

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [psf/requests#7665](https://github.com/psf/requests/issues/7665) <span class="gh-muted">· open</span>

<span class="gh-muted">:octicons-git-pull-request-16: No pull request fixes this yet</span>

</div>

<!-- status:end -->

`requests.utils.is_valid_cidr("0.0.0.0/0")` returns False. `/0` is a valid IPv4 CIDR prefix, and the library's own `address_in_network` handles it; the helper checks no_proxy CIDR entries.

## The bug
`is_valid_cidr` rejects `mask < 1`, excluding zero even though IPv4 prefix lengths run from 0 through 32. Confirmed on requests 2.34.2.

## The model
The action checks the default route CIDR and a /24 CIDR; the invariant requires both to be accepted. The source is [`src/requests/utils.py`](https://github.com/psf/requests/blob/76dfda3dbbe33933fa68700320ad889a3b97aa6a/src/requests/utils.py).

```python
from typing import Literal
from requests.utils import is_valid_cidr

seen = "192.168.1.0/24"
valid = True

def check(cidr: Literal["0.0.0.0/0", "192.168.1.0/24"]) -> None:
    global seen, valid
    seen = cidr
    valid = is_valid_cidr(cidr)

def accepts_valid_cidr() -> bool:
    return valid
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant accepts_valid_cidr is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  seen = '192.168.1.0/24'
  valid = True

State 2: <check('0.0.0.0/0')>
  seen = '0.0.0.0/0'
  valid = False

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Change the lower bound from 1 to 0. `src/requests/utils.py`
```diff
--- a/src/requests/utils.py
+++ b/src/requests/utils.py
@@ -772,7 +772,7 @@
         except ValueError:
             return False
 
-        if mask < 1 or mask > 32:
+        if mask < 0 or mask > 32:
             return False
 
         try:
```
