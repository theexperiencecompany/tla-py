"""Translate calls to built-in functions, methods of built-in types, logging and library functions.

A mixin of the translator: it uses the translator's own expression compiler for arguments and receivers,
and binds a call's arguments by the signatures in tla_py.library, refusing any call that doesn't fit one.
"""

import ast
import builtins
import re
import string
import types
import typing
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from tla_py.errors import TranslationError
from tla_py.library import (
    BUILTIN_FUNCTIONS,
    CLASS_METHODS,
    DATETIME_REPLACE,
    LOG_METHODS,
    METRIC_AMOUNT_CHECKS,
    METRIC_METHODS,
    NO_ARG,
    OUTSIDE_INPUTS,
    PATTERN_METHODS,
    READ_METHODS,
    REGEX_FUNCTIONS,
    STDLIB_LOG_KEYWORDS,
    BindingError,
    Callee,
    Param,
    bind,
    logger_kind,
    metric_kind,
    no_effect_methods,
    signature,
    string_literal,
)
from tla_py.objects import HEAP_FIELD
from tla_py.regex import compile_pattern, template

if TYPE_CHECKING:
    from tla_py.translate import _Function

# Calls that make a one-pass iterator: translated only where they are consumed at once.
ITERATORS = {builtins.enumerate, builtins.zip, builtins.reversed}
# Builtins that consume their iterable argument whole, so an iterator made in place is never seen twice.
CONSUMERS = {"list", "tuple", "set", "frozenset", "sorted", "sum", "min", "max", "any", "all", "dict"}
# Python's standard format spec: the parts an int (in base 10, 16, 8 or 2), a str or a fixed float uses.
FORMAT_SPEC = re.compile(
    r"(?:(?P<fill>.)?(?P<align>[<>=^]))?(?P<sign>[-+ ])?(?P<zero>0)?(?P<width>\d+)?(?P<grouping>[,_])?"
    r"(?:\.(?P<precision>\d+))?(?P<type>[dsf%xXob]?)"
)
IDENTITY = "LAMBDA x: x"
# Pattern methods that look for one match, from pos to endpos.
SEARCHES = ("search", "match", "fullmatch")
# Methods whose result holds the receiver's own items: with containers in the heap, those stay references.
# The names a replacement function and its match are bound to while pattern.sub(f, ...) calls f.
SUB_REPLACEMENT = "__tlapy_sub_repl__"
SUB_MATCH = "__tlapy_sub_match__"
SHARING_METHODS = frozenset({"get", "copy", "values", "items", "keys"})
SORTED = signature("iterable, /, *, key=, reverse=", "", functions="key")
EXTREME = signature("iterable, /, *, key=, default=", "", functions="key")


class _Unresolved:
    """Marks an expression whose value isn't known before the model runs."""


UNRESOLVED = _Unresolved()


