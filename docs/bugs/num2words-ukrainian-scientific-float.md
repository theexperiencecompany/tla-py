---
library: num2words
version: 0.5.14
stars: 975
downloads: 11341948
verified: 2026-12-20
fix: "+3 −1"
category: crash
engine: python
blocked: "tla-py can't translate keyword arguments to num2words (line 11)"
found_by: crash
issue: savoirfairelinux/num2words#732
---
# num2words raises `ValueError` for small or large Ukrainian floats

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [savoirfairelinux/num2words#732](https://github.com/savoirfairelinux/num2words/issues/732) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [savoirfairelinux/num2words#734](https://github.com/savoirfairelinux/num2words/pull/734) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+17</span> <span class="fix-del">−1</span>

</div>

??? note pr-diff "Diff of #734"

    ```diff
    diff --git a/num2words/lang_UK.py b/num2words/lang_UK.py
    index 188d7ced7..3977edb9a 100644
    --- a/num2words/lang_UK.py
    +++ b/num2words/lang_UK.py
    @@ -17,6 +17,8 @@
     
     from __future__ import unicode_literals
     
    +from decimal import Decimal
    +
     from .base import Num2Word_Base
     from .utils import get_digits, splitbyx
     
    @@ -923,7 +925,7 @@ def to_cardinal(self, number, **kwargs):
             else:
                 gender = False
     
    -        n = str(number).replace(',', '.')
    +        n = format(Decimal(str(number).replace(',', '.')), 'f')
             if '.' in n:
                 left, right = n.split('.')
                 leading_zero_count = len(right) - len(right.lstrip('0'))
    diff --git a/tests/test_uk.py b/tests/test_uk.py
    index 4dcd7cb1a..ce4467127 100644
    --- a/tests/test_uk.py
    +++ b/tests/test_uk.py
    @@ -3036,6 +3036,20 @@ def test_to_cardinal(self):
             for test in TEST_CASES_CARDINAL:
                 self.assertEqual(num2words(test[0], lang='uk'), test[1])
     
    +    def test_to_cardinal_scientific_floats(self):
    +        self.assertEqual(
    +            num2words(1e-5, lang='uk'),
    +            "нуль кома нуль нуль нуль нуль один"
    +        )
    +        self.assertEqual(
    +            num2words(1e-7, lang='uk'),
    +            "нуль кома нуль нуль нуль нуль нуль нуль один"
    +        )
    +        self.assertEqual(
    +            num2words(1e21, lang='uk'),
    +            "один секстильйон"
    +        )
    +
         def test_to_cardinal_feminine(self):
             for test in TEST_CASES_CARDINAL_FEMININE:
                 word = num2words(test[0], lang='uk', gender='feminine')
    ```

    [Full diff on GitHub](https://github.com/savoirfairelinux/num2words/pull/734.diff)

<!-- status:end -->

`num2words(1e-5, lang="uk")` raises `ValueError: invalid literal for int() with base 10: '1e-05'`; `num2words(1e-7, lang="uk")` and `num2words(1e21, lang="uk")` fail the same way, while `num2words(0.1, lang="uk")` returns `"нуль кома один"`.

## The bug
The README lists Ukrainian as a supported language. `Num2Word_UK.to_cardinal` builds `n = str(number).replace(',', '.')`; for `1e-5` the string `1e-05` has no dot, so it falls through to `self._int2word(int(n))`, which calls `int('1e-05')` and raises `ValueError`. Confirmed on num2words 0.5.14.

## The model
The action converts boundary float values with `lang="uk"`, catching exceptions, and the invariant requires every conversion to return non-empty words. The source is [`num2words/lang_UK.py`](https://github.com/savoirfairelinux/num2words/blob/07814cb114157f582c40a00119c2e9faba8dcee2/num2words/lang_UK.py).

```python
from typing import Literal
from num2words import num2words

value = 1.0
status = "ok"

def convert(number: Literal[1e-5, 1e-7, 1e21, 0.1, 1.5]) -> None:
    global value, status
    value = number
    try:
        text = num2words(number, lang="uk")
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
Format the input number as a fixed-point `Decimal` string before splitting it into integer and decimal parts. `num2words/lang_UK.py`
```diff
--- a/num2words/lang_UK.py
+++ b/num2words/lang_UK.py
@@ -16,6 +16,8 @@
 # MA 02110-1301 USA
 
 from __future__ import unicode_literals
+
+from decimal import Decimal
 
 from .base import Num2Word_Base
 from .utils import get_digits, splitbyx
@@ -923,7 +925,7 @@
         else:
             gender = False
 
-        n = str(number).replace(',', '.')
+        n = format(Decimal(str(number).replace(',', '.')), 'f')
         if '.' in n:
             left, right = n.split('.')
             leading_zero_count = len(right) - len(right.lstrip('0'))
```
