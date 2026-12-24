"""Objects, records, decorators and keywords: what tla-py lists, calls and translates, and that TLC agrees."""

import copy
import dataclasses
import enum
import json
import typing
from pathlib import Path
from typing import Annotated, NotRequired, TypedDict

import annotated_types
import attrs
import pytest
import typing_extensions
from pydantic import BaseModel, Field, model_validator

from tla_py.callables import CallKind
from tla_py.checker import check
from tla_py.cli import main
from tla_py.crosscheck import find_differences
from tla_py.domains import UnlistableTypeError, list_values
from tla_py.fingerprint import fingerprint
from tla_py.model import load_model
from tla_py.tlc import run_tlc
from tla_py.translate import TranslationError, explain, translate
from tla_py.verdict import Outcome

MODELS = Path(__file__).parent / "models"
SETTINGS = {"is_strict_throws": False, "should_check_deadlock": False, "max_states": 10_000}


class Color(enum.Enum):
    RED = 1
    BLUE = 2


class Inner(BaseModel):
    color: Color
    count: int = Field(ge=0, le=10)


class Outer(BaseModel):
    inner: Inner | None = None
    code: str = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def no_bb(self) -> "Outer":
        if self.code == "bb":
            raise ValueError("bb is reserved")
        return self


class Node(BaseModel):
    children: list["Node"]


class Wide(BaseModel):
    a: list[int]
    b: list[int]
    c: list[int]


class Patch(TypedDict):
    on: bool
    size: NotRequired[Annotated[int, annotated_types.Interval(ge=1, le=2)]]


@attrs.define
class Settings:
    enabled: bool
    _retries: int = 0


def test_pydantic_fields_take_their_constraints_and_boundaries():
    counts = sorted({inner.count for inner in list_values(Inner)})
    assert counts == [0, 1, 2, 3, 9, 10]


def test_a_model_validator_rejects_combinations_no_caller_can_pass():
    codes = {outer.code for outer in list_values(Outer)}
    assert codes == {"aa"}
    assert any(outer.inner is None for outer in list_values(Outer))


def test_a_model_that_contains_itself_is_refused_by_name():
    with pytest.raises(UnlistableTypeError, match=r"Node\.children: Node, which contains itself"):
        list_values(Node)


def test_a_model_too_wide_is_tried_with_values_spread_over_every_field():
    notes: list[str] = []
    made = list_values(Wide, notes)
    assert len(made) == 500
    assert notes == ["Wide takes 500 combinations of the values its parts could, a sample"]
    # Every one of the 400 lists a field can hold is in the sample.
    assert {len({tuple(getattr(item, name)) for item in made}) for name in ("a", "b", "c")} == {400}


def test_typeddict_optional_keys_may_be_absent_and_annotated_bounds_apply():
    assert list_values(Patch) == [
        {"on": False, "size": 1},
        {"on": False, "size": 2},
        {"on": False},
        {"on": True, "size": 1},
        {"on": True, "size": 2},
        {"on": True},
    ]


def test_attrs_and_bound_type_variables_are_listed():
    assert {(settings.enabled, settings._retries) for settings in list_values(Settings)} >= {(True, 0), (False, 3)}
    assert list_values(typing.TypeVar("T", bound=bool)) == [False, True]


def test_an_unlistable_field_with_a_default_takes_only_its_default_and_says_so():
    @dataclasses.dataclass
    class Job:
        done: bool
        handler: typing.Any = None

    notes: list[str] = []
    assert [job.handler for job in list_values(Job, notes)] == [None, None]
    assert notes == ["Job.handler takes only its default: Any, whose values tla-py can't list"]


def test_decorated_functions_are_called_through_what_their_decorator_exposes():
    model = load_model(MODELS / "decorated" / "model.py")
    kinds = {name: target.kind for name, target in model.targets.items()}
    assert kinds == {
        "bump": CallKind.PLAIN,
        "cached_square": CallKind.CACHE,
        "forwarded": CallKind.IDENTITY,
        "logged_add": CallKind.WRAPPER,
        "tool_add": CallKind.HOLDER,
        "count_is_small": CallKind.PLAIN,
    }
    assert dict(model.not_functions) == {"Limit": "Limit is a class, not a function"}
    reasons = explain(model)
    assert reasons["forwarded"] is None
    assert reasons["tool_add"] is None
    assert "wrapped by the function tests.models.decorated.decorators.logged.<locals>.wrapper" in str(
        reasons["logged_add"]
    )


