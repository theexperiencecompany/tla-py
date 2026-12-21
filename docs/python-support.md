# Python support

What tla-py's TLA+ translation covers. Anything it can't translate stops the run with the line and the reason; `--engine python` checks such code by running it directly.

## Values each type gets

| Type | Values |
| --- | --- |
| `bool` | `False`, `True` |
| `int` | -3 to 3 |
| `str` | `""`, `"a"`, `"b"` |
| `Literal[...]` | each literal |
| `list[T]`, `tuple[T, ...]` | every sequence of `T` up to 3 long |
| `set[T]`, `dict[K, V]` | every subset or mapping with up to 3 keys |
| `float`, `bytes`, `UUID`, `datetime`, `date`, `PurePath` | a few values each (`src/tla_py/domains.py`) |
| `tuple[A, B]`, `Enum`, `X \| None`, a bound or constrained `TypeVar` | every combination |
| dataclass, Pydantic v2 model, attrs class, `TypedDict`, `NamedTuple` | every combination of field values the class itself accepts |
| `*args: T`, `**kwargs: T` | every tuple of `T` up to 3 long; every dict of `T` under the keys `a`, `b` |

A record is built through its own class, so a Pydantic validator that rejects a combination removes it. A field with a default may also be left out; a `NotRequired` TypedDict key may be absent. Constraints on a field (`Field(ge=1, le=10)`, `Annotated[int, Ge(0)]`, `min_length`, `max_length`, `pattern`, `multiple_of`) narrow its values and add the values at each edge of a numeric range: `Field(ge=0, le=10)` gives 0, 1, 2, 3, 9 and 10. A field or parameter whose type can't be listed but has a default takes only its default, and tla-py says so. A record whose combinations pass 10,000 is refused with its widest field named, and so is a function whose argument lists pass 10,000, with its widest parameter named; a record that contains itself is refused.

A pass means no rule broke within these values. Put boundary values into the types as literals.

## Decorated functions

tla-py calls a decorated function through what the decorator exposes, never by its name:

