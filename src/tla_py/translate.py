"""Translate a model's Python into a TLA+ module over the PyRuntime value encoding.

Every Python value becomes a tagged record. A function becomes an operator from an
environment record (control flag, return value, exception, state, locals) to the
environment after its body runs. Expressions evaluate left to right and stop at the
first exception, as Python does. Anything outside the supported subset raises
TranslationError naming the construct, never a silent approximation.
"""

import ast
import asyncio
import builtins
import copy
import dataclasses
import inspect
import itertools
import re
import types
import typing
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from importlib import resources

from tla_py import generators
from tla_py.binding import Binding, BindingError, Slot, bind, parameter_names
from tla_py.callables import CallKind, NotAFunctionError, is_docstring, resolve
from tla_py.domains import MadeAgain, list_values
from tla_py.effects import find_effects
from tla_py.encode import to_tla
from tla_py.errors import TranslationError
from tla_py.fingerprint import instance_fields, is_instance
from tla_py.graft import Grafter
from tla_py.heap import CONTAINER
from tla_py.hints import type_hints
from tla_py.hoist import Hoister
from tla_py.lambdas import CLOSURE, REFUSED, lift_lambdas, signature_of
from tla_py.library import (
    ASCII_ALPHABET,
    CURRENT_ALPHABET,
    READ_METHODS,
    Alphabet,
    alphabet_for,
    chars_module,
    string_literal,
)
from tla_py.library_calls import UNRESOLVED, LibraryCalls
from tla_py.lower import AGEN_SELF, PENDING, AsyncLowering, LoweringError, entry_label
from tla_py.model import Action, Model
from tla_py.objects import HEAP, HEAP_FIELD, Classes, Decoder, instances
from tla_py.properties import PropertyKind
from tla_py.toplevel import live_definitions
from tla_py.translate_heap import BINDABLE, CALLEE, HeapTranslation
from tla_py.translate_objects import FACTORY_SENTINEL, ObjectTranslation
from tla_py.value_classes import class_key, is_dict_subclass, is_value_class
from tla_py.value_classes import refusal as value_refusal
from tla_py.walrus import has_walrus, hoist

MODULE_NAME = "TlaPyModel"
BOUND_INVARIANT = "TlaPyBound"
# Every module-level variable is a field of this one TLA+ variable: TLC checks the variables of a
# state at every lazily evaluated name, so one variable is cheaper than one per Python global.
STATE = "state"
TASKS = "tasks"
LAST = "last"
CONTROL_FIELDS = ("ctl", "ret", "exc", "cur")

# Built-in exception classes and their bases, read from CPython itself; an exception group has two bases.
BUILTIN_EXCEPTIONS: dict[str, str | None] = {
    name: (cls.__bases__[0].__name__ if cls is not BaseException else None)
    for name, cls in vars(builtins).items()
    if isinstance(cls, type) and issubclass(cls, BaseException) and cls.__name__ == name and len(cls.__bases__) == 1
} | {"FrozenInstanceError": "AttributeError"}
# Library exception classes tla-py's own runtime raises, so an except clause naming one catches them.
RAISED_LIBRARY_EXCEPTIONS: dict[type, str] = {dataclasses.FrozenInstanceError: "FrozenInstanceError"}

BINARY_OPERATORS: dict[type[ast.operator], str] = {
    ast.Add: "Add",
    ast.Sub: "Sub",
    ast.Mult: "Mul",
    ast.FloorDiv: "Div",
    ast.Div: "TrueDiv",
    ast.Pow: "PyPow",
    ast.Mod: "Mod",
    ast.BitOr: "BitOr",
    ast.BitAnd: "BitAnd",
    ast.BitXor: "BitXor",
    ast.LShift: "LShift",
    ast.RShift: "RShift",
}
COMPARE_OPERATORS: dict[type[ast.cmpop], str] = {
    ast.Eq: "PyEq",
    ast.NotEq: "PyNe",
    ast.Lt: "PyLt",
    ast.LtE: "PyLe",
    ast.Gt: "PyGt",
    ast.GtE: "PyGe",
    ast.In: "PyIn",
    ast.NotIn: "PyNotIn",
}
# Methods that change their receiver: name -> {argument count: runtime operator}.
MUTATING_METHODS: dict[str, dict[int, str]] = {
    "append": {1: "MAppend"},
    "extend": {1: "MExtend"},
    "insert": {2: "MInsert"},
    "pop": {0: "MPop0", 1: "MPop1", 2: "MPop2"},
    "remove": {1: "MRemove"},
    "clear": {0: "MClear"},
    "add": {1: "MAdd"},
    "discard": {1: "MDiscard"},
    "setdefault": {1: "MSetDefault", 2: "MSetDefault"},
    "update": {1: "MUpdate"},
    "reverse": {0: "MReverse"},
    "sort": {0: "MSort"},
}
# A literal never evaluates to an exception, so it needs no binding or exception check.
LITERAL = re.compile(r'PyNone|PyBool\((?:TRUE|FALSE)\)|PyInt\(-?\d+\)|PyStr\("(?:[^"\\]|\\.)*"\)')
# A record built with state fields, rather than an EXCEPT on one: the code may write any field.
WHOLE_STATE_RECORD = re.compile(r"\bg_\w+ \|->")
# The module functions dict subclasses' __missing__ methods become, and what d[k] binds for the call.
MISSING_PREFIX = "_tlapy_missing_"
MISSING_SELF = "__tlapy_missing_self__"
MISSING_KEY = "__tlapy_missing_key__"
# The names [[]] * n binds its new items to (_bind_repeated_items).
REPEAT_PREFIX = "_tlapy_item"
# Built-ins _builtin translates itself; every other built-in call goes through the library table.
BUILTINS = frozenset(
    {"len", "abs", "bool", "list", "tuple", "set", "frozenset", "sum", "any", "all"}
    | {"range", "print", "dict", "next"}
)
RUNTIME_MODULES = ("PyRuntime", "PyLib")
COLLECTORS = {"list": "PyList(acc)", "tuple": "PyTuple(acc)", "set": "ToSet(acc)", "frozenset": "ToFrozenSet(acc)"}


def runtime_modules(alphabet: Alphabet = ASCII_ALPHABET) -> dict[str, str]:
    """The TLA+ modules every translation extends, by name: the alphabet, values and operators, the built-in calls."""
    files = {name: resources.files("tla_py").joinpath(f"runtime/{name}.tla").read_text() for name in RUNTIME_MODULES}
    return {"PyChars": chars_module(alphabet), **files}


@dataclass(frozen=True)
class Spec:
    """A generated TLA+ module, the TLC configuration that checks it, and the module it extends."""

    module: str
    config: str
    decoder: Decoder | None = None
    # The model's state variables: each is a field g_<name> of the module's one variable, state.
    state_names: tuple[str, ...] = ()
    name: str = MODULE_NAME

    @property
    def modules(self) -> dict[str, str]:
        """The other modules TLC needs next to this one, by name."""
        return runtime_modules(self.alphabet)

    # TLC then checks temporal properties once, after the whole state graph is built, as the Python search does.
    has_liveness: bool = False
    # The characters its strings may hold, past ASCII too.
    alphabet: Alphabet = ASCII_ALPHABET


@dataclass
class _Function:
    name: str
    node: ast.FunctionDef
    params: list[str]
    declared_global: set[str]
    locals: set[str]
    # Parameters no except clause rebinds: they never hold an exception.
    plain_params: set[str] = field(default_factory=set)
    # A test of env e0 that is FALSE when the body's leading guards return at once (see _guard).
    guard: str = "TRUE"
    # The TLA+ this function compiles to: its operator and its loops' and comprehensions' operators.
    code: list[str] = field(default_factory=list)
    extra_fields: list[str] = field(default_factory=list)
    grafted: frozenset[str] = frozenset()


def explain(model: Model) -> dict[str, str | None]:
    """Say, for each function tla-py would check, why it can't be translated; None when it can."""
    reasons: dict[str, str | None] = {}
    classes: Classes | None = None
    for name in [action.name for action in model.actions] + [prop.name for prop in model.properties]:
        translator = None
        try:
            translator = _Translator(model, classes)
            classes = translator.classes
            translator._compile_functions([name])
        except TranslationError as error:
            # A grafted library name reads as the code names it.
            reasons[name] = translator.grafter.plain(str(error)) if translator else str(error)
        else:
            # Translated, but a call it certainly makes stops at run time: not checkable end to end.
            reasons[name] = (
                translator.grafter.plain(translator.run_time_stops[0]) if translator.run_time_stops else None
            )
    return reasons


def translate(
    model: Model, *, is_strict_throws: bool, should_check_deadlock: bool, max_states: int | None, max_tasks: int = 2
) -> Spec:
    """Build the TLA+ module and TLC configuration for a loaded model; max_states None sets no state bound."""
    return _Translator(model).build(
        is_strict_throws=is_strict_throws,
        should_check_deadlock=should_check_deadlock,
        max_states=max_states,
        max_tasks=max_tasks,
    )


