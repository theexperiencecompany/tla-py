"""Learn what a parameter takes from how calls with a guess fail, and give up on a guess that never works.

Python says what was wrong with an argument: an AttributeError names the object and what it lacks, a KeyError the
key, and any other error the expression it came from. Each lesson goes into the parameter's Use, the guess is made
again, and a function no guess suits is left out by name: a finding must never rest on an input tla-py got wrong.
"""

import ast
import copy
import functools
import inspect
import itertools
import types
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from tla_py.domains import UnlistableTypeError, distinct, spread
from tla_py.evidence import MAX_DEEP, Evidence, Guess, evidence_of
from tla_py.fingerprint import instance_fields, is_instance
from tla_py.guard import CALL_ERRORS, TOO_LONG, RefusedCallError, guarded, silent, time_limit
from tla_py.raising import is_raised_by_statement, place_of
from tla_py.signatures import SEEN_LISTS, arguments_of, calls_seen, parameter_domains
from tla_py.usage import Use
from tla_py.varied import UnusableError, variations

if TYPE_CHECKING:
    from tla_py.model import Action, Model, State

ROUNDS = 8
CALLS = 8
CALL_SECONDS = 0.25
# How many of the tests' calls are made again, to find the few that between them do all the others do.
SEEN_AGAIN = 600
# On how many of the objects its tests made a call is tried before it counts as one that can't be made.
RECEIVERS = 12
# A guess stands when at least this share of its calls end the way a call may.
ENOUGH = 0.5
MAX_STEPS = 50
# The most parts of its arguments looked at, to tell a caller's value from one the code made.
MOST_PARTS = 2_000
PACKAGE = str(Path(__file__).resolve().parent)


@dataclass(frozen=True)
class Ending:
    """How one trial call ended: the arguments it got, and the error Python raised, if one did."""

    arguments: tuple[object, ...]
    error: BaseException | None
    # What was passed, before the call could change it.
    passed: Mapping[int, object] = field(default_factory=dict)


class GuessRefusedError(Exception):
    """A call with an input tla-py worked out would have reached outside the program."""


def settled(model: "Model", *, is_guarded: bool = False) -> "Model":
    """The model with each guess tried and corrected, and the actions none works for left out.

    is_guarded keeps a guard on every later call with a guess: nobody asked for delete("a"). Nor did they for a call
    with what the tests gave it, a folder made for one test say, so then every call is tried and guarded.
    """
    if model.recorded is None and not any(action.is_guessed for action in model.actions):
        return model
    actions: list[Action] = []
    skipped = list(model.skipped)
    notes = dict(model.notes)
    for action in model.actions:
        if not action.is_guessed and model.recorded is None:
            actions.append(action)
            continue
        with model.untouched.watching():
            found = _as_tested(model, action) if _goes_by_tests(model, action) else _settle(model, action)
        if isinstance(found, str):
            skipped.append((action.name, found))
            notes.pop(action.name, None)
            continue
        settled_action, said = found
        if said:
            notes[action.name] = said
        if is_guarded:
            settled_action = replace(settled_action, function=_under_guard(settled_action.function))
        actions.append(settled_action)
    model.restore(model.initial_states[0])
    return replace(model, actions=tuple(actions), skipped=tuple(skipped), notes=notes)


def _goes_by_tests(model: "Model", action: "Action") -> bool:
    """Whether an action gets only calls like those its tests make.

    With no rule, a crash counts only for a call someone makes. With one, what the tests pass is no guess, as what
    tla-py works out for a function without type hints is, so there a broken rule is a verdict.
    """
    if model.recorded is None or not model.has_rules:
        return model.recorded is not None
    return action.is_guessed and bool(calls_seen(action.definition, inspect.signature(action.function).parameters))