| The decorator leaves | tla-py calls | Translated to TLA+ |
| --- | --- | --- |
| the function itself, or a `functools.wraps` wrapper whose body is only `return f(*args, **kwargs)` | the decorated function | yes |
| a cache (`functools.cache`, `lru_cache`, anything with `cache_clear` and `__wrapped__`) | the function it caches: the cache is state tla-py doesn't track, so a stale cached result is not modelled | yes |
| a wrapper with code of its own (`__wrapped__` and more) | the wrapper, since its code is real behaviour | no: check it with `--engine python` |
| an object holding the function (`.func`, `.coroutine`, `.fn`, `.function`, `.callback`, such as an agent framework's tool) | the function it holds; the object's own way of calling it (`.invoke`) is not checked | yes |

`--explain` and a run print which of these applies to each function. A class, a constant or an imported function in `__all__` is listed under `not_functions` instead of as a function tla-py can't check.

## Objects

Classes, dataclasses, Pydantic models and Enum members work in both engines. An object is state: two names holding one object see each other's changes, as in Python. In TLA+ objects live in a heap that values refer to by id; after every step the heap is renumbered in the order a fixed walk of the state reaches its objects, and objects nothing reaches are dropped, so the state count matches the Python engine's, which numbers objects by the same walk.

- Attribute reads and writes, `+=` on attributes, `x.items.append(...)` and `x.table[k] = v` through attributes, class attributes, methods (dispatched on the receiver's class at run time, inheritance included), `@property` getters, `@staticmethod`, `isinstance`, `is` between objects, and `==` by identity or, for dataclasses and Pydantic models, by field.
- Constructing a class in the module runs its `__init__`, or the one `@dataclass` writes (defaults and `default_factory=list/dict/set/tuple` included). Setting a field of a frozen dataclass raises `FrozenInstanceError`. A Pydantic model is passed in as a parameter or held as state; constructing one in the code under check isn't translated, since its validation isn't modelled.
- A call that changes state (a function that writes module state, a method that sets attributes, a constructor) may sit inside an expression: tla-py moves it into a statement of its own after the operands Python evaluates first, so evaluation order is unchanged. On the right of `and`/`or` or in one arm of an if-expression it becomes the `if` statement Python runs, so it runs only when Python would. Inside a comprehension or a while test it is refused.
- Keyword arguments in any order, defaults, keyword-only parameters, `*args` and `**kwargs` in a def, in both engines. A call may end its positional arguments with `*x`: x's items fill the parameters left, then `*args`, and the wrong number of them raises `TypeError`, as the call runs.

Lists, dicts and sets are shared the way Python shares them: two names, two objects or a caller and the function it calls can hold one list, and a change through one (`append`, `x[k] = v`, `+=`) is seen through every other. A copy (`list(x)`, `x[:]`, `.copy()`, `dict(x)`) is a new list holding the same items. `iter(x)` makes an iterator that `next()` and `for` loops advance, a `for` loop over a list sees items appended or removed while it runs, and a method such as `parts.append` can be kept in a variable or passed to a function and called later. `[[]] * n` repeats one inner list n times, as in Python. `super().method(...)` with no arguments runs the next class's method in the receiver's MRO, as Python does, and `super().__init__()` reaching `object` does nothing.

- A class's own `__eq__`, `__ne__`, `__len__`, `__bool__`, `__contains__`, `__getitem__`, `__repr__` and `__str__` run for `==`, `!=`, `len()`, `bool()`, `in`, `x[k]`, `str()`, `repr()` and f-strings, in Python's order (the left operand's `__eq__`, then the right's, then identity). Any other operation that would run a special method (an object's truth in an `if`, hashing it, comparing it inside a list, iterating it) stops the check with a gap. `__slots__` classes, `type(x)` as a value, and a library's own exception classes work too.

A set of objects, a class with its own `__getattr__`, `__setattr__` or `__delattr__`, a subclass of a built-in value type other than a namedtuple or a `dict` subclass (whose own methods, past `__missing__`, are refused), and objects in a model with async actions (run those with `--engine python`), are not translated yet.

## Library code

A function or class the model imports from the standard library or site-packages is translated from its own source, with the same rules as the model's code, and so are the functions and classes it calls in turn. So a model can call `posixpath.normpath`, `textwrap.dedent` or a parser class from a package and TLC checks that code too.

- A function written in C is translated from the pure-Python version its module falls back to when the C one can't be imported (`posixpath.normpath`). C code with no such version is translated only for the calls tla-py models (the `str` methods, `math`, `json.dumps` and the rest); any other stops the check where a call reaches it.
- A `str` holds any ASCII character, control characters included, and the characters past ASCII the program holds that behave as punctuation (U+FFFD, U+2019); `bytes` hold bytes below 128. A letter, digit or space past ASCII is refused where it is spelled.
- A generator runs to its end where it is used up at once (a `for` loop, a comprehension, `list(...)`, `"".join(...)`); a `for` loop sees its items, then the exception it raised after them. A generator that changes state, or one kept to use later, is refused.
- A library cache filled in only when it is `None` (`global G; if G is None: G = ...`) is computed afresh on each call, since it changes no result.
- A regular expression is compiled by CPython's own parser when it is fixed in the code; one the code builds at run time (`re.sub("(?m)^" + margin, "", text)`) is compiled when the call runs, for literals, escapes, classes, `.`, `^`, `$`, groups, `|` and repeats under the flags `A`, `I`, `M` and `S`. Any other construct in a built pattern stops the check with the reason.
- A float is held exactly, as a 32-bit int over a power of two, so `/` gives CPython's float when the quotient is one (`3 / 4`). A quotient that isn't (`2 / 255`) stops the check with a gap where it runs: CPython rounds it to a 53-bit float, which TLC's ints can't hold, and carrying the exact fraction instead would change what `str()`, `==` near the rounded value and every later float operation give.
- A library line tla-py can't translate (a C call, a lambda, an int past TLC's 32-bit range) stops the check only when it runs, so the rest of the function is still checked. `--explain` names it.
- A namedtuple or `dict` subclass from a library is a tuple or dict that keeps its class, as one in the model is; one with methods of its own, or a subclass of another built-in value type (`str`), stops the check where it is used.

## Trusting the translation

Every run checks the model twice: TLC on the TLA+ translation, and a direct search that runs the real Python. If the two verdicts differ, tla-py reports its own bug and exits 4 instead of reporting a result. The test suite runs the same comparison on every example and on 200 randomly generated programs in CI.

Python that tla-py can't translate stops the run with the construct and line, never an approximation. Run `--engine python` to check such a module by running it directly.
