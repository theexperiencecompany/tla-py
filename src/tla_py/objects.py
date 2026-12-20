"""Class instances in TLA+: a heap of objects that values refer to, as Python's names refer to objects.

An object is a heap entry [cls, f]: its class and a function from attribute name to value.
A value that is an object is [t |-> "ref", id, cls, cn, eq, hash]: cls names the class to tla-py,
cn is the name Python gives it, and eq and hash say whether the class compares and hashes by
identity or by value. Two names holding one object hold one id,
so a change through either is seen through both, as in Python.

The heap is one more state variable. After every step its objects are renumbered in the
order a fixed walk of the state first reaches them, and objects nothing reaches are dropped,
so two states that differ only in heap numbering or garbage are one state. The Python
fingerprint walks a state in the same order (fingerprint.py), so both engines count the
same states.
"""

import ast
import asyncio
import dataclasses
import enum
import inspect
import types
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field

from tla_py.encode import to_tla
from tla_py.errors import TranslationError
from tla_py.fingerprint import instance_fields, is_instance
from tla_py.heap import CONTAINER, container_operators
from tla_py.library import string_literal
from tla_py.toplevel import live_definitions, module_statements
from tla_py.value_classes import is_value_class, load_class

HEAP = "tlapy_heap"
HEAP_FIELD = f"g_{HEAP}"
# Library hooks that would change what an attribute access, truth test or iteration does.
CUSTOM_HOOKS = ("__getattr__", "__getattribute__", "__setattr__", "__delattr__")
# Special methods a class may define: an operation that would run one runs it, or stops the check with a gap.
# Each is named in the TLA+ ref record by the method's name without its underscores.
DUNDER_HOOKS = (
    "__bool__", "__len__", "__iter__", "__next__", "__contains__", "__getitem__", "__eq__", "__ne__", "__hash__"
)  # fmt: skip
# Text hooks count even when dataclasses or Pydantic wrote them: tla-py builds no object's text itself.
TEXT_HOOKS = ("__repr__", "__str__")
INIT_METHODS = ("__init__", "__post_init__")
TRANSLATED_DUNDERS = INIT_METHODS + DUNDER_HOOKS + TEXT_HOOKS
# Built-in types whose instances are values to tla-py: a subclass's objects would need their behaviour too.
BUILTIN_VALUE_TYPES = (tuple, list, dict, set, frozenset, str, bytes, int, float, bool)


class MethodKind(enum.StrEnum):
    METHOD = "method"
    STATIC = "static"
    PROPERTY = "property"


@dataclass(frozen=True)
class Method:
    """Where a name on a class resolves: a def in this module, or code tla-py doesn't translate."""

    owner: str
    node: ast.FunctionDef | None
    kind: MethodKind

    @property
    def operator(self) -> str:
        return method_operator(self.owner, self.node.name if self.node else "")


@dataclass
class ClassInfo:
    """What the translation needs to know about one class whose instances may appear."""

    # The class's name in the translation: its class statement's, unique among the model's classes.
    name: str
    cls: type
    node: ast.ClassDef | None
    eq: str
    hash: str
    refusal: str = ""
    frozen: bool = False
    pydantic_fields: frozenset[str] | None = None
    compared: tuple[str, ...] = ()
    data: dict[str, object] = field(default_factory=dict)
    methods: dict[str, Method] = field(default_factory=dict)
    library_names: frozenset[str] = frozenset()
    bases: tuple[str, ...] = ()
    # The special methods the class has (DUNDER_HOOKS and TEXT_HOOKS), its own or inherited.
    hooks: frozenset[str] = frozenset()
    # The attributes __slots__ allows, or None when objects have a __dict__.
    slots: frozenset[str] | None = None

    def ref(self, index: str) -> str:
        return (
            f'[t |-> "ref", id |-> {index}, cls |-> "{self.name}", cn |-> {string_literal(self.cls.__name__)}, '
            f'eq |-> "{self.eq}", hash |-> "{self.hash}", '
            f"hk |-> {{{', '.join(chr(34) + hook.strip('_') + chr(34) for hook in sorted(self.hooks))}}}]"
        )


# What super().__init__() runs when the next class in the MRO is object: nothing.
OBJECT_INIT = Method("object", None, MethodKind.METHOD)
# What super().__eq__(other) runs at object: True for the object itself, else NotImplemented.
OBJECT_EQ = Method("object", None, MethodKind.STATIC)