def test_variadic_parameters_get_tuples_and_dicts_of_their_type():
    model = load_model(MODELS / "decorated" / "model.py")
    bump = next(action for action in model.actions if action.name == "bump")
    assert ((1, 1), {"a": True}) in bump.argument_lists
    assert bump.label(((1,), {"b": False})) == "bump(1, b=False)"


def test_fingerprint_tells_one_shared_object_from_two_equal_copies():
    @dataclasses.dataclass
    class Box:
        value: int

    shared = Box(1)
    assert fingerprint({"a": shared, "b": shared}) != fingerprint({"a": Box(1), "b": Box(1)})
    assert fingerprint({"a": shared, "b": shared}) == fingerprint(copy.deepcopy({"a": shared, "b": shared}))


@pytest.mark.parametrize(
    ("name", "outcome"),
    [
        ("shared_account", Outcome.INVARIANT),
        ("pydantic_orders", Outcome.INVARIANT),
        ("frozen_point", Outcome.INVARIANT),
        ("methods_and_kwargs", Outcome.INVARIANT),
        ("hoisted", Outcome.PASSED),
        ("super_calls", Outcome.INVARIANT),
        ("dunders", Outcome.INVARIANT),
    ],
)
def test_tlc_agrees_with_python_on_objects(name: str, outcome: Outcome, tmp_path: Path):
    model = load_model(MODELS / "objects" / f"{name}.py")
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path).result
    assert find_differences(model, direct, tlc) == []
    assert direct.outcome is outcome


def test_two_names_for_one_object_see_each_others_changes():
    """Regression: initial state was deep-copied name by name, so two names for one object became two objects."""
    model = load_model(MODELS / "objects" / "shared_account.py")
    result = check(model, **SETTINGS)
    assert result.message == "Invariant total_small is violated."


def test_explain_keeps_stdout_one_json_line_per_file_when_a_module_prints(tmp_path: Path, capsys):
    """Regression (GAIA scan): a module that printed while imported broke the scan's JSON lines."""
    source = tmp_path / "noisy.py"
    source.write_text('print("loading")\n\n\ndef ok() -> bool:\n    return True\n')
    monkeypatch_argv = ["tla-py", "--explain", str(source)]
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sys.argv", monkeypatch_argv)
        main()
    captured = capsys.readouterr()
    assert [json.loads(line)["translates"] for line in captured.out.splitlines()] == [{"ok": None}]
    assert "loading" in captured.err


def test_a_pattern_none_of_the_fixed_strings_meet_gets_strings_built_from_it():
    class Trigger(BaseModel):
        name: str = Field(pattern=r"^(?:calendar_created|mail_new)$")
        code: str = Field(pattern=r"^\d{3}-[a-z]+$")

    assert {(trigger.name, trigger.code) for trigger in list_values(Trigger)} == {
        ("calendar_created", "000-a"),
        ("mail_new", "000-a"),
    }


def test_a_typing_extensions_typeddict_is_a_record_too():
    class Options(typing_extensions.TypedDict, total=False):
        tags: list[bool]
        handler: typing.Any

    values = list_values(Options)
    assert {} in values
    assert {"tags": [True]} in values
    assert all("handler" not in value for value in values)


