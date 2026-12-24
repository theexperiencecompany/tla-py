---
category: correctness
library: parsedatetime
version: 2.6
stars: 711
downloads: 25299717
verified: 2026-12-20
fix: "+1 −1"
engine: python
blocked: "in __tlapy_parsedatetime_Calendar____init__: Constants defines __getattr__, which tla-py doesn't translate"
found_by: boundary
issue: bear/parsedatetime#309
---
# `Calendar.parseDT('Mon, 15 Jun 2020')` returns `2020-06-01`, not `2020-06-15`

<!-- status:start -->
<div class="bug-status-block" markdown>

<span class="gh-merged">:octicons-issue-closed-16:</span> Issue [bear/parsedatetime#309](https://github.com/bear/parsedatetime/issues/309) <span class="gh-muted">· closed</span>

<span class="gh-merged">:octicons-git-merge-16:</span> Pull request [bear/parsedatetime#311](https://github.com/bear/parsedatetime/pull/311) <span class="gh-muted">· merged · by</span> [@aryanranderiya](https://github.com/aryanranderiya) <span class="gh-muted">·</span> <span class="fix-add">+7</span> <span class="fix-del">−1</span>

</div>

??? note pr-diff "Diff of #311"

    ```diff
    diff --git a/parsedatetime/__init__.py b/parsedatetime/__init__.py
    index 504a376..6e226d0 100644
    --- a/parsedatetime/__init__.py
    +++ b/parsedatetime/__init__.py
    @@ -2605,7 +2605,7 @@ def _buildOffsets(offsetDict, localeData, indexStart):
                                             {months}|{shortmonths}
                                         )\b
                                         |
    -                                    (?:^|\s+)
    +                                    (?:^|\s+|,\s*)
                                         (?P<day>[1-9]|[012]\d|3[01])
                                         (?P<suffix>{daysuffix}|)\b
                                         (?!\s*(?:{timecomponents}))
    diff --git a/tests/TestSimpleDateTimes.py b/tests/TestSimpleDateTimes.py
    index 8f67c0e..39ee0d4 100644
    --- a/tests/TestSimpleDateTimes.py
    +++ b/tests/TestSimpleDateTimes.py
    @@ -274,6 +274,12 @@ def testDates(self):
                 self.cal.parse('Aug  2013', start),
                 (target, pdtContext(pdtContext.ACU_YEAR | pdtContext.ACU_MONTH)))
     
    +    def testWeekdayCommaDate(self):
    +        source = datetime.datetime(2020, 6, 15, 8, 0, 0)
    +        for text in ('Mon, 15 Jun 2020', 'Monday, 15 Jun 2020', 'Mon, 15 June 2020'):
    +            result, _ = self.cal.parseDT(text, sourceTime=source)
    +            self.assertEqual(result.date(), datetime.date(2020, 6, 15), text)
    +
         def testLeapDays(self):
             start = datetime.datetime(
                 self.yr, self.mth, self.dy, self.hr, self.mn, self.sec).timetuple()
    ```

    [Full diff on GitHub](https://github.com/bear/parsedatetime/pull/311.diff)

<!-- status:end -->

`parseDT('Mon, 15 Jun 2020', sourceTime=...)` returns June 1, 2020, dropping the day number 15. The same input without the comma after the weekday (`'Mon 15 Jun 2020'`) returns June 15, and the month-first form (`'Mon, Jun 15 2020'`) also returns June 15.

## The bug
The weekday-plus-comma form of a date, `Mon, 15 Jun 2020`, parses as month June with day defaulting to 1. In `RE_DATE3`, the day alternative requires the string to start or have whitespace before the digits; after the weekday regex has consumed `Mon`, the remaining chunk begins with `, 15 Jun 2020`, so the `, 15` prefix is consumed by the optional-year alternative instead of as a day. The day is then absent and `parseDateText` sets it to 1. Confirmed on parsedatetime 2.6.

## The model
The action parses four weekday-prefixed spellings of June 15, 2020 and stores the month and day; the invariant requires all four to keep day 15 in month 6. The source is [`parsedatetime/__init__.py`](https://github.com/bear/parsedatetime/blob/c55337589ee582813182b74f2d3ae80e2fcd9738/parsedatetime/__init__.py).

```python
from typing import Literal
import datetime
import parsedatetime

start = datetime.datetime(2020, 6, 15, 8, 0, 0)
day = 15
month = 6
input_kind = ""

def parse_date(kind: Literal["weekday-abbr", "weekday-full", "weekday-long-month", "weekday-no-comma"]) -> None:
    global day, month, input_kind
    input_kind = kind
    if kind == "weekday-abbr":
        text = "Mon, 15 Jun 2020"
    elif kind == "weekday-full":
        text = "Monday, 15 Jun 2020"
    elif kind == "weekday-long-month":
        text = "Mon, 15 June 2020"
    else:
        text = "Mon 15 Jun 2020"
    cal = parsedatetime.Calendar()
    result, _ = cal.parseDT(text, sourceTime=start)
    day = result.day
    month = result.month

def keeps_the_day() -> bool:
    return day == 15 and month == 6
```

## What tla-py found
The TLC translation stops in `Calendar.__init__`; the same model under the Python engine gives:
```text
Checking pd2model.py: 4 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant keeps_the_day is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  day = 15
  month = 6
  input_kind = ''

State 2: <parse_date('weekday-abbr')>
  day = 1
  month = 6
  input_kind = 'weekday-abbr'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 0.01s.
```
After the fix, the same model checks all 21 generated states (5 distinct) and finds no violation.

## The fix
Let the day alternative in `RE_DATE3` begin after a comma and optional whitespace as well as after start/whitespace. `parsedatetime/__init__.py`
```diff
--- a/parsedatetime/__init__.py
+++ b/parsedatetime/__init__.py
@@ -2503,7 +2503,7 @@
                                     {months}|{shortmonths}
                                     )\b
                                     |
-                                    (?:^|\s+)
+                                    (?:^|\s+|,\s*)
                                     (?P<day>[1-9]|[012]\d|3[01])
                                     (?P<suffix>{daysuffix}|)\b
                                     (?!\s*(?:{timecomponents}))
```