class LibraryCalls:
    """Calls into Python's built-ins and libraries, for _Translator."""

    # Module-level names translated code uses only to call a logger, metric or declared no-effect method.
    library_receivers: set[str]
    # The call a statement of its own makes, whose value nothing reads.
    discarded_call: ast.expr | None

    model: Any
    state: list[str]
    function_nodes: dict[str, ast.AST]
    _expr: Callable[..., str]
    _iterated: Callable[..., str]
    _load: Callable[[str, str], str]
    _shallow: Callable[[str, str], str]
    _strict: Callable[[list[str], Callable[[list[str]], str]], str]
    _fresh: Callable[[str], str]
    _define: Callable[["_Function", str], None]

    # ----------------------------------------------------------- resolution

    def _static(self, node: ast.expr, function: "_Function", renames: dict[str, str]) -> object:
        """The object a module-level name or a dotted path from one refers to; UNRESOLVED otherwise."""
        if isinstance(node, ast.Name):
            if node.id in renames or node.id in function.locals or node.id in self.state:
                return UNRESOLVED
            if node.id in self.function_nodes:
                return UNRESOLVED
            namespace = vars(self.model.module)
            if node.id in namespace:
                return namespace[node.id]
            return getattr(builtins, node.id, UNRESOLVED)
        if isinstance(node, ast.Attribute):
            owner = self._static(node.value, function, renames)
            # Only modules and classes: an instance's attributes may change while the model runs.
            if isinstance(owner, types.ModuleType | type) and hasattr(owner, node.attr):
                return getattr(owner, node.attr)
        return UNRESOLVED

    def _module_object(self, node: ast.expr) -> object:
        """What a module-level name, or a dotted path through modules and classes, refers to; UNRESOLVED if not."""
        if isinstance(node, ast.Name):
            namespace = vars(self.model.module)
            return namespace[node.id] if node.id in namespace else getattr(builtins, node.id, UNRESOLVED)
        if isinstance(node, ast.Attribute):
            owner = self._module_object(node.value)
            if isinstance(owner, types.ModuleType | type) and hasattr(owner, node.attr):
                return getattr(owner, node.attr)
        return UNRESOLVED

    def _type_name(self, node: ast.Attribute, function: "_Function", env: str, renames: dict[str, str]) -> str | None:
        """type(x).__name__ (or __qualname__), the class's own name; None for any other attribute."""
        call = node.value
        if not (
            node.attr in ("__name__", "__qualname__")
            and isinstance(call, ast.Call)
            and self._static(call.func, function, renames) is builtins.type
            and len(call.args) == 1
            and not call.keywords
        ):
            return None
        return self._strict([self._expr(call.args[0], function, env, renames)], lambda v: f"PyTypeName({v[0]})")

    def _attribute_value(self, node: ast.Attribute, function: "_Function", renames: dict[str, str]) -> object:
        """A constant read through modules, such as math.pi, re.IGNORECASE or datetime.timezone.utc; UNRESOLVED
        for anything else, which the object translation reads."""
        root: ast.expr = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(self._static(root, function, renames), types.ModuleType):
            return UNRESOLVED
        value = self._static(node, function, renames)
        if callable(value) or isinstance(value, types.ModuleType):
            raise TranslationError(f"tla-py can't translate the attribute .{node.attr} (line {node.lineno})")
        return value

    def _library_call(
        self, node: ast.Call, function: "_Function", env: str, renames: dict[str, str], *, raw: bool = False
    ) -> str:
        """A call that is not to one of the model's own functions; raw keeps what get, copy, values and items
        return as references (see _apply)."""
        func = node.func
        if not isinstance(func, ast.Attribute):
            target = self._static(func, function, renames)
            if target is UNRESOLVED:
                raise TranslationError(f"tla-py can't translate the call to {ast.unparse(func)} (line {node.lineno})")
            return self._function_call(target, node, function, env, renames)
        owner = self._static(func.value, function, renames)
        metric = self._metric_target(func.value, function, renames)
        if metric is not None:
            return self._metric_call(node, metric, function, env, renames)
        pattern = owner if owner is not UNRESOLVED else self._unchanged_state(func.value, function, renames)
        if isinstance(pattern, re.Pattern):
            self._note_receiver(func.value)
            return self._regex_call(func.attr, pattern, node, node.args, function, env, renames)
        if isinstance(owner, types.ModuleType | type):
            return self._function_call(getattr(owner, func.attr, UNRESOLVED), node, function, env, renames)
        if owner is not UNRESOLVED and not _is_data(owner):
            kind = logger_kind(owner)
            if kind is not None:
                self._note_receiver(func.value)
                return self._log_call(node, kind, function, env, renames)
            raise TranslationError(f"tla-py can't translate the call to {ast.unparse(func)} (line {node.lineno})")
        if func.attr == "format" and isinstance(func.value, ast.Constant) and isinstance(func.value.value, str):
            return self._str_format(func.value.value, node, function, env, renames)
        if func.attr == "group":
            return self._match_group(node, function, env, renames)
        fixed = self._static_text(func.value, function, renames)
        if func.attr == "format" and isinstance(fixed, str):
            # A module-level template nothing reassigns: its fields are known before the model runs.
            return self._str_format(fixed, node, function, env, renames)
        if func.attr == "_replace" and not node.args and all(keyword.arg for keyword in node.keywords):
            # A namedtuple's _replace(field=value, ...); its fields keep the lists they hold.
            names = ", ".join(string_literal(keyword.arg) for keyword in node.keywords)  # type: ignore[arg-type]
            parts = [self._shallow(self._expr(func.value, function, env, renames, raw=True), env)]
            parts += [self._expr(keyword.value, function, env, renames, raw=True) for keyword in node.keywords]
            return self._strict(
                parts, lambda values: f"NtReplace({values[0]}, <<{names}>>, <<{', '.join(values[1:])}>>)"
            )
        callee = READ_METHODS.get(func.attr)
        if func.attr == "replace" and node.keywords and not node.args:
            callee = DATETIME_REPLACE
        if callee is None:
            raise TranslationError(f"tla-py can't translate the method .{func.attr} (line {node.lineno})")
        if func.attr in SHARING_METHODS:
            return self._apply(callee, node, func.value, function, env, renames, raw=raw)
        return self._apply(callee, node, func.value, function, env, renames)

    def _function_call(
        self, target: object, node: ast.Call, function: "_Function", env: str, renames: dict[str, str]
    ) -> str:
        name = ast.unparse(node.func)
        owner = getattr(target, "__self__", None)
        outside = OUTSIDE_INPUTS.get(f"{getattr(owner, '__name__', '')}.{getattr(target, '__name__', '')}")
        if outside is not None and isinstance(owner, type) and owner.__module__ == "datetime":
            raise TranslationError(
                f"tla-py can't translate {name}(): it reads {outside}, which a model doesn't fix (line {node.lineno})"
            )
        if target in ITERATORS:
            raise TranslationError(
                f"tla-py translates {name}(...) only where it is consumed at once: a for loop, a comprehension, "
                f"or list(), dict(), sorted() and the like (line {node.lineno})"
            )
        if target is builtins.isinstance:
            return self._isinstance(node, function, env, renames)  # type: ignore[attr-defined]
        if target is typing.cast:
            return self._cast(node, function, env, renames)
        if getattr(target, "__module__", None) == "re" and getattr(target, "__name__", "") in REGEX_FUNCTIONS:
            return self._regex_function(target.__name__, node, function, env, renames)  # type: ignore[attr-defined]
        if target is builtins.sorted:
            return self._sorted(node, function, env, renames)
        if target in (builtins.min, builtins.max):
            return self._extreme(node, target is builtins.max, function, env, renames)
        if target is builtins.dict and (node.args or node.keywords):
            return self._dict(node, function, env, renames)
        callee = _lookup(BUILTIN_FUNCTIONS, target)
        if callee is None and isinstance(owner, type) and owner.__module__ == "builtins":
            callee = CLASS_METHODS.get(f"{owner.__name__}.{getattr(target, '__name__', '')}")
        if callee is None:
            raise TranslationError(f"tla-py can't translate the call to {name}{_why_not(target)} (line {node.lineno})")
        return self._apply(callee, node, None, function, env, renames)

    def _apply(
        self,
        callee: Callee,
        node: ast.Call,
        receiver: ast.expr | None,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        *,
        raw: bool | None = None,
    ) -> str:
        """Evaluate the receiver, then the arguments in source order, then fill the callee's template.

        raw None reads the receiver as a plain value. True or False reads it one level (a dict's values keep
        their references), the result then raw, or as a plain value.
        """
        bound = self._bind(callee, node)
        sources: list[ast.expr] = [*node.args, *(keyword.value for keyword in node.keywords)]
        expressions = []
        if receiver is not None:
            expressions.append(
                self._expr(receiver, function, env, renames)
                if raw is None
                else self._shallow(self._expr(receiver, function, env, renames, raw=True), env)
            )
        # A sharing method's default is returned as it is: d.get(k, items) is items itself.
        defaults = {id(argument) for param, argument in bound if param.name == "default" and argument is not None}
        expressions += [
            self._expr(source, function, env, renames, raw=True)
            if raw is not None and id(source) in defaults
            else self._value_or_iteration(source, function, env, renames)
            for source in sources
        ]
        offset = 0 if receiver is None else 1

        def fill(values: list[str]) -> str:
            fields = {"self": values[0]} if receiver is not None else {}
            for param, argument in bound:
                if argument is None:
                    fields[param.name] = param.default
                else:
                    fields[param.name] = values[offset + next(i for i, s in enumerate(sources) if s is argument)]
            return callee.template.format(**fields)

        result = self._strict(expressions, fill)
        return self._load(result, env) if raw is False else result

    def _named(self, callee: Callee, node: ast.Call) -> dict[str, ast.expr | None]:
        """The argument bound to each parameter, by name; None for one the call leaves out."""
        return {param.name: argument for param, argument in self._bind(callee, node)}

    def _bind(self, callee: Callee, node: ast.Call) -> list[tuple[Param, ast.expr | None]]:
        try:
            return bind(callee, node)
        except BindingError as error:
            raise TranslationError(
                f"tla-py can't translate the call to {ast.unparse(node.func)} with {error} (line {node.lineno})"
            ) from error

    def _log_call(self, node: ast.Call, kind: str, function: "_Function", env: str, renames: dict[str, str]) -> str:
        """logger.info(...) and the like: the arguments run, and the call returns None and changes no state."""
        method = node.func.attr  # type: ignore[attr-defined]
        if method not in LOG_METHODS:
            raise TranslationError(f"tla-py can't translate the logger method .{method} (line {node.lineno})")
        if any(isinstance(argument, ast.Starred) for argument in node.args) or not node.args:
            raise TranslationError(f"tla-py translates a log call with its message first (line {node.lineno})")
        keywords = {keyword.arg for keyword in node.keywords}
        if kind == "stdlib" and not keywords <= STDLIB_LOG_KEYWORDS:
            raise TranslationError(
                f"tla-py translates logging keywords {', '.join(sorted(STDLIB_LOG_KEYWORDS))} only (line {node.lineno})"
            )
        if kind == "loguru" and (keywords or len(node.args) > 1):
            # loguru formats the message with str.format when given arguments, which can raise.
            raise TranslationError(f"tla-py translates a loguru call with only its message (line {node.lineno})")
        return self._no_effect_call(node, function, env, renames)

    def _state_value(self, node: ast.expr, function: "_Function", renames: dict[str, str]) -> object:
        """The initial value of a module variable the model tracks as state; UNRESOLVED for anything else."""
        if isinstance(node, ast.Name) and node.id in self.state and node.id not in function.locals | set(renames):
            return self.model.initial_states[0].get(node.id, UNRESOLVED)
        return UNRESOLVED

    def _declared_no_effect(self, node: ast.Call, function: "_Function", renames: dict[str, str]) -> bool:
        """Is this a call of a method the project declares free of effects, on a module-level object?"""
        func = node.func
        if not isinstance(func, ast.Attribute):
            return False
        owner = self._static(func.value, function, renames)
        if owner is UNRESOLVED:
            owner = self._state_value(func.value, function, renames)
        if owner is UNRESOLVED or func.attr not in no_effect_methods(self.model.path, owner):
            return False
        self._note_receiver(func.value)
        return True

    def _is_modeled(self, target: object) -> bool:
        """Does a library table or a special case translate calls to this function, instead of its source?"""
        if _lookup(BUILTIN_FUNCTIONS, target) is not None or target in ITERATORS or target is typing.cast:
            return True
        return getattr(target, "__module__", None) == "re" and getattr(target, "__name__", "") in REGEX_FUNCTIONS

    def _note_receiver(self, receiver: ast.expr) -> None:
        if isinstance(receiver, ast.Name):
            self.library_receivers.add(receiver.id)

    def _metric_target(
        self, receiver: ast.expr, function: "_Function", renames: dict[str, str]
    ) -> tuple[object, ast.Call | None] | None:
        """A Prometheus metric a call goes to: the metric, and its .labels(...) call when it is chained."""
        labels = None
        if (
            isinstance(receiver, ast.Call)
            and isinstance(receiver.func, ast.Attribute)
            and receiver.func.attr == "labels"
        ):
            labels, receiver = receiver, receiver.func.value
        metric = self._static(receiver, function, renames)
        if metric is UNRESOLVED or metric_kind(metric) is None:
            return None
        self._note_receiver(receiver)
        return metric, labels

    def _metric_call(
        self,
        node: ast.Call,
        target: tuple[object, ast.Call | None],
        function: "_Function",
        env: str,
        renames: dict[str, str],
    ) -> str:
        """metric.labels(...).inc(...) and the like: the label and amount checks the client makes; no state."""
        metric, labels = target
        method = node.func.attr  # type: ignore[attr-defined]
        names: tuple[str, ...] = tuple(getattr(metric, "_labelnames", ()))
        kind = metric_kind(metric)
        amounts = METRIC_METHODS.get((kind, method))
        if method == "labels" and labels is None and node is self.discarded_call:
            # A statement of its own: it makes the labelled series and drops it; only its checks remain.
            labels, amounts = node, ""
        if amounts is None or (labels is None) != (not names):
            raise TranslationError(f"tla-py can't translate the metric call .{method} (line {node.lineno})")
        expressions: list[str] = []
        checks: list[str] = []
        if labels is not None:
            if any(isinstance(a, ast.Starred) for a in labels.args) or any(k.arg is None for k in labels.keywords):
                raise TranslationError(f"tla-py can't translate *args in .labels (line {node.lineno})")
            given = [*labels.args, *(keyword.value for keyword in labels.keywords)]
            expressions += [self._expr(value, function, env, renames) for value in given]
            keywords = [keyword.arg for keyword in labels.keywords]
            if labels.args and keywords:
                checks.append('Err("ValueError", "Can\'t pass both *args and **kwargs")')
            elif keywords and sorted(keywords) != sorted(names):  # type: ignore[type-var]
                checks.append('Err("ValueError", "Incorrect label names")')
            elif not keywords and len(labels.args) != len(names):
                checks.append('Err("ValueError", "Incorrect label count")')
            order = [keywords.index(name) + len(labels.args) for name in names] if keywords else range(len(given))
            # The client turns each label value into a str, in label-name order.
            checks += [f"StrOf({{{index}}})" for index in order]
        bound = self._named(signature(amounts, ""), node) if labels is not node else {}
        amount = bound.get("amount") or bound.get("value")
        first_amount = len(expressions)
        if amount is not None:
            expressions.append(self._expr(amount, function, env, renames))
        check = METRIC_AMOUNT_CHECKS.get((kind, method), "PyNone")

        def build(values: list[str]) -> str:
            steps = [step.format(*values) for step in checks]
            value = values[first_amount] if amount is not None else "PyInt(1)"
            steps.append(check.format(amount=value))
            return self._strict(steps, lambda _done: "PyNone")

        return self._strict(expressions, build)

    def _no_effect_call(self, node: ast.Call, function: "_Function", env: str, renames: dict[str, str]) -> str:
        """Evaluate the arguments in order; the call itself returns None and changes nothing a model reads."""
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            raise TranslationError(f"tla-py can't translate *args or **kwargs here (line {node.lineno})")
        values = [self._expr(argument, function, env, renames) for argument in node.args]
        values += [self._expr(keyword.value, function, env, renames) for keyword in node.keywords]
        return self._strict(values, lambda _evaluated: "PyNone")

    # ------------------------------------------------------ special builtins

    def _cast(self, node: ast.Call, function: "_Function", env: str, renames: dict[str, str]) -> str:
        """typing.cast(T, value) is value: T is a type, or a string naming one, which evaluates without effect."""
        if len(node.args) != 2 or node.keywords:
            raise TranslationError(f"tla-py translates cast(type, value) only (line {node.lineno})")
        kind = node.args[0]
        root = kind.value if isinstance(kind, ast.Subscript) else kind
        is_type = isinstance(kind, ast.Constant) and isinstance(kind.value, str)
        named = self._static(root, function, renames)
        if not (
            is_type or isinstance(named, type) or getattr(named, "__module__", "") in ("typing", "typing_extensions")
        ):
            raise TranslationError(f"tla-py translates cast with a type it can name, line {node.lineno}")
        return self._expr(node.args[1], function, env, renames)

    # --------------------------------------------------------- regular expressions

    def _static_text(self, node: ast.expr, function: "_Function", renames: dict[str, str]) -> object:
        """A str or int fixed before the model runs: a literal, or a module-level name or constant."""
        if isinstance(node, ast.Constant):
            return node.value
        value = self._static(node, function, renames)
        if value is UNRESOLVED:
            value = self._unchanged_state(node, function, renames)
        return value if isinstance(value, str | int | re.Pattern) else UNRESOLVED

    def _unchanged_state(self, node: ast.expr, function: "_Function", renames: dict[str, str]) -> object:
        """A module variable no function writes and every initial state agrees on: a constant, in effect."""
        held = self._state_value(node, function, renames)
        if held is UNRESOLVED or any(node.id in written for written in self.model.writes.values()):  # type: ignore[attr-defined]
            return UNRESOLVED
        if any(state.get(node.id) != held for state in self.model.initial_states):  # type: ignore[attr-defined]
            return UNRESOLVED
        return held

    def _regex_function(
        self,
        name: str,
        node: ast.Call,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        *,
        consumed: bool = False,
    ) -> str:
        """re.search(pattern, string, flags), re.sub(pattern, repl, string, count, flags) and the rest."""
        params = REGEX_FUNCTIONS[name]
        bound = self._named(signature(params, ""), node)
        pattern = self._static_text(bound["pattern"], function, renames)  # type: ignore[arg-type]
        flags = 0 if bound.get("flags") is None else self._static_text(bound["flags"], function, renames)  # type: ignore[arg-type]
        if name == "escape":
            return self._strict([self._expr(bound["pattern"], function, env, renames)], lambda v: f"ReEscape({v[0]})")  # type: ignore[arg-type]
        if name == "compile":
            raise TranslationError(f"tla-py translates re.compile only at module level (line {node.lineno})")
        arguments = [
            bound[param.name] for param in signature(params, "").params if param.name not in ("pattern", "flags")
        ]
        call = ast.Call(func=node.func, args=[a for a in arguments if a is not None], keywords=[], lineno=node.lineno)
        if isinstance(pattern, re.Pattern) and not flags:
            return self._regex_call(name, pattern, call, call.args, function, env, renames, consumed=consumed)
        if isinstance(pattern, str) and isinstance(flags, int):
            compiled = re.compile(pattern, flags)
            return self._regex_call(name, compiled, call, call.args, function, env, renames, consumed=consumed)
        if pattern is UNRESOLVED and isinstance(flags, int):
            # A pattern the code builds: PyLib compiles it when the call runs.
            built = self._expr(bound["pattern"], function, env, renames)  # type: ignore[arg-type]
            letters = _flag_letters(flags, node.lineno)
            return self._regex_call(
                name, None, call, call.args, function, env, renames, consumed=consumed, built=(built, letters)
            )
        raise TranslationError(f"tla-py translates re.{name} with flags fixed in the code (line {node.lineno})")

    def _sub_by_function(
        self, record: str, evaluated: list[str], function: "_Function", env: str, renames: dict[str, str]
    ) -> str:
        """pattern.sub(f, string, count): each match's replacement is what f returns for it."""
        operator = self._fresh(f"{function.name}_subfn")
        replacement, match = self._fresh("srepl"), self._fresh("smatch")
        function.extra_fields += [replacement, match]
        call = ast.Call(
            func=ast.Name(id=SUB_REPLACEMENT, ctx=ast.Load()),
            args=[ast.Name(id=SUB_MATCH, ctx=ast.Load())],
            keywords=[],
        )
        inner = {**renames, SUB_REPLACEMENT: replacement, SUB_MATCH: match}
        returned = self._expr(ast.fix_missing_locations(call), function, "se", inner)
        self.recursive.append(f"{operator}(_, _, _, _)")
        # The pieces CPython joins: each non-empty stretch between matches, and each replacement that isn't None.
        self._define(
            function,
            f"{operator}(e, s, i, n) ==\n"
            f"  LET m == IF n = 0 THEN PyNone ELSE SearchFrom({record}, s, i) IN\n"
            '  IF m.t # "match" THEN PyTuple(IF i <= Len(s) THEN <<PyStr(SubSeq(s, i, Len(s)))>> ELSE <<>>)\n'
            f"  ELSE LET se == [{match} |-> m] @@ e r == {returned} IN\n"
            "       IF IsExc(r) THEN r\n"
            f"       ELSE LET rest == {operator}(e, s, m.e, n - 1) IN\n"
            "            IF IsExc(rest) THEN rest\n"
            "            ELSE PyTuple((IF i < m.b THEN <<PyStr(SubSeq(s, i, m.b - 1))>> ELSE <<>>)\n"
            '                         \\o (IF r.t = "none" THEN <<>> ELSE <<r>>) \\o rest.v)',
        )
        text, count = evaluated[1], evaluated[2] if len(evaluated) > 2 else "PyInt(0)"
        limit = f"IF Num({count}) = 0 THEN -1 ELSE Num({count})"
        return (
            f"(IF IsExc(ReArgs({record}, {text})) THEN ReArgs({record}, {text}) "
            f"ELSE IF ~IsNum({count}) THEN NotInteger({count}) "
            f'ELSE IF SearchFrom({record}, {text}.v, 1).t # "match" \\/ Num({count}) < 0 THEN {text} '
            # @@, not EXCEPT: an invariant's env is the state record, which has no such fields.
            f"ELSE SubJoin({operator}([{replacement} |-> {evaluated[0]}] @@ {env}, {text}.v, 1, {limit})))"
        )

    def _regex_call(
        self,
        method: str,
        pattern: re.Pattern[str] | None,
        node: ast.Call,
        arguments: list[ast.expr],
        function: "_Function",
        env: str,
        renames: dict[str, str],
        *,
        consumed: bool = False,
        built: tuple[str, str] | None = None,
    ) -> str:
        """pattern.search(string), pattern.sub(repl, string, count) and the rest: on a pattern fixed in the code,
        or on one built at run time, given as built, its expression and its flags as a TLA+ set of letters."""
        if method not in PATTERN_METHODS:
            raise TranslationError(f"tla-py can't translate the pattern method .{method} (line {node.lineno})")
        if method in SEARCHES:
            # pattern.match(string, pos, endpos): every argument by name, so pos is never taken for the string's.
            named = self._named(signature(PATTERN_METHODS[method], ""), node) if arguments is node.args else {}
            given = named.get("string") or arguments[0]
            start, end = named.get("pos"), named.get("endpos")
            arguments = [given, start or ast.Constant(value=0), end or ast.Constant(value=None)]
        elif node.keywords and arguments is node.args:
            bound = self._named(signature(PATTERN_METHODS[method], ""), node)
            arguments = [value for value in bound.values() if value is not None]
        record = ""
        if pattern is not None:
            compiled = compile_pattern(pattern.pattern, pattern.flags & ~re.UNICODE, node.lineno)
            if compiled.nullable and method in ("sub", "findall", "finditer", "split"):
                raise TranslationError(
                    f"tla-py doesn't translate .{method} with a pattern that can match nothing, line {node.lineno}"
                )
            record = compiled.tla
        pieces = ""
        dynamic = False
        if method == "sub":
            repl = self._static_text(arguments[0], function, renames)
            if isinstance(repl, str) and pattern is not None:
                pieces = template(repl, pattern, node.lineno)
                arguments = arguments[1:]
            else:
                # A replacement the code computes, or one for a built pattern: exact while it holds no backslash.
                dynamic = True
        values = [self._expr(argument, function, env, renames) for argument in arguments]

        def build(evaluated: list[str]) -> str:
            if dynamic:
                repl = self._fresh("rp")
                rest = build_from(evaluated[1:], f"{repl}.pieces")
                templated = f"(LET {repl} == ReplOf({evaluated[0]}) IN IF IsExc({repl}) THEN {repl} ELSE {rest})"
                if pattern is None:
                    return templated
                # A function as the replacement runs on each match, as Python calls it, left to right.
                called = self._sub_by_function(record, evaluated, function, env, renames)
                return f'(IF {evaluated[0]}.t \\in {{"fn", "bound"}} THEN {called} ELSE {templated})'
            return build_from(evaluated, pieces)

        def build_from(evaluated: list[str], pieces: str) -> str:
            text = evaluated[0]
            extra = evaluated[1] if len(evaluated) > 1 else "PyInt(0)"
            return {
                "search": f'ReSearch({record}, {text}, "search", {extra}, {evaluated[-1]})',
                "match": f'ReSearch({record}, {text}, "match", {extra}, {evaluated[-1]})',
                "fullmatch": f'ReSearch({record}, {text}, "fullmatch", {extra}, {evaluated[-1]})',
                "sub": f"ReSub({record}, {pieces}, {text}, {extra})",
                "findall": f"ReFindall({record}, {text})",
                "finditer": f"ReFinditer({record}, {text})",
                "split": f"ReSplit({record}, {text}, {extra})",
            }[method]

        if method == "finditer" and not consumed:
            raise TranslationError(f"tla-py translates finditer(...) only where a loop uses it up (line {node.lineno})")
        if built is not None:
            compiled_name = self._fresh("rx")

            def run(evaluated: list[str]) -> str:
                nonlocal record
                record = compiled_name
                rest = build(evaluated[1:])
                return (
                    f'(LET {compiled_name} == RePatternOf({evaluated[0]}, {built[1]}, "{method}") IN '
                    f"IF IsExc({compiled_name}) THEN {compiled_name} ELSE {rest})"
                )

            return self._strict([built[0], *values], run)

        return self._strict(values, build)

    def _match_group(self, node: ast.Call, function: "_Function", env: str, renames: dict[str, str]) -> str:
        """m.group(), m.group(1), m.group("name", 2) on a match."""
        if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
            raise TranslationError(f"tla-py can't translate this call to .group (line {node.lineno})")
        values = [self._expr(node.func.value, function, env, renames)]  # type: ignore[attr-defined]
        values += [self._expr(argument, function, env, renames) for argument in node.args]
        return self._strict(values, lambda v: f"MGroup({v[0]}, <<{', '.join(v[1:])}>>)")

    def _sorted(self, node: ast.Call, function: "_Function", env: str, renames: dict[str, str]) -> str:
        bound = self._named(SORTED, node)
        keyed = self._key_function(bound["key"], function, env, renames)
        reverse = bound["reverse"]
        expressions = [self._value_or_iteration(bound["iterable"], function, env, renames)]
        if reverse is not None:
            expressions.append(self._expr(reverse, function, env, renames))
        return self._strict(
            expressions,
            lambda values: (
                f"PySortedBy({values[0]}, {keyed}, "
                f"{values[1] if reverse is not None else 'PyBool(FALSE)'}, {'FALSE' if keyed == IDENTITY else 'TRUE'})"
            ),
        )

    def _extreme(self, node: ast.Call, is_max: bool, function: "_Function", env: str, renames: dict[str, str]) -> str:
        name = "max" if is_max else "min"
        if len(node.args) == 1:
            bound = self._named(EXTREME, node)
            items = [self._value_or_iteration(bound["iterable"], function, env, renames)]
            default = bound["default"]
        else:
            keywords = [keyword for keyword in node.keywords if keyword.arg == "key"]
            if len(keywords) != len(node.keywords) or any(isinstance(a, ast.Starred) for a in node.args):
                raise TranslationError(f"tla-py can't translate this call to {name} (line {node.lineno})")
            bound = {"key": keywords[0].value if keywords else None}
            items = [self._expr(argument, function, env, renames) for argument in node.args]
            default = None
        keyed = self._key_function(bound["key"], function, env, renames)
        expressions = [*items]
        if default is not None:
            expressions.append(self._expr(default, function, env, renames))

        def build(values: list[str]) -> str:
            if len(node.args) == 1:
                fallback = values[1] if default is not None else NO_ARG
                return f'PyExtremeOf({values[0]}, {keyed}, {"TRUE" if is_max else "FALSE"}, "{name}", {fallback})'
            return (
                f"PyExtremeOf(PyTuple(<<{', '.join(values)}>>), {keyed}, "
                f'{"TRUE" if is_max else "FALSE"}, "{name}", {NO_ARG})'
            )

        return self._strict(expressions, build)

    def _dict(
        self, node: ast.Call, function: "_Function", env: str, renames: dict[str, str], *, raw: bool = False
    ) -> str:
        """dict(pairs) or dict(mapping), then dict(..., key=value) keywords in order.

        raw: the copy holds the values themselves, as Python's shallow copy does: dict(table) shares its lists.
        """
        if len(node.args) > 1 or any(isinstance(a, ast.Starred) for a in node.args):
            raise TranslationError(f"tla-py can't translate this call to dict (line {node.lineno})")
        if any(keyword.arg is None for keyword in node.keywords):
            raise TranslationError(f"tla-py can't translate dict(**...) (line {node.lineno})")
        expressions = [
            self._iterated(argument, function, env, renames)
            if raw
            else self._value_or_iteration(argument, function, env, renames)
            for argument in node.args
        ]
        expressions += [self._expr(keyword.value, function, env, renames, raw=raw) for keyword in node.keywords]

        def build(values: list[str]) -> str:
            result = f"DictFrom({values[0]})" if node.args else "PyDict(<<>>, <<>>)"
            for keyword, value in zip(node.keywords, values[len(node.args) :], strict=True):
                result = f'DictSet({result}, PyStr("{keyword.arg}"), {value})'
            return result

        return self._strict(expressions, build)

    def _key_function(self, node: ast.expr | None, function: "_Function", env: str, renames: dict[str, str]) -> str:
        """A key= argument as a TLA+ LAMBDA from a value to its key, or an exception."""
        if node is None or (isinstance(node, ast.Constant) and node.value is None):
            return IDENTITY
        if isinstance(node, ast.Lambda):
            arguments = node.args
            if (
                len(arguments.args) != 1
                or arguments.vararg
                or arguments.kwarg
                or arguments.kwonlyargs
                or arguments.posonlyargs
                or arguments.defaults
            ):
                raise TranslationError(f"tla-py translates a key lambda of one parameter (line {node.lineno})")
            operator = self._fresh(f"{function.name}_key")
            field_name = f"k{operator}_{arguments.args[0].arg}"
            function.extra_fields.append(field_name)
            body = self._expr(node.body, function, "kb", {**renames, arguments.args[0].arg: field_name})
            self._define(function, f"{operator}(e, x) == LET kb == [e EXCEPT !.{field_name} = x] IN {body}")
            return f"LAMBDA x: {operator}({env}, x)"
        target = self._static(node, function, renames)
        if target is builtins.len:
            return "LAMBDA x: PyLen(x)"
        callee = _lookup(BUILTIN_FUNCTIONS, target)
        if callee is not None and len([p for p in callee.params if not p.optional]) <= 1 and callee.params:
            first = callee.params[0].name
            fields = {param.name: param.default for param in callee.params} | {first: "x"}
            return "LAMBDA x: " + callee.template.format(**fields)
        raise TranslationError(f"tla-py can't translate the key function {ast.unparse(node)} (line {node.lineno})")

    def _str_format(
        self, template: str, node: ast.Call, function: "_Function", env: str, renames: dict[str, str]
    ) -> str:
        """ "...".format(...) on a literal: its fields are parsed here, as str.format parses them at run time."""
        line = node.lineno
        if any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords):
            raise TranslationError(f"tla-py can't translate str.format with *args or **kwargs (line {line})")
        try:
            pieces = list(string.Formatter().parse(template))
        except ValueError as error:
            raise TranslationError(f"tla-py can't translate this format string: {error} (line {line})") from error
        names = [keyword.arg for keyword in node.keywords]
        expressions = [self._expr(argument, function, env, renames) for argument in node.args]
        expressions += [self._expr(keyword.value, function, env, renames) for keyword in node.keywords]
        automatic = 0
        numbering = set()
        plan: list[tuple[str, int | str | None, str | None, str]] = []
        for literal, field, spec, conversion in pieces:
            if field is None:
                plan.append((literal, None, None, ""))
                continue
            if field == "":
                numbering.add("auto")
                key: int | str = automatic
                automatic += 1
            elif field.isdigit():
                numbering.add("manual")
                key = int(field)
            elif field.isidentifier():
                key = field
            else:
                raise TranslationError(f"tla-py can't translate the format field {{{field}}} (line {line})")
            if spec and "{" in spec:
                raise TranslationError(f"tla-py translates only a fixed format spec (line {line})")
            plan.append((literal, key, conversion, spec or ""))
        if numbering == {"auto", "manual"}:
            raise TranslationError(f"this format string mixes {{}} and {{0}} fields, which raises (line {line})")

        def build(values: list[str]) -> str:
            parts = []
            for literal, key, conversion, spec in plan:
                if literal:
                    parts.append(f"PyStr({string_literal(literal)})")
                if key is None:
                    continue
                if isinstance(key, int):
                    if key >= len(node.args):
                        parts.append(
                            f'Err("IndexError", "Replacement index {key} out of range for positional args tuple")'
                        )
                        continue
                    value = values[key]
                elif key in names:
                    value = values[len(node.args) + names.index(key)]
                else:
                    parts.append(f'Err("KeyError", {string_literal(repr(key))})')
                    continue
                parts.append(self._format_field(value, conversion, spec, line))
            return self._strict(
                parts, lambda texts: "PyStr(" + " \\o ".join([f"{text}.v" for text in texts] or ['""']) + ")"
            )

        return self._strict(expressions, build)

    def _format_field(self, value: str, conversion: str | None, spec: str, line: int) -> str:
        """The str one replacement field makes of an evaluated value: conversion, then format spec."""
        converter = {None: None, "s": "StrOf", "r": "ReprOf"}.get(conversion, "?")
        if converter == "?":
            raise TranslationError(f"tla-py can't translate the !{conversion} conversion (line {line})")
        match = FORMAT_SPEC.fullmatch(spec)
        if match is None:
            raise TranslationError(f"tla-py can't translate the format spec {spec!r} (line {line})")
        record = _spec_record(match)
        if converter is None:
            return f"FormatValue({value}, {record})"
        converted = self._fresh("s")
        return (
            f"(LET {converted} == {converter}({value}) IN "
            f"IF IsExc({converted}) THEN {converted} ELSE FormatValue({converted}, {record}))"
        )

    def _sort_operator(
        self, call: ast.Call, function: "_Function", env: str, renames: dict[str, str]
    ) -> tuple[Callable[[list[str]], str], ast.Call]:
        """list.sort(key=..., reverse=...): the operator, and the call left with reverse as its one argument."""
        bound = self._named(signature("*, key=, reverse=", ""), call)
        keyed = self._key_function(bound["key"], function, env, renames)
        if keyed == IDENTITY:
            # Items that refer to lists compare by what the lists hold.
            keyed = f"LAMBDA x: Load({env}.{HEAP_FIELD}, x)"
        reverse = bound["reverse"] if bound["reverse"] is not None else ast.Constant(value=False)
        return (
            lambda values: f"MSort({values[0]}, {keyed}, {values[1]})",
            ast.Call(func=call.func, args=[reverse], keywords=[], lineno=call.lineno),
        )

    def _slice(
        self,
        value: ast.expr,
        key: ast.Slice,
        function: "_Function",
        env: str,
        renames: dict[str, str],
        *,
        raw: bool = False,
    ) -> str:
        """c[lo:hi:step], evaluated in Python's order: the container, then lo, hi and step. A slice is a new
        container of the same items: raw keeps them references."""
        bounds = [key.lower, key.upper, key.step]
        container = self._shallow(self._expr(value, function, env, renames, raw=True), env)
        expressions = [container] + [
            "PyNone" if part is None else self._expr(part, function, env, renames) for part in bounds
        ]
        result = self._strict(
            expressions, lambda values: f"GetSlice({values[0]}, {values[1]}, {values[2]}, {values[3]})"
        )
        return result if raw else self._load(result, env)

    def _formatted(
        self, part: ast.FormattedValue, function: "_Function", env: str, renames: dict[str, str], line: int
    ) -> str:
        """One {value!conversion:spec} field of an f-string, as a str or an exception."""
        inner = self._expr(part.value, function, env, renames)
        conversion = {-1: None, 115: "s", 114: "r"}.get(part.conversion, "a")
        spec = part.format_spec
        if spec is not None and not (
            isinstance(spec, ast.JoinedStr) and all(isinstance(v, ast.Constant) for v in spec.values)
        ):
            raise TranslationError(f"tla-py translates only a fixed format spec (line {line})")
        text = "" if spec is None else "".join(str(v.value) for v in spec.values)  # type: ignore[attr-defined]
        if not text and conversion in (None, "s", "r") and (self.has_hook("__str__") or self.has_hook("__repr__")):
            # {x} and {x!r} of an object run its __str__ or __repr__, as str() and repr() do.
            text_of = repr if conversion == "r" else str
            return self._strict([inner], lambda values: self._text_or_type(text_of, values[0], env, line))
        return self._strict([inner], lambda values: self._format_field(values[0], conversion, text, line))

    # ------------------------------------------------------------- iteration

    def _value_or_iteration(self, node: ast.expr, function: "_Function", env: str, renames: dict[str, str]) -> str:
        """An argument a callee iterates once; an enumerate(), zip() or reversed() made right there is allowed."""
        source = self._iteration_source(node, function, env, renames)
        return source if source is not None else self._expr(node, function, env, renames)

    def _iteration_source(
        self, node: ast.expr, function: "_Function", env: str, renames: dict[str, str], *, shallow: bool = False
    ) -> str | None:
        """The items of an enumerate(), zip() or reversed() call as a tuple; None for any other expression.

        shallow: for a loop, whose items keep their references (see _iterated).
        """
        if not isinstance(node, ast.Call) or any(isinstance(a, ast.Starred) for a in node.args):
            return None

        def items(source: ast.expr) -> str:
            if shallow:
                return self._iterated(source, function, env, renames)
            return self._value_or_iteration(source, function, env, renames)

        target = self._static(node.func, function, renames)
        if target is builtins.enumerate:
            bound = self._named(signature("iterable, start=", ""), node)
            parts = [items(bound["iterable"])]
            if bound["start"] is not None:
                parts.append(self._expr(bound["start"], function, env, renames))
            return self._strict(
                parts, lambda values: f"PyEnumerate({values[0]}, {values[1] if len(values) > 1 else 'PyInt(0)'})"
            )
        if target is builtins.zip:
            strict = [keyword for keyword in node.keywords if keyword.arg == "strict"]
            if len(strict) != len(node.keywords):
                raise TranslationError(f"tla-py can't translate these keywords of zip (line {node.lineno})")
            parts = [items(argument) for argument in node.args]
            if strict:
                parts.append(self._expr(strict[0].value, function, env, renames))
            count = len(node.args)
            return self._strict(
                parts,
                lambda values: (
                    f"PyZip(<<{', '.join(values[:count])}>>, {'Truthy(' + values[count] + ')' if strict else 'FALSE'})"
                ),
            )
        if isinstance(node.func, ast.Attribute) and node.func.attr == "finditer":
            owner = self._static(node.func.value, function, renames)
            if isinstance(owner, re.Pattern):
                self._note_receiver(node.func.value)
                return self._regex_call("finditer", owner, node, node.args, function, env, renames, consumed=True)
            if owner is re:
                return self._regex_function("finditer", node, function, env, renames, consumed=True)
        if target is builtins.reversed:
            bound = self._named(signature("sequence, /", ""), node)
            sequence = self._iterated(bound["sequence"], function, env, renames) if shallow else None
            return self._strict(
                [sequence or self._expr(bound["sequence"], function, env, renames)],
                lambda values: f"PyReversed({values[0]})",
            )
        return None


