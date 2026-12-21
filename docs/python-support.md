# Python support

This page lists exactly which Python tla-py can translate to TLA+, so you know before you run it whether your code is covered.

When tla-py meets Python it can't translate, it stops and names the line and the reason. It never approximates. To check such code anyway, run `tla-py --engine python file.py`: it runs the same search by executing your Python directly, without TLA+. `tla-py --explain file.py` lists which functions can be checked and why the others can't.

## Values each type gets

tla-py calls each action with every value of its parameter types, and starts from every value of a variable that has a type but no value. These are the values it uses:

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

A pass means no rule broke within these values. Put boundary values into the types as literals.

Records (dataclasses, Pydantic models and the rest):

- A record is built through its own class, so a Pydantic validator that rejects a combination removes it.
- A field with a default may also be left out. A `NotRequired` TypedDict key may be absent.
- Constraints on a field (`Field(ge=1, le=10)`, `Annotated[int, Ge(0)]`, `min_length`, `max_length`, `pattern`, `multiple_of`) narrow its values. For a numeric range they also add the values at each edge: `Field(ge=0, le=10)` gives 0, 1, 2, 3, 9 and 10.
- A field or parameter whose type can't be listed but has a default takes only its default, and tla-py says so.

Limits:

- A record with more than 10,000 combinations is refused, naming its widest field.
- A function with more than 10,000 argument lists is refused, naming its widest parameter.
- A record that contains itself is refused.

## Decorated functions

tla-py calls a decorated function through what the decorator leaves behind, never by its name:

