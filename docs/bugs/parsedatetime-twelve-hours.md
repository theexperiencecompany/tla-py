---
category: correctness
library: parsedatetime
version: 2.6
stars: 711
downloads: 25299717
verified: 2026-12-20
fix: "+1 −0"
engine: python
blocked: "in __tlapy_parsedatetime_Calendar____init__: Constants defines __getattr__, which tla-py doesn't translate"
found_by: vocabulary
issue: bear/parsedatetime#308
---
# `Calendar.parseDT('twelve hours')` returns `08:00`, not `20:00`

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-merged">:octicons-issue-closed-16:</span> Issue [bear/parsedatetime#308](https://github.com/bear/parsedatetime/issues/308) <span class="gh-muted">· closed</span>

<span class="gh-merged">:octicons-git-merge-16:</span> Pull request [bear/parsedatetime#310](https://github.com/bear/parsedatetime/pull/310) <span class="gh-muted">· merged · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+9</span> <span class="fix-del">−0</span>

</div>

??? note pr-diff "Diff of #310"

    ```diff
    diff --git a/parsedatetime/pdt_locales/base.py b/parsedatetime/pdt_locales/base.py
    index 45e058f..c178ffd 100644
    --- a/parsedatetime/pdt_locales/base.py
    +++ b/parsedatetime/pdt_locales/base.py
    @@ -72,6 +72,7 @@
         'nine': 9,
         'ten': 10,
         'eleven': 11,
    +    'twelve': 12,
         'thirteen': 13,
         'fourteen': 14,
         'fifteen': 15,
    diff --git a/tests/TestSimpleOffsetsHours.py b/tests/TestSimpleOffsetsHours.py
    index 1175812..0c77c9d 100644
    --- a/tests/TestSimpleOffsetsHours.py
    +++ b/tests/TestSimpleOffsetsHours.py
    @@ -102,6 +102,14 @@ def testHoursFromNow(self):
                 self.cal.parse('an hamburger', start),
                 (start, pdtContext()))
     
    +    def testTwelveHours(self):
    +        s = datetime.datetime(2020, 6, 15, 8, 0, 0)
    +        start = s.timetuple()
    +        target = (s + datetime.timedelta(hours=12)).timetuple()
    +        self.assertExpectedResult(
    +            self.cal.parse('twelve hours', start),
    +            (target, pdtContext(pdtContext.ACU_HOUR)))
    +
         def testHoursBeforeNow(self):
             s = datetime.datetime.now()
             t = s + datetime.timedelta(hours=-5)
    ```

    [Full diff on GitHub](https://github.com/bear/parsedatetime/pull/310.diff)

<!-- status:end -->

With a source time of `2020-06-15 08:00`, `parseDT('eleven hours')` returns 19:00 and `parseDT('thirteen hours')` returns 21:00, but `parseDT('twelve hours')` returns 08:00 unchanged with flag 0. The English number-word table lists `eleven` and `thirteen` but omits `twelve`.

## The bug
Parsedatetime's English number dictionary (`parsedatetime/pdt_locales/base.py`) contains `zero` through `twenty`, but the entry for `twelve` is missing. Its number regex is built from that dictionary, so phrases containing `twelve` never match: `parseDT('twelve hours')` returns the source time unchanged while `eleven hours` and `thirteen hours` add 11 and 13 hours. Confirmed on parsedatetime 2.6.

## The model
The action parses `eleven hours`, `twelve hours`, and `thirteen hours` from the same source time of 08:00 and stores the resulting hour; the invariant requires the hour to advance by 11, 12, and 13 hours. The source is [`parsedatetime/pdt_locales/base.py`](https://github.com/bear/parsedatetime/blob/c55337589ee582813182b74f2d3ae80e2fcd9738/parsedatetime/pdt_locales/base.py).

```python
from typing import Literal
import datetime
import parsedatetime

start = datetime.datetime(2020, 6, 15, 8, 0, 0)
hour = 8
expected_hour = 8

def parse_hours(word: Literal["eleven", "twelve", "thirteen"]) -> None:
    global hour, expected_hour
    if word == "eleven":
        expected_hour = 19
    elif word == "twelve":
        expected_hour = 20
    else:
        expected_hour = 21
    cal = parsedatetime.Calendar()
    result, _ = cal.parseDT(word + " hours", sourceTime=start)
    hour = result.hour

def adds_the_hours() -> bool:
    return hour == expected_hour
```

## What tla-py found
The TLC translation stops in `Calendar.__init__`; the same model under the Python engine gives:
```text
Checking pdmodel.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant adds_the_hours is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  hour = 8
  expected_hour = 8

State 2: <parse_hours('twelve')>
  hour = 8
  expected_hour = 20

3 states generated, 3 distinct states found, 1 states left on queue.
The depth of the state graph search is 2. Finished in 0.00s.
```
After the fix, the same model checks all 13 generated states (4 distinct) and finds no violation.

## The fix
Add the missing `twelve` entry to the English number table. `parsedatetime/pdt_locales/base.py`
```diff
--- a/parsedatetime/pdt_locales/base.py
+++ b/parsedatetime/pdt_locales/base.py
@@ -71,6 +71,7 @@
     'nine': 9,
     'ten': 10,
     'eleven': 11,
+    'twelve': 12,
     'thirteen': 13,
     'fourteen': 14,
     'fifteen': 15,
```
