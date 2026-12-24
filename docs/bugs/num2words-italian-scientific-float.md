---
library: num2words
version: 0.5.14
stars: 975
downloads: 11341948
verified: 2026-12-20
fix: "+6 −1"
category: crash
engine: python
blocked: "tla-py can't translate keyword arguments to num2words (line 11)"
found_by: crash
issue: savoirfairelinux/num2words#731
---
# num2words raises `IndexError` for small or large Italian floats

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [savoirfairelinux/num2words#731](https://github.com/savoirfairelinux/num2words/issues/731) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [savoirfairelinux/num2words#733](https://github.com/savoirfairelinux/num2words/pull/733) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+21</span> <span class="fix-del">−2</span>

</div>

??? note pr-diff "Diff of #733"

    ```diff
    diff --git a/num2words/lang_IT.py b/num2words/lang_IT.py
    index a468a0368..dea88501a 100644
    --- a/num2words/lang_IT.py
    +++ b/num2words/lang_IT.py
    @@ -16,6 +16,8 @@
     
     from __future__ import unicode_literals
     
    +from decimal import Decimal
    +
     from .lang_EU import Num2Word_EU
     
     # Globals
    @@ -74,7 +76,10 @@ def float_to_words(self, float_number, ordinal=False):
                 prefix = self.to_ordinal(int(float_number))
             else:
                 prefix = self.to_cardinal(int(float_number))
    -        float_part = str(float_number).split('.')[1]
    +        float_part = format(
    +            Decimal(str(float_number)), 'f').partition('.')[2]
    +        if not float_part:
    +            return prefix
             postfix = " ".join(
                 # Drops the trailing zero and comma
                 [self.to_cardinal(int(c)) for c in float_part]
    @@ -110,7 +115,7 @@ def thousands_to_cardinal(self, number):
             return prefix + postfix
     
         def big_number_to_cardinal(self, number):
    -        digits = [c for c in str(number)]
    +        digits = [c for c in str(int(number))]
             length = len(digits)
             if length >= 66:
                 raise NotImplementedError("The given number is too large.")
    diff --git a/tests/test_it.py b/tests/test_it.py
    index ff19ecdb0..7b784e795 100644
    --- a/tests/test_it.py
    +++ b/tests/test_it.py
    @@ -79,6 +79,20 @@ def test_float_to_cardinal(self):
                 num2words(-0.15, lang="it"), "meno zero virgola uno cinque"
             )
     
    +    def test_float_to_cardinal_scientific_notation(self):
    +        self.assertEqual(
    +            num2words(1e-5, lang="it"),
    +            "zero virgola zero zero zero zero uno"
    +        )
    +        self.assertEqual(
    +            num2words(1e-7, lang="it"),
    +            "zero virgola zero zero zero zero zero zero uno"
    +        )
    +        self.assertEqual(
    +            num2words(1e21, lang="it"),
    +            "un triliardo"
    +        )
    +
         def test_float_to_ordinal(self):
             self.assertEqual(
                 num2words(3.1415, lang="it", ordinal=True),
    ```

    [Full diff on GitHub](https://github.com/savoirfairelinux/num2words/pull/733.diff)

<!-- status:end -->

`num2words(1e-5, lang="it")` raises `IndexError: list index out of range`; `num2words(1e-7, lang="it")` and `num2words(1e21, lang="it")` fail the same way, while `num2words(0.1, lang="it")` returns `"zero virgola uno"`.

## The bug
The README says num2words converts numbers to words and lists Italian as a supported language; floats are accepted by the API and used by other converters. `Num2Word_IT.float_to_words` does `str(float_number).split('.')[1]`. Python prints `1e-05` and `1e+21` in exponential notation with no dot, so indexing `[1]` raises `IndexError`. Confirmed on num2words 0.5.14.

## The model
The action converts boundary float values with `lang="it"`, catching exceptions, and the invariant requires every conversion to return non-empty words. The source is [`num2words/lang_IT.py`](https://github.com/savoirfairelinux/num2words/blob/07814cb114157f582c40a00119c2e9faba8dcee2/num2words/lang_IT.py).

```python
from typing import Literal
from num2words import num2words

value = 1.0
status = "ok"

def convert(number: Literal[1e-5, 1e-7, 1e21, 0.1, 1.5]) -> None:
    global value, status
    value = number
    try:
        text = num2words(number, lang="it")
        status = "ok" if text else "empty"
    except Exception:
        status = "crashed"

def converts_float() -> bool:
    return status == "ok"
```

## What tla-py found
```text
Checking model.py: 2 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant converts_float is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  value = 1.0
  status = 'ok'

State 2: <convert(1e-05)>
  value = 1e-05
  status = 'crashed'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 6 distinct states and finds no violation.

## The fix
Format the float with `Decimal` in fixed-point notation, and return only the integer part when the fixed-point string has no fractional part. `num2words/lang_IT.py`
```diff
--- a/num2words/lang_IT.py
+++ b/num2words/lang_IT.py
@@ -16,6 +16,8 @@
 
 from __future__ import unicode_literals
 
+from decimal import Decimal
+
 from .lang_EU import Num2Word_EU
 
 # Globals
@@ -74,7 +76,10 @@
             prefix = self.to_ordinal(int(float_number))
         else:
             prefix = self.to_cardinal(int(float_number))
-        float_part = str(float_number).split('.')[1]
+        float_part = format(
+            Decimal(str(float_number)), 'f').partition('.')[2]
+        if not float_part:
+            return prefix
         postfix = " ".join(
             # Drops the trailing zero and comma
             [self.to_cardinal(int(c)) for c in float_part]
```