class _Translator(ObjectTranslation, HeapTranslation, LibraryCalls):
    def __init__(self, model: Model, classes: Classes | None = None) -> None:
        self.model = model
        self.tree = ast.parse(model.path.read_text(), filename=str(model.path))
        self.statements = live_definitions(self.tree, model.module)
        self.state = list(model.state_names)
        self.function_nodes = {
            node.name: node for node in self.statements if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        }
        self.exceptions = dict(BUILTIN_EXCEPTIONS)
        self._collect_exception_classes()
        self.functions: dict[str, _Function] = {}
        self.definitions: list[str] = []
        self.recursive: list[str] = []
        self.counter = itertools.count(1)
        self.locks = frozenset(
            name
            for name in self.state
            if any(isinstance(state.get(name), asyncio.Lock) for state in model.initial_states)
        )
        self.lowering = AsyncLowering(self, self.locks)
        self.compiled: set[str] = set()
        self.generator_functions: set[str] = set()
        self.library_receivers: set[str] = set()
        # Functions and classes from other modules the model calls, translated from their own source.
        self.grafter = Grafter(model.module, self._is_modeled, self.exceptions)
        self._graft_library_code()
        self.exceptions.update(self.grafter.exceptions)
        # Lambdas kept as values become module functions; the lambda expression, a closure over one.
        self.lambdas = lift_lambdas(
            [node for node in ast.walk(self.tree) if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)]
            + [node for name, node in self.grafter.nodes.items() if node not in self.tree.body]
        )
        self.function_nodes.update({name: lifted.node for name, lifted in self.lambdas.items()})
        # Each module dict subclass's __missing__, as a module function d[k] calls on a KeyError.
        self.missing_methods = self._missing_methods()
        # Every string the program may hold, so the alphabet has a stand-in for each character past ASCII.
        self.alphabet = alphabet_for(_texts(self.tree, self.grafter.nodes.values(), vars(model.module), model))
        CURRENT_ALPHABET.set(self.alphabet)
        self.discarded_call: ast.expr | None = None
        # Calls translated as a stop at run time on every path through them (a library method's code).
        self.run_time_stops: list[str] = []
        self.classes = classes or Classes(
            model.module, self.tree, _model_values(model), set(self.exceptions), self.grafter.method_refusals
        )
        # Lists, dicts and sets are shared heap objects (tla_py.heap), as class instances are.
        if HEAP in self.state:
            raise TranslationError(f"tla-py keeps its object heap in a variable named {HEAP}; rename yours")
        self.state.append(HEAP)
        self.method_nodes: dict[str, ast.FunctionDef] = {
            method.operator: method.node
            for info in self.classes.by_name.values()
            for method in info.methods.values()
            if method.node is not None and method.owner == info.name
        }
        # The functions and method names that are generators, which a caller must use up at once.
        self.generator_names = (
            frozenset(
                {name for name, node in self.function_nodes.items() if generators.is_generator(node)}
                | {node.name for node in self.method_nodes.values() if generators.is_generator(node)}
            )
            - READ_METHODS.keys()
            - MUTATING_METHODS.keys()
        )
        self.raw_store_functions: set[str] = set()
        self.constant_objects = _constant_objects(self.tree, model)
        methods_by_name: dict[str, list[ast.FunctionDef]] = {}
        for node in self.method_nodes.values():
            methods_by_name.setdefault(node.name, []).append(node)
        self.effects = find_effects(
            {name: node for name, node in self.function_nodes.items() if isinstance(node, ast.FunctionDef)},
            methods_by_name,
            [name for name, written in model.writes.items() if written],
            self.classes.by_name,
        )
        self.hoister = Hoister(lambda call: self.effects.must_be_statement(call) or self.is_advance(call))
        # Reads of a field that can't hold an exception: state, and parameters no except clause rebinds.
        self.plain_reads: set[str] = set()
        declarations = model.declarations
        # The parameter of each always property: the state before the step, read as before.<name>.
        self.before_params = {
            rule.name: next(iter(inspect.signature(rule.function).parameters)) for rule in declarations.step_rules
        }

    def _missing_methods(self) -> dict[str, str]:
        """The function each module dict subclass's __missing__ became, by the class's key."""
        found = {}
        for node in self.statements:
            cls = getattr(self.model.module, node.name, None) if isinstance(node, ast.ClassDef) else None
            if not (isinstance(cls, type) and is_dict_subclass(cls)):
                continue
            method = next(
                (item for item in node.body if isinstance(item, ast.FunctionDef) and item.name == "__missing__"), None
            )
            if method is None:
                continue
            name = f"{MISSING_PREFIX}{node.name}"
            lifted = copy.deepcopy(method)
            lifted.name = name
            self.function_nodes[name] = lifted
            found[class_key(cls)] = name
        return found

    def _graft_library_code(self) -> None:
        """Graft every library function and class the model's code reaches before anything is translated.

        Grafting first means every later analysis (effects, attribute safety, method dispatch) sees the
        whole program: a class grafted after a call site was translated would be missing from its dispatch.
        The grafted classes join the model's tree, so they are classes of the model's from here on.
        """
        namespace = vars(self.model.module)
        for node in self.statements:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                self.grafter.rewrite_calls(node, namespace)
            elif isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                        self.grafter.rewrite_calls(method, namespace)
        if self.grafter.classes:
            self.tree.body.extend(self.grafter.classes.values())
            self.statements = live_definitions(self.tree, self.model.module)
        self.function_nodes.update(self.grafter.nodes)

    # ------------------------------------------------------------------ module

    def build(
        self, *, is_strict_throws: bool, should_check_deadlock: bool, max_states: int | None, max_tasks: int
    ) -> Spec:
        declarations = self.model.declarations
        bodies = self._compile_functions(
            [action.name for action in self.model.actions]
            + [prop.name for prop in self.model.properties]
            + [predicate.name for predicate in declarations.predicates]
            + [rule.name for rule in declarations.step_rules]
        )
        # State tla-py can't compare is fine where no translated code reads it: a logger or metric it only calls.
        read = {
            sub.id
            for function in self.functions.values()
            for sub in ast.walk(function.node)
            if isinstance(sub, ast.Name) and sub.id not in self.library_receivers
        }
        untracked = [name for name, _reason in self.model.untracked if name in read]
        if untracked:
            raise TranslationError(f"tla-py can't translate state it can't compare: {', '.join(untracked)}")
        env_operators = [self._env_operator(function) for function in self.functions.values()]
        is_async = self.model.is_async
        if is_async and self.classes.is_used:
            raise TranslationError("tla-py doesn't yet translate objects in a model with async actions")

        variables = [f"g_{name}" for name in self.state]
        all_variables = [STATE, TASKS, LAST] if is_async else [STATE]
        lines = [
            f"---- MODULE {MODULE_NAME} ----",
            "EXTENDS PyLib",
            f"VARIABLES {', '.join(all_variables)}",
            f"vars == <<{', '.join(all_variables)}>>",
            f"Strict == {'TRUE' if is_strict_throws else 'FALSE'}",
            "(* where names the call: an action, or the check that raised. *)",
            "ThrowCheck(r, where) ==",
            '  IF r.ctl = "raise" /\\ r.exc.cls = "TlaPyGap" THEN Assert(FALSE, "tla-py-gap: " \\o r.exc.msg)',
            '  ELSE IF r.ctl = "raise" /\\ (Strict \\/ ~r.exc.user)',
            '    THEN Assert(FALSE, "tla-py-exception: " \\o where \\o "|" \\o r.exc.cls \\o ": " \\o r.exc.msg)',
            "  ELSE TRUE",
            "ToFrozenSet(s) == LET r == ToSet(s) IN IF IsExc(r) THEN r ELSE PyFrozenSet(r.v)",
            *self.classes.definitions(),
        ]
        if is_async:
            lines += self._task_machinery(variables, max_tasks)
        if self.recursive:
            lines.append(f"RECURSIVE {', '.join(self.recursive)}")
        lines += env_operators + self.definitions + bodies
        lines.append(self._canon_operator(variables))
        if is_async:
            lines += self._canon_tasks(variables)
            lines += self._task_steps(variables)
        lines += self._init(variables)
        if is_async:
            lines[-1:] = [lines[-1], f"  /\\ {TASKS} = [s \\in 1..MaxTasks |-> Free]", f"  /\\ {LAST} = NoCall"]
        lines += self._actions(variables)
        invariants = self._invariants(variables, lines)
        bounds = [] if max_states is None else [BOUND_INVARIANT]
        if max_states is not None:
            lines.append(f'{BOUND_INVARIANT} == TLCGet("distinct") < {max_states}')
        invariants += self._predicates(variables, lines)
        temporal = self._temporal(lines)
        constraints = [f"Holds_{predicate.name}" for predicate in declarations.constraints]
        is_specified = bool(temporal or declarations.fairness)
        if is_specified:
            conjuncts = ["Init", "[][Next]_vars", *self._fairness()]
            lines.append("Spec == " + " /\\ ".join(conjuncts))
        if is_async:
            lines.append(f"View == <<{STATE}, {TASKS}>>")
        lines.append("====")
        config = [
            *(["SPECIFICATION Spec"] if is_specified else ["INIT Init", "NEXT Next"]),
            *(["VIEW View"] if is_async else []),
            *(f"INVARIANT {name}" for name in [*invariants, *bounds]),
            *(f"PROPERTY {name}" for name in temporal),
            *(f"CONSTRAINT {name}" for name in constraints),
            f"CHECK_DEADLOCK {'TRUE' if should_check_deadlock else 'FALSE'}",
        ]
        return Spec(
            module="\n".join(lines) + "\n",
            config="\n".join(config) + "\n",
            decoder=self.classes.decoder(),
            state_names=tuple(self.state),
            has_liveness=declarations.has_liveness,
            alphabet=self.alphabet,
        )

    def _task_machinery(self, variables: list[str], max_tasks: int) -> list[str]:
        """Frames, outcomes of a block, and the lock operations every task step uses."""
        zeroed = ", ".join(f"!.{variable} = 0" for variable in variables)
        loaded = ", ".join(f"!.{variable} = src.{variable}" for variable in variables)
        return [
            f"MaxTasks == {max_tasks}",
            'Free == [fn |-> "", args |-> <<>>, fs |-> <<>>]',
            'NoCall == [act |-> "init", fn |-> "", args |-> <<>>, slot |-> 0]',
            "(* A suspended frame keeps its locals, not state: state lives in the variables. *)",
            "SaveFrame(e, pc, into) ==",
            "  [pc |-> pc, into |-> into,",
            f'   e |-> [e EXCEPT !.ctl = "normal", !.ret = PyNone, !.exc = PyNone, {zeroed}]]',
            f"LoadEnv(fr, src) == [fr.e EXCEPT {loaded}]",
            'Jump(pc, e) == [k |-> "jump", pc |-> pc, e |-> e]',
            'Yield(pc, e) == [k |-> "yield", pc |-> pc, e |-> e]',
            'Exit(e) == [k |-> "exit", e |-> e]',
            "CallOut(pc, into, e, cpc, ce) ==",
            '  [k |-> "call", pc |-> pc, into |-> into, e |-> e, cpc |-> cpc, ce |-> ce]',
            'AcquireOut(pc, wpc, lock, e) == [k |-> "acquire", pc |-> pc, wpc |-> wpc, lock |-> lock, e |-> e]',
            "(* asyncio.Lock.release: unlock and wake the first waiter, which takes the lock when it runs. *)",
            "ReleaseLock(e, f) ==",
            '  IF ~e[f].locked THEN Raise(e, Err("RuntimeError", "Lock is not acquired."))',
            "  ELSE LET L == e[f] IN",
            "       [e EXCEPT ![f] = [L EXCEPT !.locked = FALSE, !.woken = L.woken \\/ L.waiters # <<>>]]",
        ]

    def _task_steps(self, variables: list[str]) -> list[str]:
        """Exec runs one block by label; Run runs a task's frames until it suspends or its first frame exits."""
        lowered = self.lowering.out
        arms = " [] ".join(f'pc = "{label}" -> Blk_{label}(e)' for label in lowered.labels)
        runnable = " [] ".join(
            f'pc = "{wait}" -> LET L == G.{lock} IN L.waiters # <<>> /\\ L.waiters[1] = slot /\\ L.woken'
            for wait, lock in lowered.waits.items()
        )
        return [
            *lowered.blocks,
            f"Exec(pc, e) == CASE {arms}",
            'Suspend(rest, pc, e) == [k |-> "yield", fs |-> Append(rest, SaveFrame(e, pc, "")), e |-> e]',
            "RECURSIVE Run(_, _, _, _)",
            "Run(rest, pc, e, slot) ==",
            "  LET o == Exec(pc, e) IN",
            '  CASE o.k = "jump" -> Run(rest, o.pc, o.e, slot)',
            '    [] o.k = "yield" -> Suspend(rest, o.pc, o.e)',
            '    [] o.k = "call" -> Run(Append(rest, SaveFrame(o.e, o.pc, o.into)), o.cpc, o.ce, slot)',
            '    [] o.k = "acquire" ->',
            "         LET L == o.e[o.lock] IN",
            "         IF ~L.locked /\\ L.waiters = <<>>",
            "         THEN Run(rest, o.pc, [o.e EXCEPT ![o.lock] = [L EXCEPT !.locked = TRUE]], slot)",
            "         ELSE Suspend(rest, o.wpc, [o.e EXCEPT ![o.lock] = [L EXCEPT !.waiters = Append(@, slot)]])",
            '    [] o.k = "exit" ->',
            '         IF rest = <<>> THEN [k |-> "done", fs |-> <<>>, e |-> o.e]',
            "         ELSE LET caller == rest[Len(rest)]",
            "                  back == LoadEnv(caller, o.e)",
            "              IN Run(SubSeq(rest, 1, Len(rest) - 1), caller.pc,",
            '                     IF o.e.ctl = "raise" THEN [back EXCEPT !.ctl = "raise", !.exc = o.e.exc]',
            "                     ELSE [back EXCEPT ![caller.into] = o.e.ret], slot)",
            (
                f"Runnable(fs, slot, G) == LET pc == fs[Len(fs)].pc IN CASE {runnable} [] OTHER -> TRUE"
                if runnable
                else "Runnable(fs, slot, G) == TRUE"
            ),
            f"Globals == {STATE}",
            "FreeSlots == {s \\in 1..MaxTasks : tasks[s] = Free}",
            "FirstFree == CHOOSE s \\in FreeSlots : \\A j \\in FreeSlots : s <= j",
            "(* Take a task's run: its error check, the new state, and the task left in its slot. *)",
            "Finish(r, slot, task, label) ==",
            '  LET after == IF r.k = "done" THEN [tasks EXCEPT ![slot] = Free]',
            "               ELSE [tasks EXCEPT ![slot] = [task EXCEPT !.fs = r.fs]]",
            f"      c == CanonTasks({_record(variables, 'r.e.')}, after)",
            '  IN /\\ IF r.k = "done" /\\ r.e.ctl = "raise" THEN ThrowCheck(r.e, "") ELSE TRUE',
            f"     /\\ <<c.st, c.ts>> # <<{STATE}, tasks>>",
            f"     /\\ {STATE}' = c.st",
            "     /\\ tasks' = c.ts",
            "     /\\ last' = label",
            "Resume(s) ==",
            "  /\\ tasks[s] # Free",
            "  /\\ Runnable(tasks[s].fs, s, Globals)",
            "  /\\ LET fs == tasks[s].fs",
            "         top == fs[Len(fs)]",
            "     IN Finish(Run(SubSeq(fs, 1, Len(fs) - 1), top.pc, LoadEnv(top, Globals), s), s, tasks[s],",
            '               [act |-> "resume", fn |-> tasks[s].fn, args |-> tasks[s].args, slot |-> s])',
        ]

    def _compile_functions(self, names: list[str]) -> list[str]:
        """Compile the named functions and every module function they call into operators."""
        self._require(*names)
        operators = []
        while any(function.name not in self.compiled for function in list(self.functions.values())):
            function = next(function for function in self.functions.values() if function.name not in self.compiled)
            self.compiled.add(function.name)
            built = (len(self.definitions), len(self.recursive))
            if function.name in self.grafter.refusals:
                operators.append(self._refused_graft(function, self.grafter.refusals[function.name]))
                continue
            try:
                if isinstance(function.node, ast.AsyncFunctionDef):
                    try:
                        self.lowering.lower(function)
                    except LoweringError as error:
                        raise TranslationError(str(error)) from error
                else:
                    operators.append(self._function_operator(function))
            except TranslationError as error:
                if function.name not in self.grafter.nodes:
                    raise
                # Drop what the half-translated function left, so the module stays well-formed.
                del self.definitions[built[0] :], self.recursive[built[1] :]
                reason = self.grafter.plain(f"in {self.grafter.origin(function.name)}: {error}")
                operators.append(self._refused_graft(function, reason))
        return operators

    def _refused_graft(self, function: _Function, reason: str) -> str:
        """A library function tla-py can't translate stops the check when, and only when, a call reaches it:
        code that calls it on one branch translates. --explain names it, as such a stop may be reached."""
        self.run_time_stops.append(reason)
        # The reason may quote a non-ASCII literal of the library's; the TLA+ text spells it with escapes.
        spelled = reason.encode("ascii", "backslashreplace").decode("ascii")
        operator = f"F_{function.name}(e) == Raise(e, Gap({string_literal(spelled)}))"
        function.code[:] = [operator]
        if f"F_{function.name}(_)" not in self.recursive:
            self.recursive.append(f"F_{function.name}(_)")
        return operator

    def _init(self, variables: list[str]) -> list[str]:
        unset = self._unset_hints()
        domains = []
        # Objects are laid out together, so references between names number the heap as Canon does.
        named = [name for name in self.model.state_names if name not in unset]
        values, heap = self.classes.layout([self.model.initial_states[0][name] for name in named])
        laid_out = dict(zip(named, values, strict=True))
        laid_out[HEAP] = f"<<{', '.join(heap)}>>"
        for name in self.state:
            if name in laid_out:
                domains.append(f"g_{name} : {{{laid_out[name]}}}")
                continue
            # The first initial state holds the module's own value; the module itself may have moved on.
            values = list_values(unset[name]) if name in unset else [self.model.initial_states[0][name]]
            domains.append(f"g_{name} : {{{', '.join(to_tla(value) for value in values)}}}")
        records = f"[{', '.join(domains)}]"
        # An unset name's values are plain: store them, then number the heap as every step does.
        heap, lets, changes = f"r.g_{HEAP}", [], []
        for name in self.state:
            if name in unset:
                stored = self._fresh("a")
                lets.append(f"{stored} == Alloc({heap}, r.g_{name})")
                heap = f"{stored}.h"
                changes.append(f"!.g_{name} = {stored}.v")
        initial = f"LET {' '.join(lets)} IN [r EXCEPT {', '.join([*changes, f'!.g_{HEAP} = {heap}'])}]" if lets else "r"
        return ["Init ==", f"  /\\ {STATE} \\in {{CanonOf({initial}) : r \\in {records}}}"]

    def _unset_hints(self) -> dict[str, object]:
        names = {
            statement.target.id
            for statement in self.statements
            if isinstance(statement, ast.AnnAssign)
            and statement.value is None
            and isinstance(statement.target, ast.Name)
        }
        if not names:
            return {}
        hints = type_hints(self.model.module)
        # A name whose type has no list of values is no state (Model.untracked).
        return {name: hints[name] for name in names if name in self.model.state_names}

    def _actions(self, variables: list[str]) -> list[str]:
        lines = []
        disjuncts = []
        for action in self.model.actions:
            function = self.functions[action.name]
            function.grafted = frozenset(
                param
                for param, domain in zip(function.params, action.domains, strict=True)
                if any(is_instance(found) for value in domain for found in instances(value))
            )
            params = [f"a_{param}" for param in function.params]
            environment = f"Env_{action.name}({', '.join([*self._state_args(), *params])})"
            label = f'[act |-> "{{}}", fn |-> "{action.name}", args |-> <<{", ".join(params)}>>, slot |-> {{}}]'
            if action.is_async:
                if params:
                    # The arguments are stored, as a sync action's are: a list becomes a heap object.
                    stored = f"AllocSeq({STATE}.g_{HEAP}, <<{', '.join(params)}>>)"
                    arguments = [f"s0.v[{index}]" for index in range(1, len(params) + 1)]
                    environment = f"Env_{action.name}({', '.join([f'[{STATE} EXCEPT !.g_{HEAP} = s0.h]', *arguments])})"
                lines += [
                    f"Act_{action.name}{_params(params)} ==",
                    "  /\\ FreeSlots # {}",
                    f"  /\\ LET {f's0 == {stored}' + chr(10) + '         ' if params else ''}"
                    f'r == Run(<<>>, "{entry_label(action.name)}", {environment}, FirstFree) IN',
                    f'     Finish(r, FirstFree, [fn |-> "{action.name}", args |-> <<{", ".join(params)}>>,',
                    "                           fs |-> <<>>],",
                    f"            {label.format('start', 'FirstFree')})",
                ]
            else:
                lines += self._object_action(action.name, function, params, variables)
                if self.model.is_async:
                    lines += [f"  /\\ {LAST}' = {label.format('call', '0')}"]
            if params:
                disjuncts.append(f"\\E {self._bindings(action)} : Act_{action.name}({', '.join(params)})")
            else:
                disjuncts.append(f"Act_{action.name}")
        if self.model.is_async:
            disjuncts.append("\\E s \\in 1..MaxTasks : Resume(s)")
        lines.append("Next ==" if disjuncts else "Next == FALSE /\\ UNCHANGED vars")
        lines += [f"  \\/ {disjunct}" for disjunct in disjuncts]
        return lines

    def _invariants(self, variables: list[str], lines: list[str]) -> list[str]:
        names = []
        for prop in self.model.properties:
            names.append(f"Inv_{prop.name}")
            returned = self._returned_expression(self.functions[prop.name])
            if returned is not None:
                value = self._fresh("v")
                lines += [
                    f"Inv_{prop.name} ==",
                    f"  LET {value} == {returned} IN",
                    f'  /\\ IsExc({value}) => ThrowCheck([ctl |-> "raise", exc |-> {value}], "{prop.name}")',
                    f'  /\\ ~(~IsExc({value}) /\\ {value}.t = "bool" /\\ ~{value}.v)',
                ]
                continue
            call = f"F_{prop.name}(Env_{prop.name}({', '.join(self._state_args())}))"
            # Code that writes no state field can't change state, so the check would always hold.
            unchanged = (
                []
                if self._written_state(prop.name) == set()
                else [f'  /\\ Assert({self._after("r", variables)} = {STATE}, "tla-py-gap: {prop.name} changed state")']
            )
            lines += [
                f"Inv_{prop.name} ==",
                f"  LET r == {call} IN",
                f'  /\\ r.ctl = "raise" => ThrowCheck(r, "{prop.name}")',
                *unchanged,
                '  /\\ ~(r.ctl # "raise" /\\ r.ret.t = "bool" /\\ ~r.ret.v)',
            ]
        return names

    def _predicates(self, variables: list[str], lines: list[str]) -> list[str]:
        """Holds_P for each predicate a property or constraint reads; an invariant fails on its interpreter errors.

        A predicate that is also an invariant (a public leads_to target) is already checked by its Inv_.
        """
        names = []
        invariants = {prop.name for prop in self.model.properties}
        for predicate in self.model.declarations.predicates:
            function = self.functions[predicate.name]
            returned = self._returned_expression(function)
            is_checked = predicate.name not in invariants
            if returned is not None:
                value = self._fresh("v")
                lines += [
                    f"Holds_{predicate.name} ==",
                    f"  LET {value} == {returned} IN",
                    f'  ~IsExc({value}) /\\ {value}.t = "bool" /\\ {value}.v',
                ]
                check = f'  IsExc({value}) => ThrowCheck([ctl |-> "raise", exc |-> {value}], "{predicate.name}")'
                checked = [f"Inv_{predicate.name} ==", f"  LET {value} == {returned} IN", check]
            else:
                call = f"F_{predicate.name}(Env_{predicate.name}({', '.join(self._state_args())}))"
                lines += [
                    f"Holds_{predicate.name} ==",
                    f"  LET r == {call} IN",
                    '  r.ctl # "raise" /\\ r.ret.t = "bool" /\\ r.ret.v',
                ]
                checked = [
                    f"Inv_{predicate.name} ==",
                    f"  LET r == {call} IN",
                    f'  r.ctl = "raise" => ThrowCheck(r, "{predicate.name}")',
                ]
            if is_checked:
                lines += checked
                names.append(f"Inv_{predicate.name}")
        return names

    def _temporal(self, lines: list[str]) -> list[str]:
        """Prop_P for each property, in declaration order: liveness first, then the rules about steps."""
        declarations = self.model.declarations
        formulas = {
            PropertyKind.EVENTUALLY: "<>({})",
            PropertyKind.ALWAYS_EVENTUALLY: "[]<>({})",
            PropertyKind.EVENTUALLY_ALWAYS: "<>[]({})",
        }
        names = []
        for temporal in declarations.temporal:
            holds = f"Holds_{temporal.name}"
            if temporal.kind is PropertyKind.LEADS_TO:
                if temporal.target is None:
                    raise TranslationError(f"{temporal.name} leads to nothing")
                formula = f"{holds} ~> Holds_{temporal.target.name}"
            else:
                formula = formulas[temporal.kind].format(holds)
            lines.append(f"Prop_{temporal.name} == {formula}")
            names.append(f"Prop_{temporal.name}")
        for rule in declarations.step_rules:
            after = [f"{STATE}'"]
            lines += [
                f"StepOk_{rule.name} ==",
                f"  LET r == F_{rule.name}(Env_{rule.name}({', '.join([*after, STATE])})) IN",
                '  r.ctl # "raise" /\\ r.ret.t = "bool" /\\ r.ret.v',
                f"Prop_{rule.name} == [][StepOk_{rule.name}]_vars",
            ]
            names.append(f"Prop_{rule.name}")
        return names

    def _fairness(self) -> list[str]:
        """WF_vars or SF_vars of each fair action, per argument list, and of each of its tasks in flight."""
        conjuncts = []
        for action in self.model.actions:
            level = self.model.declarations.fairness.get(action.name)
            if level is None:
                continue
            operator = "WF_vars" if level == "weak" else "SF_vars"
            params = [f"a_{param}" for param in self.functions[action.name].params]
            if params:
                conjuncts.append(f"(\\A {self._bindings(action)} : {operator}(Act_{action.name}({', '.join(params)})))")
            else:
                conjuncts.append(f"{operator}(Act_{action.name})")
            if action.is_async:
                conjuncts.append(
                    f'(\\A s \\in 1..MaxTasks : {operator}(Resume(s) /\\ {TASKS}[s].fn = "{action.name}"))'
                )
        return conjuncts

    def _bindings(self, action: Action) -> str:
        """Each parameter bound to its values, as Next and the fairness conjuncts quantify over them."""
        function = self.functions[action.name]
        for found in (found for domain in action.domains for value in domain for found in instances(value)):
            if isinstance(found, MadeAgain):
                raise TranslationError(f"{action.name} takes a {found.name}, and {found.name} can't be copied")
        if action.is_sampled:
            raise TranslationError(
                f"{action.name} takes too many argument lists to try them all, and TLC would: a sample runs in Python"
            )
        return ", ".join(
            f"a_{param} \\in {{{', '.join(self._argument_literal(value, param, function) for value in domain)}}}"
            for param, domain in zip(function.params, action.domains, strict=True)
        )

    def _argument_literal(self, value: object, param: str, function: _Function) -> str:
        if param in function.grafted:
            return self.classes.grafted(value)
        return to_tla(value)

    def _after(self, result: str, variables: list[str]) -> str:
        """The state record a call leaves: with objects, its heap renumbered (CanonOf); else its g_ fields."""
        if self.model.is_async:
            return f"CanonTasks({_record(variables, f'{result}.')}, {TASKS}).st"
        return f"CanonOf({result})"

    def _canon_operator(self, variables: list[str]) -> str:
        """CanonOf(r): the state record of env r, its heap renumbered and its unreached objects dropped."""
        others = variables[:-1]
        fields = [f"{name} |-> c[1][{index}]" for index, name in enumerate(others, start=1)]
        fields.append(f"g_{HEAP} |-> c[2]")
        return (
            f"CanonOf(r) == LET c == Canon(<<{', '.join(f'r.{name}' for name in others)}>>, r.g_{HEAP}) IN "
            f"[{', '.join(fields)}]"
        )

    def _canon_tasks(self, variables: list[str]) -> list[str]:
        """CanonTasks(st, ts): state record st and tasks ts with the heap renumbered from both.

        A suspended frame's locals refer into the heap, so they are roots of the walk alongside state,
        slot by slot and frame by frame, each function's fields in a fixed order (FrameRoots).
        """
        others = variables[:-1]
        roots, maps = [], []
        for name, labels in self.lowering.out.function_labels.items():
            function = self.functions[name]
            fields = self._frame_fields(function)
            listed = ", ".join(f'"{label}"' for label in labels)
            values = [
                f"PendingRet(e.{field_name})" if field_name.startswith(PENDING) else f"e.{field_name}"
                for field_name in fields
            ]
            changes = [
                f"!.{field_name} = PendingMap(@, F)" if field_name.startswith(PENDING) else f"!.{field_name} = F(@)"
                for field_name in fields
            ]
            mapped = f"[e EXCEPT {', '.join(changes)}]" if changes else "e"
            roots.append(f"pc \\in {{{listed}}} -> <<{', '.join(values)}>>")
            maps.append(f"pc \\in {{{listed}}} -> {mapped}")
        renumbered = ", ".join(f"{name} |-> Renumber(st.{name}, seen)" for name in others)
        return [
            *self._generator_operators(),
            "(* The return value a pending way out of a finally block holds; it may refer into the heap. *)",
            'PendingRet(p) == IF "ret" \\in DOMAIN p THEN p.ret ELSE Unbound',
            'PendingMap(p, F(_)) == IF "ret" \\in DOMAIN p THEN [p EXCEPT !.ret = F(@)] ELSE p',
            f"FrameRoots(pc, e) == CASE {' [] '.join([*roots, 'OTHER -> <<>>'])}",
            f"FrameMap(pc, e, F(_)) == CASE {' [] '.join([*maps, 'OTHER -> e'])}",
            "RECURSIVE FrameSeqRoots(_, _), TaskRoots(_, _)",
            "FrameSeqRoots(fs, i) ==",
            "  IF i > Len(fs) THEN <<>> ELSE FrameRoots(fs[i].pc, fs[i].e) \\o FrameSeqRoots(fs, i + 1)",
            "RenumberFrame(fr, F(_)) == [fr EXCEPT !.e = FrameMap(fr.pc, fr.e, F)]",
            "TaskRoots(ts, s) ==",
            "  IF s > MaxTasks THEN <<>>",
            "  ELSE (IF ts[s] = Free THEN <<>> ELSE FrameSeqRoots(ts[s].fs, 1)) \\o TaskRoots(ts, s + 1)",
            "CanonTasks(st, ts) ==",
            f"  LET seen == VisitSeq(st.g_{HEAP}, <<{', '.join(f'st.{name}' for name in others)}>>",
            "                       \\o TaskRoots(ts, 1), <<>>)",
            "      F(v) == Renumber(v, seen)",
            f"  IN [st |-> [{renumbered}{', ' if renumbered else ''}g_{HEAP} |->",
            f"               [j \\in 1..Len(seen) |-> ShiftEntry(st.g_{HEAP}[seen[j]], F)]],",
            "      ts |-> [s \\in 1..MaxTasks |-> IF ts[s] = Free THEN Free",
            "              ELSE [ts[s] EXCEPT !.fs = [i \\in DOMAIN @ |-> RenumberFrame(@[i], F)]]]]",
        ]

    def _frame_fields(self, function: _Function) -> list[str]:
        """A frame's fields in the order the heap walk visits them (FrameRoots)."""
        fields = [f"l_{param}" for param in function.params]
        fields += [f"l_{local}" for local in sorted(function.locals - set(function.params))]
        return fields + function.extra_fields

    def _generator_operators(self) -> list[str]:
        """An async generator object is a heap entry holding its suspended frame: its pc and its fields, the
        exception it handles first, in the walk's order, so Canon numbers what they refer to."""
        lines = [
            "AgenNew(h, fn, pc, v) ==",
            f'  [h |-> Append(h, [cls |-> "{CONTAINER}",',
            '                     v |-> [t |-> "agen", fn |-> fn, st |-> "new", pc |-> pc, v |-> v]]),',
            "   v |-> CRef(Len(h) + 1)]",
            "(* The heap with generator a's state replaced. *)",
            f"AgenPut(e, a, st, pc, v) == [e EXCEPT !.{HEAP_FIELD} = [@ EXCEPT ![a.id] = [@ EXCEPT !.v =",
            '  [t |-> "agen", fn |-> @.fn, st |-> st, pc |-> pc, v |-> v]]]]',
        ]
        for name in self.lowering.out.generators:
            function = self.functions[name]
            fields = ["cur", *(field for field in self._frame_fields(function) if field != AGEN_SELF)]
            packed = ", ".join(f"e.{field}" for field in fields)
            loaded = ", ".join(f"!.{field} = s[{index}]" for index, field in enumerate(fields, start=1))
            unbound = ", ".join(["c", *("Unbound" for _ in function.params)])
            lines += [
                f"AgenPack_{name}(e) == <<{packed}>>",
                f"AgenLoad_{name}(e, s) == [e EXCEPT {loaded}]",
                "(* yield x: the frame goes back into its generator object, and x to the async for that resumed it. *)",
                f"AgenYield_{name}(pc, e, x) ==",
                f'  Exit([AgenPut(e, e.{AGEN_SELF}, "ready", pc, AgenPack_{name}(e)) EXCEPT !.ctl = "return",',
                "        !.ret = x])",
                f'AgenEnd_{name}(e) == Exit([AgenPut(e, e.{AGEN_SELF}, "done", "", <<>>) EXCEPT !.ret = PyNone])',
                "(* The async for's next step: resume the generator's frame on top of the task's, as an await does. *)",
                f"AgenNext_{name}(pc, into, e, a) ==",
                f"  LET ag == e.{HEAP_FIELD}[a.id].v IN",
                '  IF ag.st = "done" THEN Jump(pc, [e EXCEPT ![into] = PyNone])',
                '  ELSE LET c == AgenPut(e, a, "running", "", <<>>) IN',
                "       CallOut(pc, into, c, ag.pc,",
                f"               [AgenLoad_{name}(Env_{name}({unbound}), ag.v) EXCEPT !.{AGEN_SELF} = a])",
            ]
        return lines

    def _object_action(self, name: str, function: _Function, params: list[str], variables: list[str]) -> list[str]:
        """A sync action over objects: graft argument objects into the heap, run, then renumber the heap."""
        heap = f"{STATE}.g_{HEAP}"
        lets = []
        arguments = []
        for param in function.params:
            if param in function.grafted:
                grafted = self._fresh("a")
                lets.append(f"LET {grafted} == Graft({heap}, a_{param}) IN")
                heap = f"{grafted}.h"
                arguments.append(f"{grafted}.r")
            else:
                arguments.append(f"a_{param}")
        if arguments:
            # Plain list, dict and set arguments become heap objects, as a stored value does.
            stored = self._fresh("a")
            lets.append(f"LET {stored} == AllocSeq({heap}, <<{', '.join(arguments)}>>) IN")
            heap = f"{stored}.h"
            arguments = [f"{stored}.v[{index}]" for index in range(1, len(arguments) + 1)]
        source = f"[{STATE} EXCEPT !.g_{HEAP} = {heap}]" if heap != f"{STATE}.g_{HEAP}" else STATE
        head = [
            f"Act_{name}{_params(params)} ==",
            *(f"  {let}" for let in lets),
            f"  LET e0 == Env_{name}({', '.join([source, *arguments])}) IN",
            f"  {function.guard} /\\",
            f"  LET r == F_{name}(e0) IN",
        ]
        checks = ['  /\\ r.ctl = "raise" => ThrowCheck(r, "")', '  /\\ r.ctl # "raise"']
        if self.model.is_async:
            # The suspended tasks' frames hold references into the heap, so they are renumbered with it.
            return [
                *head,
                f"  LET c == CanonTasks({_record(variables, 'r.')}, {TASKS}) IN",
                *checks,
                f"  /\\ <<c.st, c.ts>> # <<{STATE}, {TASKS}>>",
                f"  /\\ {STATE}' = c.st",
                f"  /\\ {TASKS}' = c.ts",
            ]
        return [*head, "  LET after == CanonOf(r) IN", *checks, f"  /\\ after # {STATE}", f"  /\\ {STATE}' = after"]

    def _returned_expression(self, function: _Function) -> str | None:
        """The TLA+ of a body that is one return of an expression over state, evaluated on the state itself.

        Such a property needs no env: it binds no local, so it can't change state or read an unbound
        name. None for any other body, and for comprehensions, whose operators extend an env.
        """
        statements = [
            statement
            for statement in function.node.body
            if not (isinstance(statement, ast.Global | ast.Pass) or is_docstring(statement))
        ]
        if len(statements) != 1 or not isinstance(statements[0], ast.Return) or statements[0].value is None:
            return None
        value = statements[0].value
        for sub in ast.walk(value):
            if isinstance(sub, ast.comprehension | ast.Lambda | ast.NamedExpr):
                return None
            if isinstance(sub, ast.Name) and sub.id in function.locals:
                return None
        built = (len(self.definitions), len(self.recursive), len(function.code))
        returned = self._expr(value, function, STATE, {})
        if (len(self.definitions), len(self.recursive), len(function.code)) != built:
            # It needs operators of its own (pattern.sub(f, ...)), which are already written out: use F_.
            del self.definitions[built[0] :], self.recursive[built[1] :], function.code[built[2] :]
            return None
        return returned

    def _state_args(self) -> list[str]:
        return [STATE]

    # --------------------------------------------------------------- functions

    def _collect_exception_classes(self) -> None:
        for node in self.statements:
            if not isinstance(node, ast.ClassDef):
                continue
            bases = [base.id for base in node.bases if isinstance(base, ast.Name)]
            exception_bases = [base for base in bases if base in self.exceptions]
            if not exception_bases:
                continue
            if len(node.bases) != 1:
                raise TranslationError(f"tla-py translates exception classes with exactly one base, not {node.name}")
            if not all(isinstance(item, ast.Pass) or is_docstring(item) for item in node.body):
                raise TranslationError(f"tla-py translates exception classes with an empty body, not {node.name}")
            self.exceptions[node.name] = exception_bases[0]

    def _require(self, *names: str) -> None:
        """Describe module functions or methods (by operator name) and every module function they call.

        Last named first, as a stack: the order fixes the order of definitions in the module, and TLC
        enumerates strings in the order it first meets them, so a reordering changes state counts at a bound.
        """
        pending = list(names)
        while pending:
            current = pending.pop()
            if current in self.functions:
                continue
            node = self.method_nodes.get(current) or self.function_nodes.get(current)
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                raise TranslationError(f"tla-py translates only plain def functions, and {current} is not one")
            misplaced = generators.misplaced_call(node, self.generator_names)
            if misplaced is not None:
                raise TranslationError(
                    "tla-py translates a generator only where it is used up at once (a for loop, a comprehension, "
                    f"list(...), ''.join(...)), line {misplaced.lineno}"
                )
            if generators.is_generator(node):
                if current in self.method_nodes and (node.name in READ_METHODS or node.name in MUTATING_METHODS):
                    # A call to it can't be told from the built-in method of that name, so its use can't be checked.
                    raise TranslationError(f"tla-py doesn't translate a generator method named .{node.name}")
                node = generators.lower(node)  # type: ignore[arg-type]
                self.generator_functions.add(current)
            if isinstance(node, ast.FunctionDef):
                node = self.hoister.function(node)
            self.functions[current] = self._describe_function(node, current)  # type: ignore[arg-type]
            pending.extend(self._called_functions(node))  # type: ignore[arg-type]

    def _require_method(self, operator: str) -> None:
        self._require(operator)

    def _describe_function(self, node: ast.FunctionDef, name: str) -> _Function:
        if name in self.method_nodes:
            for decorator in node.decorator_list:
                if not (isinstance(decorator, ast.Name) and decorator.id in ("staticmethod", "property")):
                    raise TranslationError(f"tla-py doesn't translate the decorator on the method {name}")
        elif node.decorator_list:
            self._definition(node.name, as_callee=False)
        params = parameter_names(node)
        declared_global = {name for sub in ast.walk(node) if isinstance(sub, ast.Global) for name in sub.names}
        bound_by_comprehensions = _comprehension_targets(node)
        assigned = {
            sub.id
            for sub in ast.walk(node)
            if isinstance(sub, ast.Name)
            and isinstance(sub.ctx, ast.Store | ast.Del)
            and id(sub) not in bound_by_comprehensions
        }
        handler_names = {sub.name for sub in ast.walk(node) if isinstance(sub, ast.ExceptHandler) and sub.name}
        function = _Function(
            name=name,
            node=node,
            params=params,
            declared_global=declared_global,
            locals=(set(params) | assigned | handler_names) - declared_global,
            plain_params=set(params) - handler_names,
        )
        return function

    def _called_functions(self, node: ast.FunctionDef) -> list[str]:
        return [
            sub.func.id
            for sub in ast.walk(node)
            if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in self.function_nodes
        ]

    def _function_operator(self, function: _Function) -> str:
        self.recursive.append(f"F_{function.name}(_)")
        if any(action.name == function.name and not action.is_async for action in self.model.actions):
            function.guard = self._guard(function)
        body = self._block(function.node.body, function, "e", {})
        if function.name in self.generator_functions:
            return self._generator_operator(function, body)
        operator = (
            f"F_{function.name}(e) ==\n"
            f"  LET r == {body} IN\n"
            '  IF r.ctl = "return" THEN [r EXCEPT !.ctl = "normal"]\n'
            '  ELSE IF r.ctl = "normal" THEN [r EXCEPT !.ret = PyNone]\n'
            "  ELSE r"
        )
        function.code.append(operator)
        return operator

    def _generator_operator(self, function: _Function, body: str) -> str:
        """A generator's operator: its body runs to the end, and the call returns what it yielded, with the
        exception it raised after yielding, if any. A generator that changes state is refused."""
        collected = f"{self._shallow(f'r.l_{generators.YIELDED}', 'r')}.v"
        operator = (
            f"F_{function.name}(e) ==\n"
            f"  LET r == {body} IN\n"
            f'  IF r.ctl = "raise" /\\ r.l_{generators.YIELDED}.t = "unbound" THEN r\n'
            f'  ELSE [r EXCEPT !.ctl = "normal", !.ret = PyGen({collected}, IF r.ctl = "raise" THEN r.exc ELSE PyNone)]'
        )
        function.code.append(operator)
        written = self._written_state(function.name)
        if written is not None:
            # The heap grows with the lists it builds; a call that changes the heap otherwise is refused where it runs.
            written.discard(f"g_{HEAP}")
        if written is None or written:
            raise TranslationError(f"tla-py translates a generator only when it changes no state ({function.name})")
        return operator

    def _define(self, function: _Function, operator: str) -> None:
        """Add a loop's or comprehension's operator, one the function's code calls."""
        self.definitions.append(operator)
        function.code.append(operator)

    def _written_state(self, name: str, seen: frozenset[str] = frozenset()) -> set[str] | None:
        """The state fields a function's TLA+ can change, through the functions it calls too.

        Read off the generated code: every write of state is an EXCEPT on a g_ field, and a call
        copies the callee's state back. None when the code writes fields some other way.
        """
        code = "\n".join(self.functions[name].code)
        if "![" in code or WHOLE_STATE_RECORD.search(code):
            return None
        written = set(re.findall(r"!\.(g_\w+) = (?!r\d+\.\1\b)", code))
        for callee in set(CALLEE.findall(code)) - seen - {name}:
            reached = self._written_state(callee, seen | {name})
            if reached is None:
                return None
            written |= reached
        return written

    def _guard(self, function: _Function) -> str:
        """Test a body's leading if ...: return statements on env e0, before the body runs.

        A call that returns at its first guard changes nothing, so it is no step; most calls in a
        state do. FALSE means some guard holds; TRUE means none does or one raised, and the body
        runs to find out what happens.
        """
        tests = []
        for statement in function.node.body:
            if isinstance(statement, ast.Global | ast.Pass) or is_docstring(statement):
                continue
            if not (isinstance(statement, ast.If) and _is_bare_guard(statement)):
                break
            tests.append(statement.test)
        guard = "TRUE"
        for test in reversed(tests):
            condition = self._fresh("c")
            expression = self._expr(test, function, "e0", {})
            guard = f"(LET {condition} == {expression} IN IsExc({condition}) \\/ (~Truthy({condition}) /\\ {guard}))"
        return guard

    def _env_operator(self, function: _Function) -> str:
        # src is the state record, or the caller's env: both hold the state in their g_ fields.
        params = ["src", *(f"p_{param}" for param in function.params)]
        fields = ['ctl |-> "normal"', "ret |-> PyNone", "exc |-> PyNone", "cur |-> PyNone"]
        fields += [f"g_{name} |-> src.g_{name}" for name in self.state]
        fields += [f"l_{param} |-> p_{param}" for param in function.params]
        fields += [f"l_{name} |-> Unbound" for name in sorted(function.locals - set(function.params))]
        fields += [f"{name} |-> Unbound" for name in function.extra_fields]
        return f"Env_{function.name}{_params(params)} == [{', '.join(fields)}]"

    def _fresh(self, prefix: str) -> str:
        return f"{prefix}{next(self.counter)}"

    # -------------------------------------------------------------- statements

    def _block(self, statements: list[ast.stmt], function: _Function, env: str, renames: dict[str, str]) -> str:
        if not statements:
            return env
        first = self._statement(statements[0], function, env, renames)
        if len(statements) == 1:
            return first
        if first == env:
            # A statement that does nothing (pass, global, a docstring) needs no binding: a block starts normal.
            return self._block(statements[1:], function, env, renames)
        after = self._fresh("e")
        rest = self._block(statements[1:], function, after, renames)
        return f'(LET {after} == {first} IN IF {after}.ctl # "normal" THEN {after} ELSE {rest})'

    def _statement(self, node: ast.stmt, function: _Function, env: str, renames: dict[str, str]) -> str:
        if not self._is_library(function):
            return self._translated_statement(node, function, env, renames)
        built = (len(self.definitions), len(self.recursive), len(function.code))
        try:
            return self._translated_statement(node, function, env, renames)
        except TranslationError as error:
            # Library code: a statement tla-py can't translate stops the check only when it runs.
            del self.definitions[built[0] :], self.recursive[built[1] :], function.code[built[2] :]
            reason = self.grafter.plain(f"in {self.grafter.origin(function.name)}: {error}")
            self.run_time_stops.append(reason)
            spelled = reason.encode("ascii", "backslashreplace").decode("ascii")
            return f"Raise({env}, Gap({string_literal(spelled)}))"

    def _bind_repeated_items(self, node: ast.stmt, function: _Function) -> list[ast.stmt] | None:
        """[[]] * n holds one list n times: make each new item first, then repeat a name for it.

        Only items built from constants move: making one has no effect another operand could see.
        The names are unbound after the statement, so a waiting task holds no extra reference.
        """
        if not isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign | ast.Expr | ast.Return):
            return None
        repeats = [
            side
            for sub in ast.walk(node)
            if isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.Mult)
            for side in (sub.left, sub.right)
            if _repeats_new_container(side)
        ]
        items = [item for side in repeats for item in side.elts if _is_new_empty_like(item)]  # type: ignore[attr-defined]
        if not items:
            return None
        rewritten = copy.deepcopy(node)
        moved = {id(item) for item in items}
        prelude: list[ast.stmt] = []
        names: list[str] = []
        # The copy's nodes, by the node of the statement each was copied from: ast.walk visits both alike.
        originals = {id(after): before for before, after in zip(ast.walk(node), ast.walk(rewritten), strict=True)}
        for sub in list(ast.walk(rewritten)):
            if isinstance(sub, ast.List | ast.Tuple):
                for index, item in enumerate(sub.elts):
                    if id(originals[id(item)]) in moved:
                        name = f"{REPEAT_PREFIX}{next(self.counter)}"
                        function.locals.add(name)
                        names.append(name)
                        prelude.append(ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=item))
                        sub.elts[index] = ast.Name(id=name, ctx=ast.Load())
        cleanup = ast.Delete(targets=[ast.Name(id=name, ctx=ast.Del()) for name in names])
        statements = [*prelude, rewritten] if isinstance(node, ast.Return) else [*prelude, rewritten, cleanup]
        return [ast.fix_missing_locations(ast.copy_location(statement, node)) for statement in statements]

    def _is_library(self, function: _Function) -> bool:
        """Is this a function or method grafted from another module?"""
        if function.name in self.grafter.nodes:
            return True
        owner = self.classes.owner_of(function.name)
        return owner is not None and owner.node is not None and owner.node.name in self.grafter.classes

    def _translated_statement(self, node: ast.stmt, function: _Function, env: str, renames: dict[str, str]) -> str:
        if has_walrus(node) and (rewritten := hoist(node)) is not None:
            return self._block(rewritten, function, env, renames)
        if (rewritten := self._bind_repeated_items(node, function)) is not None:
            return self._block(rewritten, function, env, renames)
        match node:
            case ast.Pass() | ast.Global():
                return env
            case ast.Expr(value=ast.Constant()):
                return env
            case ast.Expr(value=value):
                self.discarded_call = value
                return self._effect(value, function, env, renames, lambda new_env, _result: new_env)
            case ast.Return(value=None):
                return f'[{env} EXCEPT !.ctl = "return", !.ret = PyNone]'
            case ast.Return(value=value):
                return self._effect(
                    value, function, env, renames,
                    lambda new_env, result: f'[{new_env} EXCEPT !.ctl = "return", !.ret = {result}]',
                )  # fmt: skip
            case ast.Assign(targets=targets, value=value):
                return self._effect(
                    value,
                    function,
                    env,
                    renames,
                    lambda new_env, result: self._assign_all(targets, result, function, new_env, renames),
                )
            case ast.AnnAssign(value=None):
                return env
            case ast.AnnAssign(target=target, value=value) if value is not None:
                return self._effect(
                    value,
                    function,
                    env,
                    renames,
                    lambda new_env, result: self._assign(target, result, function, new_env, renames),
                )
            case ast.AugAssign(target=target, op=op, value=value):
                return self._augmented(target, op, value, function, env, renames)
            case ast.If(test=test, body=body, orelse=orelse):
                return self._with_value(
                    self._expr(test, function, env, renames),
                    env,
                    lambda condition: (
                        f"IF Truthy({condition}) THEN {self._block(body, function, env, renames)} "
                        f"ELSE {self._block(orelse, function, env, renames)}"
                    ),
                )
            case ast.For():
                return self._for(node, function, env, renames)
            case ast.While():
                return self._while(node, function, env, renames)
            case ast.Break():
                return f'[{env} EXCEPT !.ctl = "break"]'
            case ast.Continue():
                return f'[{env} EXCEPT !.ctl = "continue"]'
            case ast.Raise():
                return self._raise(node, function, env, renames)
            case ast.Assert(test=test, msg=message):
                return self._assert(test, message, function, env, renames)
            case ast.Try():
                return self._try(node, function, env, renames)
            case ast.Delete(targets=targets):
                if len(targets) != 1:
                    raise TranslationError(f"tla-py translates del with one target, line {node.lineno}")
                return self._delete(targets[0], function, env, renames)
        raise TranslationError(f"tla-py can't translate {type(node).__name__} statements yet (line {node.lineno})")

    def _effect(
        self,
        value: ast.expr,
        function: _Function,
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        """Evaluate an expression that may change state, then continue with the new env and its value, raw:
        what a statement does with it (binds, returns or drops it) keeps its lists, dicts and sets shared."""
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in self.function_nodes:
            return self._user_call(value, function, env, renames, then)
        if isinstance(value, ast.Call) and self.is_construction(value):
            return self._construct(value, function, env, renames, then)
        if isinstance(value, ast.Call) and self._declared_no_effect(value, function, renames):
            return self._with_value(
                self._call(value, function, env, renames, raw=True), env, lambda result: then(env, result)
            )
        if isinstance(value, ast.Call) and self.is_user_method_call(value):
            if value.func.attr in MUTATING_METHODS:  # type: ignore[attr-defined]
                # A class in the module has a method named like list's or set's: dispatch on the receiver.
                receiver = self._fresh("o")
                return (
                    f"(LET {receiver} == {self._expr(value.func.value, function, env, renames)} IN "  # type: ignore[attr-defined]
                    f'IF ~IsExc({receiver}) /\\ {receiver}.t = "ref" '
                    f"THEN {self._method_effect(value, function, env, renames, then)} "
                    f"ELSE {self._mutating_method(value, function, env, renames, then)})"
                )
            return self._method_effect(value, function, env, renames, then)
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Attribute)
            and value.func.attr in MUTATING_METHODS
        ):
            return self._mutating_method(value, function, env, renames, then)
        if isinstance(value, ast.Call) and self.is_advance(value):
            return self._advance(value, function, env, renames, then)
        if isinstance(value, ast.Call) and self.is_dynamic_call(value, function, renames):
            return self._dynamic_call(value, function, env, renames, then)
        return self._with_value(
            self._expr(value, function, env, renames, raw=True), env, lambda result: then(env, result)
        )

    def _is_plain(self, expression: str) -> bool:
        """True when evaluating the expression can't raise: a literal, or a read of state or a parameter."""
        return expression in self.plain_reads or LITERAL.fullmatch(expression) is not None

    def _with_value(self, expression: str, env: str, then: Callable[[str], str]) -> str:
        if self._is_plain(expression):
            return then(expression)
        name = self._fresh("v")
        return f"(LET {name} == {expression} IN IF IsExc({name}) THEN Raise({env}, {name}) ELSE {then(name)})"

    def _with_values(self, expressions: list[str], env: str, then: Callable[[list[str]], str]) -> str:
        if not expressions:
            return then([])
        return self._with_value(
            expressions[0],
            env,
            lambda first: self._with_values(expressions[1:], env, lambda rest: then([first, *rest])),
        )

    def _user_call(
        self,
        call: ast.Call,
        function: _Function,
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        name = call.func.id  # type: ignore[attr-defined]
        arguments, assemble = self._call_arguments(call, name, function, env, renames)

        def run(evaluated: list[str]) -> str:
            values = assemble(evaluated)
            result = self._fresh("r")
            back = self._fresh("e")
            copy_back = ", ".join(f"!.g_{state_name} = {result}.g_{state_name}" for state_name in self.state)
            restored = f"[{env} EXCEPT {copy_back}]"
            return (
                f"(LET {result} == {self._entered(name, values, env)} IN "
                f"LET {back} == {restored} IN "
                f'IF {result}.ctl = "raise" THEN Raise({back}, {result}.exc) ELSE {then(back, f"{result}.ret")})'
            )

        return self._with_values(arguments, env, run)

    def _call_arguments(
        self,
        call: ast.Call,
        name: str,
        function: _Function,
        env: str,
        renames: dict[str, str],
        *,
        allow_async: bool = False,
    ) -> tuple[list[str], Callable[[list[str]], list[str]]]:
        """Return the call's argument expressions in evaluation order, and how their values fill the parameters."""
        callee = self.function_nodes[name]
        if isinstance(callee, ast.AsyncFunctionDef) and not allow_async:
            raise TranslationError(f"tla-py translates a call to async function {name} only as await {name}(...)")
        if not isinstance(callee, ast.FunctionDef | ast.AsyncFunctionDef):
            raise TranslationError(f"tla-py can't translate the call to {name}")
        try:
            binding = bind(call, name, inspect.signature(self._definition(name, as_callee=True)))
        except BindingError as error:
            raise TranslationError(str(error)) from error
        # An argument is passed as it is: the callee's parameter holds the caller's list, not a copy.
        return self._argument_values(binding, function, env, renames), self._assembler(binding)

    def _argument_values(self, binding: Binding, function: _Function, env: str, renames: dict[str, str]) -> list[str]:
        """The call's argument values in evaluation order; *x's value is its items, checked against the call."""
        values = []
        for index, argument in enumerate(binding.arguments):
            if binding.star is not None and index == binding.star[0] and isinstance(argument, ast.Starred):
                _index, least, most = binding.star
                items = self._expr(argument.value, function, env, renames, raw=True)
                values.append(f"StarArgs({env}.{HEAP_FIELD}, {items}, {least}, {-1 if most is None else most})")
            else:
                values.append(self._expr(argument, function, env, renames, raw=True))
        return values

    def _assembler(self, binding: Binding) -> Callable[[list[str]], list[str]]:
        """Turn argument values, in evaluation order, into one value per parameter."""

        def assemble(values: list[str]) -> list[str]:
            filled = []
            for slot in binding.slots:
                given = [values[index] for index in slot.arguments]
                if slot.star_item is not None:
                    filled.append(_starred_slot(slot, given))
                elif slot.kind is inspect.Parameter.VAR_POSITIONAL:
                    filled.append(f"PyTuple(<<{', '.join(given)}>>)")
                elif slot.kind is inspect.Parameter.VAR_KEYWORD:
                    keys = ", ".join(to_tla(key) for key in slot.keys)
                    filled.append(f"PyDict(<<{keys}>>, <<{', '.join(given)}>>)")
                elif given:
                    filled.append(given[0])
                else:
                    filled.append(to_tla(slot.default))
            return filled

        return assemble

    def _definition(self, name: str, *, as_callee: bool) -> Callable[..., object]:
        """Return the def a module name runs; refuse a decorator whose own code would run instead."""
        if name in self.lambdas or name in self.missing_methods.values():
            # A function tla-py made (a lambda's, a __missing__'s): no module name holds it.
            return signature_of(self.function_nodes[name])  # type: ignore[arg-type]
        if name in self.grafter.nodes:
            # A function from another module, grafted undecorated: its own def runs.
            return getattr(self.model.module, name)
        try:
            target = resolve(name, getattr(self.model.module, name), self.model.module)
        except NotAFunctionError as error:
            raise TranslationError(str(error)) from error
        translatable = target.runs_definition_only and (
            not as_callee or target.kind in (CallKind.PLAIN, CallKind.IDENTITY)
        )
        if not translatable:
            where = "a call to it runs" if as_callee else "tla-py calls"
            raise TranslationError(
                f"{name} is {target.note}, and {where} code tla-py doesn't translate; check it with --engine python"
            )
        return target.definition

    def _mutating_method(
        self,
        call: ast.Call,
        function: _Function,
        env: str,
        renames: dict[str, str],
        then: Callable[[str, str], str],
    ) -> str:
        if not isinstance(call.func, ast.Attribute):
            raise TranslationError(f"tla-py expected a method call on line {call.lineno}")
        method = call.func.attr
        name = MUTATING_METHODS[method].get(len(call.args))
        operator: Callable[[list[str]], str] | None = (
            None if name is None else lambda values: f"{name}({', '.join(values)})"
        )
        if method == "sort":
            operator, call = self._sort_operator(call, function, env, renames)
        if operator is None or call.keywords:
            raise TranslationError(f"tla-py can't translate .{method} with these arguments (line {call.lineno})")
        if method == "setdefault" and len(call.args) == 1:
            call = ast.Call(func=call.func, args=[*call.args, ast.Constant(value=None)], keywords=[])
        return self._heap_method(call, method, operator, function, env, renames, then)

    def _assign_all(
        self, targets: list[ast.expr], value: str, function: _Function, env: str, renames: dict[str, str]
    ) -> str:
        """a = b = value: the value is stored once, so every target holds the one list Python made."""

        def assign(after: str, stored: str) -> str:
            result = after
            for target in targets:
                result = self._assign_in(target, stored, function, result, renames)
            return result

        return self._stored(value, env, assign) if len(targets) > 1 else assign(env, value)

    def _assign(self, target: ast.expr, value: str, function: _Function, env: str, renames: dict[str, str]) -> str:
        return self._assign_in(target, value, function, env, renames)

    def _assign_in(
        self,
        target: ast.expr,
        value: str,
        function: _Function,
        env: str,
        renames: dict[str, str],
        *,
        store: bool = True,
    ) -> str:
        """Bind target to value. store moves the value's plain lists, dicts and sets into the heap; a
        comprehension's own names, which nothing changes in place, hold them plain."""
        if isinstance(target, ast.Name):
            field_name = self._field(target.id, function, renames, line=target.lineno)
            if not store:
                return f"[{env} EXCEPT !.{field_name} = {value}]"
            return self._stored(value, env, lambda after, stored: f"[{after} EXCEPT !.{field_name} = {stored}]")
        if isinstance(target, ast.Attribute):
            return self._set_attribute(target, value, function, env, renames)
        if isinstance(target, ast.Tuple | ast.List):
            value = self._shallow(value, env)
            stars = [index for index, element in enumerate(target.elts) if isinstance(element, ast.Starred)]
            if len(stars) > 1:
                raise TranslationError(f"multiple starred expressions in assignment (line {target.lineno})")
            count = len(target.elts)
            unpack = (
                f"UnpackStar({value}, {stars[0]}, {count - stars[0] - 1})" if stars else f"Unpack({value}, {count})"
            )

            def bind(items_name: str) -> str:
                current = env
                for index, element in enumerate(target.elts, start=1):
                    step = self._fresh("e")
                    bound = element.value if isinstance(element, ast.Starred) else element
                    inner = self._assign_in(bound, f"{items_name}.v[{index}]", function, current, renames, store=store)
                    current = f"(LET {step} == {inner} IN {step})"
                return current

            return self._with_value(unpack, env, bind)
        if isinstance(target, ast.Subscript):
            return self._stored(
                value,
                env,
                lambda after, stored: self._heap_item(
                    target,
                    function,
                    after,
                    renames,
                    lambda container, key, _heap: f"SetItem({container}, {key}, {stored})",
                ),
            )
        raise TranslationError(f"tla-py can't assign to {type(target).__name__} (line {target.lineno})")

    def _augmented(
        self,
        target: ast.expr,
        op: ast.operator,
        value: ast.expr,
        function: _Function,
        env: str,
        renames: dict[str, str],
    ) -> str:
        operator = _binary_operator(op, target.lineno)
        if isinstance(target, ast.Name | ast.Attribute | ast.Subscript):
            return self._heap_augmented(target, op, value, operator, function, env, renames)
        raise TranslationError(f"tla-py can't translate augmented assignment to {type(target).__name__}")

    def _delete(self, target: ast.expr, function: _Function, env: str, renames: dict[str, str]) -> str:
        if isinstance(target, ast.Subscript):
            return self._heap_item(
                target, function, env, renames, lambda container, key, _heap: f"DelItem({container}, {key})"
            )
        if isinstance(target, ast.Name) and target.id in function.locals:
            field_name = self._field(target.id, function, renames, line=target.lineno)
            return self._with_value(
                f"Read({env}.{field_name})", env, lambda _value: f"[{env} EXCEPT !.{field_name} = Unbound]"
            )
        raise TranslationError(f"tla-py can't translate del of {ast.unparse(target)} (line {target.lineno})")

    def _for(self, node: ast.For, function: _Function, env: str, renames: dict[str, str]) -> str:
        operator = self._fresh(f"{function.name}_for")
        live = isinstance(node.iter, ast.Name | ast.Attribute | ast.Subscript)
        self.recursive.append(f"{operator}(_, _, _, _{', _' if live else ''})")
        body = self._block(node.body, function, "b", renames)
        orelse = self._block(node.orelse, function, "e", renames)
        bind = self._assign_in(node.target, "st.x" if live else "items[i]", function, "e", renames)
        # A loop over a list a name holds reads the list as it is at each step, as Python's iterator does, one
        # over an iterator advances it, and one over a dict or set stops with Python's RuntimeError when the body
        # changes its size (ForStep).
        start = (
            f"  LET st == ForStep(e0.{HEAP_FIELD}, src, items, i) IN\n"
            "  IF IsExc(st) THEN Raise(e0, st)\n"
            f"  ELSE LET e == [e0 EXCEPT !.{HEAP_FIELD} = st.h] IN\n"
            '  IF st.k = "end" '
            if live
            else "  IF i > Len(items) "
        )
        rest = ", src" if live else ""
        self._define(
            function,
            f"{operator}({'e0' if live else 'e'}, items, i, tail{rest}) ==\n"
            + start
            + f'THEN (IF tail.t # "none" THEN Raise(e, tail) ELSE {orelse})\n'
            f"  ELSE LET b0 == {bind} IN\n"
            f'       IF b0.ctl # "normal" THEN b0\n'
            f"       ELSE LET b == b0 IN LET a == {body} IN\n"
            f'            IF a.ctl = "break" THEN [a EXCEPT !.ctl = "normal"]\n'
            f'            ELSE IF a.ctl = "continue"\n'
            f'              THEN {operator}([a EXCEPT !.ctl = "normal"], items, i + 1, tail{rest})\n'
            f'            ELSE IF a.ctl # "normal" THEN a\n'
            f"            ELSE {operator}(a, items, i + 1, tail{rest})",
        )
        if not live:
            return self._with_value(
                self._iterate(self._iterated(node.iter, function, env, renames), env, "ForItems"),
                env,
                lambda items: f"{operator}({env}, {items}.v, 1, {items}.tail)",
            )
        return self._with_value(
            self._expr(node.iter, function, env, renames, raw=True),
            env,
            lambda source: self._with_value(
                self._iterate(f"LoopSource({env}.{HEAP_FIELD}, {source})", env, "ForItems"),
                env,
                lambda items: f"{operator}({env}, {items}.v, 1, {items}.tail, {source})",
            ),
        )

    def _iterated(self, node: ast.expr, function: _Function, env: str, renames: dict[str, str]) -> str:
        """What a for loop, a comprehension or a copy iterates: with containers in the heap, the items keep
        their references, so for row in rows: row.append(x) changes each row."""
        source = self._iteration_source(node, function, env, renames, shallow=True)
        if source is not None:
            return source
        return self._shallow(self._expr(node, function, env, renames, raw=True), env)

    def _iterate(self, expression: str, env: str, iterate: str = "Iter") -> str:
        """The items of a value, by iterate (Iter, or ForItems for a for loop); an object's own __iter__ runs."""
        name = self._fresh("i")
        items = self._hooked(
            "__iter__", name, f"{iterate}({name})", lambda: f"{iterate}({self._hook('__iter__', name, [], env, 0)})"
        )
        return f"(LET {name} == {expression} IN IF IsExc({name}) THEN {name} ELSE {items})"

    def _while(self, node: ast.While, function: _Function, env: str, renames: dict[str, str]) -> str:
        operator = self._fresh(f"{function.name}_while")
        self.recursive.append(f"{operator}(_)")
        test = self._expr(node.test, function, "e", renames)
        body = self._block(node.body, function, "e", renames)
        orelse = self._block(node.orelse, function, "e", renames)
        self._define(
            function,
            f"{operator}(e) ==\n"
            f"  LET c == {test} IN\n"
            "  IF IsExc(c) THEN Raise(e, c)\n"
            f"  ELSE IF ~Truthy(c) THEN {orelse}\n"
            f"  ELSE LET a == {body} IN\n"
            '       IF a.ctl = "break" THEN [a EXCEPT !.ctl = "normal"]\n'
            f'       ELSE IF a.ctl = "continue" THEN {operator}([a EXCEPT !.ctl = "normal"])\n'
            '       ELSE IF a.ctl # "normal" THEN a\n'
            f"       ELSE {operator}(a)",
        )
        return f"{operator}({env})"

    def _raise(self, node: ast.Raise, function: _Function, env: str, renames: dict[str, str]) -> str:
        if node.cause is not None:
            return self._raise_from(node, function, env, renames)
        exc = node.exc
        if exc is None:
            return (
                f'IF {env}.cur.t = "exc" THEN Raise({env}, {env}.cur) '
                f'ELSE Raise({env}, Err("RuntimeError", "No active exception to reraise"))'
            )
        if isinstance(exc, ast.Name) and exc.id in self.exceptions:
            return f'Raise({env}, Exc("{exc.id}", "", TRUE))'
        if isinstance(exc, ast.Name) and exc.id in function.locals:
            field_name = self._field(exc.id, function, renames, line=exc.lineno)
            return self._with_value(
                f"Read({env}.{field_name})",
                env,
                lambda value: (
                    f'IF {value}.t = "exc" THEN Raise({env}, {value}) '
                    f'ELSE Raise({env}, Err("TypeError", "exceptions must derive from BaseException"))'
                ),
            )
        if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name) and exc.func.id in self.exceptions:
            if exc.keywords or len(exc.args) > 1:
                raise TranslationError(f"tla-py translates exceptions with at most one argument (line {node.lineno})")
            if not exc.args:
                return f'Raise({env}, Exc("{exc.func.id}", "", TRUE))'
            return self._with_value(
                self._expr(exc.args[0], function, env, renames),
                env,
                lambda message: f'Raise({env}, Exc("{exc.func.id}", ExcText({message}), TRUE))',
            )
        raise TranslationError(f"tla-py can't translate this raise (line {node.lineno})")

    def _raise_from(self, node: ast.Raise, function: _Function, env: str, renames: dict[str, str]) -> str:
        """raise X from Y: Y only becomes X.__cause__, which nothing translated reads. Y is None, an exception
        class or the exception an enclosing except clause caught, so evaluating it can't fail or change anything."""
        cause = node.cause
        plain = ast.copy_location(ast.Raise(exc=node.exc, cause=None), node)
        caught = any(
            isinstance(handler, ast.ExceptHandler)
            and isinstance(cause, ast.Name)
            and handler.name == cause.id
            and any(sub is node for sub in ast.walk(handler))
            and not any(
                isinstance(sub, ast.Name) and sub.id == cause.id and isinstance(sub.ctx, ast.Store)
                for statement in handler.body
                for sub in ast.walk(statement)
            )
            for handler in ast.walk(function.node)
        )
        is_class = isinstance(cause, ast.Name) and cause.id in self.exceptions and cause.id not in function.locals
        if node.exc is None or not (caught or is_class or (isinstance(cause, ast.Constant) and cause.value is None)):
            raise TranslationError(
                f"tla-py translates raise X from None, from a class or from the exception being handled "
                f"(line {node.lineno})"
            )
        return self._raise(plain, function, env, renames)

    def _assert(
        self, test: ast.expr, message: ast.expr | None, function: _Function, env: str, renames: dict[str, str]
    ) -> str:
        def fail() -> str:
            if message is None:
                return f'Raise({env}, Err("AssertionError", ""))'
            return self._with_value(
                self._expr(message, function, env, renames),
                env,
                lambda text: f'Raise({env}, Err("AssertionError", ExcText({text})))',
            )

        return self._with_value(
            self._expr(test, function, env, renames),
            env,
            lambda condition: f"IF Truthy({condition}) THEN {env} ELSE {fail()}",
        )

    def _try(self, node: ast.Try, function: _Function, env: str, renames: dict[str, str]) -> str:
        tried = self._fresh("t")
        cases = []
        for handler in node.handlers:
            classes = self._handled_classes(handler.type, handler.lineno)
            entered = f'[{tried} EXCEPT !.ctl = "normal", !.cur = {tried}.exc]'
            if handler.name:
                entered = f"[{entered} EXCEPT !.l_{handler.name} = {tried}.exc]"
            handled = self._fresh("h")
            finished = self._fresh("z")
            body = self._block(handler.body, function, handled, renames)
            cleanup = f"!.cur = {env}.cur" + (f", !.l_{handler.name} = Unbound" if handler.name else "")
            set_literal = ", ".join(f'"{name}"' for name in sorted(classes))
            cases.append(
                f"{tried}.exc.cls \\in {{{set_literal}}} -> "
                f"(LET {handled} == {entered} IN LET {finished} == {body} IN [{finished} EXCEPT {cleanup}])"
            )
        body = self._block(node.body, function, env, renames)
        orelse = self._block(node.orelse, function, tried, renames)
        handled_expression = f"CASE {' [] '.join(cases)} [] OTHER -> {tried}" if cases else tried
        result = (
            f"(LET {tried} == {body} IN "
            f'IF {tried}.ctl = "raise" THEN ({handled_expression}) '
            f'ELSE IF {tried}.ctl = "normal" THEN {orelse} ELSE {tried})'
        )
        if not node.finalbody:
            return result
        outcome = self._fresh("o")
        final_env = self._fresh("f")
        final = self._block(node.finalbody, function, final_env, renames)
        done = self._fresh("z")
        return (
            f'(LET {outcome} == {result} IN LET {final_env} == [{outcome} EXCEPT !.ctl = "normal"] IN '
            f"LET {done} == {final} IN "
            f'IF {done}.ctl = "normal" '
            f"THEN [{done} EXCEPT !.ctl = {outcome}.ctl, !.ret = {outcome}.ret, !.exc = {outcome}.exc] "
            f"ELSE {done})"
        )

    def _handled_classes(self, handler: ast.expr | None, line: int) -> set[str]:
        if handler is None:
            return set(self.exceptions)
        names = handler.elts if isinstance(handler, ast.Tuple) else [handler]
        caught: set[str] = set()
        for name in names:
            handled = self._exception_class(name)
            if handled is None:
                raise TranslationError(f"tla-py can't translate the except clause on line {line}")
            caught |= {cls for cls in self.exceptions if handled and self._is_subclass(cls, handled)}
        return caught

    def _exception_class(self, node: ast.expr) -> str | None:
        """The class an except clause names: a built-in's or the model's name, "" for a class from another
        module (nothing translated code raises is one of those), or None when it isn't a class tla-py knows."""
        target = self._module_object(node)
        if not (isinstance(target, type) and issubclass(target, BaseException)):
            return None
        if target in self.grafter.exception_names:
            return self.grafter.exception_names[target]
        name = target.__name__
        is_builtin = getattr(builtins, name, None) is target
        is_model_class = target.__module__ == self.model.module.__name__ and name not in BUILTIN_EXCEPTIONS
        if is_builtin or is_model_class:
            return name if name in self.exceptions else None
        return ""

    def _is_subclass(self, cls: str, base: str) -> bool:
        current: str | None = cls
        while current is not None:
            if current == base:
                return True
            current = self.exceptions[current]
        return False

    # ------------------------------------------------------------- expressions

    def _field(self, name: str, function: _Function, renames: dict[str, str], *, line: int | None) -> str:
        if name in renames:
            return renames[name]
        if name in function.locals:
            return f"l_{name}"
        if name in self.state:
            return f"g_{name}"
        raise TranslationError(f"tla-py can't write to {name} in {function.name}" + (f" (line {line})" if line else ""))

    def _expr(
        self, node: ast.expr, function: _Function, env: str, renames: dict[str, str], *, raw: bool = False
    ) -> str:
        """The TLA+ of an expression's value; raw keeps the lists, dicts and sets it reaches as references."""
        match node:
            case ast.Constant(value=value):
                return to_tla(value)
            case ast.Name(id=name):
                read = self._name(name, function, env, renames, node.lineno)
                return read if raw else self._load(read, env)
            case ast.BinOp(left=left, op=op, right=right):
                operator = _binary_operator(op, node.lineno)
                if raw and isinstance(op, ast.Mult) and any(_repeats_new_container(side) for side in (left, right)):
                    raise TranslationError(
                        f"tla-py doesn't translate {ast.unparse(node)}, whose items are one container Python shares "
                        f"for every repeat; build the items with a comprehension (line {node.lineno})"
                    )
                if raw and isinstance(op, ast.Add | ast.Mult):
                    # [a] + [b] and [a] * n hold a and b themselves, not copies.
                    return self._strict(
                        [
                            self._expr(left, function, env, renames, raw=True),
                            self._expr(right, function, env, renames, raw=True),
                        ],
                        lambda values: f"{operator}({self._shallow(values[0], env)}, {self._shallow(values[1], env)})",
                    )
                return self._strict(
                    [self._expr(left, function, env, renames), self._expr(right, function, env, renames)],
                    lambda values: f"{operator}({values[0]}, {values[1]})",
                )
            case ast.UnaryOp(op=op, operand=operand):
                unary = {ast.USub: "Neg", ast.UAdd: "Pos", ast.Not: "Not", ast.Invert: "Invert"}.get(type(op))
                if unary is None:
                    raise TranslationError(f"tla-py can't translate {type(op).__name__} (line {node.lineno})")
                return self._strict(
                    [self._expr(operand, function, env, renames)], lambda values: f"{unary}({values[0]})"
                )
            case ast.BoolOp(op=op, values=values):
                return self._bool_op(isinstance(op, ast.And), values, function, env, renames, raw=raw)
            case ast.Compare(left=left, ops=ops, comparators=comparators):
                return self._compare(left, ops, comparators, function, env, renames)
            case ast.IfExp(test=test, body=body, orelse=orelse):
                condition = self._fresh("c")
                return (
                    f"(LET {condition} == {self._expr(test, function, env, renames)} IN "
                    f"IF IsExc({condition}) THEN {condition} ELSE IF Truthy({condition}) "
                    f"THEN {self._expr(body, function, env, renames, raw=raw)} "
                    f"ELSE {self._expr(orelse, function, env, renames, raw=raw)})"
                )
            case ast.Subscript(value=value, slice=key):
                if isinstance(key, ast.Slice):
                    return self._slice(value, key, function, env, renames, raw=raw)
                # With containers in the heap, the container is read one level: its item keeps its references.
                container = self._expr(value, function, env, renames, raw=True)
                item = self._strict(
                    [container, self._expr(key, function, env, renames)],
                    lambda values: self._hooked(
                        "__getitem__",
                        values[0],
                        self._missing_or(
                            values[0],
                            values[1],
                            f"GetItem({self._shallow(values[0], env)}, {values[1]})",
                            function,
                            env,
                        ),
                        lambda: self._hook("__getitem__", values[0], [values[1]], env, node.lineno),
                    ),
                )
                return item if raw else self._load(item, env)
            case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
                kind = {ast.List: "PyList", ast.Tuple: "PyTuple", ast.Set: "ToSet"}[type(node)]
                # A set's items are hashable, so they hold no list, dict or set to share.
                held = raw and not isinstance(node, ast.Set)
                return self._strict(
                    [
                        self._iterate(
                            self._iterated(element.value, function, env, renames)
                            if held
                            else self._expr(element.value, function, env, renames),
                            env,
                        )
                        if isinstance(element, ast.Starred)
                        else self._expr(element, function, env, renames, raw=held)
                        for element in elements
                    ],
                    lambda values: f"{kind}({_spliced(elements, values)})",
                )
            case ast.Dict(keys=keys, values=values):
                if any(key is None for key in keys):
                    raise TranslationError(f"tla-py can't translate ** in a dict display (line {node.lineno})")
                expressions = []
                for key, item in zip(keys, values, strict=True):
                    if key is None:
                        raise TranslationError(f"tla-py can't translate ** in a dict display (line {node.lineno})")
                    expressions += [
                        self._expr(key, function, env, renames),
                        self._expr(item, function, env, renames, raw=raw),
                    ]

                def build(evaluated: list[str]) -> str:
                    result = "PyDict(<<>>, <<>>)"
                    for index in range(0, len(evaluated), 2):
                        result = f"SetItem({result}, {evaluated[index]}, {evaluated[index + 1]})"
                    return result

                return self._strict(expressions, build)
            case ast.Attribute(value=ast.Name(id=owner), attr=attribute) if owner == self.before_params.get(
                function.name
            ):
                if attribute not in self.state:
                    raise TranslationError(
                        f"{function.name} reads {owner}.{attribute}, but {attribute} is no state (line {node.lineno})"
                    )
                read = f"{env}.l_{owner}.g_{attribute}"
                # The state before refers into the heap before: read it out as a plain value.
                read = f"Load({env}.l_{owner}.g_{HEAP}, {read})"
                self.plain_reads.add(read)
                return read
            case ast.JoinedStr(values=parts):
                return self._format_string(parts, function, env, renames, node.lineno)
            case ast.Call(func=ast.Name(id=name), args=[ast.Constant(value=str() as reason)]) if name == REFUSED:
                raise TranslationError(reason)
            case ast.Call(func=ast.Name(id=name), args=[ast.Constant(value=str() as lifted), *captured]) if (
                name == CLOSURE
            ):
                # A lambda: a function value that carries what it captured, as a closure's cells do.
                self._require(lifted)
                return self._strict(
                    [self._expr(value, function, env, renames, raw=True) for value in captured],
                    lambda values: f'[t |-> "fn", n |-> "{lifted}", c |-> <<{", ".join(values)}>>]',
                )
            case ast.Call():
                return self._call(node, function, env, renames, raw=raw)
            case ast.Attribute():
                named = self._type_name(node, function, env, renames)
                if named is not None:
                    return named
                value = self._attribute_value(node, function, renames)
                if value is not UNRESOLVED:
                    return to_tla(value)
                if node.attr in BINDABLE:
                    bound = self._bound_method(node, function, env, renames)
                    return bound if raw else self._load(bound, env)
                attribute = self._attribute(node, function, env, renames)
                return attribute if raw else self._load(attribute, env)
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp():
                kind = "set" if isinstance(node, ast.SetComp) else "list"
                return self._comprehension(node, kind, function, env, renames, raw=raw and kind == "list")
            case ast.DictComp():
                return self._comprehension(node, "dict", function, env, renames, raw=raw)
        raise TranslationError(f"tla-py can't translate {type(node).__name__} expressions yet (line {node.lineno})")

    def _strict(self, expressions: list[str], combine: Callable[[list[str]], str]) -> str:
        """Evaluate expressions left to right; the first exception is the result."""
        if not expressions:
            return combine([])
        names = [expression if self._is_plain(expression) else self._fresh("x") for expression in expressions]
        result = combine(names)
        for name, expression in reversed(list(zip(names, expressions, strict=True))):
            if name != expression:
                result = f"(LET {name} == {expression} IN IF IsExc({name}) THEN {name} ELSE {result})"
        return result

    def _name(self, name: str, function: _Function, env: str, renames: dict[str, str], line: int) -> str:
        if name == FACTORY_SENTINEL:
            return '[t |-> "factory"]'
        if name in self.locks and name not in function.locals:
            raise TranslationError(
                f"tla-py translates the lock {name} only in async with {name}: (line {line} of {function.name})"
            )
        if name in renames:
            return f"{env}.{renames[name]}"
        if name == self.before_params.get(function.name):
            raise TranslationError(
                f"tla-py translates {name}, the state before the step, only as {name}.<state name> "
                f"(line {line} of {function.name})"
            )
        if name in function.locals:
            if name in function.params:
                read = f"{env}.l_{name}"
                if name in function.plain_params:
                    self.plain_reads.add(read)
                return read
            return f"Read({env}.l_{name})"
        if name in self.state:
            read = f"{env}.g_{name}"
            self.plain_reads.add(read)
            return read
        if isinstance(self.function_nodes.get(name), ast.FunctionDef):
            # A module function as a value: calling what holds it runs the function (see _dynamic_call).
            self._require(name)
            return f'[t |-> "fn", n |-> "{name}"]'
        value = getattr(self.model.module, name, getattr(builtins, name, None))
        if isinstance(value, type) and value in self.classes.by_class:
            return f'PyType("ref:{self.classes.by_class[value].name}")'
        if (
            isinstance(value, type)
            and value.__name__ in self.classes.enums
            and self.classes.enums[value.__name__] is value
        ):
            return f'PyType("enum:{value.__name__}")'
        if value is NotImplemented or (isinstance(value, type) and value.__module__ == "builtins"):
            # NotImplemented, and a built-in type as a value (type(x) is int): constants of PyRuntime's.
            return to_tla(value)
        if (
            hasattr(self.model.module, name)
            and not callable(value)
            and not isinstance(value, type)
            and typing.get_origin(value) is None
        ):
            return to_tla(value)
        raise TranslationError(f"tla-py can't translate the name {name} in {function.name} (line {line})")

    def _bool_op(
        self,
        is_and: bool,
        values: list[ast.expr],
        function: _Function,
        env: str,
        renames: dict[str, str],
        *,
        raw: bool = False,
    ) -> str:
        first = self._expr(values[0], function, env, renames, raw=raw)
        if len(values) == 1:
            return first
        rest = self._bool_op(is_and, values[1:], function, env, renames, raw=raw)
        if self._is_plain(first):
            truth = f"Truthy({self._shallow(first, env) if raw else first})"
            return f"(IF {'~' if is_and else ''}{truth} THEN {first} ELSE {rest})"
        name = self._fresh("b")
        truth = f"Truthy({self._shallow(name, env) if raw else name})"
        stop = f"~{truth}" if is_and else truth
        return f"(LET {name} == {first} IN IF IsExc({name}) \\/ {stop} THEN {name} ELSE {rest})"

    def _compare(
        self,
        left: ast.expr,
        ops: list[ast.cmpop],
        comparators: list[ast.expr],
        function: _Function,
        env: str,
        renames: dict[str, str],
    ) -> str:
        op = ops[0]
        right = comparators[0]
        # is compares the objects themselves: lists, dicts and sets as references.
        is_identity = isinstance(op, ast.Is | ast.IsNot)
        left_value = self._expr(left, function, env, renames, raw=is_identity)
        right_value = self._expr(right, function, env, renames, raw=is_identity)
        left_name = left_value if self._is_plain(left_value) else self._fresh("l")
        right_name = right_value if self._is_plain(right_value) else self._fresh("r")
        if isinstance(op, ast.Is | ast.IsNot):
            try:
                test = _identity_test(right, right_name, left, left_name)
            except TranslationError:
                test = self._identity(left, left_name, right, right_name)
            outcome = f"PyBool({'~' if isinstance(op, ast.IsNot) else ''}({test}))"
        else:
            operator = COMPARE_OPERATORS.get(type(op))
            if operator is None:
                raise TranslationError(f"tla-py can't translate {type(op).__name__} comparisons")
            outcome = f"{operator}({left_name}, {right_name})"
            if isinstance(op, ast.Eq | ast.NotEq):
                outcome = self._equality(
                    isinstance(op, ast.Eq), left_name, right_name, env, getattr(right, "lineno", 0)
                )
            elif isinstance(op, ast.In | ast.NotIn):
                line = getattr(right, "lineno", 0)
                positive = "TRUE" if isinstance(op, ast.In) else "FALSE"
                outcome = self._hooked(
                    "__contains__",
                    right_name,
                    outcome,
                    lambda: (
                        f"HookContains({self._hook('__contains__', right_name, [left_name], env, line)}, {positive})"
                    ),
                )
        if len(ops) == 1:
            result = outcome
        else:
            name = self._fresh("q")
            rest = self._compare_from(right_name, ops[1:], comparators[1:], function, env, renames)
            result = f"LET {name} == {outcome} IN IF IsExc({name}) \\/ ~Truthy({name}) THEN {name} ELSE {rest}"
        for name, value in ((right_name, right_value), (left_name, left_value)):
            if name != value:
                result = f"LET {name} == {value} IN IF IsExc({name}) THEN {name} ELSE {result}"
        return f"({result})"

    def _compare_from(
        self,
        left_name: str,
        ops: list[ast.cmpop],
        comparators: list[ast.expr],
        function: _Function,
        env: str,
        renames: dict[str, str],
    ) -> str:
        placeholder = ast.copy_location(ast.Name(id="__tla_py_left__", ctx=ast.Load()), comparators[0])
        inner = self._compare(placeholder, ops, comparators, function, env, {**renames, "__tla_py_left__": "__left__"})
        return inner.replace(f"{env}.__left__", left_name)

    def _format_string(
        self, parts: list[ast.expr], function: _Function, env: str, renames: dict[str, str], line: int
    ) -> str:
        expressions = []
        for part in parts:
            if isinstance(part, ast.Constant):
                expressions.append(to_tla(part.value))
                continue
            if not isinstance(part, ast.FormattedValue):
                raise TranslationError(f"tla-py can't translate this f-string (line {line})")
            expressions.append(self._formatted(part, function, env, renames, line))
        return self._strict(expressions, lambda values: "PyStr(" + " \\o ".join(f"{value}.v" for value in values) + ")")

    def _call(
        self, node: ast.Call, function: _Function, env: str, renames: dict[str, str], *, raw: bool = False
    ) -> str:
        func = node.func
        if self.is_dynamic_call(node, function, renames):
            called = self._dynamic_call(node, function, env, renames, None)
            return called if raw else self._load(called, env)
        if isinstance(func, ast.Name) and func.id in self.function_nodes:
            if self.model.writes.get(func.id):
                raise TranslationError(
                    f"{func.id} changes state, so tla-py translates a call to it only as a whole statement "
                    f"(x = {func.id}(...), {func.id}(...) or return {func.id}(...)), line {node.lineno}"
                )
            arguments, assemble = self._call_arguments(node, func.id, function, env, renames)

            def run(evaluated: list[str]) -> str:
                result = self._fresh("r")
                return (
                    f"(LET {result} == {self._entered(func.id, assemble(evaluated), env)} IN "
                    f'IF {result}.ctl = "raise" THEN {result}.exc ELSE {self._returned(result, env, raw=raw)})'
                )

            return self._strict(arguments, run)
        if isinstance(func, ast.Name) and func.id == "isinstance":
            return self._isinstance(node, function, env, renames)
        if self.is_construction(node):
            if isinstance(function.node, ast.AsyncFunctionDef):
                raise TranslationError(
                    f"tla-py doesn't yet translate objects in async functions (line {node.lineno} of {function.name})"
                )
            raise TranslationError(f"tla-py expected the construction on line {node.lineno} as a statement of its own")
        if self._declared_no_effect(node, function, renames):
            return self._no_effect_call(node, function, env, renames)
        if self.is_user_method_call(node):
            if func.attr in self.effects.methods:  # type: ignore[attr-defined]
                raise TranslationError(
                    f".{func.attr} changes state, so tla-py translates it only as a statement (line {node.lineno})"  # type: ignore[attr-defined]
                )
            if func.attr in READ_METHODS:  # type: ignore[attr-defined]
                # A class in the module has a method named like dict's or list's: dispatch on the receiver.
                receiver = self._fresh("o")
                return (
                    f"(LET {receiver} == {self._expr(func.value, function, env, renames)} IN "  # type: ignore[attr-defined]
                    f'IF ~IsExc({receiver}) /\\ {receiver}.t = "ref" '
                    f"THEN {self._pure_method(node, function, env, renames, raw=raw)} "
                    f"ELSE {self._library_call(node, function, env, renames, raw=raw)})"
                )
            return self._pure_method(node, function, env, renames, raw=raw)
        if isinstance(func, ast.Attribute):
            if func.attr in MUTATING_METHODS:
                raise TranslationError(
                    f".{func.attr} changes its receiver, so tla-py translates it only as a whole statement "
                    f"(line {node.lineno})"
                )
            return self._library_call(node, function, env, renames, raw=raw)
        target = self._static(func, function, renames) if isinstance(func, ast.Name) else None
        if target in (builtins.type, builtins.str, builtins.repr) and len(node.args) == 1 and not node.keywords:
            [argument] = node.args
            if not isinstance(argument, ast.Starred):
                return self._strict(
                    [self._expr(argument, function, env, renames)],
                    lambda values: self._text_or_type(target, values[0], env, node.lineno),  # type: ignore[arg-type]
                )
        if isinstance(func, ast.Name) and target is getattr(builtins, func.id, None):
            return self._builtin(func.id, node, function, env, renames, raw=raw)
        if is_value_class(target):
            return self._value_construction(target, node, function, env, renames)  # type: ignore[arg-type]
        return self._library_call(node, function, env, renames)

    def _value_construction(
        self, cls: type, node: ast.Call, function: _Function, env: str, renames: dict[str, str]
    ) -> str:
        """Point(x, y) or Tally(...): the tuple or dict, carrying its class (tla_py.value_classes)."""
        refused = value_refusal(cls)
        if refused is not None:
            raise TranslationError(f"{refused} (line {node.lineno})")
        if is_dict_subclass(cls):
            made = ast.copy_location(
                ast.Call(func=ast.Name(id="dict", ctx=ast.Load()), args=node.args, keywords=node.keywords), node
            )
            plain = self._builtin("dict", made, function, env, renames, raw=True)
            return f"TagDict({plain}, {string_literal(cls.__name__)}, {string_literal(class_key(cls))})"
        try:
            binding = bind(node, cls.__name__, inspect.signature(cls))
        except BindingError as error:
            raise TranslationError(str(error)) from error
        assemble = self._assembler(binding)
        fields = ", ".join(map(string_literal, cls._fields))  # type: ignore[attr-defined]
        named = f"{string_literal(cls.__name__)}, {string_literal(class_key(cls))}, <<{fields}>>"
        return self._strict(
            self._argument_values(binding, function, env, renames),
            lambda values: f"PyNamedTuple({named}, <<{', '.join(assemble(values))}>>)",
        )

    def _missing_or(self, container: str, key: str, read: str, function: _Function, env: str) -> str:
        """d[k], and on a KeyError from a dict subclass with __missing__, what __missing__ returns."""
        if not self.missing_methods:
            return read
        got, target, missing_key = self._fresh("g"), self._fresh("ms"), self._fresh("mk")
        function.extra_fields += [target, missing_key]
        inner = {MISSING_SELF: target, MISSING_KEY: missing_key}
        arms = []
        for key_of_class, name in sorted(self.missing_methods.items()):
            self._require(name)
            call = ast.Call(
                func=ast.Name(id=name, ctx=ast.Load()),
                args=[ast.Name(id=MISSING_SELF, ctx=ast.Load()), ast.Name(id=MISSING_KEY, ctx=ast.Load())],
                keywords=[],
            )
            called = self._expr(ast.fix_missing_locations(call), function, "me", inner, raw=True)
            # Bound with @@, not EXCEPT: an invariant's env is the state record, without these fields.
            bound = f"[{target} |-> {container}, {missing_key} |-> {key}] @@ {env}"
            arms.append(f"c.cls = {string_literal(key_of_class)} -> LET me == {bound} IN {called}")
        dispatch = " [] ".join([*arms, 'OTHER -> Gap("__missing__ of a dict subclass from another module")'])
        return (
            f"(LET {got} == {read} c == D({env}.{HEAP_FIELD}, {container}) IN "
            f'IF IsExc({got}) /\\ {got}.cls = "KeyError" /\\ c.t = "dict" /\\ "cls" \\in DOMAIN c '
            f"THEN (CASE {dispatch}) ELSE {got})"
        )

    def _builtin(
        self, name: str, node: ast.Call, function: _Function, env: str, renames: dict[str, str], *, raw: bool = False
    ) -> str:
        args = node.args
        if raw and name == "dict" and (args or node.keywords):
            return self._dict(node, function, env, renames, raw=True)
        if name == "iter" and len(args) == 1 and not node.keywords:
            # An iterator is an object: stored, it lives in the heap, and next() advances it there.
            return self._strict(
                [self._expr(args[0], function, env, renames, raw=True)],
                lambda values: f"IterOf({env}.{HEAP_FIELD}, {values[0]})",
            )
        if node.keywords or name not in BUILTINS:
            return self._library_call(node, function, env, renames)
        if (
            raw
            and name in ("list", "tuple")
            and len(args) == 1
            and not isinstance(args[0], ast.Starred | ast.GeneratorExp)
        ):
            # A copy holds the items themselves: list(rows) shares each row.
            items = self._iterate(self._iterated(args[0], function, env, renames), env)
            return items if name == "tuple" else self._strict([items], lambda values: f"PyList({values[0]}.v)")
        generator = args[0] if len(args) == 1 and isinstance(args[0], ast.GeneratorExp) else None
        if generator is not None and name in ("any", "all", "sum", "list", "tuple", "set", "frozenset"):
            return self._comprehension(generator, name, function, env, renames)
        if name == "next" and args and isinstance(args[0], ast.GeneratorExp) and len(args) <= 2:
            default = self._expr(args[1], function, env, renames) if len(args) == 2 else None
            return self._comprehension(args[0], "next", function, env, renames, default=default)
        values = [self._value_or_iteration(argument, function, env, renames) for argument in args]

        def over_items(value: str, make: Callable[[str], str]) -> str:
            items = self._fresh("it")
            return f"(LET {items} == {self._iterate(value, env)} IN IF IsExc({items}) THEN {items} ELSE {make(items)})"

        unary: dict[str, Callable[[str], str]] = {
            "len": lambda value: self._hooked(
                "__len__",
                value,
                f"PyLen({value})",
                lambda: f"HookLen({self._hook('__len__', value, [], env, node.lineno)})",
            ),
            "abs": lambda value: f"Abs({value})",
            "bool": lambda value: self._truth(value, env, node.lineno),
            "list": lambda value: over_items(value, lambda items: f"PyList({items}.v)"),
            "tuple": lambda value: self._iterate(value, env),
            "set": lambda value: over_items(value, lambda items: f"ToSet({items}.v)"),
            "frozenset": lambda value: over_items(value, lambda items: f"ToFrozenSet({items}.v)"),
            "sum": lambda value: over_items(value, lambda items: f"SumSeq({items}.v, PyInt(0))"),
            "any": lambda value: over_items(value, lambda items: self._quantified("E", items)),
            "all": lambda value: over_items(value, lambda items: self._quantified("A", items)),
        }
        empty = {
            "list": "PyList(<<>>)",
            "tuple": "PyTuple(<<>>)",
            "set": "PySet({})",
            "dict": "PyDict(<<>>, <<>>)",
            "frozenset": "PyFrozenSet({})",
        }
        if name in empty and not args:
            return empty[name]
        if name in unary and len(args) == 1:
            return self._strict(values, lambda evaluated: unary[name](evaluated[0]))
        if name == "range" and 1 <= len(args) <= 3:

            def make_range(evaluated: list[str]) -> str:
                if len(evaluated) == 1:
                    return f"RangeOf(PyInt(0), {evaluated[0]}, PyInt(1))"
                step = evaluated[2] if len(evaluated) == 3 else "PyInt(1)"
                return f"RangeOf({evaluated[0]}, {evaluated[1]}, {step})"

            return self._strict(values, make_range)
        if name == "print":
            return self._strict(values, lambda _evaluated: "PyNone")
        if name in self.exceptions:
            raise TranslationError(f"tla-py translates exception classes only in raise statements (line {node.lineno})")
        return self._library_call(node, function, env, renames)

    def _quantified(self, quantifier: str, items: str) -> str:
        index = self._fresh("j")
        return f"PyBool(\\{quantifier} {index} \\in 1..Len({items}.v) : Truthy({items}.v[{index}]))"

    def _comprehension(
        self,
        node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp,
        kind: str,
        function: _Function,
        env: str,
        renames: dict[str, str],
        *,
        default: str | None = None,
        raw: bool = False,
    ) -> str:
        """A comprehension, or a generator expression a builtin uses up; raw keeps its items references."""
        if len(node.generators) != 1 or node.generators[0].is_async:
            raise TranslationError(f"tla-py translates comprehensions with one for clause (line {node.lineno})")
        generator = node.generators[0]
        operator = self._fresh(f"{function.name}_comp")
        self.recursive.append(f"{operator}(_, _, _, _)")
        inner = dict(renames)
        for target_name in _target_names(generator.target, node.lineno):
            field_name = f"c{operator}_{target_name}"
            inner[target_name] = field_name
            function.extra_fields.append(field_name)
        bind = self._assign_in(generator.target, "items[i]", function, "e", inner, store=False)
        skip = f"{operator}(e, items, i + 1, acc)"
        if isinstance(node, ast.DictComp):
            element = self._strict(
                [self._expr(node.key, function, "b", inner), self._expr(node.value, function, "b", inner, raw=raw)],
                lambda values: f"PyTuple(<<{values[0]}, {values[1]}>>)",
            )
            step = (
                f"LET x == {element} IN IF IsExc(x) THEN x ELSE "
                f"LET d == SetItem(acc, x.v[1], x.v[2]) IN IF IsExc(d) THEN d ELSE {operator}(e, items, i + 1, d)"
            )
            finish, start = "acc", "PyDict(<<>>, <<>>)"
        else:
            element = f"LET x == {self._expr(node.elt, function, 'b', inner, raw=raw)} IN IF IsExc(x) THEN x ELSE "
            steps = {
                "list": (f"{operator}(e, items, i + 1, Append(acc, x))", COLLECTORS["list"], "<<>>"),
                "tuple": (f"{operator}(e, items, i + 1, Append(acc, x))", COLLECTORS["tuple"], "<<>>"),
                "set": (f"{operator}(e, items, i + 1, Append(acc, x))", COLLECTORS["set"], "<<>>"),
                "frozenset": (f"{operator}(e, items, i + 1, Append(acc, x))", COLLECTORS["frozenset"], "<<>>"),
                "any": (f"IF Truthy(x) THEN PyBool(TRUE) ELSE {skip}", "PyBool(FALSE)", "PyNone"),
                "all": (f"IF ~Truthy(x) THEN PyBool(FALSE) ELSE {skip}", "PyBool(TRUE)", "PyNone"),
                "next": ("x", 'IF acc.t = "nodefault" THEN Err("StopIteration", "") ELSE acc', "START"),
                "sum": (
                    f"LET s == Add(acc, x) IN IF IsExc(s) THEN s ELSE {operator}(e, items, i + 1, s)",
                    "acc",
                    "PyInt(0)",
                ),
            }
            if kind not in steps:
                raise TranslationError(f"tla-py can't translate {kind}(...) of a generator (line {node.lineno})")
            consume, finish, start = steps[kind]
            step = element + consume
        conditions = "".join(
            f"LET k{index} == {self._expr(condition, function, 'b', inner)} IN "
            f"IF IsExc(k{index}) THEN k{index} ELSE IF ~Truthy(k{index}) THEN {skip} ELSE "
            for index, condition in enumerate(generator.ifs)
        )
        self._define(
            function,
            f"{operator}(e, items, i, acc) ==\n"
            f"  IF i > Len(items) THEN {finish}\n"
            f"  ELSE LET b == {bind} IN\n"
            '       IF b.ctl = "raise" THEN b.exc\n'
            f"       ELSE {conditions}{step}",
        )
        # Python builds the generator (evaluating its first iterable) before next()'s default.
        expressions = [self._iterate(self._iterated(generator.iter, function, env, renames), env)]
        if kind == "next":
            expressions.append(default or '[t |-> "nodefault"]')
        return self._strict(
            expressions,
            lambda values: f"{operator}({env}, {values[0]}.v, 1, {values[1] if kind == 'next' else start})",
        )


