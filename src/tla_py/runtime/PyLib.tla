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
(* How argument-checking messages name a value's type: None, unlike other values, by itself. *)
ArgName(x) == IF x.t = "none" THEN "None" ELSE TypeName(x)
NotInteger(x) == Err("TypeError", "'" \o TypeName(x) \o "' object cannot be interpreted as an integer")
SliceTypeError == Err("TypeError", "slice indices must be integers or None or have an __index__ method")
IsText(x) == x.t \in {"str", "bytes"}
IsAscii(s) == \A i \in 1..Len(s) : OrdTab[Ch(s, i)] < 128
(* type(x): a built-in value's type by name, an object's or Enum member's class by tla-py's name for it. *)
PyTypeOf(x) ==
  CASE x.t = "ref" -> PyType("ref:" \o x.cls) [] x.t = "enum" -> PyType("enum:" \o x.cls)
    [] IsMember(x) -> PyType("enum:" \o x.en.cls)
    [] x.t \in {"exc", "match", "pattern", "lock", "factory"} -> Gap("type() of a " \o x.t)
    [] OTHER -> PyType(TypeName(x))
(* len(x) for the value an object's __len__ returned. *)
HookLen(r) ==
  IF IsExc(r) THEN r
  ELSE IF ~IsNum(r) THEN Err("TypeError", "'" \o TypeName(r) \o "' object cannot be interpreted as an integer")
  ELSE IF Num(r) < 0 THEN Err("ValueError", "__len__() should return >= 0")
  ELSE PyInt(Num(r))
(* bool(x) for the value an object's __bool__ returned. *)
HookBool(r) ==
  IF IsExc(r) \/ r.t = "bool" THEN r ELSE Err("TypeError", "__bool__ should return bool, returned " \o TypeName(r))
(* x in c (positive) or x not in c for the value c's __contains__ returned. *)
HookContains(r, positive) == IF IsExc(r) THEN r ELSE PyBool(Truthy(r) = positive)
(* What object.__ne__ makes of __eq__'s answer. *)
HookNe(r) == IF IsExc(r) \/ r.t = "notimpl" THEN r ELSE PyBool(~Truthy(r))
(* str(x) or repr(x) for the value an object's __str__ or __repr__ returned. *)
HookText(r, name) ==
  IF IsExc(r) \/ r.t = "str" THEN r ELSE Err("TypeError", name \o " returned non-string (type " \o TypeName(r) \o ")")
NotBytesLike(x) == Err("TypeError", "a bytes-like object is required, not '" \o TypeName(x) \o "'")
SearchTypeError(x, sub, name) ==
  IF x.t = "str"
    THEN IF PythonMinor < 13 THEN Err("TypeError", "must be str, not " \o TypeName(sub))
         ELSE Err("TypeError", name \o "() argument 1 must be str, not " \o ArgName(sub))
  ELSE Err("TypeError", "argument should be integer or bytes-like object, not '" \o TypeName(sub) \o "'")

----------------------------------------------------------------------------
(* Characters                                                              *)

Chars == DOMAIN OrdTab
IsUpperC(c) == OrdTab[c] \in 65..90
IsLowerC(c) == OrdTab[c] \in 97..122
IsAlphaC(c) == IsUpperC(c) \/ IsLowerC(c)
IsDigitC(c) == OrdTab[c] \in 48..57
(* What str.isspace, str.split and str.strip count as whitespace, of the characters a str may hold. *)
Whitespace == {CharOf(n) : n \in {9, 10, 11, 12, 13, 28, 29, 30, 31, 32}}
(* What str.splitlines breaks at, of the characters a str may hold; \r\n is one break. *)
LineBreaks == {CharOf(n) : n \in {10, 11, 12, 13, 28, 29, 30}}
IsSpaceC(c) == c \in Whitespace
(* What int() strips: C's isspace, without the separators \x1c-\x1f str.isspace counts too. *)
CSpace == {CharOf(n) : n \in {9, 10, 11, 12, 13, 32}}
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
  IF c.t \notin {"list", "tuple", "range", "str", "bytes"}
    THEN IF c.t = "dict" THEN Gap("a dict looked up with a slice") ELSE Err("TypeError", "'" \o TypeName(c) \o "' object is not subscriptable")
  ELSE IF ~IsIndex(st) \/ ~IsIndex(lo) \/ ~IsIndex(hi) THEN SliceTypeError
  ELSE IF st.t # "none" /\ Num(st) = 0 THEN Err("ValueError", "slice step cannot be zero")
  ELSE IF c.t \in {"str", "bytes"}
    THEN LET ps == SlicePositions(Len(c.v), lo, hi, st) IN
         IF st.t = "none" \/ Num(st) = 1
           THEN [Plain(c) EXCEPT !.v = IF ps = <<>> THEN "" ELSE SubSeq(c.v, ps[1] + 1, ps[Len(ps)] + 1)]
         ELSE [Plain(c) EXCEPT !.v = Concat([i \in DOMAIN ps |-> Ch(c.v, ps[i] + 1)])]
  ELSE LET ps == SlicePositions(Len(c.v), lo, hi, st) IN [Plain(c) EXCEPT !.v = [i \in DOMAIN ps |-> c.v[ps[i] + 1]]]

----------------------------------------------------------------------------
(* str() and repr()                                                        *)

RECURSIVE Showable(_)
(* Can repr show x exactly? A set of two or more items prints in hash order. *)
Showable(x) ==
  CASE x.t \in {"int", "bool", "none", "str", "bytes", "timedelta", "datetime", "tz", "notimpl"} -> TRUE
    [] x.t = "type" -> \A i \in 1..Len(x.n) : Ch(x.n, i) # ":"
    [] x.t = "float" -> FloatShowable(x)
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
    [] x.t = "tuple" /\ "f" \in DOMAIN x ->
         x.n \o "(" \o Join([i \in 1..Len(x.v) |-> x.f[i] \o "=" \o Shown(x.v[i])]) \o ")"
    [] x.t = "tuple" /\ "f" \notin DOMAIN x ->
         "(" \o Join([i \in 1..Len(x.v) |-> Shown(x.v[i])]) \o (IF Len(x.v) = 1 THEN ",)" ELSE ")")
    [] x.t = "dict" -> "{" \o Join([i \in 1..Len(x.k) |-> Shown(x.k[i]) \o ": " \o Shown(x.v[i])]) \o "}"
    [] OTHER -> Repr(x)

ReprOf(x) ==
  IF x.t = "exc" THEN Gap("repr() of an exception")
  ELSE IF Showable(x) THEN PyStr(Shown(x)) ELSE Gap("repr() of " \o TypeName(x) \o ", whose text tla-py can't build exactly")
(* str(x): an exception the model raised shows its message; one Python raised, a text tla-py doesn't copy. *)
StrOf(x) ==
  CASE IsMember(x) -> PyStr(x.en.s)
    [] x.t = "str" -> x
    [] x.t = "bytes" -> PyStr(Repr(x))
    [] x.t = "timedelta" -> PyStr(DeltaText(x))
    [] x.t = "datetime" -> PyStr(IsoText(x, " "))
    [] x.t = "tz" -> PyStr("UTC")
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
  LET t == StripChars(text, CSpace)
      sign == IF t # "" /\ Ch(t, 1) \in {"+", "-"} THEN Ch(t, 1) ELSE ""
      body == IF sign = "" THEN t ELSE Rest(t)
  IN IF ~IsDigitRun(body) THEN Err("ValueError", "invalid literal for int() with base 10: " \o StrRepr(text))
     ELSE LET n == DigitsValue(Unscore(body), 0) IN PyInt(IF sign = "-" THEN -n ELSE n)

(* int(x) of a float: toward zero. *)
Trunc(x) == IF x.n >= 0 THEN x.n \div P2(x.k) ELSE -((-x.n) \div P2(x.k))
FloorOf(x) == FloorDiv(x.n, P2(x.k))

(* float() of a str, as CPython reads it: [sign] digits [. digits] [e [sign] digits], single underscores *)
(* between digits. A value a float only rounds to, past TLC's ints, inf, nan or -0.0 is a gap.          *)
FloatDigitsOk(s) == s = "" \/ IsDigitRun(s)
FloatValue(sign, digits, exp) ==
  LET d == LStripChars(digits, {"0"})
      m == RStripChars(d, {"0"})
      e == exp + Len(d) - Len(m)
      n == DigitsValue(m, 0)
  IN IF m = "" THEN (IF sign = "-" THEN NegZero ELSE Norm(0, 0))
     ELSE IF Len(m) > 9 \/ (e >= 0 /\ Len(m) + e > 9) THEN Gap("a float() of a str past TLC's integers")
     ELSE IF e >= 0 THEN Norm((IF sign = "-" THEN -n ELSE n) * P2(e) * P5(e), 0)
     ELSE IF -e > 12 \/ n % P5(-e) # 0 THEN Gap("a float() of a str that a float only rounds to")
     ELSE Norm((IF sign = "-" THEN -n ELSE n) \div P5(-e), -e)
ParseFloat(text) ==
  LET t == StripChars(text, CSpace)
      sign == IF t # "" /\ Ch(t, 1) \in {"+", "-"} THEN Ch(t, 1) ELSE ""
      body == IF sign = "" THEN t ELSE Rest(t)
      low == MapStr(body, LowerTab)
      ei == Find(low, "e")
      mant == IF ei = 0 THEN body ELSE SubSeq(body, 1, ei - 1)
      ex == IF ei = 0 THEN "0" ELSE SubSeq(body, ei + 1, Len(body))
      exSign == IF ex # "" /\ Ch(ex, 1) \in {"+", "-"} THEN Ch(ex, 1) ELSE ""
      exDigits == IF exSign = "" THEN ex ELSE Rest(ex)
      di == Find(mant, ".")
      whole == IF di = 0 THEN mant ELSE SubSeq(mant, 1, di - 1)
      frac == IF di = 0 THEN "" ELSE SubSeq(mant, di + 1, Len(mant))
      fracDigits == Unscore(frac)
      exValue == LStripChars(Unscore(exDigits), {"0"})
  IN IF low \in {"inf", "infinity", "nan"} THEN Gap("float() of inf or nan")
     ELSE IF whole \o frac = "" \/ ~FloatDigitsOk(whole) \/ ~FloatDigitsOk(frac) \/ Find(frac, ".") > 0 \/ ~IsDigitRun(exDigits)
       THEN Err("ValueError", "could not convert string to float: " \o StrRepr(text))
     ELSE IF Len(exValue) > 6
       THEN IF LStripChars(Unscore(whole) \o fracDigits, {"0"}) = "" THEN FloatValue(sign, "", 0)
            ELSE Gap("a float() of a str past TLC's integers")
     ELSE FloatValue(sign, Unscore(whole) \o fracDigits,
                     (IF exSign = "-" THEN -1 ELSE 1) * DigitsValue(exValue, 0) - Len(fracDigits))

PyFloatOf(x) ==
  CASE IsNum(x) -> Norm(Num(x), 0)
    [] x.t = "float" -> x
    [] x.t = "str" -> ParseFloat(x.v)
    [] OTHER -> Err("TypeError", "float() argument must be a string or a real number, not '" \o TypeName(x) \o "'")

PyIntOf(x) ==
  CASE IsNum(x) -> PyInt(Num(x))
    [] x.t = "float" -> PyInt(Trunc(x))
    [] x.t = "str" -> ParseInt(x.v)
    [] OTHER -> Err("TypeError", "int() argument must be a string, a bytes-like object or a real number, not '" \o TypeName(x) \o "'")

(* strip, lstrip, rstrip: which says which ends. *)
MStrip(x, chars, name, left, right) ==
  IF ~IsText(x) THEN NoAttribute(x, name)
  ELSE LET c == Opt(chars, PyNone) IN
       IF c.t \notin {"none", x.t} THEN (IF x.t = "str" THEN Err("TypeError", name \o " arg must be None or str") ELSE NotBytesLike(c))
       ELSE LET cs == IF c.t # "none" THEN CharsOf(c.v) ELSE IF x.t = "str" THEN Whitespace ELSE CSpace
                l == IF left THEN LStripChars(x.v, cs) ELSE x.v
            IN [Plain(x) EXCEPT !.v = IF right THEN RStripChars(l, cs) ELSE l]

MLower(x) == IF ~IsText(x) THEN NoAttribute(x, "lower") ELSE [Plain(x) EXCEPT !.v = MapStr(x.v, LowerTab)]
MUpper(x) == IF ~IsText(x) THEN NoAttribute(x, "upper") ELSE [Plain(x) EXCEPT !.v = MapStr(x.v, UpperTab)]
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

(* find, rfind, index, rindex over x[start:end]: the 0-based hits, or the exception in e. *)
StrSearch(x, sub, start, end, name) ==
  IF ~IsText(x) THEN [e |-> NoAttribute(x, name), h |-> {}]
  ELSE IF x.t = "bytes" /\ IsNum(sub) THEN [e |-> Gap("bytes." \o name \o " of a byte value"), h |-> {}]
  ELSE IF sub.t # x.t THEN [e |-> SearchTypeError(x, sub, name), h |-> {}]
  ELSE IF ~BoundsOk(start, end) THEN [e |-> SliceTypeError, h |-> {}]
  ELSE LET l == Len(x.v)
           s == AdjustStart(start, l)
           e == AdjustEnd(end, l)
       IN [e |-> PyNone, h |-> IF s > l THEN {} ELSE Hits(x.v, sub.v, s, e)]

MFind(x, sub, start, end, name) ==
  LET r == StrSearch(x, sub, start, end, name) IN
  IF IsExc(r.e) THEN r.e
  ELSE IF r.h = {} THEN (IF name \in {"index", "rindex"} THEN Err("ValueError", "substring not found") ELSE PyInt(-1))
  ELSE PyInt(IF name \in {"find", "index"} THEN SetMin(r.h) ELSE SetMax(r.h))

RECURSIVE CountFrom(_, _, _, _)
(* Non-overlapping occurrences of sub in s from 0-based position i up to e. *)
CountFrom(s, sub, i, e) ==
  IF i + Len(sub) > e THEN 0
  ELSE IF At(s, sub, i + 1) THEN 1 + CountFrom(s, sub, i + Len(sub), e)
  ELSE CountFrom(s, sub, i + 1, e)

(* count on a str; a list's or tuple's count is MCount. *)
MCountAny(x, sub, start, end) ==
  IF x.t \in {"list", "tuple"} /\ ~Given(start) /\ ~Given(end) THEN MCount(x, sub)
  ELSE IF ~IsText(x) THEN NoAttribute(x, "count")
  ELSE IF x.t = "bytes" /\ IsNum(sub) THEN Gap("bytes.count of a byte value")
  ELSE IF sub.t # x.t THEN SearchTypeError(x, sub, "count")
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

RECURSIVE MatchAny(_, _, _, _, _)
(* Try a tuple's items in order: the first that matches wins before a later one can raise. *)
MatchAny(s, ps, start, end, name) ==
  IF ps = <<>> THEN PyBool(FALSE)
  ELSE IF Head(ps).t # "str" THEN Err("TypeError", "tuple for " \o name \o " must only contain str, not " \o TypeName(Head(ps)))
  ELSE IF Tailmatch(s, Head(ps).v, start, end, name = "endswith") THEN PyBool(TRUE)
  ELSE MatchAny(s, Tail(ps), start, end, name)

MStartsEnds(x, prefix, start, end, name) ==
  IF ~IsText(x) THEN NoAttribute(x, name)
  ELSE IF ~BoundsOk(start, end) THEN SliceTypeError
  ELSE IF prefix.t = x.t THEN PyBool(Tailmatch(x.v, prefix.v, start, end, name = "endswith"))
  ELSE IF x.t = "bytes"
    THEN (IF prefix.t = "tuple" THEN Gap("bytes." \o name \o " of a tuple")
          ELSE Err("TypeError", name \o " first arg must be bytes or a tuple of bytes, not " \o TypeName(prefix)))
  ELSE IF prefix.t = "tuple" THEN MatchAny(x.v, prefix.v, start, end, name)
  ELSE Err("TypeError", name \o " first arg must be str or a tuple of str, not " \o TypeName(prefix))

RECURSIVE ReplaceStr(_, _, _, _)
(* Replace the first m occurrences (all, for m < 0); an empty old matches between every character. *)
ReplaceStr(s, old, new, m) ==
  IF m = 0 THEN s
  ELSE IF old = "" THEN (IF s = "" THEN new ELSE new \o Ch(s, 1) \o ReplaceStr(Rest(s), old, new, m - 1))
  ELSE LET p == Find(s, old) IN
       IF p = 0 THEN s ELSE SubSeq(s, 1, p - 1) \o new \o ReplaceStr(SubSeq(s, p + Len(old), Len(s)), old, new, m - 1)

MReplace(x, old, new, count) ==
  IF ~IsText(x) THEN NoAttribute(x, "replace")
  ELSE IF x.t = "bytes" /\ old.t # "bytes" THEN NotBytesLike(old)
  ELSE IF x.t = "bytes" /\ new.t # "bytes" THEN NotBytesLike(new)
  ELSE IF old.t # "str" /\ x.t = "str" THEN Err("TypeError", "replace() argument 1 must be str, not " \o ArgName(old))
  ELSE IF new.t # "str" /\ x.t = "str" THEN Err("TypeError", "replace() argument 2 must be str, not " \o ArgName(new))
  ELSE LET c == Opt(count, PyInt(-1)) IN
       IF ~IsNum(c) THEN NotInteger(c) ELSE [Plain(x) EXCEPT !.v = ReplaceStr(x.v, old.v, new.v, Num(c))]

RECURSIVE Word(_)
Word(s) == IF s = "" \/ IsSpaceC(Ch(s, 1)) THEN "" ELSE Ch(s, 1) \o Word(Rest(s))
RECURSIVE RWord(_)
RWord(s) == IF s = "" \/ IsSpaceC(Ch(s, Len(s))) THEN "" ELSE RWord(SubSeq(s, 1, Len(s) - 1)) \o Ch(s, Len(s))

RECURSIVE SplitSpace(_, _, _), RSplitSpace(_, _, _), SplitSep(_, _, _, _), RSplitSep(_, _, _, _)
(* CPython's split_whitespace: m splits left (forever when negative), the rest kept whole. *)
SplitSpace(s, m, acc) ==
  LET t == LStripChars(s, Whitespace) IN
  IF t = "" THEN acc
  ELSE IF m = 0 THEN Append(acc, t)
  ELSE LET w == Word(t) IN SplitSpace(SubSeq(t, Len(w) + 1, Len(t)), m - 1, Append(acc, w))
RSplitSpace(s, m, acc) ==
  LET t == RStripChars(s, Whitespace) IN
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

RECURSIVE Lines(_, _, _)
(* str.splitlines over LineBreaks. *)
Lines(s, keep, acc) ==
  IF s = "" THEN acc
  ELSE LET breaks == {i \in 1..Len(s) : Ch(s, i) \in LineBreaks} IN
       IF breaks = {} THEN Append(acc, s)
       ELSE LET i == SetMin(breaks)
                width == IF Ch(s, i) = "\r" /\ i < Len(s) /\ Ch(s, i + 1) = "\n" THEN 2 ELSE 1
            IN Lines(SubSeq(s, i + width, Len(s)), keep, Append(acc, SubSeq(s, 1, IF keep THEN i + width - 1 ELSE i - 1)))

(* str.encode and bytes.decode with a codec every ASCII text is the same bytes in; any other codec is a gap. *)
AsciiCodecs == {"utf-8", "utf8", "utf_8", "u8", "ascii", "us-ascii", "us_ascii", "646", "latin-1", "latin1", "latin_1",
                "iso-8859-1", "iso8859-1", "iso_8859_1", "l1"}
MCodec(x, encoding, errors, name) ==
  LET enc == Opt(encoding, PyStr("utf-8"))
      err == Opt(errors, PyStr("strict"))
  IN IF x.t # (IF name = "encode" THEN "str" ELSE "bytes") THEN NoAttribute(x, name)
     ELSE IF enc.t # "str" THEN Err("TypeError", name \o "() argument 'encoding' must be str, not " \o TypeName(enc))
     ELSE IF err.t # "str" THEN Err("TypeError", name \o "() argument 'errors' must be str, not " \o TypeName(err))
     ELSE IF MapStr(enc.v, LowerTab) \notin AsciiCodecs THEN Gap(name \o "() with the codec " \o enc.v)
     ELSE IF ~IsAscii(x.v) THEN Gap(name \o "() of a str past ASCII")
     ELSE IF name = "encode" THEN PyBytes(x.v) ELSE PyStr(x.v)

(* os.fspath: a str or bytes is its own path; an object's __fspath__ is code tla-py doesn't run here. *)
FsPath(x) ==
  CASE IsText(x) -> x
    [] x.t \in {"ref", "enum"} -> Gap("os.fspath of an object")
    [] OTHER -> Err("TypeError", "expected str, bytes or os.PathLike object, not " \o TypeName(x))

StrList(seq) == PyList([i \in DOMAIN seq |-> PyStr(seq[i])])
BytesList(seq) == PyList([i \in DOMAIN seq |-> PyBytes(seq[i])])
(* bytes.split and rsplit by a separator; on whitespace, bytes count only C's isspace, a gap here. *)
BytesSplit(x, sp, m, name) ==
  IF sp.t = "none" THEN Gap("bytes." \o name \o "() on whitespace")
  ELSE IF sp.t # "bytes" THEN NotBytesLike(sp)
  ELSE IF ~IsNum(m) THEN NotInteger(m)
  ELSE IF sp.v = "" THEN Err("ValueError", "empty separator")
  ELSE BytesList(IF name = "split" THEN SplitSep(x.v, sp.v, Num(m), <<>>) ELSE RSplitSep(x.v, sp.v, Num(m), <<>>))

MSplit(x, sep, maxsplit, name) ==
  IF ~IsText(x) THEN NoAttribute(x, name)
  ELSE IF x.t = "bytes" THEN BytesSplit(x, Opt(sep, PyNone), Opt(maxsplit, PyInt(-1)), name)
  ELSE LET sp == Opt(sep, PyNone)
           m == Opt(maxsplit, PyInt(-1))
       IN IF sp.t \notin {"none", "str"} THEN Err("TypeError", "must be str or None, not " \o TypeName(sp))
          ELSE IF ~IsNum(m) THEN NotInteger(m)
          ELSE IF sp.t = "str" /\ sp.v = "" THEN Err("ValueError", "empty separator")
          ELSE StrList(CASE sp.t = "none" /\ name = "split" -> SplitSpace(x.v, Num(m), <<>>)
                         [] sp.t = "none" -> RSplitSpace(x.v, Num(m), <<>>)
                         [] name = "split" -> SplitSep(x.v, sp.v, Num(m), <<>>)
                         [] OTHER -> RSplitSep(x.v, sp.v, Num(m), <<>>))

MSplitlines(x, keepends) ==
  IF x.t # "str" THEN NoAttribute(x, "splitlines")
  ELSE StrList(Lines(x.v, Truthy(Opt(keepends, PyBool(FALSE))), <<>>))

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
  IF ~IsText(x) THEN NoAttribute(x, "join")
  ELSE LET it == Iter(items) IN
       IF IsExc(it) THEN (IF it.cls = "TypeError" /\ x.t = "str" THEN Err("TypeError", "can only join an iterable") ELSE it)
       ELSE IF \E i \in 1..Len(it.v) : it.v[i].t # x.t
         THEN LET i == CHOOSE i \in 1..Len(it.v) : it.v[i].t # x.t /\ \A j \in 1..(i - 1) : it.v[j].t = x.t IN
              Err("TypeError", "sequence item " \o ToString(i - 1) \o ": expected "
                               \o (IF x.t = "str" THEN "str instance" ELSE "a bytes-like object") \o ", " \o TypeName(it.v[i]) \o " found")
       ELSE [Plain(x) EXCEPT !.v = StrJoin(x.v, [i \in 1..Len(it.v) |-> it.v[i].v])]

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

RECURSIVE GroupDigits(_, _)
(* A string of digits in groups of three from the right. *)
GroupDigits(d, sep) == IF Len(d) <= 3 THEN d ELSE GroupDigits(SubSeq(d, 1, Len(d) - 3), sep) \o sep \o SubSeq(d, Len(d) - 2, Len(d))
(* Zero padding with a separator pads the digits, then groups them: the fewest digits reaching width m. *)
ZeroGrouped(d, sep, m) ==
  LET k == CHOOSE k \in Len(d)..(Len(d) + m) : k + (k - 1) \div 3 >= m /\ \A j \in Len(d)..(k - 1) : j + (j - 1) \div 3 < m
  IN GroupDigits(Pad("0", k - Len(d)) \o d, sep)

(* Lay out body (after its sign) in the spec's width. *)
Align(sign, body, spec, align, fill) ==
  LET marg == spec.width - Len(sign) - Len(body) IN
  IF marg <= 0 THEN sign \o body
  ELSE CASE align = "<" -> sign \o body \o Pad(fill, marg)
         [] align = ">" -> Pad(fill, marg) \o sign \o body
         [] align = "=" -> sign \o Pad(fill, marg) \o body
         [] OTHER -> Pad(fill, marg \div 2) \o sign \o body \o Pad(fill, marg - marg \div 2)

RECURSIVE InBase(_, _, _)
(* The digits of n >= 0 in base b, from the digit characters ds. *)
InBase(n, b, ds) == IF n < b THEN Ch(ds, n + 1) ELSE InBase(n \div b, b, ds) \o Ch(ds, (n % b) + 1)
Bases == [x |-> 16, X |-> 16, o |-> 8, b |-> 2]

FormatInt(n, spec, typeName) ==
  IF spec.type = "s" THEN Err("ValueError", "Unknown format code 's' for object of type '" \o typeName \o "'")
  ELSE IF spec.type \in {"x", "X", "o", "b"} /\ spec.grouping = "_" THEN Gap("grouping digits in base 16, 8 or 2")
  ELSE LET magnitude == IF n < 0 THEN -n ELSE n
           digits == CASE spec.type \in {"x", "o", "b"} -> InBase(magnitude, Bases[spec.type], HexDigits)
                       [] spec.type = "X" -> InBase(magnitude, 16, "0123456789ABCDEF")
                       [] OTHER -> ToString(magnitude)
           sign == IF n < 0 THEN "-" ELSE IF spec.sign \in {"+", " "} THEN spec.sign ELSE ""
           fill == IF spec.fill # "" THEN spec.fill ELSE IF spec.zero THEN "0" ELSE " "
           align == IF spec.align # "" THEN spec.align ELSE IF spec.zero THEN "=" ELSE ">"
           (* CPython pads zeros inside the groups when the fill is 0 after the sign. *)
           body == IF spec.grouping = "" THEN digits
                   ELSE IF fill = "0" /\ align = "=" THEN ZeroGrouped(digits, spec.grouping, spec.width - Len(sign))
                   ELSE GroupDigits(digits, spec.grouping)
       IN PyStr(Align(sign, body, spec, align, fill))

(* x rounded half-even to p decimal places, as format's "f" prints it. *)
FixedText(x, p) ==
  LET r == Rat(x)
      m == IF r.n < 0 THEN -r.n ELSE r.n
      scaled == RoundHalfEven(m * P5(p) * P2(p), P2(r.k))
      digits == ToString(scaled)
      padded == Zeros(p + 1 - Len(digits)) \o digits
  IN [neg |-> r.n < 0, int |-> SubSeq(padded, 1, Len(padded) - p), frac |-> SubSeq(padded, Len(padded) - p + 1, Len(padded))]

FormatFloat(x, spec) ==
  LET pct == spec.type = "%"
      p == IF spec.precision >= 0 THEN spec.precision ELSE 6
      v == IF pct THEN Mul(x, PyInt(100)) ELSE x
      r == Rat(v)
  IN IF spec.type \notin {"f", "%"} THEN Gap("this format spec for a float")
     ELSE IF IsExc(v) THEN v
     ELSE IF p > 9 \/ (IF r.n < 0 THEN -r.n ELSE r.n) > 2147483647 \div (P5(p) * P2(p)) THEN Gap("a float formatted to more digits than TLC's ints hold")
     ELSE LET t == FixedText(v, p)
              body == (IF spec.grouping = "" THEN t.int ELSE GroupDigits(t.int, spec.grouping))
                      \o (IF p > 0 THEN "." \o t.frac ELSE "") \o (IF pct THEN "%" ELSE "")
              sign == IF t.neg THEN "-" ELSE IF spec.sign \in {"+", " "} THEN spec.sign ELSE ""
              fill == IF spec.fill # "" THEN spec.fill ELSE IF spec.zero THEN "0" ELSE " "
              align == IF spec.align # "" THEN spec.align ELSE IF spec.zero THEN "=" ELSE ">"
          IN IF spec.zero /\ spec.grouping # "" THEN Gap("zero padding a grouped float")
             ELSE PyStr(Align(sign, body, spec, align, fill))

FormatText(s, spec) ==
  CASE spec.type \in {"d", "f", "%", "x", "X", "o", "b"} ->
         Err("ValueError", "Unknown format code '" \o spec.type \o "' for object of type 'str'")
    [] spec.precision >= 0 -> PyStr(Align("", SubSeq(s, 1, IF spec.precision < Len(s) THEN spec.precision ELSE Len(s)), spec,
                                         IF spec.align # "" THEN spec.align ELSE "<", IF spec.fill # "" THEN spec.fill ELSE " "))
    [] spec.grouping # "" -> Err("ValueError", "Cannot specify '" \o spec.grouping \o "' with 's'.")
    [] spec.sign = " " -> Err("ValueError", "Space not allowed in string format specifier")
    [] spec.sign # "" -> Err("ValueError", "Sign not allowed in string format specifier")
    [] spec.align = "=" -> Err("ValueError", "'=' alignment not allowed in string format specifier")
    [] OTHER -> PyStr(Align("", s, spec, IF spec.align # "" THEN spec.align ELSE "<",
                            IF spec.fill # "" THEN spec.fill ELSE IF spec.zero THEN "0" ELSE " "))

NoSpec == [fill |-> "", align |-> "", sign |-> "", zero |-> FALSE, width |-> 0, grouping |-> "", precision |-> -1, type |-> ""]
(* format(x, spec), spec parsed into its fields; an empty spec is str(x). *)
FormatValue(x, spec) ==
  CASE spec = NoSpec -> StrOf(x)
    (* A member of a class such as (str, Enum) formats its str(); a StrEnum's or IntEnum's, its value. *)
    [] IsMember(x) /\ ~x.en.byValue -> FormatText(x.en.s, spec)
    (* int, str and float parse the spec alike, and refuse "," in base 16, 8 or 2 before they format. *)
    [] spec.grouping = "," /\ spec.type \in {"x", "X", "o", "b"} /\ (IsNum(x) \/ x.t \in {"str", "float"}) ->
         Err("ValueError", "Cannot specify ',' with '" \o spec.type \o "'.")
    [] spec.type \in {"f", "%"} /\ IsReal(x) -> FormatFloat(x, spec)
    [] spec.precision >= 0 /\ IsNum(x) -> Err("ValueError", "Precision not allowed in integer format specifier")
    [] IsNum(x) -> FormatInt(Num(x), spec, x.t)
    [] x.t = "float" -> Gap("this format spec for a float")
    [] x.t = "str" -> FormatText(x.v, spec)
    [] x.t \in {"none", "list", "tuple", "dict", "set", "frozenset"} ->
         Err("TypeError", "unsupported format string passed to " \o (IF x.t = "none" THEN "NoneType" ELSE x.t) \o ".__format__")
    [] OTHER -> Gap("format() of " \o TypeName(x))

----------------------------------------------------------------------------
(* Built-in functions                                                      *)

PyOrd(c) ==
  IF c.t # "str" THEN Err("TypeError", "ord() expected string of length 1, but " \o TypeName(c) \o " found")
  ELSE IF Len(c.v) # 1 THEN Err("TypeError", "ord() expected a character, but string of length " \o ToString(Len(c.v)) \o " found")
  ELSE PyInt(OrdTab[c.v])

PyChr(i) ==
  IF ~IsNum(i) THEN Err("TypeError", "'" \o TypeName(i) \o "' object cannot be interpreted as an integer")
  ELSE IF Num(i) < 0 \/ Num(i) >= 1114112 THEN Err("ValueError", "chr() arg not in range(0x110000)")
  ELSE IF Num(i) \notin {OrdTab[c] : c \in Chars} THEN Gap("chr() of a character a TLA+ string can't hold")
  ELSE PyStr(CharOf(Num(i)))

PyDivmod(a, b) ==
  IF ~(IsNum(a) /\ IsNum(b)) THEN Err("TypeError", "unsupported operand type(s) for divmod(): '" \o TypeName(a) \o "' and '" \o TypeName(b) \o "'")
  ELSE IF Num(b) = 0 THEN DivisionByZero("integer division or modulo by zero")
  ELSE PyTuple(<<Div(a, b), Mod(a, b)>>)

RECURSIVE Power(_, _), RealPower(_, _)
Power(b, e) == IF e = 0 THEN 1 ELSE b * Power(b, e - 1)
RealPower(b, e) == IF e = 0 THEN Norm(1, 0) ELSE Mul(b, RealPower(b, e - 1))
(* a ** b and pow(a, b); a power that needs a float exponent or a root is a gap. *)
PyPow(a, b) ==
  IF ~(IsReal(a) /\ IsReal(b)) THEN Err("TypeError", "unsupported operand type(s) for ** or pow(): '" \o TypeName(a) \o "' and '" \o TypeName(b) \o "'")
  ELSE IF b.t = "float" THEN Gap("a float exponent")
  ELSE IF IsNum(a) /\ Num(b) >= 0 THEN PyInt(Power(Num(a), Num(b)))
  ELSE IF Num(b) >= 0 THEN RealPower(a, Num(b))
  ELSE IF Rat(a).n = 0 THEN 
    Err("ZeroDivisionError", IF PythonMinor < 14 THEN "0.0 cannot be raised to a negative power" ELSE "zero to a negative power")
  ELSE TrueDiv(Norm(1, 0), IF IsNum(a) THEN Norm(Power(Num(a), -Num(b)), 0) ELSE RealPower(a, -Num(b)))

PyRound(x) == IF IsNum(x) THEN PyInt(Num(x)) ELSE IF x.t = "float" THEN PyInt(RoundHalfEven(x.n, P2(x.k))) ELSE Err("TypeError", "type " \o TypeName(x) \o " doesn't define __round__ method")

(* math.floor, ceil and trunc of an int are the int; floats aren't modelled. *)
MathInt(x, name) ==
  IF IsNum(x) THEN PyInt(Num(x))
  ELSE IF x.t = "float"
    THEN PyInt(CASE name = "floor" -> FloorOf(x) [] name = "ceil" -> -FloorDiv(-x.n, P2(x.k)) [] OTHER -> Trunc(x))
  ELSE Err("TypeError", "must be real number, not " \o TypeName(x))

RECURSIVE Gcd(_, _)
Gcd(a, b) == IF b = 0 THEN a ELSE Gcd(b, a % b)
MathGcd(a, b) ==
  IF ~IsNum(a) THEN NotInteger(a) ELSE IF ~IsNum(b) THEN NotInteger(b)
  ELSE PyInt(Gcd(IF Num(a) < 0 THEN -Num(a) ELSE Num(a), IF Num(b) < 0 THEN -Num(b) ELSE Num(b)))

(* The first exception among computed keys, as Python computes them in order; PyNone when none. *)
FirstExc(ks) ==
  IF \E i \in DOMAIN ks : IsExc(ks[i])
    THEN ks[CHOOSE i \in DOMAIN ks : IsExc(ks[i]) /\ \A j \in 1..(i - 1) : ~IsExc(ks[j])]
  ELSE PyNone

RECURSIVE InsertIdx(_, _, _, _), SortIdx(_, _, _, _)
(* Insert position j into the sorted positions s, after equal keys: a stable sort. *)
InsertIdx(j, s, ks, rev) ==
  IF s = <<>> THEN [s |-> <<j>>, e |-> PyNone]
  ELSE LET l == IF rev THEN Lt(ks[Head(s)], ks[j]) ELSE Lt(ks[j], ks[Head(s)]) IN
       IF IsExc(l) THEN [s |-> <<>>, e |-> l]
       ELSE IF l.v THEN [s |-> <<j>> \o s, e |-> PyNone]
       ELSE LET r == InsertIdx(j, Tail(s), ks, rev) IN
            IF IsExc(r.e) THEN r ELSE [s |-> <<Head(s)>> \o r.s, e |-> PyNone]
SortIdx(i, done, ks, rev) ==
  IF i > Len(ks) THEN [s |-> done, e |-> PyNone]
  ELSE LET r == InsertIdx(i, done, ks, rev) IN IF IsExc(r.e) THEN r ELSE SortIdx(i + 1, r.s, ks, rev)

(* Items in key order, or the exception a key or a comparison raised. *)
SortItems(items, F(_), rev) ==
  LET ks == [i \in 1..Len(items) |-> F(items[i])]
      bad == FirstExc(ks)
  IN IF IsExc(bad) THEN [s |-> <<>>, e |-> bad]
     ELSE LET r == SortIdx(1, <<>>, ks, rev) IN
          IF IsExc(r.e) THEN r ELSE [s |-> [i \in 1..Len(items) |-> items[r.s[i]]], e |-> PyNone]

(* A set's items in some fixed order: sorting them without a key gives one result whatever the order. *)
RECURSIVE SetSeq(_)
SetSeq(S) == IF S = {} THEN <<>> ELSE LET x == CHOOSE x \in S : TRUE IN <<x>> \o SetSeq(S \ {x})
SetItems(x) == PyTuple(SetSeq(x.v))

PySortedBy(it, F(_), rev, keyed) ==
  LET items == IF IsSet(it) /\ ~keyed THEN SetItems(it) ELSE Iter(it) IN
  IF IsExc(items) THEN items
  ELSE IF ~IsNum(rev) THEN NotInteger(rev)
  ELSE LET r == SortItems(items.v, F, Truthy(rev)) IN IF IsExc(r.e) THEN r.e ELSE PyList(r.s)

(* list.sort: a failed comparison leaves the list in an order CPython doesn't promise. *)
MSort(c, F(_), rev) ==
  IF c.t # "list" THEN NoAttribute(c, "sort")
  ELSE IF ~IsNum(rev) THEN NotInteger(rev)
  ELSE LET ks == [i \in 1..Len(c.v) |-> F(c.v[i])] IN
       IF IsExc(FirstExc(ks)) THEN FirstExc(ks)
       ELSE LET r == SortIdx(1, <<>>, ks, Truthy(rev)) IN
            IF IsExc(r.e) THEN Gap("list.sort failing partway, which leaves the list in an order Python doesn't promise")
            ELSE MethodResult([c EXCEPT !.v = [i \in 1..Len(c.v) |-> c.v[r.s[i]]]], PyNone)

Reverse(s) == [i \in 1..Len(s) |-> s[Len(s) - i + 1]]
MReverse(c) == IF c.t = "list" THEN MethodResult([c EXCEPT !.v = Reverse(@)], PyNone) ELSE NoAttribute(c, "reverse")

RECURSIVE ExtremeKeyed(_, _, _, _, _)
(* min (isMax FALSE) or max by key over items i..; ties keep the first, as CPython compares strictly. *)
ExtremeKeyed(items, ks, i, best, isMax) ==
  IF i > Len(items) THEN items[best]
  ELSE IF IsExc(ks[i]) THEN ks[i]
  ELSE LET l == Order(IF isMax THEN ">" ELSE "<", ks[i], ks[best]) IN
       IF IsExc(l) THEN l ELSE ExtremeKeyed(items, ks, i + 1, IF l.v THEN i ELSE best, isMax)

PyExtremeOf(it, F(_), isMax, name, default) ==
  LET items == Iter(it) IN
  IF IsExc(items) THEN items
  ELSE IF items.v = <<>>
    THEN IF Given(default) THEN default ELSE Err("ValueError", name \o "() iterable argument is empty")
  ELSE LET ks == [i \in 1..Len(items.v) |-> F(items.v[i])] IN
       IF IsExc(ks[1]) THEN ks[1] ELSE ExtremeKeyed(items.v, ks, 2, 1, isMax)

----------------------------------------------------------------------------
(* Iterators, consumed where they are made                                 *)

PyEnumerate(it, start) ==
  LET items == Iter(it) IN
  IF IsExc(items) THEN items
  ELSE IF ~IsNum(start) THEN NotInteger(start)
  ELSE PyTuple([i \in 1..Len(items.v) |-> PyTuple(<<PyInt(Num(start) + i - 1), items.v[i]>>)])

(* zip over a sequence of iterables; strict raises when their lengths differ, naming the first that does. *)
PyZip(its, strict) ==
  LET all == [i \in 1..Len(its) |-> Iter(its[i])] IN
  IF \E i \in 1..Len(its) : IsExc(all[i]) THEN FirstExc(all)
  ELSE IF Len(its) = 0 THEN PyTuple(<<>>)
  ELSE LET n == SetMin({Len(all[i].v) : i \in 1..Len(its)}) IN
       IF strict /\ \E i \in 1..Len(its) : Len(all[i].v) # n
         THEN Gap("zip(strict=True) of iterables of different lengths")
       ELSE PyTuple([j \in 1..n |-> PyTuple([i \in 1..Len(its) |-> all[i].v[j]])])

PyReversed(x) ==
  CASE x.t \in {"list", "tuple", "range", "str", "dict", "dict_keys", "dict_values", "dict_items"} ->
         LET items == Iter(x) IN PyTuple(Reverse(items.v))
    [] OTHER -> Err("TypeError", "'" \o TypeName(x) \o "' object is not reversible")

(* dict(x): from a dict, or from an iterable of pairs. *)
RECURSIVE DictPairs(_, _, _)
DictPairs(d, items, i) ==
  IF i > Len(items) THEN d
  ELSE LET p == Iter(items[i]) IN
       IF IsExc(p) THEN Err("TypeError", "cannot convert dictionary update sequence element #" \o ToString(i - 1) \o " to a sequence")
       ELSE IF Len(p.v) # 2 THEN Err("ValueError", "dictionary update sequence element #" \o ToString(i - 1) \o " has length " \o ToString(Len(p.v)) \o "; 2 is required")
       ELSE LET n == SetItem(d, p.v[1], p.v[2]) IN IF IsExc(n) THEN n ELSE DictPairs(n, items, i + 1)

DictFrom(x) ==
  IF x.t = "dict" THEN Plain(x)
  ELSE LET items == Iter(x) IN IF IsExc(items) THEN items ELSE DictPairs(PyDict(<<>>, <<>>), items.v, 1)
RECURSIVE KeysInto(_, _, _)
KeysInto(d, items, v) == IF items = <<>> THEN d ELSE LET n == SetItem(d, Head(items), v) IN IF IsExc(n) THEN n ELSE KeysInto(n, Tail(items), v)
DictFromKeys(it, v) == LET items == Iter(it) IN IF IsExc(items) THEN items ELSE KeysInto(PyDict(<<>>, <<>>), items.v, v)
DictSet(d, k, v) == IF IsExc(d) THEN d ELSE SetItem(d, k, v)

----------------------------------------------------------------------------
(* datetime and timedelta construction, methods and attributes             *)

(* A part of a date or time past what it may be; from 3.14 the message says what it was. *)
OutOfRange(name, low, high, got) ==
  Err("ValueError", name \o " must be in " \o ToString(low) \o ".." \o ToString(high)
                    \o (IF PythonMinor < 14 THEN "" ELSE ", not " \o ToString(got)))
YearError(y) ==
  IF PythonMinor < 14 THEN Err("ValueError", "year " \o ToString(y) \o " is out of range") ELSE OutOfRange("year", 1, 9999, y)
DayError(y, mo, d) ==
  Err("ValueError",
      IF PythonMinor < 14 THEN "day is out of range for month"
      ELSE "day " \o ToString(d) \o " must be in range 1.." \o ToString(MonthDays(y, mo)) \o " for month " \o ToString(mo)
           \o " in year " \o ToString(y))
FirstNonInt(args) == CHOOSE i \in 1..Len(args) : ~IsNum(args[i]) /\ \A j \in 1..(i - 1) : IsNum(args[j])
(* datetime(year, month, day, hour, minute, second, microsecond, tzinfo), checked in CPython's order. *)
DateTimeNew(y, mo, d, h, mi, sec, us, tz) ==
  LET args == <<y, mo, d, h, mi, sec, us>> IN
  IF \E i \in 1..7 : ~IsNum(args[i])
    THEN LET bad == args[FirstNonInt(args)] IN
         IF bad.t = "float" THEN Gap("datetime() of a float") ELSE NotInteger(bad)
  ELSE IF tz.t \notin {"none", "tz"} THEN Err("TypeError", "tzinfo argument must be None or of a tzinfo subclass, not type '" \o TypeName(tz) \o "'")
  ELSE IF Num(y) < 1 \/ Num(y) > 9999 THEN YearError(Num(y))
  ELSE IF Num(mo) < 1 \/ Num(mo) > 12 THEN OutOfRange("month", 1, 12, Num(mo))
  ELSE IF Num(d) < 1 \/ Num(d) > MonthDays(Num(y), Num(mo)) THEN DayError(Num(y), Num(mo), Num(d))
  ELSE IF Num(h) < 0 \/ Num(h) > 23 THEN OutOfRange("hour", 0, 23, Num(h))
  ELSE IF Num(mi) < 0 \/ Num(mi) > 59 THEN OutOfRange("minute", 0, 59, Num(mi))
  ELSE IF Num(sec) < 0 \/ Num(sec) > 59 THEN OutOfRange("second", 0, 59, Num(sec))
  ELSE IF Num(us) < 0 \/ Num(us) > 999999 THEN OutOfRange("microsecond", 0, 999999, Num(us))
  ELSE [t |-> "datetime", o |-> Ordinal(Num(y), Num(mo), Num(d)), s |-> Num(h) * 3600 + Num(mi) * 60 + Num(sec),
        us |-> Num(us), tz |-> IF tz.t = "tz" THEN "utc" ELSE "none"]

DeltaNames == <<"days", "seconds", "microseconds", "milliseconds", "minutes", "hours", "weeks">>
TimeDeltaNew(days, seconds, micros, millis, minutes, hours, weeks) ==
  LET args == <<days, seconds, micros, millis, minutes, hours, weeks>> IN
  IF \E i \in 1..7 : ~IsNum(args[i])
    THEN LET i == FirstNonInt(args) IN
         IF args[i].t = "float" THEN Gap("a timedelta from a float")
         ELSE Err("TypeError", "unsupported type for timedelta " \o DeltaNames[i] \o " component: " \o TypeName(args[i]))
  ELSE Delta(Num(days) + Num(weeks) * 7, Num(seconds) + Num(minutes) * 60 + Num(hours) * 3600, Num(micros) + Num(millis) * 1000)

NotDateTime(x, name) == IF x.t \in {"datetime", "timedelta"} THEN Gap("." \o name \o " of " \o TypeName(x)) ELSE NoAttribute(x, name)

MIsoformat(x, sep, timespec) ==
  IF x.t # "datetime" THEN NotDateTime(x, "isoformat")
  ELSE LET c == Opt(sep, PyStr("T")) IN
       IF Given(timespec) THEN Gap("isoformat with a timespec")
       ELSE IF c.t # "str" \/ Len(c.v) # 1 THEN Gap("isoformat with this separator")
       ELSE PyStr(IsoText(x, c.v))

(* seconds + us / 10^6 as a float, for us a multiple of 15625 (1/64 s); one past TLC's ints is a gap. *)
SecondsFloat(seconds, us) ==
  IF us = 0 THEN Norm(seconds, 0)
  ELSE IF seconds > 33554431 \/ seconds < -33554431 THEN Gap("a float past TLC's integers")
  ELSE Norm(seconds * 64 + us \div 15625, 6)

MTotalSeconds(x) ==
  IF x.t # "timedelta" THEN NotDateTime(x, "total_seconds")
  ELSE IF x.us % 15625 # 0 THEN Gap("total_seconds() of a timedelta whose microseconds make an inexact float")
  ELSE SecondsFloat(x.d * 86400 + x.s, x.us)

MTimestamp(x) ==
  IF x.t # "datetime" THEN NotDateTime(x, "timestamp")
  ELSE IF x.tz = "none" THEN Gap("timestamp() of a naive datetime, which depends on the local time zone")
  ELSE IF x.us % 15625 # 0 THEN Gap("timestamp() whose microseconds make an inexact float")
  ELSE SecondsFloat((x.o - 719163) * 86400 + x.s, x.us)

MWeekday(x, iso) ==
  IF x.t # "datetime" THEN NotDateTime(x, IF iso THEN "isoweekday" ELSE "weekday")
  ELSE PyInt(((x.o + 6) % 7) + (IF iso THEN 1 ELSE 0))

MAstimezone(x, tz) ==
  IF x.t # "datetime" THEN NotDateTime(x, "astimezone")
  ELSE IF x.tz = "utc" /\ Given(tz) /\ tz.t = "tz" THEN x
  ELSE Gap("astimezone, which reads the local time zone")

(* dt.replace(...): each omitted field keeps its value; the result is checked as datetime() checks it. *)
MReplaceTime(x, y, mo, d, h, mi, sec, us, tz) ==
  IF x.t # "datetime" THEN Gap(".replace with keywords on " \o TypeName(x))
  ELSE LET ymd == YMD(x.o) IN
       DateTimeNew(Opt(y, PyInt(ymd.y)), Opt(mo, PyInt(ymd.m)), Opt(d, PyInt(ymd.d)), Opt(h, PyInt(x.s \div 3600)),
                   Opt(mi, PyInt((x.s % 3600) \div 60)), Opt(sec, PyInt(x.s % 60)), Opt(us, PyInt(x.us)),
                   Opt(tz, IF x.tz = "utc" THEN [t |-> "tz"] ELSE PyNone))

DayNames == <<"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday">>
MonthNames == <<"January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December">>
(* One %x directive of strftime in the C locale; "" marks one tla-py doesn't print. *)
Directive(dt, c) ==
  LET ymd == YMD(dt.o) h == dt.s \div 3600 wd == (dt.o + 6) % 7 IN
  CASE c = "Y" -> IF ymd.y < 1000 THEN "" ELSE ToString(ymd.y)
    [] c = "m" -> Pad0Str(ToString(ymd.m), 2)
    [] c = "d" -> Pad0Str(ToString(ymd.d), 2)
    [] c = "H" -> Pad0Str(ToString(h), 2)
    [] c = "M" -> Pad0Str(ToString((dt.s % 3600) \div 60), 2)
    [] c = "S" -> Pad0Str(ToString(dt.s % 60), 2)
    [] c = "f" -> Pad0Str(ToString(dt.us), 6)
    [] c = "y" -> Pad0Str(ToString(ymd.y % 100), 2)
    [] c = "j" -> Pad0Str(ToString(dt.o - Ordinal(ymd.y, 1, 1) + 1), 3)
    [] c = "A" -> DayNames[wd + 1]
    [] c = "a" -> SubSeq(DayNames[wd + 1], 1, 3)
    [] c = "B" -> MonthNames[ymd.m]
    [] c = "b" -> SubSeq(MonthNames[ymd.m], 1, 3)
    [] c = "p" -> IF h < 12 THEN "AM" ELSE "PM"
    [] c = "I" -> Pad0Str(ToString(IF h % 12 = 0 THEN 12 ELSE h % 12), 2)
    [] c = "z" -> IF dt.tz = "utc" THEN "+0000" ELSE "-"
    [] c = "Z" -> IF dt.tz = "utc" THEN "UTC" ELSE "-"
    [] c = "%" -> "%"
    [] OTHER -> ""

RECURSIVE Strftime(_, _)
(* [ok, s]: the text, or ok FALSE at a directive tla-py doesn't print exactly. *)
Strftime(dt, f) ==
  IF f = "" THEN [ok |-> TRUE, s |-> ""]
  ELSE IF Ch(f, 1) # "%" THEN LET r == Strftime(dt, Rest(f)) IN [r EXCEPT !.s = Ch(f, 1) \o @]
  ELSE IF Len(f) = 1 THEN [ok |-> FALSE, s |-> ""]
  ELSE LET d == Directive(dt, Ch(f, 2)) IN
       IF d = "" THEN [ok |-> FALSE, s |-> ""]
       ELSE LET r == Strftime(dt, SubSeq(f, 3, Len(f))) IN
            [r EXCEPT !.s = (IF d = "-" THEN "" ELSE d) \o @]

MStrftime(x, f) ==
  IF x.t # "datetime" THEN NotDateTime(x, "strftime")
  ELSE IF f.t # "str" THEN Err("TypeError", "strftime() argument 1 must be str, not " \o TypeName(f))
  ELSE LET r == Strftime(x, f.v) IN IF r.ok THEN PyStr(r.s) ELSE Gap("a strftime directive tla-py doesn't print exactly")
(* type(x).__name__                                                        *)

PyTypeName(x) ==
  CASE x.t = "exc" -> PyStr(x.cls)
    [] x.t = "ref" -> PyStr(x.cn)
    [] x.t = "enum" \/ IsMember(x) ->
         (* tla-py renames a second class of one name with a trailing _, so such a name may not be Python's. *)
         LET cls == TypeName(x) IN
         IF SubSeq(cls, Len(cls), Len(cls)) = "_" THEN Gap("type(x).__name__ of a class named with a trailing _")
         ELSE PyStr(cls)
    [] x.t = "none" -> PyStr("NoneType")
    [] x.t = "tz" -> PyStr("timezone")
    [] x.t = "match" -> PyStr("Match")
    [] x.t \in {"tuple", "dict"} /\ "n" \in DOMAIN x -> PyStr(x.n)
    [] x.t \in {"tuple", "dict"} /\ "n" \notin DOMAIN x -> PyStr(x.t)
    [] OTHER -> PyStr(x.t)

----------------------------------------------------------------------------
(* Regular expressions. A pattern is a node list from regex.py; ReMatch    *)
(* tries its ways of matching in sre's order and keeps the first. A group  *)
(* is [o, s, e]: where its open was seen, and its last capture (0: none).  *)

ReFail == [ok |-> FALSE, i |-> 0, caps |-> <<>>]
ReAt(kind, word, s, i) ==
  CASE kind = "bos" -> i = 1
    [] kind = "eos" -> i = Len(s) + 1
    [] kind = "eosnl" -> i = Len(s) + 1 \/ (i = Len(s) /\ Ch(s, i) = "\n")
    [] kind = "bol" -> i = 1 \/ Ch(s, i - 1) = "\n"
    [] kind = "eol" -> i = Len(s) + 1 \/ Ch(s, i) = "\n"
    [] OTHER -> LET before == i > 1 /\ Ch(s, i - 1) \in word
                    after == i <= Len(s) /\ Ch(s, i) \in word
                IN IF kind = "b" THEN before # after ELSE before = after

RECURSIVE ReMatch(_, _, _, _, _), ReAlt(_, _, _, _, _, _, _)
(* The first way node list K matches s from 1-based position i: [ok, i (where it ends), caps]. *)
ReMatch(K, s, i, caps, word) ==
  IF K = <<>> THEN [ok |-> TRUE, i |-> i, caps |-> caps]
  ELSE LET n == Head(K) rest == Tail(K) IN
  CASE n.op = "c" -> IF i <= Len(s) /\ Ch(s, i) \in n.cs THEN ReMatch(rest, s, i + 1, caps, word) ELSE ReFail
    [] n.op = "at" -> IF ReAt(n.kind, word, s, i) THEN ReMatch(rest, s, i, caps, word) ELSE ReFail
    [] n.op = "open" -> ReMatch(rest, s, i, [caps EXCEPT ![n.g].o = i], word)
    [] n.op = "close" -> ReMatch(rest, s, i, [caps EXCEPT ![n.g].s = caps[n.g].o, ![n.g].e = i], word)
    [] n.op = "alt" -> ReAlt(n.alts, 1, rest, s, i, caps, word)
    [] OTHER ->
         LET again == n.body \o <<[n EXCEPT !.k = n.k + 1]>> \o rest
             more == n.max < 0 \/ n.k < n.max
         IN IF n.k < n.min THEN ReMatch(again, s, i, caps, word)
            ELSE IF n.greedy
              THEN IF more THEN LET r == ReMatch(again, s, i, caps, word) IN IF r.ok THEN r ELSE ReMatch(rest, s, i, caps, word)
                   ELSE ReMatch(rest, s, i, caps, word)
            ELSE LET r == ReMatch(rest, s, i, caps, word) IN
                 IF r.ok \/ ~more THEN r ELSE ReMatch(again, s, i, caps, word)
ReAlt(alts, j, rest, s, i, caps, word) ==
  IF j > Len(alts) THEN ReFail
  ELSE LET r == ReMatch(alts[j] \o rest, s, i, caps, word) IN IF r.ok THEN r ELSE ReAlt(alts, j + 1, rest, s, i, caps, word)

NoCaps(p) == [g \in 1..p.groups |-> [o |-> 0, s |-> 0, e |-> 0]]
MatchAt(p, s, i, nodes) ==
  LET r == ReMatch(nodes, s, i, NoCaps(p), p.word) IN
  IF r.ok THEN [t |-> "match", str |-> s, b |-> i, e |-> r.i, caps |-> r.caps, names |-> p.names] ELSE PyNone
RECURSIVE SearchFrom(_, _, _)
SearchFrom(p, s, i) ==
  IF i > Len(s) + 1 THEN PyNone
  ELSE LET m == MatchAt(p, s, i, p.nodes) IN IF m.t = "match" THEN m ELSE SearchFrom(p, s, i + 1)

ReArgs(p, x) == IF x.t # "str" THEN Err("TypeError", "expected string or bytes-like object, got '" \o TypeName(x) \o "'") ELSE PyNone
(* A Python index pos or endpos into a string of length n, clamped as Pattern.search clamps it. *)
Clamp(x, n) == IF Num(x) < 0 THEN 0 ELSE IF Num(x) > n THEN n ELSE Num(x)
(* Pattern.search/match/fullmatch from pos, the string read as if endpos long (None: its own length). *)
ReSearch(p, x, how, pos, endpos) ==
  IF IsExc(ReArgs(p, x)) THEN ReArgs(p, x)
  ELSE IF ~IsNum(pos) \/ ~(IsNum(endpos) \/ endpos.t = "none")
    THEN Err("TypeError", "'" \o TypeName(IF IsNum(pos) THEN endpos ELSE pos) \o "' object cannot be interpreted as an integer")
  ELSE LET s == IF endpos.t = "none" THEN x.v ELSE SubSeq(x.v, 1, Clamp(endpos, Len(x.v)))
           i == Clamp(pos, Len(s)) + 1
       IN CASE how = "search" -> SearchFrom(p, s, i)
            [] how = "match" -> MatchAt(p, s, i, p.nodes)
            [] OTHER -> MatchAt(p, s, i, p.nodes \o <<[op |-> "at", kind |-> "eos"]>>)

(* The text of group g of a match, or None when it took no part. *)
GroupText(m, g) ==
  IF g = 0 THEN PyStr(SubSeq(m.str, m.b, m.e - 1))
  ELSE IF m.caps[g].s = 0 THEN PyNone ELSE PyStr(SubSeq(m.str, m.caps[g].s, m.caps[g].e - 1))
GroupIndex(m, g) ==
  IF IsNum(g) /\ Num(g) >= 0 /\ Num(g) <= Len(m.caps) THEN Num(g)
  ELSE IF g.t = "str" /\ m.names # <<>> /\ g.v \in DOMAIN m.names THEN m.names[g.v]
  ELSE -1
MGroup(m, gs) ==
  IF m.t # "match" THEN NoAttribute(m, "group")
  ELSE IF \E i \in 1..Len(gs) : GroupIndex(m, gs[i]) < 0 THEN Err("IndexError", "no such group")
  ELSE IF gs = <<>> THEN GroupText(m, 0)
  ELSE IF Len(gs) = 1 THEN GroupText(m, GroupIndex(m, gs[1]))
  ELSE PyTuple([i \in 1..Len(gs) |-> GroupText(m, GroupIndex(m, gs[i]))])
MGroups(m, default) ==
  IF m.t # "match" THEN NoAttribute(m, "groups")
  ELSE PyTuple([g \in 1..Len(m.caps) |-> IF m.caps[g].s = 0 THEN Opt(default, PyNone) ELSE GroupText(m, g)])
MSpan(m, g, part) ==
  IF m.t # "match" THEN NoAttribute(m, part)
  ELSE LET i == GroupIndex(m, Opt(g, PyInt(0))) IN
       IF i < 0 THEN Err("IndexError", "no such group")
       ELSE LET b == IF i = 0 THEN m.b - 1 ELSE IF m.caps[i].s = 0 THEN -1 ELSE m.caps[i].s - 1
                e == IF i = 0 THEN m.e - 1 ELSE IF m.caps[i].s = 0 THEN -1 ELSE m.caps[i].e - 1
            IN CASE part = "start" -> PyInt(b) [] part = "end" -> PyInt(e) [] OTHER -> PyTuple(<<PyInt(b), PyInt(e)>>)

RECURSIVE AllMatches(_, _, _)
(* Every match of a pattern that can't match empty, left to right, without overlap. *)
AllMatches(p, s, i) ==
  LET m == SearchFrom(p, s, i) IN IF m.t # "match" THEN <<>> ELSE <<m>> \o AllMatches(p, s, m.e)

Expand(m, pieces) == Concat([i \in DOMAIN pieces |-> IF pieces[i].k = "lit" THEN pieces[i].lit
                                                      ELSE LET g == GroupText(m, pieces[i].g) IN IF g.t = "none" THEN "" ELSE g.v])
RECURSIVE SubFrom(_, _, _, _, _)
SubFrom(p, s, i, pieces, n) ==
  LET m == IF n = 0 THEN PyNone ELSE SearchFrom(p, s, i) IN
  IF m.t # "match" THEN SubSeq(s, i, Len(s))
  ELSE SubSeq(s, i, m.b - 1) \o Expand(m, pieces) \o SubFrom(p, s, m.e, pieces, n - 1)
(* A replacement str computed at run time, as template pieces; one with a backslash is a gap. *)
ReplOf(r) ==
  IF r.t # "str" THEN Gap("re.sub with a replacement that isn't a str")
  ELSE IF Find(r.v, "\\") > 0 THEN Gap("re.sub with a computed replacement holding a backslash")
  ELSE [t |-> "repl", pieces |-> <<[k |-> "lit", lit |-> r.v, g |-> 0]>>]
(* "".join of what pattern.sub(f, ...) collected, or the TypeError join raises at the first piece not a str. *)
SubJoin(items) ==
  IF IsExc(items) THEN items
  ELSE LET bad == {j \in 1..Len(items.v) : items.v[j].t # "str"} IN
       IF bad = {} THEN PyStr(Concat([j \in 1..Len(items.v) |-> items.v[j].v]))
       ELSE LET j == SetMin(bad) IN
            Err("TypeError", "sequence item " \o ToString(j - 1) \o ": expected str instance, "
                \o TypeName(items.v[j]) \o " found")
ReSub(p, pieces, x, count) ==
  IF IsExc(ReArgs(p, x)) THEN ReArgs(p, x)
  ELSE IF ~IsNum(count) THEN NotInteger(count)
  ELSE IF Num(count) < 0 THEN x
  ELSE PyStr(SubFrom(p, x.v, 1, pieces, IF Num(count) = 0 THEN -1 ELSE Num(count)))

ReFindall(p, x) ==
  IF IsExc(ReArgs(p, x)) THEN ReArgs(p, x)
  ELSE LET ms == AllMatches(p, x.v, 1)
           Item(m) == IF p.groups = 0 THEN GroupText(m, 0)
                      ELSE IF p.groups = 1 THEN (IF m.caps[1].s = 0 THEN PyStr("") ELSE GroupText(m, 1))
                      ELSE PyTuple([g \in 1..p.groups |-> IF m.caps[g].s = 0 THEN PyStr("") ELSE GroupText(m, g)])
       IN PyList([i \in DOMAIN ms |-> Item(ms[i])])
ReFinditer(p, x) == IF IsExc(ReArgs(p, x)) THEN ReArgs(p, x) ELSE PyTuple(AllMatches(p, x.v, 1))

RECURSIVE SplitFrom(_, _, _, _)
SplitFrom(p, s, i, n) ==
  LET m == IF n = 0 THEN PyNone ELSE SearchFrom(p, s, i) IN
  IF m.t # "match" THEN <<PyStr(SubSeq(s, i, Len(s)))>>
  ELSE <<PyStr(SubSeq(s, i, m.b - 1))>> \o [g \in 1..p.groups |-> GroupText(m, g)] \o SplitFrom(p, s, m.e, n - 1)
ReSplit(p, x, maxsplit) ==
  IF IsExc(ReArgs(p, x)) THEN ReArgs(p, x)
  ELSE IF ~IsNum(maxsplit) THEN NotInteger(maxsplit)
  ELSE PyList(SplitFrom(p, x.v, 1, IF Num(maxsplit) <= 0 THEN -1 ELSE Num(maxsplit)))

ReSpecial == {"(", ")", "[", "]", "{", "}", "?", "*", "+", "-", "|", "^", "$", "\\", ".", "&", "~", "#", " ", "\t", "\n", "\r", "\f", CharOf(11)}
ReEscapeTab == [c \in Chars |-> IF c \in ReSpecial THEN "\\" \o c ELSE c]
ReEscape(x) == IF x.t # "str" THEN Gap("re.escape of " \o TypeName(x)) ELSE PyStr(MapStr(x.v, ReEscapeTab))

----------------------------------------------------------------------------
(* A pattern the code builds at run time, compiled here to the nodes the  *)
(* matcher runs, as regex.py compiles a fixed one with CPython's parser:  *)
(* literals, escapes, classes, . ^ $, groups, (?:...), |, and greedy or   *)
(* lazy repeats, under the flags a i m s. Any other construct, and a      *)
(* pattern CPython would reject, is a gap.                                *)

RcWord(fl) == {c \in Chars : IsAlphaC(c) \/ IsDigitC(c) \/ c = "_"}
RcSpace(fl) == IF "a" \in fl THEN CSpace ELSE Whitespace
RcCase(cs, fl) == IF "i" \in fl THEN cs \cup {LowerTab[c] : c \in cs} \cup {UpperTab[c] : c \in cs} ELSE cs
RcAt(s, p) == IF p <= Len(s) THEN Ch(s, p) ELSE ""
RcOk(nodes, pos, g, nul) == [nodes |-> nodes, pos |-> pos, g |-> g, nul |-> nul, gap |-> ""]
RcGap(why) == [nodes |-> <<>>, pos |-> 0, g |-> 0, nul |-> FALSE, gap |-> why]
RcChar(cs) == [op |-> "c", cs |-> cs]
(* The class a letter escape names (\d \s \w and their complements), or {} for any other. *)
RcClassEscape(c, fl) ==
  CASE c = "d" -> Digits [] c = "D" -> Chars \ Digits [] c = "s" -> RcSpace(fl) [] c = "S" -> Chars \ RcSpace(fl)
    [] c = "w" -> RcWord(fl) [] c = "W" -> Chars \ RcWord(fl) [] OTHER -> {}
(* The character a control escape names (\n \t \r \f \v \a), or "". *)
RcControl(c) ==
  CASE c = "n" -> "\n" [] c = "t" -> "\t" [] c = "r" -> "\r" [] c = "f" -> "\f" [] c = "v" -> CharOf(11) [] c = "a" -> CharOf(7) [] OTHER -> ""
IsAlnumC(c) == IsAlphaC(c) \/ IsDigitC(c)

RECURSIVE RcNumber(_, _, _)
(* The decimal digits of s from p on: their value (-1 for none) and the position after them. *)
RcNumber(s, p, acc) ==
  IF RcAt(s, p) # "" /\ IsDigitC(RcAt(s, p)) THEN RcNumber(s, p + 1, (IF acc < 0 THEN 0 ELSE acc) * 10 + OrdTab[RcAt(s, p)] - 48)
  ELSE [n |-> acc, pos |-> p]

(* A repeat at p: *, +, ?, {m}, {m,}, {,n} or {m,n}, then ? for lazy; has is FALSE when there is none. *)
RcRepeat(s, p) ==
  LET c == RcAt(s, p)
      lazy(q) == RcAt(s, q) = "?"
      done(lo, hi, q) == [has |-> TRUE, min |-> lo, max |-> hi, greedy |-> ~lazy(q), pos |-> IF lazy(q) THEN q + 1 ELSE q]
  IN CASE c = "*" -> done(0, -1, p + 1)
       [] c = "+" -> done(1, -1, p + 1)
       [] c = "?" -> done(0, 1, p + 1)
       [] c = "{" ->
            LET lo == RcNumber(s, p + 1, -1) IN
            IF RcAt(s, lo.pos) = "}" /\ lo.n >= 0 THEN done(lo.n, lo.n, lo.pos + 1)
            ELSE IF RcAt(s, lo.pos) # "," THEN [has |-> FALSE, pos |-> p]
            ELSE LET hi == RcNumber(s, lo.pos + 1, -1) IN
                 IF RcAt(s, hi.pos) # "}" THEN [has |-> FALSE, pos |-> p]
                 ELSE done(IF lo.n < 0 THEN 0 ELSE lo.n, hi.n, hi.pos + 1)
       [] OTHER -> [has |-> FALSE, pos |-> p]

RECURSIVE RcClassItems(_, _, _, _, _)
(* The items of a [...] class from p up to its ], first is TRUE at the first item (where ] is literal). *)
RcClassItems(s, p, fl, cs, first) ==
  LET c == RcAt(s, p) IN
  IF c = "" THEN [cs |-> {}, pos |-> 0, gap |-> "a class with no closing ]"]
  ELSE IF c = "]" /\ ~first THEN [cs |-> cs, pos |-> p + 1, gap |-> ""]
  ELSE LET one ==
             IF c # "\\" THEN [cs |-> {c}, ch |-> c, pos |-> p + 1, gap |-> ""]
             ELSE LET e == RcAt(s, p + 1) IN
                  IF RcClassEscape(e, fl) # {} THEN [cs |-> RcClassEscape(e, fl), ch |-> "", pos |-> p + 2, gap |-> ""]
                  ELSE IF RcControl(e) # "" THEN [cs |-> {RcControl(e)}, ch |-> RcControl(e), pos |-> p + 2, gap |-> ""]
                  ELSE IF e = "" \/ IsAlnumC(e) THEN [cs |-> {}, ch |-> "", pos |-> 0, gap |-> "the escape \\" \o e \o " in a class"]
                  ELSE [cs |-> {e}, ch |-> e, pos |-> p + 2, gap |-> ""]
       IN IF one.gap # "" THEN [cs |-> {}, pos |-> 0, gap |-> one.gap]
          ELSE IF RcAt(s, one.pos) = "-" /\ RcAt(s, one.pos + 1) \notin {"]", ""}
            THEN LET hi == RcAt(s, one.pos + 1) IN
                 IF one.ch = "" \/ hi = "\\" THEN [cs |-> {}, pos |-> 0, gap |-> "a class range with an escape"]
                 ELSE IF OrdTab[hi] < OrdTab[one.ch] THEN [cs |-> {}, pos |-> 0, gap |-> "a bad class range"]
                 ELSE RcClassItems(s, one.pos + 2, fl, cs \cup {CharOf(n) : n \in OrdTab[one.ch]..OrdTab[hi]}, FALSE)
          ELSE RcClassItems(s, one.pos, fl, cs \cup one.cs, FALSE)

(* One atom at p: a group, a class, ., ^, $, an escape or a literal character. *)
RECURSIVE RcAlts(_, _, _, _, _, _), RcSeq(_, _, _, _, _, _), RcAtom(_, _, _, _)
RcAtom(s, p, g, fl) ==
  LET c == RcAt(s, p) IN
  CASE c = "(" /\ RcAt(s, p + 1) = "?" ->
         IF RcAt(s, p + 2) # ":" THEN RcGap("the group (?" \o RcAt(s, p + 2))
         ELSE LET inner == RcAlts(s, p + 3, g, fl, <<>>, FALSE) IN
              IF inner.gap # "" THEN inner
              ELSE IF RcAt(s, inner.pos) # ")" THEN RcGap("a group with no closing )")
              ELSE RcOk(inner.nodes, inner.pos + 1, inner.g, inner.nul)
    [] c = "(" ->
         LET inner == RcAlts(s, p + 1, g + 1, fl, <<>>, FALSE) IN
         IF inner.gap # "" THEN inner
         ELSE IF RcAt(s, inner.pos) # ")" THEN RcGap("a group with no closing )")
         ELSE RcOk(<<[op |-> "open", g |-> g + 1]>> \o inner.nodes \o <<[op |-> "close", g |-> g + 1]>>, inner.pos + 1, inner.g, inner.nul)
    [] c = "[" ->
         LET negated == RcAt(s, p + 1) = "^"
             items == RcClassItems(s, IF negated THEN p + 2 ELSE p + 1, fl, {}, TRUE)
         IN IF items.gap # "" THEN RcGap(items.gap)
            ELSE RcOk(<<RcChar(IF negated THEN Chars \ RcCase(items.cs, fl) ELSE RcCase(items.cs, fl))>>, items.pos, g, FALSE)
    [] c = "." -> RcOk(<<RcChar(IF "s" \in fl THEN Chars ELSE Chars \ {"\n"})>>, p + 1, g, FALSE)
    [] c = "^" -> RcOk(<<[op |-> "at", kind |-> IF "m" \in fl THEN "bol" ELSE "bos"]>>, p + 1, g, TRUE)
    [] c = "$" -> RcOk(<<[op |-> "at", kind |-> IF "m" \in fl THEN "eol" ELSE "eosnl"]>>, p + 1, g, TRUE)
    [] c = "\\" ->
         LET e == RcAt(s, p + 1) IN
         CASE e = "A" -> RcOk(<<[op |-> "at", kind |-> "bos"]>>, p + 2, g, TRUE)
           [] e = "Z" -> RcOk(<<[op |-> "at", kind |-> "eos"]>>, p + 2, g, TRUE)
           [] e = "b" -> RcOk(<<[op |-> "at", kind |-> "b"]>>, p + 2, g, TRUE)
           [] e = "B" -> RcOk(<<[op |-> "at", kind |-> "B"]>>, p + 2, g, TRUE)
           [] RcClassEscape(e, fl) # {} -> RcOk(<<RcChar(RcClassEscape(e, fl))>>, p + 2, g, FALSE)
           [] RcControl(e) # "" -> RcOk(<<RcChar({RcControl(e)})>>, p + 2, g, FALSE)
           [] e = "" \/ IsAlnumC(e) -> RcGap("the escape \\" \o e)
           [] OTHER -> RcOk(<<RcChar(RcCase({e}, fl))>>, p + 2, g, FALSE)
    [] c \in {"*", "+", "?"} \/ RcRepeat(s, p).has -> RcGap("a repeat with nothing to repeat")
    [] OTHER -> RcOk(<<RcChar(RcCase({c}, fl))>>, p + 1, g, FALSE)

(* Atoms, each with its repeat, up to a | or ) or the end. *)
RcSeq(s, p, g, fl, acc, nul) ==
  IF RcAt(s, p) \in {"", "|", ")"} THEN RcOk(acc, p, g, nul)
  ELSE LET a == RcAtom(s, p, g, fl) IN
       IF a.gap # "" THEN a
       ELSE LET q == RcRepeat(s, a.pos) IN
            IF ~q.has THEN RcSeq(s, a.pos, a.g, fl, acc \o a.nodes, nul /\ a.nul)
            ELSE IF a.nul THEN RcGap("a repeat whose body can match the empty string")
            ELSE IF q.max >= 0 /\ q.max < q.min THEN RcGap("a repeat whose bounds are out of order")
            ELSE IF RcAt(s, q.pos) \in {"*", "+", "?"} \/ RcRepeat(s, q.pos).has THEN RcGap("a repeat of a repeat")
            ELSE RcSeq(s, q.pos, a.g, fl,
                       acc \o <<[op |-> "rep", min |-> q.min, max |-> q.max, greedy |-> q.greedy, body |-> a.nodes, k |-> 0]>>,
                       nul /\ q.min = 0)

(* Alternatives separated by |: one alternative is its nodes, several an alt node. *)
RcAlts(s, p, g, fl, alts, nul) ==
  LET one == RcSeq(s, p, g, fl, <<>>, TRUE) IN
  IF one.gap # "" THEN one
  ELSE IF RcAt(s, one.pos) = "|" THEN RcAlts(s, one.pos + 1, one.g, fl, Append(alts, one.nodes), nul \/ one.nul)
  ELSE IF alts = <<>> THEN one
  ELSE RcOk(<<[op |-> "alt", alts |-> Append(alts, one.nodes)]>>, one.pos, one.g, nul \/ one.nul)

RECURSIVE RcFlags(_, _, _)
(* The global flags (?aimsu) at the start of a pattern, and where the pattern proper begins. *)
RcFlags(s, p, fl) ==
  IF RcAt(s, p) = "(" /\ RcAt(s, p + 1) = "?" /\ RcAt(s, p + 2) \in {"a", "i", "m", "s", "u", "x", "L"}
    THEN LET close == SetMin({q \in (p + 2)..(Len(s) + 1) : RcAt(s, q) \notin {"a", "i", "m", "s", "u", "x", "L"}}) IN
         IF RcAt(s, close) # ")" THEN [fl |-> fl, pos |-> 0, gap |-> "inline flags inside a group"]
         ELSE LET letters == {RcAt(s, q) : q \in (p + 2)..(close - 1)} IN
              IF letters \cap {"x", "L"} # {} THEN [fl |-> fl, pos |-> 0, gap |-> "the flag (?x) or (?L)"]
              ELSE RcFlags(s, close + 1, fl \cup letters)
  ELSE [fl |-> fl, pos |-> p, gap |-> ""]

(* re.<method>(text, ...) with flags fixed in the code (a set of letters), text built at run time. *)
RePatternOf(x, flags, method) ==
  IF x.t # "str" THEN Gap("re." \o method \o " with a pattern built at run time that isn't a str")
  ELSE LET f == RcFlags(x.v, 1, flags)
           r == IF f.gap # "" THEN RcGap(f.gap) ELSE RcAlts(x.v, f.pos, 0, f.fl, <<>>, FALSE)
       IN IF r.gap # "" THEN Gap("a pattern built at run time with " \o r.gap)
          ELSE IF r.pos # Len(x.v) + 1 THEN Gap("a pattern built at run time with an unbalanced )")
          ELSE IF r.nul /\ method \in {"sub", "findall", "finditer", "split"}
            THEN Gap("re." \o method \o " with a pattern that can match nothing")
          ELSE [t |-> "pattern", nodes |-> r.nodes, groups |-> r.g, word |-> RcWord(f.fl), names |-> <<>>]

----------------------------------------------------------------------------
(* json.dumps, for the values a model holds: every str is ASCII, so      *)
(* ensure_ascii escapes only the quote, the backslash and the controls.  *)

RECURSIVE JsonEscape(_)
JsonEscape(s) ==
  IF s = "" THEN ""
  ELSE LET c == Ch(s, 1) IN
       (CASE c = "\"" -> "\\\"" [] c = "\\" -> "\\\\" [] c = "\t" -> "\\t" [] c = "\n" -> "\\n"
          [] c = "\f" -> "\\f" [] c = "\r" -> "\\r" [] OrdTab[c] = 8 -> "\\b"
          [] IsControl(c) \/ OrdTab[c] > 127 -> "\\u" \o Hex4(OrdTab[c]) [] OTHER -> c) \o JsonEscape(Rest(s))

JsonKey(k) ==
  CASE k.t = "str" -> [e |-> PyNone, s |-> "\"" \o JsonEscape(k.v) \o "\""]
    [] k.t = "int" -> [e |-> PyNone, s |-> "\"" \o ToString(k.v) \o "\""]
    [] k.t = "bool" -> [e |-> PyNone, s |-> IF k.v THEN "\"true\"" ELSE "\"false\""]
    [] k.t = "none" -> [e |-> PyNone, s |-> "\"null\""]
    [] OTHER -> [e |-> Err("TypeError", "keys must be str, int, float, bool or None, not " \o TypeName(k)), s |-> ""]

RECURSIVE Json(_, _, _), JsonItems(_, _, _, _), JsonPairs(_, _, _, _, _)
(* x as JSON: [e |-> the exception or PyNone, s |-> the text]; sep is [item, key, sort]. *)
Json(x, sep, depth) ==
  CASE x.t = "none" -> [e |-> PyNone, s |-> "null"]
    [] x.t = "bool" -> [e |-> PyNone, s |-> IF x.v THEN "true" ELSE "false"]
    [] x.t = "int" -> [e |-> PyNone, s |-> ToString(x.v)]
    [] x.t = "float" -> IF FloatShowable(x) THEN [e |-> PyNone, s |-> FloatText(x)] ELSE [e |-> Gap("json.dumps of a float tla-py can't print exactly"), s |-> ""]
    [] x.t = "str" -> [e |-> PyNone, s |-> "\"" \o JsonEscape(x.v) \o "\""]
    [] x.t \in {"list", "tuple"} ->
         LET r == JsonItems(x.v, 1, sep, depth) IN IF IsExc(r.e) THEN r ELSE [e |-> PyNone, s |-> "[" \o r.s \o "]"]
    [] x.t = "dict" ->
         LET order == IF sep.sort THEN SortIdx(1, <<>>, x.k, FALSE) ELSE [e |-> PyNone, s |-> [i \in 1..Len(x.k) |-> i]] IN
         IF IsExc(order.e) THEN [e |-> order.e, s |-> ""]
         ELSE LET r == JsonPairs(x, order.s, 1, sep, depth) IN IF IsExc(r.e) THEN r ELSE [e |-> PyNone, s |-> "{" \o r.s \o "}"]
    [] OTHER -> [e |-> Err("TypeError", "Object of type " \o TypeName(x) \o " is not JSON serializable"), s |-> ""]
JsonItems(items, i, sep, depth) ==
  IF i > Len(items) THEN [e |-> PyNone, s |-> ""]
  ELSE LET head == Json(items[i], sep, depth + 1) IN
       IF IsExc(head.e) THEN head
       ELSE LET rest == JsonItems(items, i + 1, sep, depth) IN
            IF IsExc(rest.e) THEN rest ELSE [e |-> PyNone, s |-> head.s \o (IF i < Len(items) THEN sep.item ELSE "") \o rest.s]
JsonPairs(d, order, i, sep, depth) ==
  IF i > Len(order) THEN [e |-> PyNone, s |-> ""]
  ELSE LET key == JsonKey(d.k[order[i]]) IN
       IF IsExc(key.e) THEN key
       ELSE LET value == Json(d.v[order[i]], sep, depth + 1) IN
            IF IsExc(value.e) THEN value
            ELSE LET rest == JsonPairs(d, order, i + 1, sep, depth) IN
                 IF IsExc(rest.e) THEN rest
                 ELSE [e |-> PyNone, s |-> key.s \o sep.key \o value.s \o (IF i < Len(order) THEN sep.item ELSE "") \o rest.s]

JsonDumps(x, sortKeys, separators) ==
  LET seps == IF separators.t = "none" THEN <<PyStr(", "), PyStr(": ")>> ELSE separators.v IN
  IF separators.t \notin {"none", "tuple", "list"} \/ Len(seps) # 2 \/ seps[1].t # "str" \/ seps[2].t # "str"
    THEN Gap("json.dumps with these separators")
  ELSE LET r == Json(x, [item |-> seps[1].v, key |-> seps[2].v, sort |-> Truthy(sortKeys)], 0) IN
       IF IsExc(r.e) THEN r.e ELSE PyStr(r.s)

=============================================================================