| The decorator leaves | tla-py calls | Translated to TLA+ |
| --- | --- | --- |
| the function itself, or a `functools.wraps` wrapper whose body is only `return f(*args, **kwargs)` | the decorated function | yes |
| a cache (`functools.cache`, `lru_cache`, anything with `cache_clear` and `__wrapped__`) | the function it caches: the cache is state tla-py doesn't track, so a stale cached result is not modelled | yes |
| a wrapper with code of its own (`__wrapped__` and more) | the wrapper, since its code is real behaviour | no: check it with `--engine python` |
| an object holding the function (`.func`, `.coroutine`, `.fn`, `.function`, `.callback`, such as an agent framework's tool) | the function it holds; the object's own way of calling it (`.invoke`) is not checked | yes |

`--explain` and every run print which of these applies to each function. A class, a constant or an imported function in `__all__` is listed under `not_functions`, not as a function tla-py can't check.

## Objects

Classes, dataclasses, Pydantic models and Enum members work in both engines. An object is state: two names holding one object see each other's changes, as in Python.

What works:

- Attribute reads and writes, `+=` on attributes, and `x.items.append(...)` or `x.table[k] = v` through attributes.
- Class attributes, methods (chosen by the receiver's class at run time, inheritance included), `@property` getters, `@staticmethod`, `isinstance`, and `is` between objects.
- `==` by identity, or by field for dataclasses and Pydantic models.
- Creating an object runs its `__init__`, or the one `@dataclass` writes (defaults and `default_factory=list/dict/set/tuple` included). Setting a field of a frozen dataclass raises `FrozenInstanceError`.
- Keyword arguments in any order, defaults, keyword-only parameters, and `*args` and `**kwargs` in a `def`. A call may end its positional arguments with `*x`: x's items fill the parameters left, then `*args`, and the wrong number of them raises `TypeError`, as in Python.
- `super().method(...)` with no arguments runs the next class's method in the receiver's MRO, as Python does. `super().__init__()` reaching `object` does nothing.
- A class's own `__eq__`, `__ne__`, `__len__`, `__bool__`, `__contains__`, `__getitem__`, `__repr__` and `__str__` run for `==`, `!=`, `len()`, `bool()`, `in`, `x[k]`, `str()`, `repr()` and f-strings, in Python's order (the left operand's `__eq__`, then the right's, then identity).
- `__slots__` classes, `type(x)` as a value, and a library's own exception classes.

A call that changes state (a function that writes module state, a method that sets attributes, a constructor) may sit inside an expression. tla-py moves it into a statement of its own, after the operands Python evaluates first, so the order of evaluation doesn't change. On the right of `and`/`or` or in one arm of an if-expression, it runs only when Python would run it. Inside a comprehension or a `while` test it is refused.

Not translated yet:

- Creating a Pydantic model inside the code under check, since its validation isn't modelled. Pass it in as a parameter or hold it as state instead.
- Any other use of a special method: an object's truth in an `if`, hashing it, comparing it inside a list, iterating it. The check stops with the reason.
- A set of objects, and a class with its own `__getattr__`, `__setattr__` or `__delattr__`.
- A subclass of a built-in value type, except a namedtuple or a `dict` subclass (whose own methods, past `__missing__`, are refused).
- Objects in a model with `async def` actions. Run those with `--engine python`.

## Lists, dicts and sets

Lists, dicts and sets are shared the way Python shares them. Two names, two objects, or a caller and the function it calls can hold one list, and a change through one (`append`, `x[k] = v`, `+=`) is seen through every other.

- A copy (`list(x)`, `x[:]`, `.copy()`, `dict(x)`) is a new list holding the same items.
- `iter(x)` makes an iterator that `next()` and `for` loops advance.
- A `for` loop over a list sees items appended or removed while it runs.
- A method such as `parts.append` can be kept in a variable or passed to a function and called later. So can a lambda (`shift = lambda x: x + n`, `pattern.sub(function, text)`).
- `[[]] * n` repeats one inner list n times, as in Python.
- Looping over a set with two or more items is refused, because Python visits them in hash order, which TLA+ can't match. `--engine python` checks it.

## Library code

A function or class the model imports from the standard library or site-packages is translated from its own source, with the same rules as the model's code, and so are the functions and classes it calls in turn. So a model can call `posixpath.normpath`, `textwrap.dedent` or a parser class from a package, and TLC checks that code too.

- **C code.** A function written in C is translated from the pure-Python version its module falls back to (`posixpath.normpath` has one). C code with no such version works only for the calls tla-py models itself (the `str` methods, `math`, `json.dumps` and the rest). Any other stops the check where a call reaches it.
- **Strings and bytes.** A `str` holds any ASCII character, control characters included, and the characters past ASCII that the program holds and that behave as punctuation (U+FFFD, U+2019). `bytes` hold bytes below 128. A letter, digit or space past ASCII is refused where it is spelled.
- **Generators.** A generator runs to its end where it is used up at once: a `for` loop, a comprehension, `list(...)`, `"".join(...)`. A `for` loop sees its items, then any exception the generator raised after them. A generator that changes state, or one kept to use later, is refused.
- **Lazy caches.** A library cache filled in only when it is `None` (`global G; if G is None: G = ...`) is computed afresh on each call, since that changes no result.
- **Regular expressions.** A pattern fixed in the code is compiled by CPython's own parser. A pattern the code builds at run time (`re.sub("(?m)^" + margin, "", text)`) is compiled when the call runs. It may use literals, escapes, classes, `.`, `^`, `$`, groups, `|` and repeats, under the flags `A`, `I`, `M` and `S`. Any other construct stops the check with the reason.
- **Floats.** A float is held exactly, as a 32-bit int over a power of two, so `/` gives CPython's float when the quotient is one (`3 / 4`). A quotient that isn't (`2 / 255`) stops the check where it runs. CPython rounds it to a 53-bit float, which TLC's ints can't hold, and carrying the exact fraction instead would change what `str()`, `==` and every later float operation give.
- **Lines tla-py can't translate.** A library line it can't translate (a C call, a lambda that reads a name bound again after it is made, an int past TLC's 32-bit range) stops the check only when it runs, so the rest of the function is still checked. `--explain` names it.
- **Library subclasses.** A namedtuple or `dict` subclass from a library is a tuple or dict that keeps its class, as one in the model is. One with methods of its own, or a subclass of another built-in value type (`str`), stops the check where it is used.

## How the translation is double-checked

Every run checks the model twice: TLC on the TLA+ translation, and a direct search that runs the real Python. If the two answers differ, tla-py reports a bug in itself and exits with code 4 instead of giving a result. The test suite runs the same comparison on every example, and CI runs it on 500 randomly generated programs on every change: plain, async, object, shared-list and property models.
