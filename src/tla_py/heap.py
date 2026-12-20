"""Lists, dicts and sets as shared objects in TLA+, as Python's names share them.

A list, dict or set that a name, an attribute or another container holds lives in the heap
class instances use, as the entry [cls |-> "#c", v |-> container]; the value that holds it is
a reference, [t |-> "cref", id |-> n]. Assigning or passing the reference shares the
container, and a change in place (append, x[k] = v, +=) writes its heap entry, so every
holder sees it. Values an expression builds are plain containers until they are stored:
Alloc moves every plain container in a stored value into the heap.

Operators read containers two ways: Load copies every container a value reaches out of the
heap, for the operations that read contents (==, len, str, sorted, a library call); D looks
through one reference only, for the ones that move items (indexing, iteration, +, a copy), so
the items keep their references. After every step objects.Canon renumbers the heap and drops
what nothing reaches, so two states that differ only in heap numbering are one state.
"""

# The cls of a heap entry that holds a list, dict or set.
CONTAINER = "#c"
# The tags of the values Alloc moves into the heap: the mutable containers.
MUTABLE = ("list", "dict", "set", "iter")


def container_operators() -> list[str]:
    """The TLA+ operators that store, read and change containers in the heap."""
    return [
        'CRef(n) == [t |-> "cref", id |-> n]',
        "(* The container x refers to, or x itself: one level, so its items keep their references. *)",
        'D(h, x) == IF x.t = "cref" THEN h[x.id].v ELSE x',
        "(* The values whose v is a sequence of items that may refer to containers. *)",
        'Holders == SeqKinds \\cup {"gen", "dict"}',
        "RECURSIVE Load(_, _)",
        "(* x with every container it reaches copied out of the heap; objects stay references. *)",
        "Load(h, x) ==",
        '  CASE x.t = "cref" -> IF h[x.id].v.t = "iter" THEN x ELSE Load(h, h[x.id].v)',
        "    [] x.t \\in Holders -> [x EXCEPT !.v = [i \\in 1..Len(@) |-> Load(h, @[i])]]",
        "    [] OTHER -> x",
        "RECURSIVE Alloc(_, _), AllocSeq(_, _)",
        "(* Store x: each plain list, dict and set in it becomes a heap entry. The heap after, and the value. *)",
        "Alloc(h, x) ==",
        '  CASE x.t = "iter" ->',
        "         LET w == Alloc(h, x.s) s == AllocSeq(w.h, x.v) IN",
        f'         [h |-> Append(s.h, [cls |-> "{CONTAINER}", v |-> [x EXCEPT !.s = w.v, !.v = s.v]]),',
        "          v |-> CRef(Len(s.h) + 1)]",
        '    [] x.t \\in {"list", "tuple", "dict"} ->',
        "         LET s == AllocSeq(h, x.v) IN",
        '         IF x.t = "tuple" THEN [h |-> s.h, v |-> [x EXCEPT !.v = s.v]]',
        f'         ELSE [h |-> Append(s.h, [cls |-> "{CONTAINER}", v |-> [x EXCEPT !.v = s.v]]),',
        "               v |-> CRef(Len(s.h) + 1)]",
        f'    [] x.t = "set" -> [h |-> Append(h, [cls |-> "{CONTAINER}", v |-> x]), v |-> CRef(Len(h) + 1)]',
        '    [] x.t = "bound" -> LET a == Alloc(h, x.r) IN [h |-> a.h, v |-> [x EXCEPT !.r = a.v]]',
        "    [] OTHER -> [h |-> h, v |-> x]",
        "AllocSeq(h, s) ==",
        "  IF s = <<>> THEN [h |-> h, v |-> <<>>]",
        "  ELSE LET a == Alloc(h, Head(s)) r == AllocSeq(a.h, Tail(s)) IN [h |-> r.h, v |-> <<a.v>> \\o r.v]",
        "(* The heap with the container c refers to replaced by x; a container nothing holds changes nothing. *)",
        'HPut(h, c, x) == IF c.t = "cref" THEN [h EXCEPT ![c.id] = [@ EXCEPT !.v = x]] ELSE h',
        "RECURSIVE Inline(_, _, _)",
        "(* x with the containers past the first n heap entries, which a call made, copied out as plain values. *)",
        "Inline(h, n, x) ==",
        '  CASE x.t = "cref" -> IF x.id > n THEN Inline(h, n, h[x.id].v) ELSE x',
        '    [] x.t = "ref" ->',
        '         IF x.id > n THEN Assert(FALSE, "tla-py-gap: an object made by a call inside an expression") ELSE x',
        "    [] x.t \\in Holders -> [x EXCEPT !.v = [i \\in 1..Len(@) |-> Inline(h, n, @[i])]]",
        '    [] x.t = "bound" -> [x EXCEPT !.r = Inline(h, n, @)]',
        '    [] x.t = "iter" -> [x EXCEPT !.s = Inline(h, n, @), !.v = [i \\in 1..Len(@) |-> Inline(h, n, @[i])]]',
        "    [] OTHER -> x",
        "(* Did a call that ran on heap h0 and left h1 change nothing that was there before? *)",
        "Kept(h0, h1) == Len(h1) >= Len(h0) /\\ SubSeq(h1, 1, Len(h0)) = h0",
        'KeptGap == Gap("a call inside an expression that changes a list, dict, set or object in place; '
        'call it in a statement of its own")',
        "(* What a call inside an expression returns: its new containers as plain values. *)",
        "Lift(h0, h1, x) == IF IsExc(x) THEN x ELSE IF ~Kept(h0, h1) THEN KeptGap ELSE Inline(h1, Len(h0), x)",
        "(* The same, as a plain value. *)",
        "LiftLoad(h0, h1, x) == IF IsExc(x) THEN x ELSE IF ~Kept(h0, h1) THEN KeptGap ELSE Load(h1, x)",
        "(* What a for loop over src reads at its next step: a list as it is now, as Python's iterator does. *)",
        'LiveItems(h, src, items) == IF src.t = "cref" /\\ h[src.id].v.t = "list" THEN h[src.id].v.v ELSE items',
        "(* The RuntimeError Python raises at a loop's next step once the dict or set it walks changed size. *)",
        "(* n is the size it had when the loop began. *)",
        "SizeChange(h, src, n) ==",
        '  IF src.t # "cref" THEN PyNone',
        "  ELSE LET c == h[src.id].v IN",
        '       CASE c.t = "dict" /\\ Len(c.k) # n ->',
        '              Err("RuntimeError", "dictionary changed size during iteration")',
        '         [] c.t = "set" /\\ Cardinality(c.v) # n ->',
        '              Err("RuntimeError", "Set changed size during iteration")',
        "         [] OTHER -> PyNone",
        "(* iter(x): an iterator over x's items, as Python's remembers them. Over a list: the list and a",
        "   position, so it reads the list as it is at each next(). Over a dict or set: the container, the",
        "   items still to come and how many came, so a change of size raises. Over anything else: the",
        "   items still to come. A list, dict or set it walks is stored with it (Alloc). *)",
        "IterOf(h, x) ==",
        "  LET c == D(h, x) IN",
        '  IF c.t = "iter" THEN x',
        "  ELSE LET items == Iter(c) IN",
        "       IF IsExc(items) THEN items",
        '       ELSE IF c.t = "list" THEN [t |-> "iter", s |-> x, v |-> <<>>, i |-> 0]',
        '       ELSE [t |-> "iter", s |-> IF c.t \\in {"dict", "set"} THEN x ELSE PyNone, v |-> items.v, i |-> 0]',
        "(* The items an iterator not yet stored has still to give. *)",
        'Ahead(r) == IF r.s.t = "list" THEN SubSeq(r.s.v, r.i + 1, Len(r.s.v)) ELSE r.v',
        "(* The next item of iterator r and the heap after: [x |-> item, h], x StopIteration once it is used up. *)",
        "NextOf(h, r) ==",
        '  IF r.t = "iter" THEN [x |-> IF Ahead(r) # <<>> THEN Head(Ahead(r)) ELSE Err("StopIteration", ""), h |-> h]',
        '  ELSE IF r.t # "cref" \\/ h[r.id].v.t # "iter" THEN',
        '    [x |-> Err("TypeError", "\'" \\o TypeName(D(h, r)) \\o "\' object is not an iterator"), h |-> h]',
        "  ELSE LET it == h[r.id].v moved == SizeChange(h, it.s, it.i + Len(it.v)) IN",
        '  IF moved.t # "none" THEN [x |-> moved, h |-> h]',
        '  ELSE IF it.s.t = "cref" /\\ h[it.s.id].v.t = "list" THEN',
        "    LET l == h[it.s.id].v.v IN",
        "    IF it.i < Len(l) THEN [x |-> l[it.i + 1], h |-> HPut(h, r, [it EXCEPT !.i = @ + 1])]",
        '    ELSE [x |-> Err("StopIteration", ""), h |-> HPut(h, r, [it EXCEPT !.s = PyNone, !.i = 0])]',
        "  ELSE IF it.v # <<>> THEN",
        "    [x |-> Head(it.v),",
        '     h |-> HPut(h, r, [it EXCEPT !.v = Tail(@), !.i = IF it.s.t = "cref" THEN @ + 1 ELSE 0])]',
        '  ELSE [x |-> Err("StopIteration", ""), h |-> h]',
        "(* What a for loop over src starts from: an iterator it advances itself, or the items it walks. *)",
        'LoopSource(h, src) == IF src.t = "cref" /\\ h[src.id].v.t = "iter" THEN PyTuple(<<>>) ELSE D(h, src)',
        '(* Step i of a for loop over src whose items were items when it began: [k |-> "item", x, h], or',
        '   [k |-> "end", h], or an exception. A list is read as it is now; an iterator advances. *)',
        "ForStep(h, src, items, i) ==",
        '  IF src.t = "cref" /\\ h[src.id].v.t = "iter" THEN',
        "    LET n == NextOf(h, src) IN",
        '    IF ~IsExc(n.x) THEN [t |-> "step", k |-> "item", x |-> n.x, h |-> n.h]',
        '    ELSE IF n.x.cls = "StopIteration" THEN [t |-> "step", k |-> "end", h |-> n.h] ELSE n.x',
        "  ELSE LET moved == SizeChange(h, src, Len(items)) now == LiveItems(h, src, items) IN",
        '  IF moved.t # "none" THEN moved',
        '  ELSE IF i > Len(now) THEN [t |-> "step", k |-> "end", h |-> h]',
        '  ELSE [t |-> "step", k |-> "item", x |-> now[i], h |-> h]',
        "(* list.remove(y) compares items by value, through the heap; a set's items hold no containers. *)",
        "MRemoveH(h, c, y) ==",
        '  IF c.t # "list" THEN MRemove(c, y)',
        "  ELSE LET hits == {i \\in 1..Len(c.v) : Eq(Load(h, c.v[i]), y)} IN",
        '       IF hits = {} THEN Err("ValueError", "list.remove(x): x not in list")',
        "       ELSE MethodResult([c EXCEPT !.v = RemoveAt(@, SetMin(hits))], PyNone)",
    ]
