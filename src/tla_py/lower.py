"""Lower an async function to TLA+ blocks: each suspension point ends a block, as PlusCal labels do.

A block is a run of sync statements, translated by the expression translator, then a
terminator: a jump, a branch, a loop step, an await on another async function, a sleep,
or a lock acquire. A block's context (the enclosing try, handler, finally, loop, lock and
hoisted temporaries, innermost first) says where return, raise, break and continue go.
Values Python keeps on a suspended frame's stack (a for loop's iterator, an operand
evaluated before an await, the exception an except clause handles) become hidden fields
of the frame, bound exactly while Python's stack holds them, so both engines key a
suspended task by the same information.
"""

import ast
import asyncio
import itertools
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from tla_py.generators import is_async_generator, own_nodes
from tla_py.objects import HEAP_FIELD

if TYPE_CHECKING:
    from tla_py.translate import _Function, _Translator

TEMP_PREFIX = "__tla_t"
# The hidden field that holds a finally block's pending way out: a record, not a value.
PENDING = "h_pf"
CONTROLS = ("raise", "return", "break", "continue")
# The hidden field of an async generator's frame that refers to the generator object holding it.
AGEN_SELF = "h_self"


class LoweringError(Exception):
    """Raised as TranslationError by the translator; kept separate so this module has no import cycle."""


@dataclass(frozen=True)
class _TryExcept:
    dispatch: str


@dataclass(frozen=True)
class _Handler:
    saved: str
    name_field: str | None


@dataclass(frozen=True)
class _Finally:
    label: str
    pending: str


@dataclass(frozen=True)
class _Loop:
    on_break: str
    on_continue: str
    iterator: str | None


@dataclass(frozen=True)
class _With:
    lock: str


@dataclass(frozen=True)
class _Temps:
    fields: tuple[str, ...]


Context = tuple[_TryExcept | _Handler | _Finally | _Loop | _With | _Temps, ...]


@dataclass
class Lowered:
    """Every block of every async function, and what the task machinery needs to know about them."""

    blocks: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    entries: dict[str, str] = field(default_factory=dict)
    waits: dict[str, str] = field(default_factory=dict)
    # Each async function's labels: a suspended frame's pc says whose locals it holds.
    function_labels: dict[str, list[str]] = field(default_factory=dict)
    # The async functions that are async generators.
    generators: list[str] = field(default_factory=list)


def has_await(node: ast.AST) -> bool:
    """True when a statement or expression awaits or enters an async block anywhere inside it."""
    return any(isinstance(sub, ast.Await | ast.AsyncWith | ast.AsyncFor) for sub in ast.walk(node))


def suspends(node: ast.AST) -> bool:
    """True when a statement awaits, or yields from the async generator it is in: a point where the frame stops."""
    return has_await(node) or any(isinstance(sub, ast.Yield) for sub in ast.walk(node))