def _constant_objects(tree: ast.Module, model: Model) -> frozenset[str]:
    """Module names bound to objects that aren't state and whose attributes no code in the module sets:
    reading their attributes reads constants (an imported settings object, a config instance)."""
    changed = {
        root.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute | ast.Subscript) and isinstance(node.ctx, ast.Store | ast.Del)
        for root in [_root(node)]
        if isinstance(root, ast.Name)
    }
    changed |= {
        root.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        for root in [_root(node.func.value)]
        if isinstance(root, ast.Name)
    }
    return frozenset(
        name
        for name, value in vars(model.module).items()
        if name not in model.state_names
        and name not in changed
        and is_instance(value)
        and not isinstance(value, types.ModuleType)
    )


def _root(node: ast.expr) -> ast.expr:
    while isinstance(node, ast.Attribute | ast.Subscript):
        node = node.value
    return node


def _texts(tree: ast.Module, library: Iterable[ast.AST], namespace: dict[str, object], model: Model) -> Iterator[str]:
    """Every str the program spells or starts with: literals in the model's and the grafted code, the values
    of module names (the library constants grafted in as aliases too), classes' data, and argument values."""
    for node in [tree, *library]:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str | bytes):
                yield sub.value if isinstance(sub.value, str) else sub.value.decode("latin-1")
    stack: list[object] = [*namespace.values(), *_model_values(model)]
    seen: set[int] = set()
    while stack:
        value = stack.pop()
        if id(value) in seen or isinstance(value, types.ModuleType | types.FunctionType | types.BuiltinFunctionType):
            continue
        seen.add(id(value))
        if isinstance(value, str):
            yield value
        elif isinstance(value, bytes):
            yield value.decode("latin-1")
        elif isinstance(value, dict):
            stack.extend([*value.keys(), *value.values()])
        elif isinstance(value, list | tuple | set | frozenset):
            stack.extend(value)
        elif isinstance(value, type) and value.__module__ != "builtins":
            # A class's data: its plain constants (a Pydantic class's attributes are machinery, not data).
            stack.extend(item for item in vars(value).values() if isinstance(item, str | bytes | tuple | frozenset))
        elif is_instance(value) and not hasattr(type(value), "model_fields"):
            stack.extend(instance_fields(value).values())


