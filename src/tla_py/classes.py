"""Check a class as it is: every object its constructor makes, and its public methods in every order.

Each class is its own model. The state is one object plus the module's own state, the actions are the
object's public methods, and the rules are the methods marked @tla.invariant. An unmarked method that
returns bool is no rule: is_open() is an answer, not a promise.
"""

import builtins
import contextlib
import copy
import dataclasses
import enum
import inspect
import types
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from tla_py.domains import Making, UnlistableTypeError, list_values, spread
from tla_py.evidence import Guess
from tla_py.fingerprint import HEAP_TYPE, UnsupportedValueError, fingerprint
from tla_py.guard import CALL_ERRORS, RefusedCallError, guarded, time_limit
from tla_py.model import Action, Model, ModelError, Property, State
from tla_py.outside import tracking_only_here
from tla_py.properties import KIND_ATTRIBUTE, Declarations, PropertyKind
from tla_py.realcode import EXPECTED_ATTRIBUTE, MAX_CALLS_ATTRIBUTE
from tla_py.signatures import arguments_of, calls_seen, parameter_domains, rests_on_a_guess
from tla_py.snapshot import Snapshot
from tla_py.tracking import track
from tla_py.trials import settled
from tla_py.verdict import Result

# Objects often hold a counter or a list that grows forever; a class stops here unless --max-states says otherwise.
CLASS_MAX_STATES = 20_000
# How many of the objects the tests made a check starts from.
SEEN_OBJECTS = 12
# How many calls a class's check may take when its tests give it inputs, which are many.
SEEN_CALLS = 50_000
# To make all of a class's objects and read its methods.
READING_SECONDS = 20.0


class UncheckableClassError(Exception):
    """A class tla-py can't make an object of, or that has no method it can call."""


@dataclass(frozen=True)
class ClassModels:
    """The classes of a file as models, and why each other one can't be checked."""

    models: tuple[Model, ...]
    unchecked: tuple[tuple[str, str], ...]


def class_models(model: Model, only: str | None = None) -> ClassModels:
    """Read every public class the file defines, or only the named one, as a model of its own."""
    models: list[Model] = []
    unchecked: list[tuple[str, str]] = []
    for cls in own_classes(model.module):
        if only not in (None, cls.__name__):
            continue
        try:
            with _as_it_was(model, cls), guarded({}), time_limit(seconds=READING_SECONDS):
                models.append(_class_model(model, cls))
        except UncheckableClassError as error:
            unchecked.append((cls.__name__, str(error)))
        except (*CALL_ERRORS, RefusedCallError) as error:
            # Its metaclass, __getattr__ or __deepcopy__ ran and raised: that costs this class, not the file.
            unchecked.append((cls.__name__, f"reading it raised {type(error).__name__}: {error}"))
    return ClassModels(tuple(models), tuple(unchecked))