class AsyncLowering:
    """Lower each async function of a model into labelled TLA+ blocks."""

    def __init__(self, translator: "_Translator", locks: frozenset[str]) -> None:
        self.t = translator
        self.locks = locks
        self.out = Lowered()
        self.counter = itertools.count(1)
        self.function: _Function | None = None

    # --------------------------------------------------------------- function

    @property
    def current(self) -> "_Function":
        """The function being lowered."""
        if self.function is None:
            raise LoweringError("tla-py lowered a block outside any function")
        return self.function

    def lower(self, function: "_Function") -> None:
        self.function = function
        if is_async_generator(function.node):
            self._refuse_yields_outside_statements(function.node)
            function.extra_fields.append(AGEN_SELF)
            self.out.generators.append(function.name)
        end = self._reserve("end")
        self._emit(end, [], (), ("end",))
        first = self._sequence(function.node.body, (), end)
        entry = entry_label(function.name)
        self.out.labels.append(entry)
        self.out.function_labels[function.name].append(entry)
        self._emit(entry, [], (), ("goto", first, ()))
        self.out.entries[function.name] = entry

    def _reserve(self, hint: str) -> str:
        label = f"{self.current.name}_{hint}{next(self.counter)}"
        self.out.labels.append(label)
        self.out.function_labels.setdefault(self.current.name, []).append(label)
        return label

    def _hidden(self, kind: str) -> str:
        name = f"h_{kind}{next(self.counter)}"
        self.current.extra_fields.append(name)
        return name

    def _temp(self) -> str:
        name = f"{TEMP_PREFIX}{next(self.counter)}"
        self.current.locals.add(name)
        return name

    @property
    def is_generator(self) -> bool:
        return self.current.name in self.out.generators

    def _refuse_yields_outside_statements(self, node: ast.AsyncFunctionDef) -> None:
        statements = {id(sub.value) for sub in own_nodes(node) if isinstance(sub, ast.Expr)}
        for sub in own_nodes(node):
            if isinstance(sub, ast.Yield) and id(sub) not in statements:
                raise self._error("tla-py translates yield in an async generator only as a statement, `yield x`", sub)
            if isinstance(sub, ast.Try) and any(
                isinstance(inner, ast.Yield) for final in sub.finalbody for inner in ast.walk(final)
            ):
                raise self._error("tla-py doesn't translate yield inside a finally block", sub)

    def _error(self, message: str, node: ast.AST) -> LoweringError:
        return LoweringError(f"{message} in {self.current.name} (line {getattr(node, 'lineno', '?')})")

    # -------------------------------------------------------------- sequences

    def _sequence(self, statements: list[ast.stmt], context: Context, after: str) -> str:
        label = after
        plain: list[ast.stmt] = []
        for statement in reversed(statements):
            if not suspends(statement):
                plain.insert(0, statement)
                continue
            if plain:
                label = self._plain(plain, context, label)
                plain = []
            label = self._statement(statement, context, label)
        if plain:
            label = self._plain(plain, context, label)
        return label

    def _plain(self, statements: list[ast.stmt], context: Context, after: str) -> str:
        label = self._reserve("b")
        self._emit(label, statements, context, ("goto", after, ()))
        return label

    def _statement(self, statement: ast.stmt, context: Context, after: str) -> str:
        match statement:
            case ast.AsyncWith():
                return self._async_with(statement, context, after)
            case ast.If():
                return self._if(statement, context, after)
            case ast.While():
                return self._while(statement, context, after)
            case ast.For():
                return self._for(statement, context, after)
            case ast.Try():
                return self._try(statement, context, after)
            case ast.AsyncFor():
                return self._async_for(statement, context, after)
            case ast.Expr(value=ast.Yield(value=value)):
                if value is not None and has_await(value):
                    raise self._error(
                        "tla-py can't translate an await inside yield; await into a variable first", statement
                    )
                label = self._reserve("y")
                self._emit(label, [], context, ("yield", value, after))
                return label
            case ast.Assign() | ast.AnnAssign() | ast.AugAssign() | ast.Expr() | ast.Return() | ast.Assert():
                return self._simple(statement, context, after)
            case ast.Raise():
                return self._simple(statement, context, after)
        raise self._error(f"tla-py can't translate an await inside {type(statement).__name__}", statement)

    def _with_prelude(self, prelude: list[ast.stmt], context: Context, after: str) -> str:
        label = after
        for statement in reversed(prelude):
            if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Await):
                label = self._await(statement, context, label)
            else:
                label = self._plain([statement], context, label)
        return label

    # ---------------------------------------------------------------- simple

    def _simple(self, statement: ast.stmt, context: Context, after: str) -> str:
        hoister = _Hoister(self)
        final = hoister.statement(statement)
        temps = tuple(f"l_{name}" for name in hoister.temps)
        inner: Context = (_Temps(temps), *context)
        label = self._reserve("s")
        self._emit(label, [final] if final is not None else [], inner, ("goto", after, temps))
        return self._with_prelude(hoister.prelude, inner, label)

    def _await(self, statement: ast.Assign, context: Context, resume: str) -> str:
        target = statement.targets[0]
        if not isinstance(target, ast.Name) or not isinstance(statement.value, ast.Await):
            raise self._error("tla-py expected a hoisted await", statement)
        call = statement.value.value
        label = self._reserve("a")
        into = f"l_{target.id}"
        if not isinstance(call, ast.Call) or call.keywords:
            raise self._error(f"tla-py can't schedule `await {ast.unparse(call)}`", statement)
        if isinstance(call.func, ast.Name) and isinstance(
            self.t.function_nodes.get(call.func.id), ast.AsyncFunctionDef
        ):
            self._emit(label, [], context, ("call", call.func.id, call, into, resume))
            return label
        if self._resolve(call.func) is asyncio.sleep:
            if not 1 <= len(call.args) <= 2:
                raise self._error("tla-py translates asyncio.sleep(delay) and asyncio.sleep(delay, result)", call)
            self._emit(label, [], context, ("sleep", call, into, resume))
            return label
        raise self._error(
            f"tla-py can't schedule `await {ast.unparse(call)}`: it awaits only asyncio.sleep, async with on a "
            "module-level asyncio.Lock, and the module's own async functions. Model an external service as a "
            "sync function",
            statement,
        )

    def _resolve(self, node: ast.expr) -> object:
        module = self.t.model.module
        if isinstance(node, ast.Name):
            return getattr(module, node.id, None)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            owner = getattr(module, node.value.id, None)
            return getattr(owner, node.attr, None) if owner is asyncio else None
        return None

    # -------------------------------------------------------------- compound

    def _test(self, test: ast.expr, context: Context, true: str, false: str) -> str:
        hoister = _Hoister(self)
        value = hoister.expression(test)
        temps = tuple(f"l_{name}" for name in hoister.temps)
        inner: Context = (_Temps(temps), *context)
        label = self._reserve("c")
        self._emit(label, [], inner, ("branch", value, true, false, temps))
        return self._with_prelude(hoister.prelude, inner, label)

    def _if(self, statement: ast.If, context: Context, after: str) -> str:
        true = self._sequence(statement.body, context, after)
        false = self._sequence(statement.orelse, context, after)
        return self._test(statement.test, context, true, false)

    def _while(self, statement: ast.While, context: Context, after: str) -> str:
        head = self._reserve("w")
        body = self._sequence(statement.body, (_Loop(after, head, None), *context), head)
        orelse = self._sequence(statement.orelse, context, after)
        self._emit(head, [], context, ("goto", self._test(statement.test, context, body, orelse), ()))
        return head

    def _for(self, statement: ast.For, context: Context, after: str) -> str:
        if _is_dict_view(statement.iter) and has_await(ast.Module(body=statement.body, type_ignores=[])):
            view = ast.unparse(statement.iter)
            raise self._error(
                f"a for loop over {view} awaits in its body; tla-py walks a dict view as the items it had, "
                f"not the live dict: iterate over the dict, or over list({view})",
                statement,
            )
        iterator = self._hidden("it")
        head = self._reserve("f")
        loop: Context = (_Loop(after, head, iterator), *context)
        body = self._sequence(statement.body, loop, head)
        orelse = self._sequence(statement.orelse, context, after)
        self._emit(head, [], loop, ("next", iterator, statement.target, body, orelse))
        hoister = _Hoister(self)
        items = hoister.expression(statement.iter)
        temps = tuple(f"l_{name}" for name in hoister.temps)
        inner: Context = (_Temps(temps), *context)
        start = self._reserve("i")
        self._emit(start, [], inner, ("iterate", items, iterator, head, temps))
        return self._with_prelude(hoister.prelude, inner, start)

    def _try(self, statement: ast.Try, context: Context, after: str) -> str:
        outer = context
        normal = after
        if statement.finalbody:
            # The pending way out (a return, an error) is a hidden field while the finally block runs, so the
            # block may await: another task runs there, and the way out resumes after the block.
            pending = self._hidden(PENDING.removeprefix("h_"))
            inner: Context = (_Temps((pending,)), *context)
            resume = self._reserve("fin")
            self._emit(resume, [], inner, ("finally", pending, after, context))
            final = self._sequence(statement.finalbody, inner, resume)
            outer = (_Finally(final, pending), *context)
            normal = self._reserve("fn")
            self._emit(normal, [], context, ("pend", pending, final))
        body_context = outer
        if statement.handlers:
            saved = self._hidden("hc")
            cases = []
            for handler in statement.handlers:
                classes = self.t._handled_classes(handler.type, handler.lineno)
                name_field = f"l_{handler.name}" if handler.name else None
                leave = self._reserve("hx")
                self._emit(leave, [], outer, ("cleanup", saved, name_field, normal))
                entry = self._sequence(handler.body, (_Handler(saved, name_field), *outer), leave)
                cases.append((classes, entry, name_field))
            dispatch = self._reserve("d")
            self._emit(dispatch, [], outer, ("dispatch", cases, saved))
            body_context = (_TryExcept(dispatch), *outer)
        orelse = self._sequence(statement.orelse, outer, normal)
        return self._sequence(statement.body, body_context, orelse)

    def _async_for(self, statement: ast.AsyncFor, context: Context, after: str) -> str:
        """async for over a call to one of the module's async generators, which makes the generator object."""
        call = statement.iter
        generator = call.func.id if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) else None
        if generator is None or not is_async_generator(self.t.function_nodes.get(generator)):
            raise self._error(
                "tla-py translates async for only over a call to the module's own async generator", statement
            )
        if has_await(call):
            raise self._error("tla-py can't translate an await in the call an async for walks", statement)
        self.t._require(generator)
        iterator = self._hidden("ag")
        item = self._hidden("ai")
        head = self._reserve("af")
        loop: Context = (_Loop(after, head, iterator), *context)
        body = self._sequence(statement.body, loop, head)
        orelse = self._sequence(statement.orelse, context, after)
        got = self._reserve("ag")
        self._emit(got, [], loop, ("agot", iterator, item, statement.target, body, orelse))
        self._emit(head, [], loop, ("anext", generator, iterator, item, got))
        start = self._reserve("ai")
        self._emit(start, [], context, ("agen", generator, call, iterator, head))
        return start

    def _async_with(self, statement: ast.AsyncWith, context: Context, after: str) -> str:
        if len(statement.items) != 1:
            raise self._error("tla-py translates async with on one lock", statement)
        item = statement.items[0]
        if item.optional_vars is not None or not (
            isinstance(item.context_expr, ast.Name) and item.context_expr.id in self.locks
        ):
            raise self._error(
                "tla-py translates async with only as `async with lock:` on a module-level asyncio.Lock", statement
            )
        lock = f"g_{item.context_expr.id}"
        release = self._reserve("r")
        self._emit(release, [], context, ("release", lock, after))
        body = self._sequence(statement.body, (_With(lock), *context), release)
        wait = self._reserve("wait")
        self.out.waits[wait] = lock
        self.out.blocks.append(
            f'Blk_{wait}(e) == Jump("{body}", [e EXCEPT !.{lock} = '
            f"[@ EXCEPT !.locked = TRUE, !.waiters = Tail(e.{lock}.waiters), !.woken = FALSE]])"
        )
        acquire = self._reserve("q")
        self._emit(acquire, [], context, ("acquire", lock, body, wait))
        return acquire

    # ----------------------------------------------------------------- emit

    def _emit(self, label: str, statements: list[ast.stmt], context: Context, terminator: tuple) -> None:
        if terminator[0] == "dispatch":
            self.out.blocks.append(f"Blk_{label}(e) ==\n  {self._dispatch(terminator, context)}")
            return
        body = self.t._block(statements, self.current, "e", {})
        controls = " [] ".join(
            f'r.ctl = "{control}" -> {self.route(context, control, "r")}'
            for control in CONTROLS
            if control in ("raise", "return") or any(isinstance(entry, _Loop) for entry in context)
        )
        self.out.blocks.append(
            f"Blk_{label}(e) ==\n"
            f'  LET r == IF e.ctl # "normal" THEN e ELSE {body} IN\n'
            f'  IF r.ctl = "normal" THEN {self._terminator(terminator, context, "r")}\n'
            f"  ELSE (CASE {controls})"
        )

    def _value(self, expression: str, env: str, context: Context, then: "callable") -> str:  # type: ignore[valid-type]
        name = self.t._fresh("v")
        return (
            f"(LET {name} == {expression} IN IF IsExc({name}) "
            f"THEN {self.route(context, 'raise', f'Raise({env}, {name})')} ELSE {then(name)})"
        )

    def _values(self, expressions: list[str], env: str, context: Context, then: "callable") -> str:  # type: ignore[valid-type]
        if not expressions:
            return then([])
        return self._value(
            expressions[0],
            env,
            context,
            lambda first: self._values(expressions[1:], env, context, lambda rest: then([first, *rest])),
        )

    def _terminator(self, terminator: tuple, context: Context, env: str) -> str:
        function = self.current
        kind = terminator[0]
        if kind == "goto":
            _kind, target, temps = terminator
            return f'Jump("{target}", {_clear(env, temps)})'
        if kind == "end":
            return self.route(context, "return", f'[{env} EXCEPT !.ctl = "return", !.ret = PyNone]')
        if kind == "branch":
            _kind, test, true, false, temps = terminator
            cleared = _clear(env, temps)
            return self._value(
                self.t._expr(test, function, env, {}),
                env,
                context,
                lambda value: f'IF Truthy({value}) THEN Jump("{true}", {cleared}) ELSE Jump("{false}", {cleared})',
            )
        if kind == "iterate":
            # The loop's iterator is a heap object, as Python's is: a list it walks is read at each step.
            _kind, items, iterator, head, temps = terminator
            source = self.t._expr(items, function, env, {}, raw=True)
            stored = self.t._fresh("a")
            return self._value(
                f"(LET i0 == {source} IN IF IsExc(i0) THEN i0 ELSE IterOf({env}.{HEAP_FIELD}, i0))",
                env,
                context,
                lambda value: (
                    f"LET {stored} == Alloc({env}.{HEAP_FIELD}, {value}) IN "
                    f'Jump("{head}", [{_clear(env, temps)} EXCEPT !.{iterator} = {stored}.v, '
                    f"!.{HEAP_FIELD} = {stored}.h])"
                ),
            )
        if kind == "next":
            _kind, iterator, target, body, orelse = terminator
            step = self.t._fresh("n")
            stepped = self.t._fresh("n")
            bound = self.t._fresh("b")
            assign = self.t._assign_in(target, f"{step}.x", function, stepped, {})
            return (
                f"LET {step} == NextOf({env}.{HEAP_FIELD}, {env}.{iterator}) IN "
                f"LET {stepped} == [{env} EXCEPT !.{HEAP_FIELD} = {step}.h] IN "
                f'IF IsExc({step}.x) /\\ {step}.x.cls = "StopIteration" '
                f'THEN Jump("{orelse}", [{stepped} EXCEPT !.{iterator} = Unbound]) '
                f"ELSE IF IsExc({step}.x) THEN {self.route(context, 'raise', f'Raise({stepped}, {step}.x)')} "
                f"ELSE LET {bound} == {assign} IN "
                f'IF {bound}.ctl # "normal" THEN {self.route(context, "raise", bound)} ELSE Jump("{body}", {bound})'
            )
        if kind == "call":
            _kind, callee, call, into, resume = terminator
            arguments, assemble = self.t._call_arguments(call, callee, function, env, {}, allow_async=True)

            def call_out(values: list[str]) -> str:
                # The arguments are stored, as a sync call's are: a list literal becomes a heap object.
                filled = assemble(values)
                stored = self.t._fresh("al")
                parameters = [f"{stored}.v[{index}]" for index in range(1, len(filled) + 1)]
                callee_env = f"Env_{callee}({', '.join([f'[{env} EXCEPT !.{HEAP_FIELD} = {stored}.h]', *parameters])})"
                return (
                    f"LET {stored} == AllocSeq({env}.{HEAP_FIELD}, <<{', '.join(filled)}>>) IN "
                    f'CallOut("{resume}", "{into}", {env}, "{entry_label(callee)}", {callee_env})'
                )

            return self._values(arguments, env, context, call_out)
        if kind == "sleep":
            _kind, call, into, resume = terminator
            delay = self.t._expr(call.args[0], function, env, {})
            result = self.t._expr(call.args[1], function, env, {}) if len(call.args) == 2 else "PyNone"
            return self._values(
                [delay, result],
                env,
                context,
                lambda values: self._value(
                    f"PyLe({values[0]}, PyInt(0))",
                    env,
                    context,
                    lambda _test: f'Yield("{resume}", [{env} EXCEPT !.{into} = {values[1]}])',
                ),
            )
        if kind == "yield":
            _kind, value, after = terminator
            item = "PyNone" if value is None else self.t._expr(value, function, env, {}, raw=True)
            stored = self.t._fresh("a")
            return self._value(
                item,
                env,
                context,
                lambda found: (
                    f"LET {stored} == Alloc({env}.{HEAP_FIELD}, {found}) IN "
                    f'AgenYield_{function.name}("{after}", [{env} EXCEPT !.{HEAP_FIELD} = {stored}.h], {stored}.v)'
                ),
            )
        if kind == "agen":
            _kind, generator, call, iterator, head = terminator
            arguments, assemble = self.t._call_arguments(call, generator, function, env, {}, allow_async=True)

            def made(values: list[str]) -> str:
                filled = assemble(values)
                stored = self.t._fresh("al")
                parameters = [f"{stored}.v[{index}]" for index in range(1, len(filled) + 1)]
                frame = f"Env_{generator}({', '.join([f'[{env} EXCEPT !.{HEAP_FIELD} = {stored}.h]', *parameters])})"
                return (
                    f"LET {stored} == AllocSeq({env}.{HEAP_FIELD}, <<{', '.join(filled)}>>) IN "
                    f'LET a == AgenNew({stored}.h, "{generator}", "{entry_label(generator)}", '
                    f"AgenPack_{generator}({frame})) IN "
                    f'Jump("{head}", [{env} EXCEPT !.{HEAP_FIELD} = a.h, !.{iterator} = a.v])'
                )

            return self._values(arguments, env, context, made)
        if kind == "anext":
            _kind, generator, iterator, item, got = terminator
            return f'AgenNext_{generator}("{got}", "{item}", {env}, {env}.{iterator})'
        if kind == "agot":
            _kind, iterator, item, target, body, orelse = terminator
            bound = self.t._fresh("b")
            assign = self.t._assign_in(target, f"{env}.{item}", function, env, {})
            return (
                f'IF {env}.{HEAP_FIELD}[{env}.{iterator}.id].v.st = "done" '
                f'THEN Jump("{orelse}", {_clear(env, (iterator, item))}) '
                f"ELSE LET {bound} == {assign} IN "
                f'IF {bound}.ctl # "normal" THEN {self.route(context, "raise", bound)} '
                f'ELSE Jump("{body}", {_clear(bound, (item,))})'
            )
        if kind == "acquire":
            _kind, lock, body, wait = terminator
            return f'AcquireOut("{body}", "{wait}", "{lock}", {env})'
        if kind == "release":
            _kind, lock, after = terminator
            released = self.t._fresh("z")
            return (
                f'LET {released} == ReleaseLock({env}, "{lock}") IN IF {released}.ctl = "raise" '
                f'THEN {self.route(context, "raise", released)} ELSE Jump("{after}", {released})'
            )
        if kind == "cleanup":
            _kind, saved, name_field, after = terminator
            return f'Jump("{after}", {_leave_handler(env, saved, name_field)})'
        if kind == "pend":
            _kind, pending, final = terminator
            return f'Jump("{final}", [{env} EXCEPT !.{pending} = [ctl |-> "normal", ret |-> PyNone, exc |-> PyNone]])'
        if kind == "finally":
            _kind, pending, after, outer = terminator
            done = self.t._fresh("p")
            rest = self.t._fresh("z")
            arms = [f'{done}.ctl = "normal" -> Jump("{after}", {rest})']
            arms.append(
                f'{done}.ctl = "return" -> '
                + self.route(outer, "return", f'[{rest} EXCEPT !.ctl = "return", !.ret = {done}.ret]')
            )
            arms.append(
                f'{done}.ctl = "raise" -> '
                + self.route(outer, "raise", f'[{rest} EXCEPT !.ctl = "raise", !.exc = {done}.exc]')
            )
            if any(isinstance(entry, _Loop) for entry in outer):
                for control in ("break", "continue"):
                    arms.append(f'{done}.ctl = "{control}" -> ' + self.route(
                        outer, control, f'[{rest} EXCEPT !.ctl = "{control}"]'
                    ))  # fmt: skip
            return (
                f"LET {done} == {env}.{pending} IN LET {rest} == [{env} EXCEPT !.{pending} = Unbound] IN "
                f"(CASE {' [] '.join(arms)})"
            )
        raise AssertionError(f"unknown terminator {kind}")

    def _dispatch(self, terminator: tuple, context: Context) -> str:
        _kind, cases, saved = terminator
        arms = []
        for classes, entry, name_field in cases:
            bind = f'[e EXCEPT !.ctl = "normal", !.{saved} = e.cur, !.cur = e.exc'
            bind += f", !.{name_field} = e.exc]" if name_field else "]"
            listed = ", ".join(f'"{name}"' for name in sorted(classes))
            arms.append(f'e.exc.cls \\in {{{listed}}} -> Jump("{entry}", {bind})')
        arms.append(f"OTHER -> {self.route(context, 'raise', 'e')}")
        return f"CASE {' [] '.join(arms)}"

    # ---------------------------------------------------------------- route

    def route(self, context: Context, control: str, env: str) -> str:
        """Where a block that ends with ctl = control goes, through its enclosing statements."""
        for index, entry in enumerate(context):
            rest = context[index + 1 :]
            match entry:
                case _Temps(fields=fields):
                    env = _clear(env, fields)
                case _TryExcept(dispatch=dispatch) if control == "raise":
                    return f'Jump("{dispatch}", {env})'
                case _Handler(saved=saved, name_field=name_field):
                    name = self.t._fresh("z")
                    return (
                        f"(LET {name} == {env} IN {self.route(rest, control, _leave_handler(name, saved, name_field))})"
                    )
                case _Finally(label=label, pending=pending):
                    name = self.t._fresh("z")
                    record = f"[ctl |-> {name}.ctl, ret |-> {name}.ret, exc |-> {name}.exc]"
                    entered = f'[{name} EXCEPT !.ctl = "normal", !.{pending} = {record}]'
                    return f'(LET {name} == {env} IN Jump("{label}", {entered}))'
                case _Loop(on_break=on_break, on_continue=on_continue, iterator=iterator):
                    if control == "continue":
                        return f'Jump("{on_continue}", [{env} EXCEPT !.ctl = "normal"])'
                    if iterator is not None:
                        env = _clear(env, (iterator,))
                    if control == "break":
                        return f'Jump("{on_break}", [{env} EXCEPT !.ctl = "normal"])'
                case _With(lock=lock):
                    name = self.t._fresh("z")
                    if control == "raise":
                        return f'(LET {name} == ReleaseLock({env}, "{lock}") IN {self.route(rest, "raise", name)})'
                    return (
                        f'(LET {name} == ReleaseLock({env}, "{lock}") IN IF {name}.ctl = "raise" '
                        f"THEN {self.route(rest, 'raise', name)} ELSE {self.route(rest, control, name)})"
                    )
        return f"AgenEnd_{self.current.name}({env})" if self.is_generator else f"Exit({env})"