def _model_values(model: Model) -> list[object]:
    """Every value a model starts with or passes as an argument, so every class among them is known."""
    values: list[object] = [value for state in model.initial_states for value in state.values()]
    for action in model.actions:
        for domain in action.domains:
            values.extend(domain)
    return values


def _record(fields: list[str], prefix: str) -> str:
    """The state record whose fields are read from prefix: [g_x |-> r.g_x, ...]."""
    return f"[{', '.join(f'{name} |-> {prefix}{name}' for name in fields)}]"


def _params(names: list[str]) -> str:
    return f"({', '.join(names)})" if names else ""


def _is_bare_guard(node: ast.If) -> bool:
    """if test: return, with no else and nothing to evaluate in the return."""
    return (
        not node.orelse
        and not has_walrus(node.test)
        and len(node.body) == 1
        and isinstance(node.body[0], ast.Return)
        and (node.body[0].value is None or isinstance(node.body[0].value, ast.Constant))
    )


def _comprehension_targets(function: ast.FunctionDef) -> set[int]:
    """The ids of the nodes a comprehension in function binds: its own scope's names, not the function's."""
    return {
        id(node)
        for sub in ast.walk(function)
        if isinstance(sub, ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp)
        for generator in sub.generators
        for node in ast.walk(generator.target)
    }


