---
category: correctness
library: boltons
version: 26.2.0
stars: 6961
downloads: 29975966
verified: 2026-12-21
fix: +2 −0
engine: tlc
blocked: none
found_by: documented plural inverse
---
# `boltons.singularize("movies")` returns `"movy"`, not `"movie"`

`boltons.strutils.singularize("movies")` returns `"movy"`, `singularize("cookies")` returns `"cooky"`, and `singularize("ties")` returns `"ty"`. These plurals come from singulars ending in `-ie`, but the `-ies` rule assumes every `-ies` word comes from `-y`.

## The bug
`singularize` is documented as "Semi-intelligently converts an English plural *word* to its singular form, preserving case pattern." Its `-ies` branch replaces the ending with `y` whenever the preceding letter is not a vowel, so `movies` becomes `movy` instead of `movie`. Confirmed on boltons 26.2.0.

## The model
The action singularizes `movies`, `cookies`, and `ties`; the invariant requires `movie`, `cookie`, and `tie`.

```python
from typing import Literal
from boltons.strutils import singularize

word = ""
result = ""
expected = ""

def singular(choice: Literal["movies", "cookies", "ties"]) -> None:
    global word, result, expected
    word = choice
    expected = {"movies": "movie", "cookies": "cookie", "ties": "tie"}[choice]
    result = singularize(choice)

def keeps_final_e() -> bool:
    return not word or result == expected
```

## What tla-py found
```text
Checking model.py: 3 state variables, 1 actions, 1 invariants and checks, 1 initial states.
Error: Invariant keeps_final_e is violated.
Error: The behavior up to this point is:
State 1: <Initial predicate>
  word = ''
  result = ''
  expected = ''

State 2: <singular('movies')>
  word = 'movies'
  result = 'movy'
  expected = 'movie'

2 states generated, 2 distinct states found, 0 states left on queue.
The depth of the state graph search is 2. Finished in 1.62s.
```
After the fix, the same model checks all 4 distinct states and finds no violation.

## The fix
Add the common `-ie` plurals to the irregular singular-to-plural table so `_IRR_P2S` maps them back correctly. `boltons/strutils.py`
```diff
--- a/boltons/strutils.py
+++ b/boltons/strutils.py
@@ -283,6 +283,8 @@
             'appendix': 'appendices', 'axis': 'axes', 'bacillus': 'bacilli',
             'bacterium': 'bacteria', 'basis': 'bases', 'beau': 'beaux',
             'bison': 'bison', 'bureau': 'bureaus', 'cactus': 'cacti',
+            'cookie': 'cookies', 'lie': 'lies', 'movie': 'movies',
+            'pie': 'pies', 'tie': 'ties',
             'calf': 'calves', 'child': 'children', 'corps': 'corps',
             'corpus': 'corpora', 'crisis': 'crises', 'criterion': 'criteria',
             'curriculum': 'curricula', 'datum': 'data', 'deer': 'deer',
```
