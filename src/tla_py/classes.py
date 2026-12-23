"""Check a class as it is: every object its constructor makes, and its public methods in every order.

Each class is its own model. The state is one object plus the module's own state, the actions are the
object's public methods, and the rules are the methods marked @tla.invariant. An unmarked method that
returns bool is no rule: is_open() is an answer, not a promise.
"""

import contextlib
import copy
import dataclasses
import enum
import inspect
import itertools
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from tla_py.checker import check
from tla_py.domains import UnlistableTypeError, list_values
from tla_py.fingerprint import HEAP_TYPE, UnsupportedValueError, fingerprint
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, time_limit
from tla_py.model import Action, Model, Property, parameter_domains
from tla_py.outside import tracking_only_here
from tla_py.properties import KIND_ATTRIBUTE, Declarations, PropertyKind
from tla_py.realcode import EXPECTED_ATTRIBUTE, MAX_CALLS_ATTRIBUTE
from tla_py.snapshot import Snapshot
from tla_py.tracking import track
from tla_py.verdict import Result

# Objects often hold a counter or a list that grows forever; a class stops here unless --max-states says otherwise.
CLASS_MAX_STATES = 20_000


class UncheckableClassError(Exception):
    """A class tla-py can't make an object of, or that has no method it can call."""


@dataclass(frozen=True)
class ClassModels:
    """The classes of a file as models, and why each other one can't be checked."""

    models: tuple[Model, ...]
    unchecked: tuple[tuple[str, str], ...]


def class_models(model: Model) -> ClassModels:
    """Read every public class the file defines as a model of its own."""
    models: list[Model] = []
    unchecked: list[tuple[str, str]] = []
    for cls in _classes(model.module):
        try:
            models.append(_class_model(model, cls))
        except UncheckableClassError as error:
            unchecked.append((cls.__name__, str(error)))
        except CALL_ERRORS as error:
            # Its metaclass, __getattr__ or __deepcopy__ ran and raised: that costs this class, not the file.
            unchecked.append((cls.__name__, f"reading it raised {type(error).__name__}: {error}"))
    return ClassModels(tuple(models), tuple(unchecked))


def marks_its_methods(model: Model) -> bool:
    """True when some class of the file marks a method as an invariant or an action."""
    return any(
        getattr(method, KIND_ATTRIBUTE, None) is not None
        for cls in _classes(model.module)
        for _, method in _methods(cls)
    )


def _classes(module: types.ModuleType) -> Iterator[type]:
    exported = getattr(module, "__all__", None)
    for name, value in list(vars(module).items()):
        is_public = name in exported if exported is not None else not name.startswith("_")
        if (
            is_public
            and isinstance(value, type)
            and value.__module__ == module.__name__
            and not issubclass(value, BaseException | enum.Enum)
            and any(_methods(value))
        ):
            yield value


def _methods(cls: type) -> Iterator[tuple[str, object]]:
    """The public methods Python code defines, inherited ones included, in the order the classes define them."""
    seen: set[str] = set()
    for base in cls.__mro__:
        for name, value in vars(base).items():
            if name in seen or name.startswith("_"):
                continue
            seen.add(name)
            function = value.__func__ if isinstance(value, staticmethod | classmethod) else value
            if isinstance(function, types.FunctionType):
                yield name, function


def _class_model(model: Model, cls: type) -> Model:
    if inspect.isabstract(cls) or getattr(cls, "_is_protocol", False):
        raise UncheckableClassError("it is abstract, so no object of it exists")
    notes: list[str] = []
    try:
        objects = list_values(cls, notes)
    except UnlistableTypeError as error:
        raise UncheckableClassError(f"tla-py can't make one: {error}") from error
    try:
        fingerprint(copy.deepcopy(objects[0]))
    except (UnsupportedValueError, TypeError) as error:
        raise UncheckableClassError(f"tla-py can't copy and compare its objects: {error}") from error

    held = _free_name(model.module, cls)
    setattr(model.module, held, objects[0])
    actions: list[Action] = []
    properties: list[Property] = []
    skipped: list[tuple[str, str]] = []
    method_notes = {cls.__name__: tuple(notes)} if notes else {}
    marks_actions = any(getattr(item, KIND_ATTRIBUTE, None) is PropertyKind.ACTION for _, item in _methods(cls))
    for name, definition in _methods(cls):
        shown = f"{cls.__name__}.{name}"
        call = _call_on(model.module, held, name, shown, definition)
        parameters = inspect.signature(call).parameters
        if getattr(definition, KIND_ATTRIBUTE, None) is PropertyKind.INVARIANT:
            if parameters or inspect.iscoroutinefunction(definition):
                raise UncheckableClassError(f"{name} is declared invariant, but it takes a parameter or is async")
            properties.append(Property(shown, call))
            continue
        if marks_actions and getattr(definition, KIND_ATTRIBUTE, None) is not PropertyKind.ACTION:
            continue
        found: list[str] = []
        try:
            domains = parameter_domains(inspect.unwrap(definition), parameters, found)
        except UnlistableTypeError as error:
            skipped.append((shown, str(error)))
            continue
        if found:
            method_notes[shown] = tuple(found)
        kinds = tuple((parameter.name, parameter.kind) for parameter in parameters.values())
        is_async = inspect.iscoroutinefunction(inspect.unwrap(definition))
        actions.append(Action(shown, call, tuple(itertools.product(*domains)), kinds, is_async, tuple(domains)))
    if not actions:
        reasons = "; ".join(f"{name}: {reason}" for name, reason in skipped)
        raise UncheckableClassError(f"it has no method tla-py can call ({reasons or 'every one is a rule'})")
    return dataclasses.replace(
        model,
        checked_class=cls.__name__,
        state_names=(*model.state_names, held),
        shown_names=(held,),
        initial_states=tuple(
            {**copy.deepcopy(state), held: made} for state in model.initial_states for made in objects
        ),
        actions=tuple(actions),
        properties=tuple(properties),
        skipped=tuple(skipped),
        notes=method_notes,
        targets={},
        unmarked_rules=(),
        declarations=Declarations(),
    )