def _target_names(target: ast.expr, line: int) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Tuple | ast.List):
        return [name for element in target.elts for name in _target_names(element, line)]
    raise TranslationError(f"tla-py can't translate this comprehension target (line {line})")


def _spliced(elements: list[ast.expr], values: list[str]) -> str:
    """The items of a display: a starred element's iterated items in place, the rest one each."""
    parts = []
    for element, value in zip(elements, values, strict=True):
        parts.append(f"{value}.v" if isinstance(element, ast.Starred) else f"<<{value}>>")
    return " \\o ".join(parts) if parts else "<<>>"


def _is_new_empty_like(node: ast.expr) -> bool:
    """A display or constructor call that makes a new list, dict or set from constants alone."""
    return isinstance(node, ast.List | ast.Dict | ast.Set | ast.Call) and all(
        isinstance(sub, ast.List | ast.Dict | ast.Set | ast.Tuple | ast.Constant | ast.Load | ast.expr_context)
        or (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name) and sub.func.id in ("list", "dict", "set"))
        or (isinstance(sub, ast.Name) and sub.id in ("list", "dict", "set"))
        for sub in ast.walk(node)
    )


def _repeats_new_container(node: ast.expr) -> bool:
    """A display such as [[]] whose items are new lists, dicts or sets: [[]] * n repeats one of them n times."""
    return isinstance(node, ast.List | ast.Tuple) and any(
        isinstance(item, ast.List | ast.Dict | ast.Set | ast.ListComp | ast.DictComp | ast.SetComp)
        or (isinstance(item, ast.Call) and isinstance(item.func, ast.Name) and item.func.id in ("list", "dict", "set"))
        for item in node.elts
    )