def most_states(model: Model) -> int:
    """How many states of a class a check visits at most."""
    if model.recorded is None:
        return CLASS_MAX_STATES
    calls = sum(len(action.argument_lists) for action in model.actions)
    return min(CLASS_MAX_STATES, max(len(model.initial_states) + 1, SEEN_CALLS // max(calls, 1)))


def has_classes(model: Model) -> bool:
    return any(True for _ in own_classes(model.module))


def marks_its_methods(model: Model) -> bool:
    """True when some class of the file marks a method as an invariant or an action."""
    return any(
        getattr(method, KIND_ATTRIBUTE, None) is not None
        for cls in own_classes(model.module)
        for _, method in methods_of(cls)
    )


def own_classes(module: types.ModuleType) -> Iterator[type]:
    """The public classes the file itself defines that have a public method."""
    exported = getattr(module, "__all__", None)
    for name, value in list(vars(module).items()):
        is_public = name in exported if exported is not None else not name.startswith("_")
        if (
            is_public
            and isinstance(value, type)
            and value.__module__ == module.__name__
            and not issubclass(value, BaseException | enum.Enum)
            and any(methods_of(value))
        ):
            yield value


def methods_of(cls: type) -> Iterator[tuple[str, object]]:
    """The public methods Python code defines, inherited ones included, in the order the classes define them."""
    seen: set[str] = set()
    for base in cls.__mro__:
        # A copy: reading a method's hints gives its class an __annotations__ while the caller goes through these.
        for name, value in list(vars(base).items()):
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
    held = _free_name(model.module, cls)
    states = _states_with_one(model, cls, held, notes)
    setattr(model.module, held, states[0][held])
    actions: list[Action] = []
    properties: list[Property] = []
    skipped: list[tuple[str, str]] = []
    method_notes = {cls.__name__: tuple(notes)} if notes else {}
    marks_actions = any(getattr(item, KIND_ATTRIBUTE, None) is PropertyKind.ACTION for _, item in methods_of(cls))
    for name, definition in methods_of(cls):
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
            argument_lists = arguments_of(domains, found, calls_seen(inspect.unwrap(definition), parameters))
        except UnlistableTypeError as error:
            skipped.append((shown, str(error)))
            continue
        if found:
            method_notes[shown] = tuple(found)
        kinds = tuple((parameter.name, parameter.kind) for parameter in parameters.values())
        is_async = inspect.iscoroutinefunction(inspect.unwrap(definition))
        body = inspect.unwrap(definition)  # type: ignore[arg-type]
        is_guessed = rests_on_a_guess(found)
        actions.append(Action(shown, call, argument_lists, kinds, is_async, tuple(domains), body, is_guessed))
    if not actions:
        reasons = "; ".join(f"{name}: {reason}" for name, reason in skipped)
        raise UncheckableClassError(f"it has no method tla-py can call ({reasons or 'every one is a rule'})")
    found = dataclasses.replace(
        model,
        checked_class=cls.__name__,
        is_guessed=model.is_guessed or rests_on_a_guess(notes),
        state_names=(*model.state_names, held),
        shown_names=(held,),
        initial_states=tuple(states),
        actions=tuple(actions),
        properties=tuple(properties),
        skipped=tuple(skipped),
        notes=method_notes,
        targets={},
        unmarked_rules=(),
        declarations=Declarations(invariants=frozenset(rule.name for rule in properties)),
    )
    found = settled(found, is_guarded=model.recorded is not None)
    if not found.actions:
        reasons = "; ".join(f"{name}: {reason}" for name, reason in found.skipped)
        raise UncheckableClassError(f"it has no method tla-py can call ({reasons})")
    return found


def _states_with_one(model: Model, cls: type, held: str, notes: list[str]) -> list[State]:
    """Every distinct state right after making an object: the object may share the module's state, or change it."""
    states: dict[object, State] = {}
    # Objects that can't be state, one holding a lock say: the others are still worth checking.
    refused: list[str] = []
    seen = spread(model.recorded.objects.get(cls, ()), SEEN_OBJECTS) if model.recorded else ()
    before = _class_data(cls)

    def after(made: object, module_state: State | None = None) -> None:
        if changed := _changed(before, _class_data(cls)):
            raise UncheckableClassError(f"making one changes {changed}, which every object shares")
        try:
            # One deepcopy, so what the object and the module share stays shared.
            state = copy.deepcopy({**(module_state or model.snapshot()), held: made})
            states.setdefault(fingerprint(state), state)
        except (*CALL_ERRORS, UnsupportedValueError) as error:
            is_said = isinstance(error, UnsupportedValueError | TypeError)
            why = str(error) if is_said else f"{type(error).__name__}: {error}"
            refused.append(f"tla-py can't copy and compare its objects: {why}")

    for initial in model.initial_states:
        for made in seen:
            # The objects its tests found in the file, which it may hold too.
            held_by_module = model.recorded.held[model.module]  # type: ignore[union-attr]
            after(made, {name: held_by_module.get(name, value) for name, value in initial.items()})
    from_tests, making, is_open = dict(states), [], False
    for initial in model.initial_states:
        try:
            list_values(cls, making, Making(lambda initial=initial: model.restore(initial), after))
        except UnlistableTypeError as error:
            if not from_tests:
                raise UncheckableClassError(f"tla-py can't make one: {error}") from error
            making.append(str(error))
            is_open = True
            break
    if from_tests and (is_open or rests_on_a_guess(making)):
        # The constructor's hints leave something open, and the tests show what it is made with.
        states = from_tests
        making = [f"starts from {len(from_tests)} objects its tests made"]
    elif model.recorded and not from_tests:
        if any(cls in made.__mro__[1:] for made in model.recorded.objects):
            raise UncheckableClassError("its tests only make objects of the classes built on it")
        if rests_on_a_guess(making):
            raise UncheckableClassError("its tests never make one, and its constructor has no type hints")
        making.append(Guess("its tests never make one, so whether anyone does is a guess"))
    notes += making
    if refused and not states:
        raise UncheckableClassError(refused[0])
    if refused:
        notes.append(f"without {len(refused)} of its objects, which it can't copy and compare")
    if not states:
        raise UncheckableClassError("tla-py can't make one with its constructor")
    notes[:] = dict.fromkeys(notes)
    return list(states.values())


@contextlib.contextmanager
def _as_it_was(model: Model, cls: type) -> Iterator[None]:
    """Put back what the block changes in the module, the class and the project's other files."""
    module, bases = model.module, own_bases(cls)
    names = (*model.state_names, *(name for name, _ in model.untracked))
    bound = {name: vars(module)[name] for name in names if name in vars(module)}
    attributes = {base: dict(vars(base)) for base in bases}
    tracked = [value for name, value in bound.items() if name in model.state_names]
    contents = Snapshot([*tracked, *(value for held in attributes.values() for value in held.values())])
    try:
        with tracking_only_here(module, model.untouched):
            yield
    finally:
        contents.restore()
        for name in names:
            if name in bound:
                setattr(module, name, bound[name])
            elif name in vars(module):
                delattr(module, name)
        for base, held in attributes.items():
            put_back(base, held)


@dataclass(frozen=True)
class ClassResult:
    """How a class's check ended, the model without the methods it left out, and why it left each one out."""

    model: Model
    result: Result
    left_out: tuple[tuple[str, str], ...]

    def parts(self) -> tuple[Model, Result, tuple[tuple[str, str], ...]]:
        return self.model, self.result, self.left_out


def check_class(
    model: Model, run: Callable[[Model], Result], unkeyable: tuple[type[BaseException], ...]
) -> ClassResult:
    """Check or replay one class with run; a method that reaches outside or never returns is left out by name.

    unkeyable are the errors that mean tla-py can't follow what a call did; they too cost only that method.
    """
    left_out: list[tuple[str, str]] = []
    cls = getattr(model.module, model.checked_class)
    while True:
        before = _class_data(cls)
        untracked = {name: getattr(model.module, name, None) for name, _ in model.untracked}
        failure: BaseException | None = None
        with _as_it_was(model, cls), guarded(_codes(cls)) as guard:
            try:
                tracked, _ = track(model)
                if not guard.reason:
                    with tracked.untouched.watching():
                        result = run(tracked)
                    tracked.untouched.verify()
            except RefusedCallError:
                pass
            except ModelError as error:
                raise UncheckableClassError(str(error)) from error
            except unkeyable as error:
                failure = error
            changed = _changed(before, _class_data(cls))
            replaced = [name for name, value in untracked.items() if getattr(model.module, name, None) is not value]
        if changed:
            raise UncheckableClassError(f"its calls change {changed}, which every object shares")
        if replaced:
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


def _changed(before: dict[str, object], after: dict[str, object]) -> str:
    """The first of a class's own attributes that differs, or an empty string."""
    return next((name for name in {**before, **after} if before.get(name) != after.get(name)), "")


def _codes(cls: type) -> dict[types.CodeType, str]:
    return {
        inspect.unwrap(method).__code__: f"{cls.__name__}.{name}"  # type: ignore[attr-defined]
        for name, method in methods_of(cls)
    }


def _class_data(cls: type) -> dict[str, object]:
    """The class's own attributes by content: one object's call that changes them would reach into every other path."""
    found: dict[str, object] = {}
    for base in own_bases(cls):
        for name, value in vars(base).items():
            if not name.startswith("__") and not callable(value):
                with contextlib.suppress(UnsupportedValueError, TypeError):
                    found[f"{base.__name__}.{name}"] = fingerprint(value)
    return found


def own_bases(cls: type) -> list[type]:
    """The class and the ones it derives from that Python code wrote, which alone can be changed."""
    return [base for base in cls.__mro__ if base.__flags__ & HEAP_TYPE]


def put_back(cls: type, held: dict[str, object]) -> None:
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
    """What the object is called in a trace: the class's name in lower case, unless the module or Python uses it."""
    name = cls.__name__.lower()
    while hasattr(module, name) or hasattr(builtins, name):
        name = f"a_{name}"
    return name