def method_operator(owner: str, method: str) -> str:
    return f"{owner}__{method}"


class Classes:
    """Every class the model's objects may have, read from the module and from its values."""

    def __init__(
        self,
        module: types.ModuleType,
        tree: ast.Module,
        values: Iterable[object],
        exceptions: set[str],
        refused_methods: Mapping[tuple[str, str], str] | None = None,
    ):
        self.module = module
        self.by_name: dict[str, ClassInfo] = {}
        self.by_class: dict[type, ClassInfo] = {}
        self.enums: dict[str, type] = {}
        # Methods of classes from other modules tla-py can't translate: kept as library methods.
        self.refused_methods = refused_methods or {}
        nodes = {
            node.name: node
            for node in live_definitions(tree, module)
            if isinstance(node, ast.ClassDef) and node.name not in exceptions
        }
        self.nodes_by_class = {getattr(module, name): node for name, node in nodes.items()}
        for name, node in nodes.items():
            cls = getattr(module, name, None)
            if isinstance(cls, type) and issubclass(cls, enum.Enum):
                self.enums[cls.__name__] = cls
            elif isinstance(cls, type) and not is_value_class(cls):
                # A namedtuple or dict subclass is a value (tla_py.value_classes), not an object.
                self._add(cls, node)
        for value in values:
            for found in instances(value):
                if isinstance(found, enum.Enum):
                    self.enums[type(found).__name__] = type(found)
                elif type(found) not in self.by_class:
                    self._add(type(found), None)
        self.field_names = self._field_names(tree)
        # Lists, dicts and sets live in the heap too (tla_py.heap), so values share them.

    @property
    def is_used(self) -> bool:
        return bool(self.by_name)

    def _add(self, cls: type, node: ast.ClassDef | None) -> None:
        name = node.name if node else cls.__name__
        while name in self.by_name:
            name += "_"
        info = ClassInfo(name, cls, node, eq="id", hash="id")
        self.by_name[name] = info
        self.by_class[cls] = info
        self._describe(info)

    def _describe(self, info: ClassInfo) -> None:
        cls = info.cls
        is_pydantic = hasattr(cls, "model_fields") and hasattr(cls, "model_validate")
        for hook in CUSTOM_HOOKS:
            owner = _owner(cls, hook)
            if owner is None or owner is object or _is_generated(vars(owner)[hook]):
                continue
            info.refusal = f"{cls.__qualname__} defines {hook}, which tla-py doesn't translate"
        info.hooks = frozenset(
            hook
            for hook in DUNDER_HOOKS + TEXT_HOOKS
            if (owner := _owner(cls, hook)) not in (None, object)
            and (hook in TEXT_HOOKS or not _is_generated(vars(owner)[hook]))
        )
        builtin_base = next((base for base in cls.__mro__[1:] if base in BUILTIN_VALUE_TYPES), None)
        if builtin_base is not None:
            info.refusal = f"{cls.__qualname__} subclasses {builtin_base.__name__}, which tla-py doesn't translate"
        if not is_pydantic:
            info.slots = _slot_names(cls)
        info.eq = "id" if cls.__eq__ is object.__eq__ else "custom" if "__eq__" in info.hooks else "value"
        info.hash = "none" if cls.__hash__ is None else "id" if cls.__hash__ is object.__hash__ else "value"
        if dataclasses.is_dataclass(cls):
            parameters = cls.__dataclass_params__  # type: ignore[attr-defined]
            info.frozen = parameters.frozen
            info.compared = tuple(item.name for item in dataclasses.fields(cls) if item.compare)
        if is_pydantic:
            config = getattr(cls, "model_config", {})
            info.pydantic_fields = frozenset(cls.model_fields)  # type: ignore[attr-defined]
            info.compared = tuple(cls.model_fields)  # type: ignore[attr-defined]
            if config.get("frozen") or config.get("validate_assignment") or config.get("extra") == "allow":
                info.frozen = True
        module_bases = []
        library_names: set[str] = set()
        for base in cls.__mro__:
            if base is object:
                continue
            base_node = self._node_of(base)
            if base_node is None:
                library_names |= {name for name in vars(base) if not _is_dunder(name)}
            else:
                module_bases.append(base_node.name)
            for name, value in vars(base).items():
                if (
                    (_is_dunder(name) and name not in INIT_METHODS + DUNDER_HOOKS + TEXT_HOOKS)
                    or name in info.methods
                    or name in info.data
                ):
                    continue
                if base_node is None:
                    if name in INIT_METHODS:
                        continue
                    if callable(value) or isinstance(value, property | staticmethod | classmethod):
                        info.methods[name] = Method(base.__qualname__, None, MethodKind.METHOD)
                    continue
                if (base_node.name, name) in self.refused_methods:
                    info.methods[name] = Method(base.__qualname__, None, MethodKind.METHOD)
                    continue
                method = _method(base_node.name, base_node, name, value)
                if method is not None:
                    info.methods[name] = method
                elif not callable(value):
                    info.data[name] = value
        info.bases = tuple(module_bases)
        info.library_names = frozenset(library_names)

    def _node_of(self, cls: type) -> ast.ClassDef | None:
        if cls in self.nodes_by_class:
            return self.nodes_by_class[cls]
        if getattr(self.module, cls.__name__, None) is not cls:
            return None
        info = self.by_class.get(cls)
        if info is not None:
            return info.node
        try:
            tree = ast.parse(inspect.getsource(self.module))
        except (OSError, TypeError):
            return None
        return next(
            (node for node in module_statements(tree) if isinstance(node, ast.ClassDef) and node.name == cls.__name__),
            None,
        )

    def _field_names(self, tree: ast.Module) -> tuple[str, ...]:
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del):
                names.add(node.attr)
        for info in self.by_name.values():
            if dataclasses.is_dataclass(info.cls):
                names |= {item.name for item in dataclasses.fields(info.cls)}
            names |= set(info.pydantic_fields or ())
            for statement in info.node.body if info.node else []:
                if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
                    names.add(statement.target.id)
        return tuple(sorted(names))

    def info(self, value: object) -> ClassInfo:
        info = self.by_class.get(type(value))
        if info is None:
            raise TranslationError(f"tla-py can't translate an object of class {type(value).__qualname__}")
        if info.refusal:
            raise TranslationError(info.refusal)
        return info

    def check(self, name: str) -> ClassInfo:
        """Return the class tla-py may construct or dispatch to by this name, or say why not."""
        info = self.by_name[name]
        if info.refusal:
            raise TranslationError(info.refusal)
        return info

    def owner_of(self, operator: str) -> ClassInfo | None:
        """The class whose own method a function's operator name is, or None for a plain function."""
        return next(
            (
                info
                for info in self.by_name.values()
                for method in info.methods.values()
                if method.owner == info.name and method.node is not None and method.operator == operator
            ),
            None,
        )

    def resolve_after(self, info: ClassInfo, after: type, name: str, line: int) -> Method:
        """The method name resolves to for an object of info's class, searching its MRO past the class after."""
        mro = info.cls.__mro__
        for base in mro[mro.index(after) + 1 :]:
            if name not in vars(base):
                continue
            if base is object:
                if name == "__init__":
                    return OBJECT_INIT
                if name == "__eq__":
                    return OBJECT_EQ
                break
            base_info = self.by_class.get(base)
            method = base_info.methods.get(name) if base_info is not None else None
            if base_info is not None and method is not None and method.owner == base_info.name:
                return method
            return Method(base.__qualname__, None, MethodKind.METHOD)
        raise TranslationError(f"tla-py can't find what super().{name} names (line {line})")

    def methods_named(self, name: str) -> dict[str, Method]:
        """Every class's resolution of a method name; a class without it raises AttributeError."""
        return {info.name: info.methods[name] for info in self.by_name.values() if name in info.methods}

    # ------------------------------------------------------------------ values

    def layout(self, values: list[object]) -> tuple[list[str], list[str]]:
        """Encode values and the objects they reach, numbered in the walk order Canon uses."""
        order: list[object] = []
        index: dict[int, int] = {}

        def visit(value: object) -> None:
            is_container = isinstance(value, list | dict | set)
            if isinstance(value, asyncio.Lock):
                # A lock is a value in its own state variable, not an object of the heap.
                return
            if is_instance(value) or is_container:
                if id(value) in index:
                    return
                index[id(value)] = len(order) + 1
                order.append(value)
            if is_container:
                for item in [*value, *value.values()] if isinstance(value, dict) else value:  # type: ignore[union-attr]
                    visit(item)
            elif is_instance(value):
                fields = instance_fields(value)
                for name in sorted(fields):
                    if name not in self.field_names:
                        raise TranslationError(
                            f"an object of class {type(value).__qualname__} has attribute {name}, "
                            "which no code in the module sets"
                        )
                    visit(fields[name])
            elif isinstance(value, list | tuple):
                for item in value:
                    visit(item)
            elif isinstance(value, dict):
                for key, item in value.items():
                    if is_instance(key) and self.info(key).hash == "value":
                        raise TranslationError("tla-py can't translate a dict keyed by objects hashed by value")
                    visit(key)
                    visit(item)
            elif isinstance(value, set | frozenset) and any(
                is_instance(found) for item in value for found in instances(item)
            ):
                raise TranslationError("tla-py can't translate a set of objects, whose order is hash order")

        for value in values:
            visit(value)

        def refer(value: object) -> str | None:
            if isinstance(value, list | dict | set):
                return f"CRef({index[id(value)]})"
            return self.info(value).ref(str(index[id(value)]))

        heap = []
        for value in order:
            if isinstance(value, list | dict | set):
                heap.append(f'[cls |-> "{CONTAINER}", v |-> {to_tla(value, refer, is_held=True)}]')
                continue
            fields = instance_fields(value)
            entries = ", ".join(f"{name} |-> {to_tla(fields[name], refer)}" for name in sorted(fields))
            heap.append(f'[cls |-> "{self.info(value).name}", f |-> {f"[{entries}]" if entries else "<<>>"}]')
        return [to_tla(value, refer) for value in values], heap

    def grafted(self, value: object) -> str:
        """An argument value with the objects it reaches, to be appended to the heap when a call starts."""
        values, heap = self.layout([value])
        return f"[v |-> {values[0]}, h |-> <<{', '.join(heap)}>>]"

    # --------------------------------------------------------------- operators

    def definitions(self) -> list[str]:
        """The heap operators for this model's classes and attribute names."""
        field_order = ", ".join(string_literal(name) for name in self.field_names)
        lines = [
            f"FieldOrder == <<{field_order}>>",
            *_walk_operators(),
            self._class_attribute(),
            "EnumAttr(x, name) ==",
            '  CASE name = "value" -> x.v [] name = "name" -> PyStr(x.n)',
            '    [] OTHER -> Gap("attribute ." \\o name \\o " of an Enum member")',
            "(* Reading x.name: the object's own attribute first, then its class's. *)",
            "GetAttr(h, x, name) ==",
            '  CASE x.t = "ref" -> IF name \\in DOMAIN h[x.id].f THEN h[x.id].f[name] ELSE ClassAttr(x.cls, name)',
            '    [] x.t = "enum" -> EnumAttr(x, name)',
            "    [] OTHER -> GetField(x, name)",
            "(* The heap after x.name = v, or the exception the assignment raises. *)",
            "WriteAttr(h, x, name, v) ==",
            "  LET o == h[x.id] IN",
            '  [t |-> "heap", h |-> [h EXCEPT ![x.id] = [o EXCEPT !.f = IF name \\in DOMAIN o.f',
            "                        THEN [o.f EXCEPT ![name] = v] ELSE o.f @@ (name :> v)]]]",
            self._set_attribute(),
            "(* Write back a value changed in place, such as x.items after x.items.append(v). *)",
            "SetField(h, x, name, v) ==",
            "  IF name \\in DOMAIN h[x.id].f THEN WriteAttr(h, x, name, v)",
            '  ELSE Gap("changing the class attribute ." \\o name \\o " in place")',
            "(* A new, empty object of a class: the heap with it, and a reference to it. *)",
            "NewObject(h, ref) == [h |-> Append(h, [cls |-> ref.cls, f |-> <<>>]), r |-> ref]",
            self._compared_names(),
            *_equality_operators(),
            *container_operators(),
        ]
        return lines

    def _class_attribute(self) -> str:
        arms = []
        for info in self.by_name.values():
            for name, value in info.data.items():
                try:
                    literal = to_tla(value)
                except TranslationError:
                    literal = f'Gap("the class attribute {info.name}.{name}")'
                arms.append(f'c = "{info.name}" /\\ name = "{name}" -> {literal}')
            for name in [*info.methods, *(info.library_names - set(info.data) - set(info.methods))]:
                arms.append(f'c = "{info.name}" /\\ name = "{name}" -> Gap("the method {info.name}.{name} as a value")')
        missing = 'Err("AttributeError", "\'" \\o c \\o "\' object has no attribute \'" \\o name \\o "\'")'
        return "ClassAttr(c, name) ==\n  " + case_arms([*arms, f"OTHER -> {missing}"])

    def _set_attribute(self) -> str:
        arms = []
        for info in self.by_name.values():
            properties = {name for name, method in info.methods.items() if method.kind is MethodKind.PROPERTY}
            if info.frozen and info.pydantic_fields is not None:
                arms.append(f'x.cls = "{info.name}" -> Gap("setting an attribute of a frozen or validating model")')
            elif info.frozen:
                arms.append(
                    f'x.cls = "{info.name}" -> '
                    'Err("FrozenInstanceError", "cannot assign to field \'" \\o name \\o "\'")'
                )
            elif info.pydantic_fields is not None:
                fields = ", ".join(f'"{name}"' for name in sorted(info.pydantic_fields))
                arms.append(
                    f'x.cls = "{info.name}" -> IF name \\in {{{fields}}} THEN WriteAttr(h, x, name, v) '
                    f'ELSE Err("ValueError", "\\"{info.cls.__name__}\\" object has no field \\"" \\o name \\o "\\"")'
                )
            elif info.slots is not None:
                allowed = ", ".join(string_literal(name) for name in sorted(info.slots - properties))
                arms.append(
                    f'x.cls = "{info.name}" -> IF name \\in {{{allowed}}} THEN WriteAttr(h, x, name, v) '
                    'ELSE Gap("setting ." \\o name \\o ", which the class\'s __slots__ or property governs")'
                )
            elif properties:
                names = ", ".join(f'"{name}"' for name in sorted(properties))
                arms.append(
                    f'x.cls = "{info.name}" -> IF name \\in {{{names}}} THEN Gap("setting the property ." \\o name) '
                    "ELSE WriteAttr(h, x, name, v)"
                )
        arms.append("OTHER -> WriteAttr(h, x, name, v)")
        return (
            "SetAttr(h, x, name, v) ==\n"
            '  IF x.t # "ref" THEN Gap("setting attribute ." \\o name \\o " of a " \\o TypeName(x))\n'
            "  ELSE " + case_arms(arms)
        )

    def _compared_names(self) -> str:
        arms = [
            f'c = "{info.name}" -> {{{", ".join(string_literal(name) for name in info.compared)}}}'
            for info in self.by_name.values()
        ]
        return "ComparedNames(c) == " + case_arms([*arms, "OTHER -> {}"])

    def decoder(self) -> "Decoder":
        return Decoder({info.name: info.cls for info in self.by_name.values()}, dict(self.enums))