def _is_dict_view(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("keys", "values", "items")
        and not node.args
    )


def entry_label(function_name: str) -> str:
    """The label a call to an async function starts at."""
    return f"{function_name}_entry"


def _clear(env: str, fields: tuple[str, ...]) -> str:
    if not fields:
        return env
    return f"[{env} EXCEPT {', '.join(f'!.{name} = Unbound' for name in fields)}]"


def _leave_handler(env: str, saved: str, name_field: str | None) -> str:
    unbind = f", !.{name_field} = Unbound" if name_field else ""
    return f"[{env} EXCEPT !.cur = {env}.{saved}, !.{saved} = Unbound{unbind}]"


class _Hoister:
    """Rewrite a statement so each await is its own `temp = await call(...)`, keeping Python's evaluation order.

    An operand Python evaluates before an await stays on its stack until the await
    returns; it becomes a temporary here, bound for exactly that long.
    """

    def __init__(self, lowering: AsyncLowering) -> None:
        self.lowering = lowering
        self.prelude: list[ast.stmt] = []
        self.temps: list[str] = []

    def _bind(self, value: ast.expr, node: ast.AST) -> ast.Name:
        name = self.lowering._temp()
        self.temps.append(name)
        line = getattr(node, "lineno", 0)
        self.prelude.append(
            ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store(), lineno=line)], value=value, lineno=line)
        )
        return ast.Name(id=name, ctx=ast.Load(), lineno=line)

    def statement(self, node: ast.stmt) -> ast.stmt | None:
        match node:
            case ast.Expr(value=value):
                result = self.expression(value)
                return (
                    None
                    if isinstance(result, ast.Name) and result.id in self.temps
                    else ast.Expr(value=result, lineno=node.lineno)
                )
            case ast.Assign(targets=targets, value=value):
                self._refuse_in(targets, node)
                return ast.Assign(targets=targets, value=self.expression(value), lineno=node.lineno)
            case ast.AnnAssign(target=target, value=value) if value is not None:
                self._refuse_in([target], node)
                return ast.Assign(targets=[target], value=self.expression(value), lineno=node.lineno)
            case ast.AugAssign(target=ast.Name() as target, op=op, value=value):
                current = self._operand(ast.Name(id=target.id, ctx=ast.Load(), lineno=node.lineno), True)
                right = self.expression(value)
                return ast.Assign(
                    targets=[target],
                    value=ast.BinOp(left=current, op=op, right=right, lineno=node.lineno),
                    lineno=node.lineno,
                )
            case ast.Return(value=value) if value is not None:
                return ast.Return(value=self.expression(value), lineno=node.lineno)
            case ast.Assert(test=test, msg=message):
                self._refuse_in([message] if message is not None else [], node)
                return ast.Assert(test=self.expression(test), msg=message, lineno=node.lineno)
            case ast.Raise(exc=ast.Call(func=ast.Name() as func, args=[argument], keywords=[]), cause=None):
                return ast.Raise(
                    exc=ast.Call(func=func, args=[self.expression(argument)], keywords=[], lineno=node.lineno),
                    cause=None,
                    lineno=node.lineno,
                )
        raise self.lowering._error(f"tla-py can't translate an await inside this {type(node).__name__}", node)

    def _refuse_in(self, nodes: list[ast.expr], statement: ast.stmt) -> None:
        if any(has_await(node) for node in nodes):
            raise self.lowering._error("tla-py translates an await only in the value of a statement", statement)

    def _operand(self, value: ast.expr, is_followed_by_await: bool) -> ast.expr:
        if not is_followed_by_await or isinstance(value, ast.Constant):
            return value
        return self._bind(value, value)

    def _children(self, children: list[ast.expr]) -> list[ast.expr]:
        last = max((index for index, child in enumerate(children) if has_await(child)), default=-1)
        return [self._operand(self.expression(child), index < last) for index, child in enumerate(children)]

    def expression(self, node: ast.expr) -> ast.expr:
        if not has_await(node):
            return node
        match node:
            case ast.Await(value=ast.Call(func=func, args=args, keywords=keywords) as call):
                if any(has_await(keyword.value) for keyword in keywords) or has_await(func):
                    raise self.lowering._error("tla-py can't translate this await", node)
                inner = ast.Call(func=func, args=self._children(args), keywords=keywords, lineno=call.lineno)
                return self._bind(ast.Await(value=inner, lineno=node.lineno), node)
            case ast.BinOp(left=left, op=op, right=right):
                first, second = self._children([left, right])
                return ast.BinOp(left=first, op=op, right=second, lineno=node.lineno)
            case ast.UnaryOp(op=op, operand=operand):
                return ast.UnaryOp(op=op, operand=self.expression(operand), lineno=node.lineno)
            case ast.Compare(left=left, ops=[op], comparators=[right]):
                first, second = self._children([left, right])
                return ast.Compare(left=first, ops=[op], comparators=[second], lineno=node.lineno)
            case ast.BoolOp(op=op, values=[first, *rest]) if not any(has_await(value) for value in rest):
                return ast.BoolOp(op=op, values=[self.expression(first), *rest], lineno=node.lineno)
            case ast.IfExp(test=test, body=body, orelse=orelse) if not has_await(body) and not has_await(orelse):
                return ast.IfExp(test=self.expression(test), body=body, orelse=orelse, lineno=node.lineno)
            case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
                kind = type(node)
                values = self._children(elements)
                if kind is ast.Set:
                    return ast.Set(elts=values, lineno=node.lineno)
                return kind(elts=values, ctx=ast.Load(), lineno=node.lineno)
            case ast.Call(func=ast.Name() as func, args=args, keywords=[]) if not any(
                isinstance(argument, ast.Starred) for argument in args
            ):
                return ast.Call(func=func, args=self._children(args), keywords=[], lineno=node.lineno)
        raise self.lowering._error(
            f"tla-py can't translate an await inside {type(node).__name__}; await into a variable first", node
        )