@dataclass(frozen=True)
class ClassResult:
    """How a class's check ended, the model without the methods it left out, and why it left each one out."""

    model: Model
    result: Result
    left_out: tuple[tuple[str, str], ...]


def check_class(model: Model, unkeyable: tuple[type[BaseException], ...], **settings: object) -> ClassResult:
    """Check one class; a method that would reach outside the program or that never returns is left out by name.

    unkeyable are the errors that mean tla-py can't follow what a call did; they too cost only that method.
    """
    left_out: list[tuple[str, str]] = []
    cls = getattr(model.module, model.checked_class)
    while True:
        codes = _codes(cls)
        before = _class_data(cls)
        shared = Snapshot(value for base in _own_bases(cls) for value in vars(base).values())
        attributes = {base: dict(vars(base)) for base in _own_bases(cls)}
        untracked = {name: getattr(model.module, name, None) for name, _ in model.untracked}
        failure: BaseException | None = None
        with tracking_only_here(model.module, model.untouched), guarded(codes) as guard:
            try:
                tracked, _ = track(model)
                if not guard.reason:
                    with tracked.untouched.watching():
                        result = check(tracked, **settings)
                    tracked.untouched.verify()
            except RefusedCallError:
                pass
            except unkeyable as error:
                failure = error
        after = _class_data(cls)
        if changed := [name for name in {**before, **after} if before.get(name) != after.get(name)]:
            shared.restore()
            for base, held in attributes.items():
                _put_back(base, held)
            raise UncheckableClassError(f"its calls change {changed[0]}, which every object shares")
        if replaced := [name for name, value in untracked.items() if getattr(model.module, name, None) is not value]:
            raise UncheckableClassError(f"its calls change {replaced[0]}, which tla-py can't track")
        if not guard.reason and failure is None:
            return ClassResult(tracked, result, tuple(left_out))
        blamed, reason = (guard.method or guard.last, guard.reason) if guard.reason else (guard.last, str(failure))
        remaining = tuple(action for action in model.actions if action.name != blamed)
        if len(remaining) == len(model.actions):
            raise UncheckableClassError(reason)
        left_out.append((blamed, reason))
        if not remaining:
            raise UncheckableClassError("; ".join(f"{name}: {why}" for name, why in left_out))
        model = dataclasses.replace(model, actions=remaining)


def _codes(cls: type) -> dict[types.CodeType, str]:
    return {
        inspect.unwrap(method).__code__: f"{cls.__name__}.{name}"  # type: ignore[attr-defined]
        for name, method in _methods(cls)
    }


def _class_data(cls: type) -> dict[str, object]:
    """The class's own attributes by content: one object's call that changes them would reach into every other path."""
    found: dict[str, object] = {}
    for base in _own_bases(cls):
        for name, value in vars(base).items():
            if not name.startswith("__") and not callable(value):
                with contextlib.suppress(UnsupportedValueError, TypeError):
                    found[f"{base.__name__}.{name}"] = fingerprint(value)
    return found


def _own_bases(cls: type) -> list[type]:
    """The class and the ones it derives from that Python code wrote, which alone can be changed."""
    return [base for base in cls.__mro__ if base.__flags__ & HEAP_TYPE]


def _put_back(cls: type, held: dict[str, object]) -> None:
    for name in [name for name in vars(cls) if name not in held]:
        delattr(cls, name)
    for name, value in held.items():
        if vars(cls).get(name) is not value:
            setattr(cls, name, value)


def _call_on(module: types.ModuleType, held: str, name: str, shown: str, definition: object) -> Callable[..., object]:
    """Call the method on the object the state now binds; every state holds its own copy."""

    def call(*arguments: object, **keywords: object) -> object:
        with time_limit(shown):
            return getattr(getattr(module, held), name)(*arguments, **keywords)

    call.__name__ = name
    call.__signature__ = inspect.signature(getattr(getattr(module, held), name))  # type: ignore[attr-defined]
    for attribute in (MAX_CALLS_ATTRIBUTE, EXPECTED_ATTRIBUTE):
        if hasattr(definition, attribute):
            setattr(call, attribute, getattr(definition, attribute))
    return call


def _free_name(module: types.ModuleType, cls: type) -> str:
    """What the object is called in a trace: the class's name in lower case, unless the module uses it."""
    name = cls.__name__.lower()
    while hasattr(module, name):
        name = f"a_{name}"
    return name
