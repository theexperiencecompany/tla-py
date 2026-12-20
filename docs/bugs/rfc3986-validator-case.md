---
category: correctness
library: rfc3986
version: 2.0.0
stars: 190
downloads: 22184151
verified: 2026-12-20
fix: "+5 −0"
engine: python
blocked: "in rfc3986.api.uri_reference: tla-py can't translate the call to rfc3986.uri.URIReference.from_string (line 36)"
found_by: case-insensitive component contract
issue: python-hyper/rfc3986#175
---
# rfc3986 Validator rejects allowed schemes and hosts when the URI writes them in uppercase.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python-hyper/rfc3986#175](https://github.com/python-hyper/rfc3986/issues/175) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [python-hyper/rfc3986#176](https://github.com/python-hyper/rfc3986/pull/176) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+23</span> <span class="fix-del">−0</span>

</div>

??? note pr-diff "Diff of #176"

    ```diff
    diff --git a/src/rfc3986/validators.py b/src/rfc3986/validators.py
    index d68f16b..83b8ffd 100644
    --- a/src/rfc3986/validators.py
    +++ b/src/rfc3986/validators.py
    @@ -254,6 +254,11 @@ def ensure_one_of(
     ) -> None:
         """Assert that the uri's attribute is one of the allowed values."""
         value = getattr(uri, attribute)
    +    if value is not None:
    +        if attribute == "scheme":
    +            value = normalizers.normalize_scheme(value)
    +        elif attribute == "host":
    +            value = normalizers.normalize_host(value)
         if value is not None and allowed_values and value not in allowed_values:
             raise exceptions.UnpermittedComponentError(
                 attribute,
    diff --git a/tests/test_validators.py b/tests/test_validators.py
    index 2bab3a1..18e5122 100644
    --- a/tests/test_validators.py
    +++ b/tests/test_validators.py
    @@ -203,6 +203,24 @@ def test_allowed_hosts_and_schemes(uri, failed_component):
         assert exc.component_name == failed_component
     
     
    +@pytest.mark.parametrize(
    +    "uri",
    +    [
    +        rfc3986.uri_reference("https://example.com/"),
    +        rfc3986.uri_reference("HTTPS://example.com/"),
    +        rfc3986.uri_reference("https://EXAMPLE.COM/"),
    +    ],
    +)
    +def test_allowed_hosts_and_schemes_are_case_insensitive(uri):
    +    """Verify allowed schemes and hosts match regardless of case."""
    +    validator = (
    +        validators.Validator()
    +        .allow_schemes("https")
    +        .allow_hosts("example.com")
    +    )
    +    validator.validate(uri)
    +
    +
     @pytest.mark.parametrize(
         "uri",
         [
    ```

    [Full diff on GitHub](https://github.com/python-hyper/rfc3986/pull/176.diff)

<!-- status:end -->

`Validator().allow_schemes("https").allow_hosts("example.com").validate(uri_reference("HTTPS://EXAMPLE.COM/"))` raises `UnpermittedComponentError`. The same validator accepts the lowercase URI, and `URIReference.normalize()` lowercases both components, so the case difference should not change acceptance.

## The bug
`allow_schemes` and `allow_hosts` normalize their allowed values to lowercase, but `ensure_one_of` compares the URI's raw `scheme` and `host` attributes against those sets. Since the parser preserves the case written in the URI, uppercase components are rejected as unpermitted. Confirmed on rfc3986 2.0.0.

## The model
The action validates lowercase, uppercase-scheme, and uppercase-host variants of the same URI against a lowercase allow-list; the invariant requires all three to be accepted. The source is [`src/rfc3986/validators.py`](https://github.com/python-hyper/rfc3986/blob/3bd3832b72eb981d080514a8192046e3177263be/src/rfc3986/validators.py).

```python
from typing import Literal
from rfc3986 import uri_reference
from rfc3986.exceptions import UnpermittedComponentError
from rfc3986.validators import Validator

checked = False
accepted = True

def validate(variant: Literal["lower", "upper_scheme", "upper_host"]) -> None:
    global checked, accepted
    checked = True
    if variant == "upper_scheme":
        text = "HTTPS://example.com/"
    elif variant == "upper_host":
        text = "https://EXAMPLE.COM/"
    else:
        text = "https://example.com/"
    try:
        Validator().allow_schemes("https").allow_hosts("example.com").validate(uri_reference(text))
        accepted = True
    except UnpermittedComponentError:
        accepted = False

def allowed_values_are_case_insensitive() -> bool:
    return not checked or accepted
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant allowed_values_are_case_insensitive is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  checked = False
  accepted = True

State 2: <validate('upper_scheme')>
  checked = True
  accepted = False

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 2 distinct states and finds no violation.

## The fix
Normalize the URI's scheme and host before comparing them with the normalized allow-lists. `src/rfc3986/validators.py`
```diff
--- a/src/rfc3986/validators.py
+++ b/src/rfc3986/validators.py
@@ -243,6 +243,11 @@
 def ensure_one_of(allowed_values, uri, attribute):
     """Assert that the uri's attribute is one of the allowed values."""
     value = getattr(uri, attribute)
+    if value is not None:
+        if attribute == "scheme":
+            value = normalizers.normalize_scheme(value)
+        elif attribute == "host":
+            value = normalizers.normalize_host(value)
     if value is not None and allowed_values and value not in allowed_values:
         raise exceptions.UnpermittedComponentError(
             attribute,
```