class Decoder:
    """Rebuild Python objects from the heap TLC prints, one object per heap entry."""

    def __init__(self, classes: dict[str, type], enums: dict[str, type]) -> None:
        self.classes = classes
        self.enums = enums

    def resolver(
        self, heap: list[object], decode: Callable[[object, Callable[[dict[str, object]], object]], object]
    ) -> Callable[[dict[str, object]], object]:
        """Return how to turn a ref or Enum value into its Python object, building each heap entry once."""
        built: list[object] = []
        for entry in heap:
            if entry["cls"] == CONTAINER:  # type: ignore[index]
                kind = entry["v"]["t"]  # type: ignore[index]
                # An iterator is built once every container it may walk exists; a generator is a task's, not state.
                if kind in ("iter", "agen"):
                    built.append(None)
                elif "cls" in entry["v"]:  # type: ignore[operator]
                    built.append(dict.__new__(load_class(entry["v"]["cls"])))  # type: ignore[index, arg-type]
                else:
                    built.append(_EMPTY_CONTAINERS[kind]())
                continue
            cls = self.classes[str(entry["cls"])]  # type: ignore[index]
            built.append(cls.model_construct() if hasattr(cls, "model_construct") else object.__new__(cls))

        def resolve(value: dict[str, object]) -> object:
            if value["t"] == "enum":
                return self.enum(value)
            return built[int(value["id"]) - 1]  # type: ignore[call-overload]

        for index, entry in enumerate(heap):
            if entry["cls"] == CONTAINER and entry["v"]["t"] == "iter":  # type: ignore[index]
                built[index] = _iterator(entry["v"], lambda value: decode(value, resolve))  # type: ignore[index]
        for instance, entry in zip(built, heap, strict=True):
            if entry["cls"] == CONTAINER and entry["v"]["t"] in ("iter", "agen"):  # type: ignore[index]
                continue
            if entry["cls"] == CONTAINER:  # type: ignore[index]
                # Filled in place, so every value that refers to the container holds this one object.
                contents = decode(entry["v"], resolve)  # type: ignore[index]
                if isinstance(instance, list):
                    instance.extend(contents)  # type: ignore[arg-type]
                elif isinstance(instance, dict):
                    # dict.update, past a subclass's own update; contents decoded as the plain dict.
                    dict.update(instance, contents)  # type: ignore[call-overload]
                else:
                    instance.update(contents)  # type: ignore[attr-defined]
                continue
            fields = entry["f"] if isinstance(entry["f"], Mapping) else {}  # type: ignore[index]
            if hasattr(instance, "__dict__"):
                vars(instance).clear()
            for name, value in fields.items():
                # object.__setattr__ writes a slot or the __dict__ alike, past a frozen class's guard.
                object.__setattr__(instance, name, decode(value, resolve))
        return resolve

    def enum(self, value: dict[str, object]) -> object:
        return self.enums[str(value["cls"])][str(value["n"])]