def _as_tested(model: "Model", action: "Action") -> "tuple[Action, tuple[str, ...]] | str":
    """The action with calls like those its tests make."""
    seen = calls_seen(action.definition, inspect.signature(action.function).parameters)
    if not seen:
        return "its tests never call it, and it has no type hints" if action.is_guessed else _settle(model, action)
    kept, refused = _with_variations(model, action, seen)
    said = [note for note in model.notes.get(action.name, ()) if isinstance(note, Guess)]
    if model.has_rules:
        # Two calls that run the same lines may leave states a rule tells apart.
        every = tuple(distinct([*spread(seen, SEEN_LISTS // 4), *kept]))
        return _without_refused_calls(model, replace(action, argument_lists=every, is_guessed=False), tuple(said))
    if not kept:
        return next(iter(refused), "none of the calls its tests make can be made again")
    if refused:
        said.append(f"without {len(refused):,} calls like the ones its tests make: {refused[0]}")
    return replace(action, argument_lists=tuple(kept), is_guessed=False), tuple(said)


def _with_variations(
    model: "Model", action: "Action", seen: Sequence[tuple[object, ...]]
) -> tuple[list[tuple[object, ...]], list[str]]:
    """Calls the tests make and small changes of them that do something new, and why each other one can't be made."""
    refused: list[str] = []

    def failure(arguments: tuple[object, ...]) -> object | None:
        ending = _ending(model, action, arguments)
        if isinstance(ending, str):
            refused.append(ending)
            raise UnusableError
        if ending.error is None:
            return None
        # A refusal of the argument itself doesn't stand for one of a value the code made from it.
        is_refusal = refuses_what_was_passed(ending.error, ending.passed)
        return type(ending.error), place_of(ending.error), is_refusal

    return variations(action.name, spread(seen, SEEN_AGAIN), failure), refused


def _under_guard(function: Callable[..., object]) -> Callable[..., object]:
    @functools.wraps(function)
    def call(*arguments: object, **keywords: object) -> object:
        result, failure = None, None
        with guarded({}) as guard, time_limit():
            try:
                result = function(*arguments, **keywords)
            except (*CALL_ERRORS, RefusedCallError) as error:
                failure = error
        # Also when the code swallowed the refusal and went on, or failed for it: no real call would.
        if guard.reason:
            raise GuessRefusedError(f"{function.__name__} was stopped: {guard.reason}") from failure
        if failure is not None:
            raise failure
        return result

    return call


def _settle(model: "Model", action: "Action") -> "tuple[Action, tuple[str, ...]] | str":
    """The action with a guess that works and what to say of it, or why none does."""
    if not action.is_guessed:
        if model.recorded is None:
            return action, model.notes.get(action.name, ())
        return _without_refused_calls(model, _with_seen(model, action), model.notes.get(action.name, ()))
    evidence = evidence_of(action.definition)
    why = ""
    for _ in range(ROUNDS):
        notes: list[str] = []
        try:
            domains = parameter_domains(action.definition, inspect.signature(action.function).parameters, notes)
        except UnlistableTypeError as error:
            return f"{error}{f' ({why})' if why else ''}"
        parameters = inspect.signature(action.function).parameters
        seen = calls_seen(action.definition, parameters)
        action = replace(action, domains=tuple(domains), argument_lists=arguments_of(domains, notes, seen))
        if seen:
            found = _without_refused_calls(model, action, tuple(notes))
            if isinstance(found, str):
                return found
            action, notes = found[0], list(found[1])
        endings = list(_try(model, action))
        if not endings:
            return "one of its parameters has no value at all"
        if isinstance(endings[-1], str):
            return endings[-1]
        failed = [ending for ending in endings if ending.error is not None]
        if len(failed) <= len(endings) * (1 - ENOUGH):
            return action, tuple(notes)
        error = failed[0].error
        why = f"the inputs tla-py worked out for it end in {type(error).__name__}: {str(error)[:80]}"
        # Every failure teaches, so all are read before asking whether any was news.
        lessons = [_learn(evidence, action, ending) for ending in failed]
        if not any(lessons):
            break
    # Mixed with one another the tests' arguments make no sense; each list by itself does.
    return (replace(action, argument_lists=tuple(seen)), tuple(notes)) if seen else why


def _with_seen(model: "Model", action: "Action") -> "Action":
    """The action with the calls its tests make, varied, beside those its hints allow."""
    seen = calls_seen(action.definition, inspect.signature(action.function).parameters)
    kept, _ = _with_variations(model, action, seen) if seen else ([], [])
    return replace(action, argument_lists=tuple(distinct([*action.argument_lists, *kept])))


def _without_refused_calls(
    model: "Model", action: "Action", notes: tuple[str, ...]
) -> "tuple[Action, tuple[str, ...]] | str":
    """The action without the argument lists that make it reach outside the program, or why none is left."""
    endings = [_ending(model, action, argument_list) for argument_list in action.argument_lists]
    refused = {position: ending for position, ending in enumerate(endings) if isinstance(ending, str)}
    if not refused:
        return action, notes
    kept = tuple(lists for position, lists in enumerate(action.argument_lists) if position not in refused)
    why = next(iter(refused.values()))
    if not kept:
        return why
    note = f"without {len(refused):,} of its argument lists: {why}"
    return replace(action, argument_lists=kept), (*notes, note)


def _try(model: "Model", action: "Action") -> Iterator[Ending | str]:
    """Call with a few of the argument lists; a str instead of an ending says the calls had to stop."""
    for argument_list in spread(action.argument_lists, CALLS):
        ending = _ending(model, action, argument_list)
        yield ending
        if isinstance(ending, str):
            return


def _ending(model: "Model", action: "Action", argument_list: tuple[object, ...]) -> Ending | str:
    """How one call ends, from the first state that lets it be made, or why none does.

    One of the objects the tests made may write a file where another returns at once.
    """
    refusal = ""
    states = model.initial_states[:RECEIVERS] if model.recorded is not None else model.initial_states[:1]
    for state in states:
        ending = _ending_from(state, model, action, argument_list)
        if not isinstance(ending, str):
            return ending
        refusal = refusal or ending
        if ending.startswith(TOO_LONG):
            break
    return refusal


def _ending_from(state: "State", model: "Model", action: "Action", argument_list: tuple[object, ...]) -> Ending | str:
    model.restore(state)
    arguments: tuple[object, ...] | None = None
    try:
        with silent(), guarded({}) as guard, time_limit(seconds=CALL_SECONDS):
            # Inside the guard too: copying runs the code of the inputs' classes.
            arguments = copy.deepcopy(argument_list)
            passed = parts_of(arguments)
            result = action.call_with(arguments)
            if inspect.iscoroutine(result):
                _run(result)
    except RefusedCallError as error:
        return str(error)
    except CALL_ERRORS as error:
        if guard.reason:
            return guard.reason
        if arguments is None:
            return f"tla-py can't copy the inputs it worked out for it: {error}"
        return Ending(arguments, None if is_raised_by_statement(error) else error, passed)
    finally:
        model.untouched.restore()
    # Code that swallows a refusal goes on as no real call would.
    return guard.reason or Ending(arguments, None)


def _run(coroutine: types.CoroutineType) -> None:
    """Run a coroutine to its first real wait."""
    try:
        for _ in range(MAX_STEPS):
            if coroutine.send(None) is not None:
                break
    except StopIteration:
        return
    finally:
        coroutine.close()


def _learn(evidence: Evidence, action: "Action", ending: Ending) -> bool:
    """Put what one failed call says into the uses of the parameters it blames; False when it says nothing new."""
    names = [name for name, _ in action.kinds]
    held = [
        (value, use)
        for name, argument in zip(names, ending.arguments, strict=True)
        if name in evidence.guessed
        for value, use in _parts(argument, evidence.uses[name])
    ]
    error = ending.error
    if isinstance(error, AttributeError) and error.name:
        blamed = [use for value, use in held if value is error.obj]
        fresh = [use for use in blamed if error.name not in use.attributes]
        for use in fresh:
            use.attribute(error.name)
        if blamed:
            return bool(fresh)
    if isinstance(error, KeyError) and error.args and isinstance(error.args[0], str):
        key = error.args[0]
        lacking = [use for value, use in held if isinstance(value, dict) and key not in value]
        fresh = [use for use in lacking if key not in use.required]
        for use in fresh:
            use.key(key)
            use.required.add(key)
        if lacking:
            return bool(fresh)
    return _reject(held, values_at_fault(error))


def _reject(held: list[tuple[object, Use]], at_fault: list[object]) -> bool:
    """Rule out the type of each value the failing expression reads."""
    is_new = False
    for value, use in held:
        if any(value is other for other in at_fault) and type(value) not in use.rejected:
            use.rejected.add(type(value))
            is_new = True
    return is_new


def _parts(value: object, use: Use) -> Iterator[tuple[object, Use]]:
    """An argument and what is in it, each with the use it was made for."""
    yield value, use
    if isinstance(value, dict):
        for key, item in value.items():
            if key in use.keys:
                yield from _parts(item, use.keys[key])
            elif use.items is not None:
                yield from _parts(item, use.items)
    elif isinstance(value, list | tuple | set) and use.items is not None:
        for item in value:
            yield from _parts(item, use.items)
    elif is_instance(value):
        for name, item in instance_fields(value).items():
            if name in use.attributes:
                yield from _parts(item, use.attributes[name])


def refuses_what_was_passed(error: BaseException, passed: Mapping[int, object]) -> bool:
    """Whether Python refused a value a caller passed as it was: float("x"), or a key or an index nothing has."""
    if not isinstance(error, ValueError | LookupError):
        return False
    refused = next(_read_at(error, _looked_up), [])
    if isinstance(error, IndexError):
        # The first or the last of nothing is about the list, whoever chose the index.
        refused = [index for index in refused if index not in (0, -1)]
    else:
        refused = [*refused, *values_at_fault(error)]
    return any(is_among(value, passed) for value in refused)


def is_among(value: object, passed: Mapping[int, object]) -> bool:
    """Whether a value was passed, or a number or text equal to it: Python's own code hands on a new one."""
    if id(value) in passed:
        return True
    return type(value) in (int, float, str, bytes) and any(
        type(part) is type(value) and part == value for part in passed.values()
    )


def parts_of(arguments: tuple[object, ...]) -> dict[int, object]:
    """What a caller passes, by id, with what is in it: noted before the call, which may put things of its own there."""
    parts = itertools.chain.from_iterable(map(_everything_in, arguments))
    return {id(part): part for part in itertools.islice(parts, MOST_PARTS)}


def _everything_in(value: object, deep: int = 0) -> Iterator[object]:
    yield value
    if deep < MAX_DEEP and isinstance(value, list | tuple | dict):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _everything_in(item, deep + 1)


def values_at_fault(error: BaseException | None) -> list[object]:
    """The values the expression that raised works on, in the innermost call where one can be read."""
    return next(filter(None, _read_at(error, _operands)), [])


def _read_at(error: BaseException | None, wanted: Callable[[ast.AST | None], list[ast.expr]]) -> Iterator[list[object]]:
    """What can be read of the wanted parts of the expression that raised, from the innermost call out."""
    traces = []
    trace = error.__traceback__ if error is not None else None
    while trace is not None:
        if not trace.tb_frame.f_code.co_filename.startswith(PACKAGE):
            traces.append(trace)
        trace = trace.tb_next
    for trace in reversed(traces):
        code = trace.tb_frame.f_code
        positions = list(code.co_positions())
        place = positions[trace.tb_lasti // 2] if trace.tb_lasti // 2 < len(positions) else (None,) * 4
        node = _expression_at(code.co_filename, place)
        yield [value for part in wanted(node) for value in _read(part, trace.tb_frame.f_locals)]


def _looked_up(node: ast.AST | None) -> list[ast.expr]:
    """The key or index an expression looks up as it was given: items[index] or items.pop(index), not items[n - 1]."""
    match node:
        case ast.Subscript(slice=ast.Name() as index):
            return [index]
        case ast.Call(args=arguments):
            return [argument for argument in arguments if isinstance(argument, ast.Name)]
    return []


def _operands(node: ast.AST | None) -> list[ast.expr]:
    """What an expression works on: both sides of an operator, what is called and what it is given."""
    match node:
        case ast.BinOp(left=left, right=right):
            return [left, right]
        case ast.UnaryOp(operand=operand):
            return [operand]
        case ast.Compare(left=left, comparators=others):
            return [left, *others]
        case ast.Subscript(value=value):
            return [value]
        case ast.Call(func=function, args=arguments, keywords=keywords):
            holder = [function.value] if isinstance(function, ast.Attribute) else []
            named = [keyword.value if keyword.arg else ast.Starred(keyword.value) for keyword in keywords]
            return [function, *holder, *arguments, *named]
        case ast.Name() | ast.Attribute():
            return [node]
    return []


def _read(node: ast.expr, names: dict[str, object]) -> list[object]:
    """The value of a name, or of attributes and items reached from one; nothing for what only a call would give."""
    if isinstance(node, ast.Name):
        return [names[node.id]] if node.id in names else []
    if isinstance(node, ast.Starred):
        # A function's own *args and **options are new, but hold what its caller passed.
        spread = _read(node.value, names)
        return [*spread, *(item for value in spread for item in _everything_in(value))]
    if isinstance(node, ast.BinOp):
        # What it was computed from answers for it.
        return [*_read(node.left, names), *_read(node.right, names)]
    if isinstance(node, ast.UnaryOp):
        return _read(node.operand, names)
    if not isinstance(node, ast.Attribute | ast.Subscript):
        return []
    holders = _read(node.value, names)
    if not holders:
        return []
    if isinstance(node, ast.Attribute):
        # Only what is stored: a property would run code.
        held = instance_fields(holders[0]) if is_instance(holders[0]) else {}
        return [held[node.attr]] if node.attr in held else []
    index = [node.slice.value] if isinstance(node.slice, ast.Constant) else _read(node.slice, names)
    if not index or type(holders[0]) not in (list, tuple, dict):
        return []
    try:
        return [holders[0][index[0]]]
    except (LookupError, TypeError):
        return []


def _expression_at(path: str, place: tuple[int | None, int | None, int | None, int | None]) -> ast.AST | None:
    """The expression at a place in a file, as a traceback marks it."""
    line, last, column, end = place
    if line is None or last is None or column is None or end is None:
        return None
    lines = list(_file(path)[line - 1 : last])
    if not lines:
        return None
    # Columns count bytes of UTF-8.
    lines[-1] = lines[-1][:end]
    lines[0] = lines[0][column:]
    try:
        return ast.parse(b"(" + b"\n".join(lines) + b")", mode="eval").body
    except (SyntaxError, ValueError):
        return None


@functools.lru_cache(maxsize=1_000)
def _file(path: str) -> tuple[bytes, ...]:
    try:
        return tuple(Path(path).read_bytes().split(b"\n"))
    except OSError:
        return ()
