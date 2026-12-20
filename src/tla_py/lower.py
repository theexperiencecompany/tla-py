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

if TYPE_CHECKING:
    from tla_py.translate import _Function, _Translator

TEMP_PREFIX = "__tla_t"
CONTROLS = ("raise", "return", "break", "continue")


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


def has_await(node: ast.AST) -> bool:
    """True when a statement or expression awaits or enters an async block anywhere inside it."""
    return any(isinstance(sub, ast.Await | ast.AsyncWith | ast.AsyncFor) for sub in ast.walk(node))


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
        self._check_local_aliases(function)
        end = self._reserve("end")
        self._emit(end, [], (), ("end",))
        first = self._sequence(function.node.body, (), end)
        entry = entry_label(function.name)
        self.out.labels.append(entry)
        self._emit(entry, [], (), ("goto", first, ()))
        self.out.entries[function.name] = entry

    def _reserve(self, hint: str) -> str:
        label = f"{self.current.name}_{hint}{next(self.counter)}"
        self.out.labels.append(label)
        return label

    def _hidden(self, kind: str) -> str:
        name = f"h_{kind}{next(self.counter)}"
        self.current.extra_fields.append(name)
        return name

    def _temp(self) -> str:
        name = f"{TEMP_PREFIX}{next(self.counter)}"
        self.current.locals.add(name)
        return name

    def _error(self, message: str, node: ast.AST) -> LoweringError:
        return LoweringError(f"{message} in {self.current.name} (line {getattr(node, 'lineno', '?')})")

    # -------------------------------------------------------------- sequences

    def _sequence(self, statements: list[ast.stmt], context: Context, after: str) -> str:
        label = after
        plain: list[ast.stmt] = []
        for statement in reversed(statements):
            if not has_await(statement):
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
                raise self._error("tla-py can't translate async for", statement)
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
        if has_await(ast.Module(body=[*statement.body, *statement.orelse], type_ignores=[])):
            self._check_fresh_iterable(statement.iter)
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
            pending = self._hidden("pf")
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

    # ------------------------------------------------------------ aliasing

    def _check_fresh_iterable(self, iterable: ast.expr) -> None:
        if _is_fresh_iterable(iterable) or self._is_constant(iterable):
            return
        raise self._error(
            f"a for loop over {ast.unparse(iterable)} awaits in its body, and another task can change "
            f"{ast.unparse(iterable)} meanwhile. Iterate over a copy: for ... in list({ast.unparse(iterable)})",
            iterable,
        )

    def _is_constant(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Constant):
            return True
        if isinstance(node, ast.Name) and self.function is not None:
            return node.id not in self.function.locals and node.id not in self.t.state
        return False

    def may_share(self, node: ast.expr) -> bool:
        """True when an expression may evaluate to a list, dict, set or object that module state holds."""
        root, depth = _state_path(node)
        if root is None or self.function is None or root in self.function.locals or root not in self.t.state:
            return False
        return any(_holds_mutable(state[root], depth) for state in self.t.model.initial_states if root in state)

    def _check_local_aliases(self, function: "_Function") -> None:
        if not has_await(function.node):
            return
        for sub in ast.walk(function.node):
            if isinstance(sub, ast.Assign | ast.AnnAssign) and sub.value is not None:
                targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                names = [target.id for target in targets if isinstance(target, ast.Name)]
                if any(name in function.locals for name in names) and self.may_share(sub.value):
                    raise LoweringError(
                        f"{function.name} binds {', '.join(names)} to {ast.unparse(sub.value)}, which module state "
                        f"also holds, and awaits; another task's change to it would go unseen (line {sub.lineno}). "
                        "Copy it: list(...), dict(...)"
                    )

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
            _kind, items, iterator, head, temps = terminator
            return self._value(
                f"(LET i0 == {self.t._expr(items, function, env, {})} IN IF IsExc(i0) THEN i0 ELSE Iter(i0))",
                env,
                context,
                lambda value: f'Jump("{head}", [{_clear(env, temps)} EXCEPT !.{iterator} = {value}.v])',
            )
        if kind == "next":
            _kind, iterator, target, body, orelse = terminator
            stepped = self.t._fresh("n")
            bound = self.t._fresh("b")
            assign = self.t._assign_in(target, f"Head({env}.{iterator})", function, stepped, {})
            return (
                f'IF {env}.{iterator} = <<>> THEN Jump("{orelse}", [{env} EXCEPT !.{iterator} = Unbound]) '
                f"ELSE LET {stepped} == [{env} EXCEPT !.{iterator} = Tail({env}.{iterator})] IN "
                f"LET {bound} == {assign} IN "
                f'IF {bound}.ctl # "normal" THEN {self.route(context, "raise", bound)} ELSE Jump("{body}", {bound})'
            )
        if kind == "call":
            _kind, callee, call, into, resume = terminator
            arguments, assemble = self.t._call_arguments(call, callee, function, env, {}, allow_async=True)
            state = [env] if self.t.state else []
            return self._values(
                arguments,
                env,
                context,
                lambda values: (
                    f'CallOut("{resume}", "{into}", {env}, "{entry_label(callee)}", '
                    f"Env_{callee}({', '.join([*state, *assemble(values)])}))"
                ),
            )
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
        return f"Exit({env})"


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


def _is_fresh_iterable(node: ast.expr) -> bool:
    if isinstance(node, ast.List | ast.Tuple | ast.Set | ast.Dict | ast.ListComp | ast.SetComp | ast.DictComp):
        return True
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        return node.func.id in ("list", "dict", "set", "sorted", "tuple", "range")
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "copy"


def _state_path(node: ast.expr) -> tuple[str | None, int]:
    depth = 0
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("get", "pop", "setdefault")
    ):
        node, depth = node.func.value, 1
    while isinstance(node, ast.Subscript):
        node, depth = node.value, depth + 1
    return (node.id, depth) if isinstance(node, ast.Name) else (None, 0)


def _holds_mutable(value: object, depth: int) -> bool:
    if depth == 0:
        return isinstance(value, list | dict | set) or (hasattr(value, "__dict__") and not callable(value))
    if isinstance(value, dict):
        children = list(value.values())
    elif isinstance(value, list | tuple):
        children = list(value)
    else:
        return False
    return any(_holds_mutable(child, depth - 1) for child in children)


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
        if self.lowering.may_share(value):
            raise self.lowering._error(
                f"{ast.unparse(value)} is evaluated before an await, and module state holds the same object, so "
                "another task's change to it would go unseen. Copy it into a variable before the await",
                value,
            )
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