_EMPTY_CONTAINERS: dict[object, type] = {"list": list, "dict": dict, "set": set}


def _iterator(value: Mapping[str, object], decode: Callable[[object], object]) -> Iterator[object]:
    """The iterator a heap iterator stands for: over a list, that list at position i; else its items to come."""
    source = value["s"]
    if isinstance(source, Mapping) and source["t"] == "cref":
        walked = decode(source)
        if isinstance(walked, list):
            iterator = iter(walked)
            iterator.__setstate__(int(value["i"]))  # type: ignore[attr-defined, call-overload]
            return iterator
    return iter([decode(item) for item in value["v"]])  # type: ignore[attr-defined]


def case_arms(arms: list[str]) -> str:
    """A TLA+ CASE over arms whose last is OTHER; with only OTHER, just its value."""
    if len(arms) == 1:
        return arms[0].removeprefix("OTHER -> ")
    return "CASE " + "\n    [] ".join(arms)


def _walk_operators() -> list[str]:
    """Walk a state to number its objects, then renumber every reference and drop unreached objects."""
    return [
        "RECURSIVE HasRef(_)",
        "HasRef(v) ==",
        '  CASE v.t \\in {"ref", "cref"} -> TRUE',
        "    [] v.t \\in SeqKinds -> \\E i \\in 1..Len(v.v) : HasRef(v.v[i])",
        '    [] v.t \\in {"set", "frozenset"} -> \\E x \\in v.v : HasRef(x)',
        "    [] OTHER -> FALSE",
        "RECURSIVE Visit(_, _, _), VisitSeq(_, _, _), VisitFields(_, _, _, _)",
        "Visit(h, v, seen) ==",
        '  CASE v.t = "ref" ->',
        "         IF \\E i \\in 1..Len(seen) : seen[i] = v.id THEN seen",
        "         ELSE VisitFields(h, h[v.id].f, 1, Append(seen, v.id))",
        '    [] v.t = "cref" ->',
        "         IF \\E i \\in 1..Len(seen) : seen[i] = v.id THEN seen ELSE Visit(h, h[v.id].v, Append(seen, v.id))",
        "    [] v.t \\in SeqKinds -> VisitSeq(h, v.v, seen)",
        '    [] v.t = "iter" -> VisitSeq(h, <<v.s>> \\o v.v, seen)',
        '    [] v.t = "agen" -> VisitSeq(h, v.v, seen)',
        '    [] v.t = "bound" -> Visit(h, v.r, seen)',
        '    [] v.t = "dict" -> VisitSeq(h, [i \\in 1..(2 * Len(v.k)) |->',
        "                          IF i % 2 = 1 THEN v.k[(i + 1) \\div 2] ELSE v.v[i \\div 2]], seen)",
        '    [] v.t \\in {"set", "frozenset"} ->',
        '         IF \\E x \\in v.v : HasRef(x) THEN Assert(FALSE, "tla-py-gap: a set of objects") ELSE seen',
        "    [] OTHER -> seen",
        "VisitSeq(h, s, seen) == IF s = <<>> THEN seen ELSE VisitSeq(h, Tail(s), Visit(h, Head(s), seen))",
        "VisitFields(h, f, i, seen) ==",
        "  IF i > Len(FieldOrder) THEN seen",
        "  ELSE VisitFields(h, f, i + 1,",
        "                   IF FieldOrder[i] \\in DOMAIN f THEN Visit(h, f[FieldOrder[i]], seen) ELSE seen)",
        "HeapPosition(seen, id) == CHOOSE i \\in 1..Len(seen) : seen[i] = id",
        "(* A heap entry with F applied to each value it holds: an object's attributes, or a container. *)",
        f'ShiftEntry(o, F(_)) == IF o.cls = "{CONTAINER}" THEN [o EXCEPT !.v = F(@)] '
        "ELSE [o EXCEPT !.f = [n \\in DOMAIN @ |-> F(@[n])]]",
        "RECURSIVE Renumber(_, _)",
        "Renumber(v, seen) ==",
        '  CASE v.t \\in {"ref", "cref"} -> [v EXCEPT !.id = HeapPosition(seen, @)]',
        "    [] v.t \\in SeqKinds -> [v EXCEPT !.v = [i \\in 1..Len(@) |-> Renumber(@[i], seen)]]",
        '    [] v.t = "iter" -> [v EXCEPT !.s = Renumber(@, seen), !.v = [i \\in 1..Len(@) |-> Renumber(@[i], seen)]]',
        '    [] v.t = "agen" -> [v EXCEPT !.v = [i \\in 1..Len(@) |-> Renumber(@[i], seen)]]',
        '    [] v.t = "bound" -> [v EXCEPT !.r = Renumber(@, seen)]',
        '    [] v.t = "dict" -> [v EXCEPT !.k = [i \\in 1..Len(@) |-> Renumber(@[i], seen)],',
        "                               !.v = [i \\in 1..Len(@) |-> Renumber(@[i], seen)]]",
        "    [] OTHER -> v",
        "(* The values and heap renumbered in walk order, without the objects no value reaches. *)",
        "Canon(values, h) ==",
        "  LET seen == VisitSeq(h, values, <<>>) IN",
        "  <<[i \\in 1..Len(values) |-> Renumber(values[i], seen)],",
        "    [j \\in 1..Len(seen) |-> ShiftEntry(h[seen[j]], LAMBDA v : Renumber(v, seen))]>>",
        "RECURSIVE Shift(_, _)",
        "Shift(v, k) ==",
        '  CASE v.t \\in {"ref", "cref"} -> [v EXCEPT !.id = @ + k]',
        "    [] v.t \\in SeqKinds -> [v EXCEPT !.v = [i \\in 1..Len(@) |-> Shift(@[i], k)]]",
        '    [] v.t = "iter" -> [v EXCEPT !.s = Shift(@, k), !.v = [i \\in 1..Len(@) |-> Shift(@[i], k)]]',
        '    [] v.t = "agen" -> [v EXCEPT !.v = [i \\in 1..Len(@) |-> Shift(@[i], k)]]',
        '    [] v.t = "bound" -> [v EXCEPT !.r = Shift(@, k)]',
        '    [] v.t = "dict" -> [v EXCEPT !.k = [i \\in 1..Len(@) |-> Shift(@[i], k)],',
        "                               !.v = [i \\in 1..Len(@) |-> Shift(@[i], k)]]",
        "    [] OTHER -> v",
        "(* Append an argument's own objects to the heap: the heap after, and the argument. *)",
        "Graft(h, a) ==",
        "  [h |-> h \\o [j \\in 1..Len(a.h) |-> ShiftEntry(a.h[j], LAMBDA v : Shift(v, Len(h)))],",
        "   r |-> Shift(a.v, Len(h))]",
    ]


