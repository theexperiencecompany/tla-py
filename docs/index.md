# tla-py

<p class="tp-lede">Find the bugs your Python tests miss. tla-py checks every input, every order of calls and every moment two things run at once, using <a href="https://lamport.azurewebsites.net/tla/tla.html">TLA+</a>.</p>

[GitHub](https://github.com/theexperiencecompany/tla-py){ .md-button }

## Install

```shell
pip install tla-python     # needs Java 11 or later; without Java: 'tla-python[manyan]'
tla-py your_file.py
```

Or run it without installing:

```shell
uvx --from tla-python tla-py your_file.py
```

Or paste this prompt into your coding agent:

<div class="tp-prompt" markdown>

```text
Read https://tla-py.com/llms.txt, then use tla-py to formally verify the Python code in this project. Show me each violation with the steps that cause it, and ask before you change any code.
```

</div>

## How it works

1. **Write a rule.** A plain Python function that returns `True` when things are right.
2. **Run tla-py.** It turns your Python into TLA+ and has TLC, the official TLA+ checker, try every input and every order of calls. You never need to read TLA+.
3. **Get the steps.** If anything can make your rule return `False`, you get the shortest sequence of calls that does it.

## No rule yet? Start from your tests

```shell
tla-py bank.py --tests tests/test_bank.py
```

tla-py runs your tests once to see what they pass, and goes on from there. There is nothing to write, and your code needs no type hints.

- **Crashes:** it changes those inputs a little at a time and makes the calls in other orders.
- **Races:** it makes two of your async calls at once, and stops one part way, as a timeout would.

What it finds is listed as "worth a look", with a command to see it again. Only a rule you wrote can fail the check. Read more about [crashes](models.md#inputs-from-your-tests) and [races](async-and-real-code.md#races-found-from-your-tests-with-no-rule-written).

## What you can check

- **Plain functions:** round trips, parsers, formatters, edge cases.
- **Async code:** two requests at once, retries, races.
- **Real apps:** your code with Redis or a database, with failures and timeouts injected.
- **Rules about time:** "every job eventually finishes".

## Example

Two people buy the last ticket at the same time. `never_oversold` is the rule:

```python title="tickets.py"
import asyncio

tickets = 1
sold = 0


async def buy() -> None:
    global tickets, sold
    if tickets > 0:
        await asyncio.sleep(0)  # say, waiting for the payment
        tickets -= 1
        sold += 1


def never_oversold() -> bool:
    return sold <= 1
```

```text
$ tla-py tickets.py
…
Error: Invariant never_oversold is violated.
…
State 2: <buy() [task 1]>
  tickets = 1
  sold = 0

State 3: <buy() [task 2]>
  tickets = 1
  sold = 0

State 4: <buy() resumes [task 1]>
  tickets = 0
  sold = 1

State 5: <buy() resumes [task 2]>
  tickets = -1
  sold = 2
```

Both buyers see one ticket left before either pays, so it is sold twice. A test that calls `buy()` twice in a row passes. ("Invariant" is TLA+'s word for a rule that must hold in every state.)

<!-- bugs:start -->
## Bugs found <span class="tp-count">76</span> { #bugs-found }

tla-py found these bugs in Python libraries.

<div class="tp-cards"><a class="tp-card" href="bugs/email-utils-trailing-comma/"><span class="tp-card-head"><svg class="tp-logo" aria-hidden="true" fill="currentColor" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M11.858 0c-.978.005-1.913.088-2.736.234C6.7.662 6.26 1.558 6.26 3.21v2.182h5.725v.727H4.111c-1.664 0-3.121 1-3.577 2.903-.526 2.181-.549 3.542 0 5.82.407 1.694 1.379 2.902 3.043 2.902h1.969v-2.616c0-1.89 1.635-3.557 3.576-3.557h5.72c1.591 0 2.862-1.31 2.862-2.91v-5.45c0-1.553-1.309-2.718-2.863-2.977A18 18 0 0 0 11.858 0M8.762 1.755c.591 0 1.074.491 1.074 1.095 0 .601-.483 1.087-1.074 1.087A1.08 1.08 0 0 1 7.688 2.85c0-.604.48-1.095 1.074-1.095m9.656 4.364v2.543c0 1.971-1.671 3.63-3.577 3.63H9.122c-1.566 0-2.862 1.34-2.862 2.91v5.452c0 1.551 1.349 2.464 2.862 2.91 1.813.532 3.55.628 5.72 0 1.44-.418 2.862-1.258 2.862-2.91V18.47h-5.719v-.727h8.582c1.664 0 2.284-1.16 2.862-2.903.598-1.793.573-3.518 0-5.819-.41-1.656-1.196-2.903-2.862-2.903zm-3.216 13.807a1.08 1.08 0 0 1 1.074 1.088c0 .604-.48 1.094-1.074 1.094-.592 0-1.075-.49-1.075-1.094 0-.601.483-1.088 1.075-1.088"/></svg><span>cpython</span><span class="tp-fix"><span class="fix-add">+3</span><span class="fix-del">−1</span></span></span><span class="tp-card-title"><code>email.utils.getaddresses</code> drops an address when a <code>strict</code> header has a trailing comma</span><span class="tp-card-text" title="getaddresses([&quot;a@example.com,&quot;]) returns [(&quot;&quot;, &quot;&quot;)] in default strict mode, while the same input with strict=False returns [(&quot;&quot;, &quot;a@example.com&quot;)]. RFC 5322&#x27;s obs-addr-list permits a trailing comma after an address."><code>getaddresses(["a@example.com,"])</code> returns <code>[("", "")]</code> in default strict mode, while the same input with <code>strict=False</code> returns <code>[("", "a@example.com")]</code>. RFC 5322's <code>obs-addr-list</code> permits a trailing comma after an address.</span></a><a class="tp-card" href="bugs/requests-cidr-zero-mask/"><span class="tp-card-head"><svg class="tp-logo" aria-hidden="true" fill="currentColor" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M11.858 0c-.978.005-1.913.088-2.736.234C6.7.662 6.26 1.558 6.26 3.21v2.182h5.725v.727H4.111c-1.664 0-3.121 1-3.577 2.903-.526 2.181-.549 3.542 0 5.82.407 1.694 1.379 2.902 3.043 2.902h1.969v-2.616c0-1.89 1.635-3.557 3.576-3.557h5.72c1.591 0 2.862-1.31 2.862-2.91v-5.45c0-1.553-1.309-2.718-2.863-2.977A18 18 0 0 0 11.858 0M8.762 1.755c.591 0 1.074.491 1.074 1.095 0 .601-.483 1.087-1.074 1.087A1.08 1.08 0 0 1 7.688 2.85c0-.604.48-1.095 1.074-1.095m9.656 4.364v2.543c0 1.971-1.671 3.63-3.577 3.63H9.122c-1.566 0-2.862 1.34-2.862 2.91v5.452c0 1.551 1.349 2.464 2.862 2.91 1.813.532 3.55.628 5.72 0 1.44-.418 2.862-1.258 2.862-2.91V18.47h-5.719v-.727h8.582c1.664 0 2.284-1.16 2.862-2.903.598-1.793.573-3.518 0-5.819-.41-1.656-1.196-2.903-2.862-2.903zm-3.216 13.807a1.08 1.08 0 0 1 1.074 1.088c0 .604-.48 1.094-1.074 1.094-.592 0-1.075-.49-1.075-1.094 0-.601.483-1.088 1.075-1.088"/></svg><span>requests</span><span class="tp-fix"><span class="fix-add">+1</span><span class="fix-del">−1</span></span></span><span class="tp-card-title"><code>requests.utils.is_valid_cidr</code> rejects the valid <code>/0</code> network mask</span><span class="tp-card-text" title="requests.utils.is_valid_cidr(&quot;0.0.0.0/0&quot;) returns False. /0 is a valid IPv4 CIDR prefix, and the library&#x27;s own address_in_network handles it; the helper checks no_proxy CIDR entries."><code>requests.utils.is_valid_cidr("0.0.0.0/0")</code> returns False. <code>/0</code> is a valid IPv4 CIDR prefix, and the library's own <code>address_in_network</code> handles it; the helper checks no_proxy CIDR entries.</span></a><a class="tp-card" href="bugs/pyotp-invalid-counter/"><span class="tp-card-head"><svg class="tp-logo" aria-hidden="true" fill="currentColor" role="img" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="M23.922 13.58v3.912L20.55 18.72l-.078.055.052.037 3.45-1.256.026-.036v-3.997l-.053-.036-.025.092z M23.621 5.618l-3.04 1.107v3.912l3.339-1.215V5.509zM23.92 13.457V9.544l-3.336 1.215v3.913zM20.47 14.71V10.8L17.17 12v3.913zM17.034 19.996v-3.912l-3.313 1.206v3.912zM17.17 16.057v3.868l3.314-1.206V14.85l-3.314 1.206zm2.093 1.882c-.367.134-.663-.074-.663-.463s.296-.814.663-.947c.365-.133.662.075.662.464s-.297.814-.662.946z M13.225 9.315l.365-.132-3.285-1.197-3.323 1.21.102.037 3.184 1.16zM20.507 10.664V6.751L17.17 7.965v3.913zM17.058 11.918V8.005l-3.302 1.202v3.912zM13.643 9.246l-3.336 1.215v3.913l3.336-1.215zM6.907 13.165l3.322 1.209v-3.913L6.907 9.252z M10.34 7.873l3.281 1.193V5.198l-3.28-1.193zM20.507 2.715L17.19 3.922v3.913l3.317-1.207zM16.95 3.903L13.724 2.73l-3.269 1.19 3.225 1.174zM15.365 4.606l-1.624.592v3.868l3.317-1.207V3.991l-1.693.615zm-.391 2.778c-.367.134-.662-.074-.662-.464s.295-.813.662-.946c.366-.133.663.074.663.464s-.297.813-.663.946z M10.229 18.41v-3.914l-3.322-1.209V17.2zM13.678 17.182v-3.913l-3.371 1.227v3.913z M13.756 17.154l3.3-1.2V12.04l-3.3 1.2zM13.678 21.217l-3.371 1.227v-3.912h-.078v3.912l-3.322-1.209v-3.913l-.053-.058-.025-.06-3.336-1.21v-3.948l.034.013 3.287 1.196.015-.078-3.261-1.187 3.26-1.187v-.109L3.876 9.62l-.307-.112 3.26-1.188v.877l.079-.055V6.769l3.257 1.185.058-.061L7.084 6.75l-.102-.037 3.24-1.179v-.083L6.854 6.677v.018l-.025.018v1.523L3.44 9.47v.02l-.025.017v4.007l-3.39 1.233v.019L0 14.784v3.995l.025.037 3.4 1.237.008-.006.007.01 3.4 1.238.008-.006.006.01 3.4 1.237.014-.009.012.01 3.45-1.256.026-.037-.078-.027zM3.493 9.563l3.257 1.185-3.257 1.187V9.562zM3.4 19.96L.078 18.752v-3.913l2.361.86.96.349v3.913zm.015-3.99L.335 14.85l-.182-.066 3.262-1.187v2.374zm3.399 5.231l-3.321-1.209v-3.912l3.321 1.209v3.912zM23.791 5.434l-3.21-1.17v2.338zM20.387 2.643l-3.24-1.18-3.27 1.19 3.247 1.182z"/></svg><span>pyotp</span><span class="tp-fix"><span class="fix-add">+2</span><span class="fix-del">−0</span></span></span><span class="tp-card-title"><code>pyotp.parse_uri</code> accepts negative and oversized HOTP counters</span><span class="tp-card-text" title="parse_uri accepts counter=-1 and counter=18446744073709551616 (2^64). HOTP counters are 8-byte unsigned integers per RFC 4226, and pyotp itself raises ValueError when asked to generate with a negative counter."><code>parse_uri</code> accepts <code>counter=-1</code> and <code>counter=18446744073709551616</code> (2^64). HOTP counters are 8-byte unsigned integers per RFC 4226, and pyotp itself raises <code>ValueError</code> when asked to generate with a negative counter.</span></a></div>

[View 73 more bugs](bugs/index.md){ .tp-more }
<!-- bugs:end -->

## CLI

Pass a Python file, a TLA+ spec, or a TLA+ module with proofs:

```shell
# check a Python file
tla-py counter.py

# check a TLA+ spec with the Counter.cfg next to it
tla-py Counter.tla

# prove a TLA+ module's theorems with TLAPM
tla-py tlapm Module.tla
```

TLC's own options work too. The [CLI reference](cli.md) lists every option and exit code.

## Docs

| Page | Covers |
| --- | --- |
| [Quickstart](quickstart.md) | Your first model, its failure and the fix |
| [Writing models](models.md) | How tla-py reads a Python file: state, actions and rules |
| [Properties](properties.md) | Rules about the future: "every job eventually finishes" |
| [Async and real code](async-and-real-code.md) | Overlapping requests, I/O faults, real libraries |
| [Finding bugs](finding-bugs.md) | Scanning a codebase, by hand or with agents |
| [Bugs found](bugs/index.md) | Every bug tla-py found, with its model and fix |
| [How it works](how-it-works.md) | Python to TLA+ to TLC, and how tla-py double-checks the answer |
| [CLI reference](cli.md) | Every option and exit code |
| [Python API](api.md) | `compile`, `check`, `prove` and friends |

## About

tla-py is built by [The Experience Company](https://github.com/theexperiencecompany), the team behind GAIA, as the Python counterpart of [TLA-ts](https://github.com/aidenybai/tla-ts).

It translates your Python into a TLA+ spec and checks it with [TLC](https://lamport.azurewebsites.net/tla/tools.html). Then it runs the same search on your real Python and compares the two answers. If they disagree, tla-py reports a bug in itself instead of giving you an answer. The numbers below measure how often the two agree.

<div class="tp-stats">
  <div class="tp-stat"><span class="tp-stat-value">11,569</span><span class="tp-stat-label">of 11,732 expressions agree between CPython and TLC, 0 disagree</span></div>
  <div class="tp-stat"><span class="tp-stat-value">3,478</span><span class="tp-stat-label">of 3,500 fuzzed programs agree between Python and TLC, 0 disagree</span></div>
  <div class="tp-stat"><span class="tp-stat-value">443</span><span class="tp-stat-label">tests in the suite</span></div>
</div>

<figure class="tp-chart" role="img" aria-label="TLC time on large models before and after the speedup">
  <figcaption class="tp-chart-title">TLC time on tla-py's translation, before and after <a href="https://github.com/theexperiencecompany/tla-py/pull/8">#8</a></figcaption>
  <div class="tp-bars">
    <span class="tp-bar-label">link_code<small>70,252 states</small></span><span class="tp-bar-value">487.1 s → 20.9 s<b>23.3×</b></span><span class="tp-bar"><span style="width: 4.29%"></span></span>
    <span class="tp-bar-label">effect_claims<small>18,199 states</small></span><span class="tp-bar-value">85.9 s → 6.6 s<b>13.0×</b></span><span class="tp-bar"><span style="width: 7.66%"></span></span>
    <span class="tp-bar-label">subagent_dispatch<small>715 states</small></span><span class="tp-bar-value">2.6 s → 0.6 s<b>4.2×</b></span><span class="tp-bar"><span style="width: 23.92%"></span></span>
    <span class="tp-axis"><span>0%</span><span>100% of the time before</span></span>
  </div>
  <p class="tp-chart-note">Wall-clock time from <code>benchmarks/bench.py</code> on an M4 Mac mini (after: median of 3 runs; before: 1 run); verdicts, state counts and traces unchanged.</p>
</figure>

<figure class="tp-chart" role="img" aria-label="Conformance: 11,569 agree, 160 gaps by design, 3 refused, 0 disagree, of 11,732 cases">
  <figcaption class="tp-chart-title">Conformance: each case is a Python expression run by CPython and by TLC</figcaption>
  <div class="tp-stack">
    <span class="tp-seg tp-seg-agree" style="width: 98.61%"></span>
    <span class="tp-seg tp-seg-gap" style="width: 1.36%"></span>
    <span class="tp-seg tp-seg-refused" style="width: 0.03%"></span>
  </div>
  <div class="tp-legend">
    <span><i class="tp-seg-agree"></i><b>11,569</b> agree</span>
    <span><i class="tp-seg-gap"></i><b>160</b> gaps by design</span>
    <span><i class="tp-seg-refused"></i><b>3</b> refused</span>
    <span><b>0</b> disagree</span>
  </div>
  <p class="tp-chart-note">Values, exception classes and messages must match. Measured in <a href="https://github.com/theexperiencecompany/tla-py/pull/16">#16</a>.</p>
</figure>

<p class="tp-muted">Fuzz: 500 seeds in each of 7 lanes on <a href="https://github.com/theexperiencecompany/tla-py/pull/26">#26</a>; 22 env-lane seeds stopped at the state bound. Tests: <code>pytest --collect-only</code> on main.</p>
