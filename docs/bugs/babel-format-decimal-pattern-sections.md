---
category: correctness
library: babel
version: 2.19.0
stars: 1474
downloads: 125509805
verified: 2026-12-20
fix: "+6 −0"
engine: python
blocked: "calling .parse on a type"
found_by: output contract
issue: python-babel/babel#1619
---
# babel.numbers.format_decimal(-1, format='#,##0;(#,##0);0') returns '(1);0', not '(1)'.

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-open">:octicons-issue-opened-16:</span> Issue [python-babel/babel#1619](https://github.com/python-babel/babel/issues/1619) <span class="gh-muted">· open</span>

<span class="gh-open">:octicons-git-pull-request-16:</span> Pull request [python-babel/babel#1620](https://github.com/python-babel/babel/pull/1620) <span class="gh-muted">· open · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+11</span> <span class="fix-del">−0</span>

</div>

??? note pr-diff "Diff of #1620"

    ```diff
    diff --git a/babel/numbers.py b/babel/numbers.py
    index f884b921d..639d7c7c0 100644
    --- a/babel/numbers.py
    +++ b/babel/numbers.py
    @@ -595,6 +595,12 @@ def format_decimal(
         locale = Locale.parse(locale or LC_NUMERIC)
         if format is None:
             format = locale.decimal_formats[format]
    +    if isinstance(format, str) and format.count(';') >= 2:
    +        positive, negative, zero = format.split(';', 2)
    +        if decimal.Decimal(str(number)) == 0:
    +            format = zero
    +        else:
    +            format = f"{positive};{negative}"
         pattern = parse_pattern(format)
         return pattern.apply(
             number,
    diff --git a/tests/test_numbers_format_decimal.py b/tests/test_numbers_format_decimal.py
    index a615d88fd..06e235127 100644
    --- a/tests/test_numbers_format_decimal.py
    +++ b/tests/test_numbers_format_decimal.py
    @@ -31,6 +31,11 @@ def test_subpatterns():
         assert numbers.format_decimal(-12345, '#,##0.##;(#)', locale='en_US') == '(12,345)'
     
     
    +def test_subpatterns_zero_section():
    +    assert numbers.format_decimal(-1, '#,##0;(#,##0);0', locale='en_US') == '(1)'
    +    assert numbers.format_decimal(0, '#,##0;(#,##0);zero', locale='en_US') == 'zero'
    +
    +
     def test_default_rounding():
         """
         Testing Round-Half-Even (Banker's rounding)
    ```

    [Full diff on GitHub](https://github.com/python-babel/babel/pull/1620.diff)

<!-- status:end -->

A three-section ICU number pattern (`positive;negative;zero`) leaves the second semicolon and the zero subpattern in negative output: `format_decimal(-1, format='#,##0;(#,##0);0', locale='en_US')` returns `'(1);0'`. The zero section is never used either: `format_decimal(0, format='#,##0;(#,##0);zero', locale='en_US')` returns `'0'` instead of `'zero'`.

## The bug
ICU/CLDR decimal patterns have up to three number sections: positive, negative, and zero. Babel's `parse_pattern()` splits at the first semicolon only, so a third section stays attached to the negative subpattern's suffix. The literal pattern text then appears in the formatted number (`'(1);0'`) for every negative value, and the zero subpattern is ignored. Confirmed on babel 2.19.0.

## The model
The action formats `-1`, `0`, and `1` with 2- and 3-section ICU number patterns; the invariant requires the output to contain no pattern separator `;`. The source is [`babel/numbers.py`](https://github.com/python-babel/babel/blob/351b14508b0bdeeeb7b0feea92d768a753e1487d/babel/numbers.py).

```python
from typing import Literal
from babel.numbers import format_decimal

formatted = ""

def render(pattern: Literal["#,##0;(#,##0)", "#,##0;(#,##0);0", "#,##0;(#,##0);zero"], value: Literal[-1, 0, 1]) -> None:
    global formatted
    formatted = format_decimal(value, format=pattern, locale="en_US")

def no_pattern_text_in_output() -> bool:
    return ";" not in formatted
```

## What tla-py found
The TLC translation stops on `.parse` in Babel's pattern code; the same model under the Python engine gives:
```text
Checking babelmodel.py: 1 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant no_pattern_text_in_output is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  formatted = ''

State 2: <render('#,##0;(#,##0);0', -1)>
  formatted = '(1);0'

5 states generated, 5 distinct states found, 3 states left on queue.
The depth of the state graph search is 2. Finished in 0.02s.
```
After the fix, the same model checks all 46 generated states (5 distinct) and finds no violation.

## The fix
Split three-section string patterns before parsing, choosing the zero section for zero and the positive/negative pair otherwise. `babel/numbers.py`
```diff
--- a/babel/numbers.py
+++ b/babel/numbers.py
@@ -595,6 +595,12 @@
     locale = Locale.parse(locale or LC_NUMERIC)
     if format is None:
         format = locale.decimal_formats[format]
+    if isinstance(format, str) and format.count(';') >= 2:
+        positive, negative, zero = format.split(';', 2)
+        if decimal.Decimal(str(number)) == 0:
+            format = zero
+        else:
+            format = f"{positive};{negative}"
     pattern = parse_pattern(format)
     return pattern.apply(
         number,
```