def _equality_operators() -> list[str]:
    """== with the heap: objects of a class that compares by value compare their compared fields."""
    return [
        "RECURSIVE DeepEq(_, _, _)",
        "DeepEq(h, a, b) ==",
        '  IF a.t = b.t /\\ a.t \\in {"ref", "cref"} /\\ a.id = b.id THEN TRUE',
        '  ELSE IF a.t = "cref" THEN DeepEq(h, h[a.id].v, b)',
        '  ELSE IF b.t = "cref" THEN DeepEq(h, a, h[b.id].v)',
        '  ELSE IF (a.t = "ref" /\\ a.eq = "custom") \\/ (b.t = "ref" /\\ b.eq = "custom")',
        '    THEN Assert(FALSE, "tla-py-gap: comparing an object whose class defines __eq__ inside a value")',
        '  ELSE IF a.t = "ref" /\\ b.t = "ref" THEN',
        "    FALSE",
        '    \\/ (a.cls = b.cls /\\ a.eq = "value"',
        "        /\\ \\A n \\in ComparedNames(a.cls) :",
        "             /\\ (n \\in DOMAIN h[a.id].f) = (n \\in DOMAIN h[b.id].f)",
        "             /\\ n \\in DOMAIN h[a.id].f => DeepEq(h, h[a.id].f[n], h[b.id].f[n]))",
        '  ELSE IF a.t = b.t /\\ a.t \\in {"list", "tuple"}',
        "    THEN Len(a.v) = Len(b.v) /\\ \\A i \\in 1..Len(a.v) : DeepEq(h, a.v[i], b.v[i])",
        '  ELSE IF a.t = "dict" /\\ b.t = "dict"',
        "    THEN Len(a.k) = Len(b.k)",
        "         /\\ \\A i \\in 1..Len(a.k) : \\E j \\in 1..Len(b.k) :",
        "              Eq(a.k[i], b.k[j]) /\\ DeepEq(h, a.v[i], b.v[j])",
        "  ELSE Eq(a, b)",
        "PyEqH(h, a, b) == PyBool(DeepEq(h, a, b))",
        "PyNeH(h, a, b) == PyBool(~DeepEq(h, a, b))",
    ]


