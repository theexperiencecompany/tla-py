------------------------------ MODULE PyLib ------------------------------
(* Python's built-in methods and functions, over the values of PyRuntime.  *)
(* Each operator does what CPython does for the same arguments, including  *)
(* the exception it raises; what it can't do exactly is a Gap, never a     *)
(* guess. A method's receiver comes first; an argument the call left out   *)
(* is NoArg.                                                                *)
EXTENDS PyRuntime

NoArg == [t |-> "noarg"]
Given(x) == x.t # "noarg"
Opt(x, default) == IF Given(x) THEN x ELSE default
IsIndex(x) == IsNum(x) \/ x.t = "none"
NotInteger(x) == Err("TypeError", "'" \o TypeName(x) \o "' object cannot be interpreted as an integer")
SliceTypeError == Err("TypeError", "slice indices must be integers or None or have an __index__ method")

----------------------------------------------------------------------------
(* Characters                                                              *)

Chars == {Ch(Ascii, i) : i \in 1..95}
IsUpperC(c) == OrdTab[c] \in 65..90
IsLowerC(c) == OrdTab[c] \in 97..122
IsAlphaC(c) == IsUpperC(c) \/ IsLowerC(c)
IsDigitC(c) == OrdTab[c] \in 48..57
(* The only whitespace among printable ASCII characters. *)
IsSpaceC(c) == c = " "
LowerTab == [c \in Chars |-> IF IsUpperC(c) THEN CharOf(OrdTab[c] + 32) ELSE c]
UpperTab == [c \in Chars |-> IF IsLowerC(c) THEN CharOf(OrdTab[c] - 32) ELSE c]
SwapTab == [c \in Chars |-> IF IsUpperC(c) THEN LowerTab[c] ELSE UpperTab[c]]

RECURSIVE MapStr(_, _)
MapStr(s, f) == IF s = "" THEN "" ELSE f[Ch(s, 1)] \o MapStr(Rest(s), f)

RECURSIVE AllChars(_, _)
(* Does every character of s satisfy the set of characters cs? *)
AllChars(s, cs) == s = "" \/ (Ch(s, 1) \in cs /\ AllChars(Rest(s), cs))
CharsOf(s) == {Ch(s, i) : i \in 1..Len(s)}

RECURSIVE Concat(_)
Concat(seq) == IF seq = <<>> THEN "" ELSE Head(seq) \o Concat(Tail(seq))

RECURSIVE StrJoin(_, _)
StrJoin(sep, seq) == IF seq = <<>> THEN "" ELSE IF Len(seq) = 1 THEN Head(seq) ELSE Head(seq) \o sep \o StrJoin(sep, Tail(seq))

----------------------------------------------------------------------------
(* Indices and slices, as PySlice_AdjustIndices computes them              *)

(* Python's start/end arguments of find, count, startswith...: 0-based, clamped. *)
AdjustEnd(e, l) == IF e.t = "none" \/ ~Given(e) THEN l ELSE LET n == Num(e) IN IF n > l THEN l ELSE IF n < 0 THEN (IF n + l < 0 THEN 0 ELSE n + l) ELSE n
AdjustStart(s, l) == IF s.t = "none" \/ ~Given(s) THEN 0 ELSE LET n == Num(s) IN IF n < 0 THEN (IF n + l < 0 THEN 0 ELSE n + l) ELSE n
BoundsOk(s, e) == (~Given(s) \/ IsIndex(s)) /\ (~Given(e) \/ IsIndex(e))

(* The 0-based positions s[lo:hi:st] takes from a sequence of length l. *)
SlicePositions(l, lo, hi, st) ==
  LET step == IF st.t = "none" THEN 1 ELSE Num(st)
      Bound(x, default) ==
        IF x.t = "none" THEN default
        ELSE LET a == IF Num(x) < 0 THEN Num(x) + l ELSE Num(x) IN
             IF step > 0 THEN (IF a < 0 THEN 0 ELSE IF a > l THEN l ELSE a)
             ELSE (IF a < 0 THEN -1 ELSE IF a >= l THEN l - 1 ELSE a)
      start == Bound(lo, IF step > 0 THEN 0 ELSE l - 1)
      stop == Bound(hi, IF step > 0 THEN l ELSE -1)
      count == IF step > 0 THEN (IF stop > start THEN (stop - start + step - 1) \div step ELSE 0)
               ELSE (IF start > stop THEN (start - stop - step - 1) \div (-step) ELSE 0)
  IN [i \in 1..count |-> start + (i - 1) * step]

(* c[lo:hi:st]; an omitted part is PyNone. Python checks the step, then the start, then the stop. *)
GetSlice(c, lo, hi, st) ==
  IF c.t \notin {"list", "tuple", "range", "str"}
    THEN IF c.t = "dict" THEN Gap("a dict looked up with a slice") ELSE Err("TypeError", "'" \o TypeName(c) \o "' object is not subscriptable")
  ELSE IF ~IsIndex(st) \/ ~IsIndex(lo) \/ ~IsIndex(hi) THEN SliceTypeError
  ELSE IF st.t # "none" /\ Num(st) = 0 THEN Err("ValueError", "slice step cannot be zero")
  ELSE IF c.t = "str"
    THEN LET ps == SlicePositions(Len(c.v), lo, hi, st) IN
         IF st.t = "none" \/ Num(st) = 1
           THEN PyStr(IF ps = <<>> THEN "" ELSE SubSeq(c.v, ps[1] + 1, ps[Len(ps)] + 1))
         ELSE PyStr(Concat([i \in DOMAIN ps |-> Ch(c.v, ps[i] + 1)]))
  ELSE LET ps == SlicePositions(Len(c.v), lo, hi, st) IN [c EXCEPT !.v = [i \in DOMAIN ps |-> c.v[ps[i] + 1]]]

----------------------------------------------------------------------------
(* str() and repr()                                                        *)

RECURSIVE Showable(_)
(* Can repr show x exactly? A set of two or more items prints in hash order. *)
Showable(x) ==
  CASE x.t \in {"int", "bool", "none", "str"} -> TRUE
    [] x.t \in {"list", "tuple", "dict_keys", "dict_values", "dict_items"} -> \A i \in 1..Len(x.v) : Showable(x.v[i])
    [] x.t = "dict" -> \A i \in 1..Len(x.k) : Showable(x.k[i]) /\ Showable(x.v[i])
    [] IsSet(x) -> Cardinality(x.v) <= 1 /\ \A y \in x.v : Showable(y)
    [] OTHER -> FALSE

RECURSIVE Shown(_)
Shown(x) ==
  CASE x.t = "set" -> IF x.v = {} THEN "set()" ELSE "{" \o Shown(CHOOSE y \in x.v : TRUE) \o "}"
    [] x.t = "frozenset" -> IF x.v = {} THEN "frozenset()" ELSE "frozenset({" \o Shown(CHOOSE y \in x.v : TRUE) \o "})"
    [] x.t \in {"dict_keys", "dict_values", "dict_items"} -> x.t \o "([" \o Join([i \in 1..Len(x.v) |-> Shown(x.v[i])]) \o "])"
    [] x.t = "list" -> "[" \o Join([i \in 1..Len(x.v) |-> Shown(x.v[i])]) \o "]"
    [] x.t = "tuple" -> "(" \o Join([i \in 1..Len(x.v) |-> Shown(x.v[i])]) \o (IF Len(x.v) = 1 THEN ",)" ELSE ")")
    [] x.t = "dict" -> "{" \o Join([i \in 1..Len(x.k) |-> Shown(x.k[i]) \o ": " \o Shown(x.v[i])]) \o "}"
    [] OTHER -> Repr(x)

ReprOf(x) ==
  IF x.t = "exc" THEN Gap("repr() of an exception")
  ELSE IF Showable(x) THEN PyStr(Shown(x)) ELSE Gap("repr() of " \o TypeName(x) \o ", whose text tla-py can't build exactly")
(* str(x): an exception the model raised shows its message; one Python raised, a text tla-py doesn't copy. *)
StrOf(x) ==
  CASE x.t = "str" -> x
    [] x.t = "exc" -> IF x.user THEN PyStr(x.msg) ELSE Gap("str() of an error Python raised, whose message tla-py doesn't copy exactly")
    [] OTHER -> ReprOf(x)

----------------------------------------------------------------------------
(* str methods                                                             *)

RECURSIVE LStripChars(_, _), RStripChars(_, _)
LStripChars(s, cs) == IF s # "" /\ Ch(s, 1) \in cs THEN LStripChars(Rest(s), cs) ELSE s
RStripChars(s, cs) == IF s # "" /\ Ch(s, Len(s)) \in cs THEN RStripChars(SubSeq(s, 1, Len(s) - 1), cs) ELSE s
StripChars(s, cs) == RStripChars(LStripChars(s, cs), cs)

(* int()                                                                   *)

RECURSIVE DigitsValue(_, _)
DigitsValue(s, acc) == IF s = "" THEN acc ELSE DigitsValue(Rest(s), acc * 10 + OrdTab[Ch(s, 1)] - 48)

RECURSIVE IsDigitRun(_)
(* Digits with single underscores between them, as int() accepts. *)
IsDigitRun(s) ==
  /\ s # "" /\ IsDigitC(Ch(s, 1))
  /\ \/ Len(s) = 1
     \/ IsDigitC(Ch(s, 2)) /\ IsDigitRun(Rest(s))
     \/ Ch(s, 2) = "_" /\ Len(s) > 2 /\ IsDigitRun(SubSeq(s, 3, Len(s)))

RECURSIVE Unscore(_)
Unscore(s) == IF s = "" THEN "" ELSE (IF Ch(s, 1) = "_" THEN "" ELSE Ch(s, 1)) \o Unscore(Rest(s))

ParseInt(text) ==
  LET t == StripChars(text, {" "})
      sign == IF t # "" /\ Ch(t, 1) \in {"+", "-"} THEN Ch(t, 1) ELSE ""
      body == IF sign = "" THEN t ELSE Rest(t)
  IN IF ~IsDigitRun(body) THEN Err("ValueError", "invalid literal for int() with base 10: " \o StrRepr(text))
     ELSE LET n == DigitsValue(Unscore(body), 0) IN PyInt(IF sign = "-" THEN -n ELSE n)

PyIntOf(x) ==
  CASE IsNum(x) -> PyInt(Num(x))
    [] x.t = "str" -> ParseInt(x.v)
    [] OTHER -> Err("TypeError", "int() argument must be a string, a bytes-like object or a real number, not '" \o TypeName(x) \o "'")

(* strip, lstrip, rstrip: which says which ends. *)
MStrip(x, chars, name, left, right) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE LET c == Opt(chars, PyNone) IN
       IF c.t \notin {"none", "str"} THEN Err("TypeError", name \o " arg must be None or str")
       ELSE LET cs == IF c.t = "none" THEN {" "} ELSE CharsOf(c.v)
                l == IF left THEN LStripChars(x.v, cs) ELSE x.v
            IN PyStr(IF right THEN RStripChars(l, cs) ELSE l)

MLower(x) == IF x.t # "str" THEN NoAttribute(x, "lower") ELSE PyStr(MapStr(x.v, LowerTab))
MUpper(x) == IF x.t # "str" THEN NoAttribute(x, "upper") ELSE PyStr(MapStr(x.v, UpperTab))
MCasefold(x) == IF x.t # "str" THEN NoAttribute(x, "casefold") ELSE PyStr(MapStr(x.v, LowerTab))
MSwapcase(x) == IF x.t # "str" THEN NoAttribute(x, "swapcase") ELSE PyStr(MapStr(x.v, SwapTab))
MCapitalize(x) ==
  IF x.t # "str" THEN NoAttribute(x, "capitalize")
  ELSE IF x.v = "" THEN x ELSE PyStr(UpperTab[Ch(x.v, 1)] \o MapStr(Rest(x.v), LowerTab))

RECURSIVE TitleFrom(_, _)
(* str.title: a letter after a letter is lowered, any other letter raised. *)
TitleFrom(s, afterCased) ==
  IF s = "" THEN ""
  ELSE LET c == Ch(s, 1) IN
       (IF IsAlphaC(c) THEN (IF afterCased THEN LowerTab[c] ELSE UpperTab[c]) ELSE c) \o TitleFrom(Rest(s), IsAlphaC(c))
MTitle(x) == IF x.t # "str" THEN NoAttribute(x, "title") ELSE PyStr(TitleFrom(x.v, FALSE))

(* isdigit, isalpha, ...: non-empty and every character in the class. *)
Digits == {c \in Chars : IsDigitC(c)}
Letters == {c \in Chars : IsAlphaC(c)}
MIsClass(x, name, cs) == IF x.t # "str" THEN NoAttribute(x, name) ELSE PyBool(x.v # "" /\ AllChars(x.v, cs))
MIsUpper(x) ==
  IF x.t # "str" THEN NoAttribute(x, "isupper")
  ELSE PyBool((\E i \in 1..Len(x.v) : IsUpperC(Ch(x.v, i))) /\ ~\E i \in 1..Len(x.v) : IsLowerC(Ch(x.v, i)))
MIsLower(x) ==
  IF x.t # "str" THEN NoAttribute(x, "islower")
  ELSE PyBool((\E i \in 1..Len(x.v) : IsLowerC(Ch(x.v, i))) /\ ~\E i \in 1..Len(x.v) : IsUpperC(Ch(x.v, i)))
MIsIdentifier(x) ==
  IF x.t # "str" THEN NoAttribute(x, "isidentifier")
  ELSE PyBool(x.v # "" /\ ~IsDigitC(Ch(x.v, 1)) /\ AllChars(x.v, Letters \cup Digits \cup {"_"}))

(* find, rfind, index, rindex and count over x[start:end]. *)
StrSearch(x, sub, start, end, name) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE IF sub.t # "str" THEN Err("TypeError", "must be str, not " \o TypeName(sub))
  ELSE IF ~BoundsOk(start, end) THEN SliceTypeError
  ELSE LET l == Len(x.v)
           s == AdjustStart(start, l)
           e == AdjustEnd(end, l)
       IN IF s > l THEN {} ELSE Hits(x.v, sub.v, s, e)

MFind(x, sub, start, end, name) ==
  LET h == StrSearch(x, sub, start, end, name) IN
  IF h \notin SUBSET Int THEN h
  ELSE IF h = {} THEN (IF name \in {"index", "rindex"} THEN Err("ValueError", "substring not found") ELSE PyInt(-1))
  ELSE PyInt(IF name \in {"find", "index"} THEN SetMin(h) ELSE SetMax(h))

RECURSIVE CountFrom(_, _, _, _)
(* Non-overlapping occurrences of sub in s from 0-based position i up to e. *)
CountFrom(s, sub, i, e) ==
  IF i + Len(sub) > e THEN 0
  ELSE IF At(s, sub, i + 1) THEN 1 + CountFrom(s, sub, i + Len(sub), e)
  ELSE CountFrom(s, sub, i + 1, e)

(* count on a str; a list's or tuple's count is MCount. *)
MCountAny(x, sub, start, end) ==
  IF x.t \in {"list", "tuple"} /\ ~Given(start) /\ ~Given(end) THEN MCount(x, sub)
  ELSE IF x.t # "str" THEN NoAttribute(x, "count")
  ELSE IF sub.t # "str" THEN Err("TypeError", "must be str, not " \o TypeName(sub))
  ELSE IF ~BoundsOk(start, end) THEN SliceTypeError
  ELSE LET l == Len(x.v)
           s == AdjustStart(start, l)
           e == AdjustEnd(end, l)
       IN IF s > l \/ e < s THEN PyInt(0)
          ELSE IF sub.v = "" THEN PyInt(e - s + 1)
          ELSE PyInt(CountFrom(x.v, sub.v, s, e))

(* index on a str, list or tuple. *)
MIndexAny(x, sub, start, end) ==
  IF x.t = "str" THEN MFind(x, sub, start, end, "index")
  ELSE IF ~Given(start) /\ ~Given(end) THEN MIndex(x, sub)
  ELSE Gap("list.index with start or end")

(* startswith and endswith: prefix is a str or a tuple of str. *)
Tailmatch(s, p, start, end, atEnd) ==
  LET l == Len(s)
      b == AdjustStart(start, l)
      e == AdjustEnd(end, l)
  IN /\ b <= l /\ e - b >= Len(p)
     /\ IF atEnd THEN At(s, p, e - Len(p) + 1) ELSE At(s, p, b + 1)

MStartsEnds(x, prefix, start, end, name) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE IF ~BoundsOk(start, end) THEN SliceTypeError
  ELSE IF prefix.t = "str" THEN PyBool(Tailmatch(x.v, prefix.v, start, end, name = "endswith"))
  ELSE IF prefix.t = "tuple" THEN
    IF \E i \in 1..Len(prefix.v) : prefix.v[i].t # "str"
      THEN Err("TypeError", "tuple for " \o name \o " must only contain str, not "
                \o TypeName(prefix.v[CHOOSE i \in 1..Len(prefix.v) : prefix.v[i].t # "str" /\ \A j \in 1..(i - 1) : prefix.v[j].t = "str"]))
    ELSE PyBool(\E i \in 1..Len(prefix.v) : Tailmatch(x.v, prefix.v[i].v, start, end, name = "endswith"))
  ELSE Err("TypeError", name \o " first arg must be str or a tuple of str, not " \o TypeName(prefix))

RECURSIVE ReplaceStr(_, _, _, _)
(* Replace the first m occurrences (all, for m < 0); an empty old matches between every character. *)
ReplaceStr(s, old, new, m) ==
  IF m = 0 THEN s
  ELSE IF old = "" THEN (IF s = "" THEN new ELSE new \o Ch(s, 1) \o ReplaceStr(Rest(s), old, new, m - 1))
  ELSE LET p == Find(s, old) IN
       IF p = 0 THEN s ELSE SubSeq(s, 1, p - 1) \o new \o ReplaceStr(SubSeq(s, p + Len(old), Len(s)), old, new, m - 1)

MReplace(x, old, new, count) ==
  IF x.t # "str" THEN NoAttribute(x, "replace")
  ELSE IF old.t # "str" THEN Err("TypeError", "replace() argument 1 must be str, not " \o TypeName(old))
  ELSE IF new.t # "str" THEN Err("TypeError", "replace() argument 2 must be str, not " \o TypeName(new))
  ELSE LET c == Opt(count, PyInt(-1)) IN
       IF ~IsNum(c) THEN NotInteger(c) ELSE PyStr(ReplaceStr(x.v, old.v, new.v, Num(c)))

RECURSIVE Word(_)
Word(s) == IF s = "" \/ IsSpaceC(Ch(s, 1)) THEN "" ELSE Ch(s, 1) \o Word(Rest(s))
RECURSIVE RWord(_)
RWord(s) == IF s = "" \/ IsSpaceC(Ch(s, Len(s))) THEN "" ELSE RWord(SubSeq(s, 1, Len(s) - 1)) \o Ch(s, Len(s))

RECURSIVE SplitSpace(_, _, _), RSplitSpace(_, _, _), SplitSep(_, _, _, _), RSplitSep(_, _, _, _)
(* CPython's split_whitespace: m splits left (forever when negative), the rest kept whole. *)
SplitSpace(s, m, acc) ==
  LET t == LStripChars(s, {" "}) IN
  IF t = "" THEN acc
  ELSE IF m = 0 THEN Append(acc, t)
  ELSE LET w == Word(t) IN SplitSpace(SubSeq(t, Len(w) + 1, Len(t)), m - 1, Append(acc, w))
RSplitSpace(s, m, acc) ==
  LET t == RStripChars(s, {" "}) IN
  IF t = "" THEN acc
  ELSE IF m = 0 THEN <<t>> \o acc
  ELSE LET w == RWord(t) IN RSplitSpace(SubSeq(t, 1, Len(t) - Len(w)), m - 1, <<w>> \o acc)
SplitSep(s, sep, m, acc) ==
  LET p == Find(s, sep) IN
  IF m = 0 \/ p = 0 THEN Append(acc, s)
  ELSE SplitSep(SubSeq(s, p + Len(sep), Len(s)), sep, m - 1, Append(acc, SubSeq(s, 1, p - 1)))
RSplitSep(s, sep, m, acc) ==
  LET p == RFind(s, sep) IN
  IF m = 0 \/ p = 0 THEN <<s>> \o acc
  ELSE RSplitSep(SubSeq(s, 1, p - 1), sep, m - 1, <<SubSeq(s, p + Len(sep), Len(s))>> \o acc)

StrList(seq) == PyList([i \in DOMAIN seq |-> PyStr(seq[i])])

MSplit(x, sep, maxsplit, name) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE LET sp == Opt(sep, PyNone)
           m == Opt(maxsplit, PyInt(-1))
       IN IF sp.t \notin {"none", "str"} THEN Err("TypeError", "must be str or None, not " \o TypeName(sp))
          ELSE IF ~IsNum(m) THEN NotInteger(m)
          ELSE IF sp.t = "str" /\ sp.v = "" THEN Err("ValueError", "empty separator")
          ELSE StrList(CASE sp.t = "none" /\ name = "split" -> SplitSpace(x.v, Num(m), <<>>)
                         [] sp.t = "none" -> RSplitSpace(x.v, Num(m), <<>>)
                         [] name = "split" -> SplitSep(x.v, sp.v, Num(m), <<>>)
                         [] OTHER -> RSplitSep(x.v, sp.v, Num(m), <<>>))

MPartition(x, sep, name) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE IF sep.t # "str" THEN Err("TypeError", "must be str, not " \o TypeName(sep))
  ELSE IF sep.v = "" THEN Err("ValueError", "empty separator")
  ELSE LET p == IF name = "partition" THEN Find(x.v, sep.v) ELSE RFind(x.v, sep.v) IN
       IF p = 0 THEN PyTuple(IF name = "partition" THEN <<x, PyStr(""), PyStr("")>> ELSE <<PyStr(""), PyStr(""), x>>)
       ELSE PyTuple(<<PyStr(SubSeq(x.v, 1, p - 1)), sep, PyStr(SubSeq(x.v, p + Len(sep.v), Len(x.v)))>>)

MRemoveAffix(x, affix, name) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE IF affix.t # "str" THEN Err("TypeError", name \o "() argument must be str, not " \o TypeName(affix))
  ELSE IF name = "removeprefix"
    THEN PyStr(IF At(x.v, affix.v, 1) THEN SubSeq(x.v, Len(affix.v) + 1, Len(x.v)) ELSE x.v)
  ELSE PyStr(IF Len(affix.v) <= Len(x.v) /\ At(x.v, affix.v, Len(x.v) - Len(affix.v) + 1)
             THEN SubSeq(x.v, 1, Len(x.v) - Len(affix.v)) ELSE x.v)

MJoin(x, items) ==
  IF x.t # "str" THEN NoAttribute(x, "join")
  ELSE LET it == Iter(items) IN
       IF IsExc(it) THEN (IF it.cls = "TypeError" THEN Err("TypeError", "can only join an iterable") ELSE it)
       ELSE IF \E i \in 1..Len(it.v) : it.v[i].t # "str"
         THEN LET i == CHOOSE i \in 1..Len(it.v) : it.v[i].t # "str" /\ \A j \in 1..(i - 1) : it.v[j].t = "str" IN
              Err("TypeError", "sequence item " \o ToString(i - 1) \o ": expected str instance, " \o TypeName(it.v[i]) \o " found")
       ELSE PyStr(StrJoin(x.v, [i \in 1..Len(it.v) |-> it.v[i].v]))

RECURSIVE Pad(_, _)
Pad(c, n) == IF n <= 0 THEN "" ELSE c \o Pad(c, n - 1)

(* ljust, rjust, center and zfill. *)
MJustify(x, width, fill, name) ==
  IF x.t # "str" THEN NoAttribute(x, name)
  ELSE IF ~IsNum(width) THEN NotInteger(width)
  ELSE LET f == Opt(fill, PyStr(" ")) IN
       IF f.t # "str" THEN Err("TypeError", "The fill character must be a unicode character, not " \o TypeName(f))
       ELSE IF Len(f.v) # 1 THEN Err("TypeError", "The fill character must be exactly one character long")
       ELSE LET marg == Num(width) - Len(x.v)
                left == IF name = "rjust" THEN marg ELSE IF name = "ljust" THEN 0
                        (* CPython's pad: marg // 2 + (marg & width & 1) *)
                        ELSE marg \div 2 + (IF marg % 2 = 1 /\ Num(width) % 2 = 1 THEN 1 ELSE 0)
            IN IF marg <= 0 THEN x ELSE PyStr(Pad(f.v, left) \o x.v \o Pad(f.v, marg - left))

MZfill(x, width) ==
  IF x.t # "str" THEN NoAttribute(x, "zfill")
  ELSE IF ~IsNum(width) THEN NotInteger(width)
  ELSE LET fill == Num(width) - Len(x.v) IN
       IF fill <= 0 THEN x
       ELSE IF x.v # "" /\ Ch(x.v, 1) \in {"+", "-"} THEN PyStr(Ch(x.v, 1) \o Pad("0", fill) \o Rest(x.v))
       ELSE PyStr(Pad("0", fill) \o x.v)

----------------------------------------------------------------------------
(* Format specs: [[fill]align][sign][0][width][,|_][d|s], already parsed.  *)

RECURSIVE Grouped(_, _)
(* Digits of n >= 0 in groups of three. *)
Grouped(n, sep) == IF n < 1000 THEN ToString(n) ELSE Grouped(n \div 1000, sep) \o sep \o SubSeq(ToString(1000 + n % 1000), 2, 4)

(* format(x, spec) for an int or str x; spec is a record of the parsed fields. *)
FormatWith(x, spec) ==
  LET isInt == IsNum(x) /\ spec.type \in {"", "d"}
      body == IF isInt THEN (IF spec.grouping = "" THEN ToString(IF Num(x) < 0 THEN -Num(x) ELSE Num(x))
                             ELSE Grouped(IF Num(x) < 0 THEN -Num(x) ELSE Num(x), spec.grouping))
              ELSE x.v
      sign == IF ~isInt THEN "" ELSE IF Num(x) < 0 THEN "-" ELSE IF spec.sign = "+" THEN "+" ELSE IF spec.sign = " " THEN " " ELSE ""
      align == IF spec.align # "" THEN spec.align ELSE IF spec.zero THEN "=" ELSE IF isInt THEN ">" ELSE "<"
      fill == IF spec.fill # "" THEN spec.fill ELSE IF spec.zero /\ spec.align = "" THEN "0" ELSE " "
      marg == spec.width - Len(sign) - Len(body)
  IN IF ~isInt /\ ~(x.t = "str" /\ spec.type \in {"", "s"} /\ spec.sign = "" /\ spec.grouping = "" /\ spec.align # "=")
       THEN Gap("this format spec for " \o TypeName(x))
     ELSE IF marg <= 0 THEN PyStr(sign \o body)
     ELSE PyStr(CASE align = "<" -> sign \o body \o Pad(fill, marg)
                  [] align = ">" -> Pad(fill, marg) \o sign \o body
                  [] align = "=" -> sign \o Pad(fill, marg) \o body
                  [] OTHER -> Pad(fill, marg \div 2) \o sign \o body \o Pad(fill, marg - marg \div 2))

----------------------------------------------------------------------------
(* Bitwise operators on ints, as two's complement                          *)

RECURSIVE BitsAnd(_, _), BitsOr(_, _), BitsXor(_, _)
(* Nonnegative a and b. *)
BitsAnd(a, b) == IF a = 0 \/ b = 0 THEN 0 ELSE 2 * BitsAnd(a \div 2, b \div 2) + (IF a % 2 = 1 /\ b % 2 = 1 THEN 1 ELSE 0)
BitsOr(a, b) == IF a = 0 THEN b ELSE IF b = 0 THEN a ELSE 2 * BitsOr(a \div 2, b \div 2) + (IF a % 2 = 1 \/ b % 2 = 1 THEN 1 ELSE 0)
BitsXor(a, b) == IF a = 0 THEN b ELSE IF b = 0 THEN a ELSE 2 * BitsXor(a \div 2, b \div 2) + (IF (a % 2) # (b % 2) THEN 1 ELSE 0)

(* ~x = -x - 1 lets each negative operand be rewritten through its complement. *)
IntAnd(a, b) ==
  CASE a >= 0 /\ b >= 0 -> BitsAnd(a, b)
    [] a >= 0 -> a - BitsAnd(a, -b - 1)
    [] b >= 0 -> b - BitsAnd(b, -a - 1)
    [] OTHER -> -BitsOr(-a - 1, -b - 1) - 1
IntOr(a, b) == IF a >= 0 /\ b >= 0 THEN BitsOr(a, b) ELSE -IntAnd(-a - 1, -b - 1) - 1
IntXor(a, b) ==
  CASE a >= 0 /\ b >= 0 -> BitsXor(a, b)
    [] a < 0 /\ b < 0 -> BitsXor(-a - 1, -b - 1)
    [] a < 0 -> -BitsXor(-a - 1, b) - 1
    [] OTHER -> -BitsXor(a, -b - 1) - 1

=============================================================================