def test_attributes_of_an_imported_object_nothing_changes_are_constants(tmp_path: Path, monkeypatch):
    (tmp_path / "configured_settings.py").write_text(
        "class Config:\n    def __init__(self) -> None:\n        self.limit = 2\n\n\nconfig = Config()\n"
    )
    source = tmp_path / "configured.py"
    source.write_text(
        "from configured_settings import config\n\ncount = 0\n\n\n"
        "def bump() -> None:\n    global count\n    if count < config.limit:\n        count += 1\n\n\n"
        "def bounded() -> bool:\n    return count <= config.limit\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    model = load_model(source)
    assert explain(model) == {"bump": None, "bounded": None}
    direct = check(model, **SETTINGS)
    tlc = run_tlc(model, translate(model, **SETTINGS), is_strict_throws=False, workdir=tmp_path / "tlc").result
    assert find_differences(model, direct, tlc) == []
    assert direct.distinct == 3


def _write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(source)
    return path


def test_kwargs_never_repeat_a_named_parameter(tmp_path: Path):
    """Review: **extra once listed the key a, so step(a, a=...) raised TypeError before the body ran."""
    model = load_model(_write(tmp_path, "kw", "def step(a: bool, **extra: bool) -> None:\n    pass\n"))
    assert all("a" not in arguments[1] for arguments in model.actions[0].argument_lists)
    assert check(model, **SETTINGS).outcome is Outcome.PASSED


def test_a_wrapper_that_calls_another_function_is_not_a_pass_through(tmp_path: Path, monkeypatch):
    (tmp_path / "swap_decorators.py").write_text(
        "import functools\n\n\ndef _other(*args, **kwargs):\n    return False\n\n\n"
        "def swap(func):\n    other = _other\n\n    @functools.wraps(func)\n    def wrapper(*args, **kwargs):\n"
        "        return other(*args, **kwargs)\n\n    return wrapper\n"
    )
    source = _write(
        tmp_path, "swapped", "from swap_decorators import swap\n\n\n@swap\ndef rule() -> bool:\n    return True\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    model = load_model(source)
    assert model.targets["rule"].kind is CallKind.WRAPPER


def test_a_cache_inside_a_pass_through_wrapper_is_still_bypassed(tmp_path: Path, monkeypatch):
    (tmp_path / "same_decorators.py").write_text(
        "import functools\n\n\ndef same(func):\n    @functools.wraps(func)\n    def wrapper(*args, **kwargs):\n"
        "        return func(*args, **kwargs)\n\n    return wrapper\n"
    )
    source = _write(
        tmp_path,
        "cached_rule",
        "import functools\n\nfrom same_decorators import same\n\nn = 0\n\n\n@same\n@functools.cache\n"
        "def read() -> int:\n    return n\n",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    model = load_model(source)
    target = model.targets["read"]
    assert target.kind is CallKind.CACHE
    assert target.call is target.definition


def test_a_validator_that_changes_an_argument_does_not_change_the_next_combination():
    class Tagged(BaseModel):
        tags: list[bool]
        flag: bool

        @model_validator(mode="before")
        @classmethod
        def add_tag(cls, data: dict) -> dict:
            data["tags"].append(True)
            return data

    values = list_values(Tagged)
    assert Tagged.model_construct(tags=[True], flag=True) in values


def test_an_augmented_global_whose_value_changes_it_is_refused(tmp_path: Path):
    """Review: n += bump() read n after bump() ran; Python reads it before."""
    model = load_model(
        _write(
            tmp_path,
            "aug",
            "n = 0\n\n\ndef _bump() -> int:\n    global n\n    n = 2\n    return 1\n\n\n"
            "def step() -> None:\n    global n\n    if n == 0:\n        n += _bump()\n",
        )
    )
    with pytest.raises(TranslationError, match="augmented assignment"):
        translate(model, **SETTINGS)


def test_a_function_with_too_many_argument_lists_is_called_with_some_of_them(tmp_path: Path):
    model = load_model(
        _write(tmp_path, "wide_args", "def step(flags: list[bool], counts: list[int], on: bool) -> None:\n    pass\n")
    )
    (step,) = model.actions
    assert (len(step.argument_lists), step.is_sampled) == (500, True)
    assert {len({repr(chosen[position]) for chosen in step.argument_lists}) for position in range(3)} == {15, 400, 2}
    assert model.notes["step"] == ("with 500 of the 12,000 argument lists its parameters make, a sample",)
    with pytest.raises(TranslationError, match="too many argument lists to try them all"):
        translate(model, is_strict_throws=False, should_check_deadlock=False, max_states=10)


def test_a_set_of_objects_reached_after_a_step_is_a_reported_limit(tmp_path: Path, capsys):
    """Review: fingerprinting a successor that holds a set of objects crashed the checker."""
    source = _write(
        tmp_path,
        "object_set",
        "class Key:\n    pass\n\n\nkeys = set()\n\n\ndef add() -> None:\n    if not keys:\n        keys.add(Key())\n",
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("sys.argv", ["tla-py", "--engine", "python", str(source)])
        with pytest.raises(SystemExit) as exited:
            main()
    assert exited.value.code == 3
    assert "a set of objects, whose order is hash order, in the state add() reaches" in capsys.readouterr().out