def instances(value: object) -> Iterator[object]:
    """Yield every object and Enum member a value reaches."""
    stack = [value]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if id(current) in seen or isinstance(current, asyncio.Lock):
            continue
        seen.add(id(current))
        if isinstance(current, enum.Enum):
            yield current
        elif isinstance(current, list | tuple | set | frozenset):
            stack.extend(current)
        elif isinstance(current, dict):
            stack.extend(current.keys())
            stack.extend(current.values())
        elif is_instance(current):
            yield current
            stack.extend(instance_fields(current).values())


def _slot_names(cls: type) -> frozenset[str] | None:
    """Every attribute the classes' __slots__ allow, or None when some class in the MRO gives a __dict__."""
    names: set[str] = set()
    for base in cls.__mro__[:-1]:
        slots = vars(base).get("__slots__")
        if slots is None:
            return None
        names |= {slots} if isinstance(slots, str) else set(slots)
    return None if "__dict__" in names else frozenset(names)


def _owner(cls: type, name: str) -> type | None:
    return next((base for base in cls.__mro__ if name in vars(base)), None)


def _is_generated(method: object) -> bool:
    """True when dataclasses or Pydantic wrote this method, so tla-py knows what it does."""
    if method is None:
        return True
    code = getattr(method, "__code__", None)
    module = getattr(method, "__module__", "") or ""
    return (code is not None and code.co_filename == "<string>") or module.startswith("pydantic")


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _method(owner: str, node: ast.ClassDef, name: str, value: object) -> Method | None:
    definition = next(
        (item for item in node.body if isinstance(item, ast.FunctionDef) and item.name == name),
        None,
    )
    if definition is None:
        return None
    if isinstance(value, staticmethod):
        return Method(owner, definition, MethodKind.STATIC)
    if isinstance(value, property):
        return Method(owner, definition, MethodKind.PROPERTY)
    if isinstance(value, types.FunctionType) and not definition.decorator_list:
        return Method(owner, definition, MethodKind.METHOD)
    return Method(owner, None, MethodKind.METHOD)
