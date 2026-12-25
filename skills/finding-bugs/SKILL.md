---
name: finding-bugs
description: >
  Scan a Python codebase for bugs with tla-py: list every function, apply the generic properties
  (no crash, round trip, idempotent, output contract, agreement, ordering, every case handled,
  state machine, permission, escaping, time, money, purity) over exhaustive adversarial inputs,
  and report only violations that meet the eight-point bar. Use for "find bugs in X", "scan this
  repo", "formally verify these functions", or when splitting a scan across several agents.
---

# Finding bugs with tla-py

Follow `docs/finding-bugs.md` in the tla-py repo
(https://tla-py.com/finding-bugs/) exactly. The short version:

0. If the project has pytest tests, run `tla-py FILE.py --tests tests/test_file.py` for each file first
   (`--tests-once` if they reach a paid API or a shared database). It lists crashes and races with
   nothing written. Take each as a candidate for step 5, not as a bug.
1. `grep -rnE "^(async )?def [a-z]" <folder>` lists the functions. Check every one, in file
   order; don't pick the ones you suspect.
2. One model per function, from the template: the real function, called with
   `list[Literal[...]]` inputs that tla-py expands to every sequence up to 3 long. Add one
   invariant per property that applies (P1-P13).
3. `tla-py model.py`, or `tla-py --engine python model.py` when TLC can't translate the
   function. `--explain` says why it can't.
4. Every 10 functions, make an invariant `return False` and confirm tla-py fails it.
5. A violation counts as a bug only when all eight hold:
   - tla-py shows it;
   - a direct call reproduces it;
   - a written promise says otherwise: open it and copy the exact words and the link;
   - a real caller can send the input;
   - nobody has reported it;
   - a small fix makes the same model pass, and the library's test suite too;
   - at least 20 nearby inputs or orderings give the same result before and after the fix, or you can explain why not;
   - you wrote the maintainer's best case that it is intended, and the evidence answers it.
6. Write each bug as: the bug, the model, what tla-py found, the fix.

Never change the code under check, except to test a fix in your own checkout. Never report
anything you didn't run.

## Splitting a scan across agents

Give each folder to one agent, using the prompt in the "Scanning with several agents" section of
the docs page. Each agent gets its own checkout. Run the checks on a machine with spare cores.
Merge the findings files at the end.
