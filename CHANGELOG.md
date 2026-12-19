# Changelog

## [0.3.1](https://github.com/theexperiencecompany/tla-py/compare/v0.3.0...v0.3.1) (2026-12-19)


### Documentation

* finding bugs, the method for scanning a codebase alone or with agents, and its skill ([#18](https://github.com/theexperiencecompany/tla-py/issues/18)) ([1307445](https://github.com/theexperiencecompany/tla-py/commit/130744562d79037d879862c8e1abcffe2d9934ac))

## [0.3.0](https://github.com/theexperiencecompany/tla-py/compare/v0.2.0...v0.3.0) (2026-12-19)


### Features

* always, eventually, leads_to, fairness and constraints in both engines ([#10](https://github.com/theexperiencecompany/tla-py/issues/10)) ([da1a269](https://github.com/theexperiencecompany/tla-py/commit/da1a2696f305e8cdc3772a1b837aaa88cc3ee056))
* cap a function's argument lists at 10,000 and name its widest parameter when refused ([6eccf02](https://github.com/theexperiencecompany/tla-py/commit/6eccf0276fcb59ede2fd986f8445279f044f8d57))
* check Pydantic/dataclass parameters, decorated functions, objects and keyword calls ([#7](https://github.com/theexperiencecompany/tla-py/issues/7)) ([acd65de](https://github.com/theexperiencecompany/tla-py/commit/acd65decba863e25dbc1dfba69d5fe1992269857))
* datetime and timedelta: construction, arithmetic, comparison, isoformat, strftime, attributes; refuse the current time ([2d86024](https://github.com/theexperiencecompany/tla-py/commit/2d86024a3897a7110f6cd868f90663336f7f6ca9))
* dict.fromkeys ([3d8fa3e](https://github.com/theexperiencecompany/tla-py/commit/3d8fa3e05e9362d8910f12c9bc9f4775221a0054))
* every built-in exception class, and except clauses that name a library's exception class ([d0a037e](https://github.com/theexperiencecompany/tla-py/commit/d0a037e0f1fe990ea2d5b3606395f6628cde7bf9))
* exact ** on ints and floats; fix float modulo message and wide right shifts ([ae9c3ae](https://github.com/theexperiencecompany/tla-py/commit/ae9c3ae4aaa21a7adcbd34e686ed1d9691d1fd88))
* exact dyadic floats, true division, float formatting; tabs and newlines in strings; splitlines ([f635a5b](https://github.com/theexperiencecompany/tla-py/commit/f635a5b6e06c7c5eec12f4a5a2c22b2d18c69ce8))
* exact floats, datetime and timedelta ([10b0672](https://github.com/theexperiencecompany/tla-py/commit/10b067268a9ed11645776efb3cd260dd027d9842))
* format templates held in unwritten module variables; a metric's .labels(...) as a statement ([811ce25](https://github.com/theexperiencecompany/tla-py/commit/811ce254568237e51b0a40163ea6c61722294782))
* raise X from None, from a class, or from the exception being handled ([e6fe063](https://github.com/theexperiencecompany/tla-py/commit/e6fe06330a7099c343763773c508f0a6a2f3df6f))
* re.sub with a replacement the code computes ([b547769](https://github.com/theexperiencecompany/tla-py/commit/b54776989657d9cd741a6ea91e8d1535ea369019))
* regular expressions matched as CPython does, raise from, and smaller gaps ([9785b47](https://github.com/theexperiencecompany/tla-py/commit/9785b47a045484c4c7c9f4265c0f664484c2d307))
* regular expressions: search, match, fullmatch, sub, findall, finditer, split and escape, matched in sre's order over CPython's own character classes ([5605905](https://github.com/theexperiencecompany/tla-py/commit/5605905669f530ecc4ea53bee7a86673534d82ca))
* str.format on a module-level template ([1a49a40](https://github.com/theexperiencecompany/tla-py/commit/1a49a401ce48d3f37bd553d56579b242eb983ee3))
* string ordering, indexing, search and iteration in the runtime; PyLib for built-in calls ([17d00f7](https://github.com/theexperiencecompany/tla-py/commit/17d00f70533733537b097f00f1c188e9c9b3fa9d))
* TLA-ts parity: TLA+ specs, TLC options, --frame, several files, TLAPM proofs, Python API ([#11](https://github.com/theexperiencecompany/tla-py/issues/11)) ([7df734e](https://github.com/theexperiencecompany/tla-py/commit/7df734ecdc71c9cde81057a62ba956ab79c60e54))
* translate built-in and library calls exactly (str, formatting, sorting, logging, metrics, json) and fix two silent passes ([a8f4106](https://github.com/theexperiencecompany/tla-py/commit/a8f41065728cccf95377aba6788957a19334c1b8))
* translate functions a model imports from other modules from their own source; stop where a call reaches one that can't be ([054b4f1](https://github.com/theexperiencecompany/tla-py/commit/054b4f1e77a9ae17d42724a2febc093e90e4c3b3))
* translate Prometheus metric calls with the client's checks; metrics and loggers are no state ([8492f37](https://github.com/theexperiencecompany/tla-py/commit/8492f37c91da5a75aca152ee9f939cdd0919b370))
* translate str methods, formatting, sorting with keys, iterators, json.dumps and logging calls ([f516028](https://github.com/theexperiencecompany/tla-py/commit/f516028a0cb2b7762235b4a92b132dd01bd4b9f1))
* translate the library functions a model imports from their own source ([998070c](https://github.com/theexperiencecompany/tla-py/commit/998070ca15295ac9379bcd6347a025546e1dd393))
* type(x).__name__ ([96e6a38](https://github.com/theexperiencecompany/tla-py/commit/96e6a38e871312edb3f1658c885538b0c84880dd))
* typing.cast is its value ([aa100f9](https://github.com/theexperiencecompany/tla-py/commit/aa100f90c82b1a3f66c247f8fe0d1fe46310e7dc))
* walrus bindings, starred unpacking, bitwise operators, sorting a set ([9a06f26](https://github.com/theexperiencecompany/tla-py/commit/9a06f260268dc831a03085941247143b11098e91))


### Bug Fixes

* --explain counts a function only if it runs end to end; a call to an untranslated library method is its reason ([0d1ffc2](https://github.com/theexperiencecompany/tla-py/commit/0d1ffc2a6803da8670ecf74e2a94b1b9c0a08aa6))
* a module-level compiled pattern is a constant, not state ([adcc15c](https://github.com/theexperiencecompany/tla-py/commit/adcc15c3c5ab53fe2cb5fb9e6a89ddb796694278))
* asyncio's own functions are scheduling, never grafted ([51d7f59](https://github.com/theexperiencecompany/tla-py/commit/51d7f59419e545847b7b54adf208c3ebee1e7c36))
* declared no-effect methods on objects the model tracks as state; re-read the declaration when pyproject changes ([3456e25](https://github.com/theexperiencecompany/tla-py/commit/3456e255635e6982d45ef87b04c4ef7b826cc5f7))
* describe functions in main's order, so TLC meets strings in the same order and state counts at a violation match ([3aa6ad5](https://github.com/theexperiencecompany/tla-py/commit/3aa6ad5c12cc20145ad24c28f8cbed2776814299))
* refuse awaits that need an asyncio task (wait_for with a timeout) instead of passing silently; check actions defined under module-level if, try and with blocks ([28b6132](https://github.com/theexperiencecompany/tla-py/commit/28b613201fb7a4702df29088bce70fee5bd116f3))
* refuse environment declarations inside an action; read the logical clock under every name a module bound time, monotonic and perf_counter to ([a1c3844](https://github.com/theexperiencecompany/tla-py/commit/a1c384474c5920aea6e3c981fc13b4077bb5a303))
* report a set of objects reached after a step as a limit of the check, not a crash ([6dce85c](https://github.com/theexperiencecompany/tla-py/commit/6dce85c7ec59eb65976a5433ed48f3fe00f57d30))
* restore and key a fakeredis server's Lua script cache between replays ([117f70e](https://github.com/theexperiencecompany/tla-py/commit/117f70e719cf973e438e98ff0d7377239a9d393a))
* restore typing.cast, which the merge of semantics dropped ([9264295](https://github.com/theexperiencecompany/tla-py/commit/9264295bfb2548e492abb92e7165d72c54bc39e2))
* review findings: kwargs never repeat a parameter, pass-through wrappers must call what they wrap, caches stay bypassed, validators can't change the next combination, and in-place changes refused where a copy would show ([8b7e8d0](https://github.com/theexperiencecompany/tla-py/commit/8b7e8d0f96a825646056e2f01c96cf0819d30361))
* say that objects in async functions aren't translated yet, instead of a hoisting message ([ce76d78](https://github.com/theexperiencecompany/tla-py/commit/ce76d7800c6a2715149971e07dec5c3867d97593))
* timestamps and total_seconds of large values; conformance probes import datetime ([307a283](https://github.com/theexperiencecompany/tla-py/commit/307a28390e679436e4888094109bd781249be642))
* TLC traces carry floats, datetimes and timedeltas back; a compiled pattern's methods before other module objects ([0e26b64](https://github.com/theexperiencecompany/tla-py/commit/0e26b64a490962d525daed3f023c91169990575a))


### Performance Improvements

* check large models 13-23x faster in TLC, with the same verdicts, state counts and traces ([09cb706](https://github.com/theexperiencecompany/tla-py/commit/09cb706b1eacb1a919e6cdd147b4f15f5dfe8f20))
* compare and copy only the state fields an action's TLA+ can write; skip the unchanged-state check for properties that write none ([f23b75f](https://github.com/theexperiencecompany/tla-py/commit/f23b75fa75e1ff3abb8e96f2130fb879c3674aa4))
* race parallel TLC workers only on idle cores ([fa38e30](https://github.com/theexperiencecompany/tla-py/commit/fa38e30d8ad0993caf923e2b771d1d81df0da315))


### Documentation

* checklist of parity with TLA-ts in the README ([38fbda7](https://github.com/theexperiencecompany/tla-py/commit/38fbda7e9a87d9b94cc7587d897c217d4ce960d2))
* llms.txt, the whole tool on one page for AI agents ([#12](https://github.com/theexperiencecompany/tla-py/issues/12)) ([c862dfc](https://github.com/theexperiencecompany/tla-py/commit/c862dfcb193b1b3827ff4ddc33902b0776f58325))

## [0.2.0](https://github.com/theexperiencecompany/tla-py/compare/v0.1.0...v0.2.0) (2026-12-18)


### Features

* check real async code against stand-ins, with I/O faults, logical time and replay ([1c0f388](https://github.com/theexperiencecompany/tla-py/commit/1c0f38863963c8e6f7a0495babb4ac485afce3d2))
* check real async code against stand-ins, with I/O faults, logical time and replay ([8e7f778](https://github.com/theexperiencecompany/tla-py/commit/8e7f778695f8d730a01359b8236a8d7064ce43c0))
* publish a ready-to-run container image (Python, Java, TLC) and attach builds to each GitHub release ([87d1f9b](https://github.com/theexperiencecompany/tla-py/commit/87d1f9b082051ce58745051fe5f7c5df1fa5108a))
* publish to PyPI with release-please; download the pinned TLC on first use ([c17556e](https://github.com/theexperiencecompany/tla-py/commit/c17556e2c77dc18d02ac2037eccaf73910e556b5))
* tla-py, an explicit-state model checker for Python modules ([53bee18](https://github.com/theexperiencecompany/tla-py/commit/53bee182e361d82e43589697e3d7ca6217b58b68))


### Bug Fixes

* build the tla_py package under the tla-python distribution name ([f54c4d4](https://github.com/theexperiencecompany/tla-py/commit/f54c4d4a8666bf3dbb87f4be5818b80fd9ca8908))
* finish closing a discarded task whose finally block awaits, so the GC never runs it against live state ([23a5c7d](https://github.com/theexperiencecompany/tla-py/commit/23a5c7d0d535e89e7da3db3b1ce360b48c042e1d))
* run stand-ins on a virtual-time loop so a polling stand-in costs no real time, and never swallow tla-py's own stand-in errors ([14caaa9](https://github.com/theexperiencecompany/tla-py/commit/14caaa9246ea67790e3198b02967e4250216e688))
* ship the tla_py package in the tla-python wheel ([303225b](https://github.com/theexperiencecompany/tla-py/commit/303225bf6e6235d3e877f16274a110d7345ee666))
* support fakeredis 2.34 through 2.41 by reading only what every release has ([9805f11](https://github.com/theexperiencecompany/tla-py/commit/9805f11bb19214c7f0f723962c21f6cb7c723d25))


### Documentation

* a six-page documentation site built with Zensical, published to GitHub Pages ([dbd9108](https://github.com/theexperiencecompany/tla-py/commit/dbd91088ab75fd64cda31053d9b196d71cf33ad1))
* license tla-py under MIT ([72c35ac](https://github.com/theexperiencecompany/tla-py/commit/72c35ac23c70a496abf14552e2e5ad536e5380b0))
* rewrite the pages in plain language, examples first ([b957ee1](https://github.com/theexperiencecompany/tla-py/commit/b957ee181ae31d7f5498e693d5e3b023733ecc22))