def _binary_operator(op: ast.operator, line: int) -> str:
    operator = BINARY_OPERATORS.get(type(op))
    if operator is None:
        raise TranslationError(f"tla-py can't translate the {type(op).__name__} operator (line {line})")
    return operator


def _names(name: str, *nodes: ast.expr) -> bool:
    return any(isinstance(node, ast.Name) and node.id == name for node in nodes)


def _identity_test(right: ast.expr, right_name: str, left: ast.expr, left_name: str) -> str:
    for constant, other in ((right, left_name), (left, right_name)):
        if isinstance(constant, ast.Constant) and constant.value is None:
            return f'{other}.t = "none"'
        if isinstance(constant, ast.Constant) and isinstance(constant.value, bool):
            return f'{other}.t = "bool" /\\ {other}.v = {"TRUE" if constant.value else "FALSE"}'
    raise TranslationError("tla-py translates `is` only against None, True or False")


def _starred_slot(slot: Slot, given: list[str]) -> str:
    """A parameter *x fills: its item, or its default when *x ran out; for *args, the items left."""
    *explicit, items = given
    if slot.kind is inspect.Parameter.VAR_POSITIONAL:
        return f"PyTuple(<<{', '.join(explicit)}>> \\o SubSeq({items}.v, {slot.star_item}, Len({items}.v)))"
    if slot.default is inspect.Parameter.empty:
        return f"{items}.v[{slot.star_item}]"
    return f"(IF {slot.star_item} <= Len({items}.v) THEN {items}.v[{slot.star_item}] ELSE {to_tla(slot.default)})"