# The flags a pattern built at run time may carry, as the letters PyLib's compiler reads.
FLAG_LETTERS = {re.ASCII: "a", re.IGNORECASE: "i", re.MULTILINE: "m", re.DOTALL: "s", re.UNICODE: "u"}


def _flag_letters(flags: int, line: int) -> str:
    """The TLA+ set of flag letters for flags fixed in the code; a flag PyLib's compiler lacks is refused."""
    letters = [letter for flag, letter in FLAG_LETTERS.items() if flags & flag]
    if flags & ~sum(FLAG_LETTERS):
        raise TranslationError(
            f"tla-py translates a pattern built at run time only with the flags A, I, M, S (line {line})"
        )
    return "{" + ", ".join(f'"{letter}"' for letter in letters) + "}"


def _why_not(target: object) -> str:
    """Why a library callable isn't translated from its source, when there is a reason to give."""
    if isinstance(target, types.BuiltinFunctionType | types.BuiltinMethodType):
        name = getattr(target, "__qualname__", target)
        return f": {name} is implemented in C, which tla-py models only for the calls it lists"
    if isinstance(target, type):
        return f": {target.__module__}.{target.__qualname__} is a class from another module, not translated yet"
    return ""


def _is_data(value: object) -> bool:
    """A value tla-py holds as data: None, bool, int, str and containers of them."""
    if value is None or isinstance(value, bool | int | str):
        return True
    if isinstance(value, list | tuple | set | frozenset):
        return all(_is_data(item) for item in value)
    if isinstance(value, dict):
        return all(_is_data(key) and _is_data(item) for key, item in value.items())
    return False


def _lookup(table: dict[object, Any], target: object) -> Any:
    """table[target], for a target that may not be hashable."""
    try:
        return table.get(target)
    except TypeError:
        return None


def _spec_record(match: re.Match[str]) -> str:
    """The parsed fields of a format spec, as the record FormatValue takes."""
    fields = match.groupdict()
    return (
        f"[fill |-> {string_literal(fields['fill'] or '')}, align |-> {string_literal(fields['align'] or '')}, "
        f"sign |-> {string_literal(fields['sign'] or '')}, zero |-> {'TRUE' if fields['zero'] else 'FALSE'}, "
        f"width |-> {int(fields['width'] or 0)}, grouping |-> {string_literal(fields['grouping'] or '')}, "
        f"precision |-> {int(fields['precision']) if fields['precision'] is not None else -1}, "
        f"type |-> {string_literal(fields['type'])}]"
    )
