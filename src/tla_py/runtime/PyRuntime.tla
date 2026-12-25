---------------------------- MODULE PyRuntime ----------------------------
(* Python values and operations in TLA+. Every Python value is a record    *)
(* tagged with its type in field t, so TLC never compares values of        *)
(* different kinds. An operation returns a value or an exception record;  *)
(* generated code checks IsExc after each one, in Python's eval order.    *)
EXTENDS Integers, Sequences, FiniteSets, TLC, PyChars

PyInt(n) == [t |-> "int", v |-> n]
PyBool(b) == [t |-> "bool", v |-> b]
PyStr(s) == [t |-> "str", v |-> s]
(* bytes: a string whose characters are the bytes, so every byte is ASCII, as every str character is. *)
PyBytes(s) == [t |-> "bytes", v |-> s]
PyNone == [t |-> "none"]
PyList(s) == [t |-> "list", v |-> s]
PyTuple(s) == [t |-> "tuple", v |-> s]
PyDict(ks, vs) == [t |-> "dict", k |-> ks, v |-> vs]
PySet(s) == [t |-> "set", v |-> s]
PyFrozenSet(s) == [t |-> "frozenset", v |-> s]
(* A namedtuple: a tuple that knows its class (n its name, cls where it lives) and its field names. *)
PyNamedTuple(n, cls, f, s) == [t |-> "tuple", v |-> s, n |-> n, cls |-> cls, f |-> f]
(* A dict subclass's dict: a dict that knows its class, so d[k] can run its __missing__. *)
TagDict(d, n, cls) == IF d.t # "dict" THEN d ELSE [t |-> "dict", k |-> d.k, v |-> d.v, n |-> n, cls |-> cls]
(* The plain tuple or dict a namedtuple or a dict subclass's dict holds: what slicing, + and copy() make. *)
(* x without the subclass it is of: a namedtuple, a dict subclass, or a str or int Enum member. *)
Plain(x) == IF x.t \in {"int", "str"} THEN [t |-> x.t, v |-> x.v] ELSE IF x.t = "tuple" THEN PyTuple(x.v) ELSE IF x.t = "dict" THEN PyDict(x.k, x.v) ELSE x
Unbound == [t |-> "unbound"]
PyNotImplemented == [t |-> "notimpl"]
(* A class as a value, by its name: a built-in type's own, "ref:" or "enum:" and tla-py's name for a model's. *)
PyType(n) == [t |-> "type", n |-> n]
(* A generator, run to its end when called: what it yielded, and the exception it raised after, or PyNone. *)
PyGen(items, exc) == [t |-> "gen", v |-> items, exc |-> exc]
MethodResult(c, r) == [t |-> "mres", c |-> c, r |-> r]

Exc(cls, msg, user) == [t |-> "exc", cls |-> cls, msg |-> msg, user |-> user]
Err(cls, msg) == Exc(cls, msg, FALSE)
(* Up to Python 3.13 each kind of division had words of its own for this.  *)
DivisionByZero(before) == Err("ZeroDivisionError", IF PythonMinor < 14 THEN before ELSE "division by zero")
(* A construct tla-py can't model. It is never caught by except.           *)
Gap(msg) == Exc("TlaPyGap", msg, FALSE)
IsExc(x) == x.t = "exc"
(* Leave env e by raising x.                                               *)
Raise(e, x) == [e EXCEPT !.ctl = "raise", !.exc = x]
(* How translated code calls a translated function. Before checking, TLC walks the body of every        *)
(* operator a definition applies, at every application and without remembering it, so direct calls      *)
(* cost it time exponential in the depth of the call graph; an operator argument is a leaf to that walk. *)
(* Exact here: a function's body reads only its env, never the state variable.                         *)
Call(F(_), e) == F(e)
(* Read a local that may not be bound yet.                                  *)
Read(x) == IF x.t = "unbound" THEN Err("UnboundLocalError", "local variable referenced before assignment") ELSE x

SeqKinds == {"list", "tuple", "range", "dict_keys", "dict_values", "dict_items"}
(* A str or int that is a member of an Enum: en holds the member's class, name, value, str() and repr(). *)
IsMember(x) == x.t \in {"int", "str"} /\ "en" \in DOMAIN x
TypeName(x) ==
  CASE x.t = "none" -> "NoneType" [] x.t \in {"datetime", "timedelta"} -> "datetime." \o x.t
    [] x.t = "tz" -> "datetime.timezone" [] x.t = "notimpl" -> "NotImplementedType" [] x.t = "type" -> "type" [] x.t = "gen" -> "generator" [] x.t = "ref" -> x.cn [] x.t = "enum" -> x.cls [] IsMember(x) -> x.en.cls [] x.t \in {"tuple", "dict"} /\ "n" \in DOMAIN x -> x.n [] OTHER -> x.t
(* An object lives in the heap; a value refers to it by id. cls, eq and hash are its class's, fixed. *)
IsRef(x) == x.t = "ref"
IsNum(x) == x.t = "int" \/ x.t = "bool"
Num(x) == IF x.t = "bool" THEN (IF x.v THEN 1 ELSE 0) ELSE x.v
FloorDiv(x, y) == IF y > 0 THEN x \div y ELSE (-x) \div (-y)

(* Floats. A float is the dyadic rational n / 2^k, normalized (n odd or k = 0). Every value TLC's    *)
(* integers can spell this way is an IEEE double exactly, and so is every sum, difference and       *)
(* product of two of them (TLC stops on overflow), so arithmetic on them is exact. A quotient that   *)
(* isn't dyadic would round, and -0.0 would print differently: both are gaps, never guesses.        *)
IsReal(x) == IsNum(x) \/ x.t = "float"
RECURSIVE P2(_)
P2(k) == IF k = 0 THEN 1 ELSE 2 * P2(k - 1)
RECURSIVE Norm(_, _)
Norm(n, k) == IF k > 0 /\ n % 2 = 0 THEN Norm(n \div 2, k - 1) ELSE [t |-> "float", n |-> n, k |-> k]
Rat(x) == IF x.t = "float" THEN [n |-> x.n, k |-> x.k] ELSE [n |-> Num(x), k |-> 0]
(* a and b as numerators over the larger of their denominators. *)
Common(a, b) ==
  LET ra == Rat(a) rb == Rat(b) k == IF ra.k > rb.k THEN ra.k ELSE rb.k IN
  [a |-> ra.n * P2(k - ra.k), b |-> rb.n * P2(k - rb.k), k |-> k]
RealCmp(a, b) == LET c == Common(a, b) IN IF c.a < c.b THEN -1 ELSE IF c.a = c.b THEN 0 ELSE 1
NegZero == Gap("-0.0, which prints differently from 0.0")
(* n / d rounded: to the nearest int, halves to even. *)
RoundHalfEven(n, d) ==
  LET q == FloorDiv(n, d) r == n - q * d IN
  IF 2 * r > d THEN q + 1 ELSE IF 2 * r < d THEN q ELSE q + (q % 2)

----------------------------------------------------------------------------
(* Strings. Every str a model holds is ASCII: PyChars' Alphabet holds    *)
(* each character in code point order, literals must be, and no          *)
(* operation makes another character, so these tables are exact.         *)

Ch(s, i) == SubSeq(s, i, i)
Rest(s) == SubSeq(s, 2, Len(s))
(* ord(c) for each character a str may hold. *)
OrdTab == [c \in {Ch(Alphabet, i) : i \in 1..Len(Alphabet)} \cup DOMAIN Wide |->
             IF c \in DOMAIN Wide THEN Wide[c] ELSE CHOOSE n \in 0..(Len(Alphabet) - 1) : Ch(Alphabet, n + 1) = c]
(* chr(n) for an n that is some character's ord. *)
CharOf(n) == IF n < 128 THEN Ch(Alphabet, n + 1) ELSE CHOOSE c \in DOMAIN Wide : Wide[c] = n
HexDigits == "0123456789abcdef"
(* n in 0..255 as two lowercase hex digits; n in 0..65535 as four. *)
Hex2(n) == Ch(HexDigits, (n \div 16) + 1) \o Ch(HexDigits, (n % 16) + 1)
Hex4(n) == Hex2(n \div 256) \o Hex2(n % 256)

RECURSIVE StrLt(_, _)
StrLt(a, b) ==
  IF a = "" THEN b # "" ELSE IF b = "" THEN FALSE
  ELSE IF Ch(a, 1) = Ch(b, 1) THEN StrLt(Rest(a), Rest(b)) ELSE OrdTab[Ch(a, 1)] < OrdTab[Ch(b, 1)]

(* Is sub at 1-based position i of s? *)
At(s, sub, i) == i >= 1 /\ i + Len(sub) - 1 <= Len(s) /\ SubSeq(s, i, i + Len(sub) - 1) = sub
(* The 0-based positions where sub starts inside s[start:end], Python's indices already adjusted. *)
Hits(s, sub, start, end) == {i \in start..(end - Len(sub)) : At(s, sub, i + 1)}
SetMin(S) == CHOOSE i \in S : \A j \in S : i <= j
SetMax(S) == CHOOSE i \in S : \A j \in S : i >= j
(* str.find over the whole of s: a 1-based position, or 0. *)
Find(s, sub) == LET h == Hits(s, sub, 0, Len(s)) IN IF h = {} THEN 0 ELSE SetMin(h) + 1
RFind(s, sub) == LET h == Hits(s, sub, 0, Len(s)) IN IF h = {} THEN 0 ELSE SetMax(h) + 1

(* repr's escaping of a control character: \t, \n and \r by name, the rest by hex code. *)
ReprEscape(c) == CASE c = "\t" -> "\\t" [] c = "\n" -> "\\n" [] c = "\r" -> "\\r" [] OTHER -> "\\x" \o Hex2(OrdTab[c])
IsControl(c) == OrdTab[c] < 32 \/ OrdTab[c] = 127
RECURSIVE EscapeStr(_, _)
(* repr's escaping of a string quoted with q. *)
EscapeStr(s, q) ==
  IF s = "" THEN ""
  ELSE LET c == Ch(s, 1) IN
       (CASE c = "\\" -> "\\\\" [] c = q -> "\\" \o q [] IsControl(c) -> ReprEscape(c) [] OTHER -> c) \o EscapeStr(Rest(s), q)
StrRepr(s) ==
  IF Find(s, "'") > 0 /\ Find(s, "\"") = 0 THEN "\"" \o EscapeStr(s, "\"") \o "\"" ELSE "'" \o EscapeStr(s, "'") \o "'"

RECURSIVE P5(_), Zeros(_)
P5(k) == IF k = 0 THEN 1 ELSE 5 * P5(k - 1)
Zeros(n) == IF n <= 0 THEN "" ELSE "0" \o Zeros(n - 1)
(* Is repr(x) the exact decimal of x? When x has at most 13 binary places and its digits fit TLC's ints. *)
FloatShowable(x) == x.k = 0 \/ (x.k <= 13 /\ (IF x.n < 0 THEN -x.n ELSE x.n) <= 2147483647 \div P5(x.k))
(* repr of a float FloatShowable allows: every digit of n / 2^k = n * 5^k / 10^k. *)
FloatText(x) ==
  IF x.k = 0 THEN ToString(x.n) \o ".0"
  ELSE LET m == IF x.n < 0 THEN -x.n ELSE x.n
           digits == ToString(m * P5(x.k))
           padded == Zeros(x.k + 1 - Len(digits)) \o digits
       IN (IF x.n < 0 THEN "-" ELSE "") \o SubSeq(padded, 1, Len(padded) - x.k) \o "." \o SubSeq(padded, Len(padded) - x.k + 1, Len(padded))

RECURSIVE Join(_)
Join(s) == IF s = <<>> THEN "" ELSE IF Len(s) = 1 THEN Head(s) ELSE Head(s) \o ", " \o Join(Tail(s))

----------------------------------------------------------------------------
(* datetime.timedelta: days, seconds in 0..86399, microseconds in         *)
(* 0..999999, normalized as CPython does. datetime.datetime: an ordinal   *)
(* day (0001-01-01 is 1), seconds and microseconds of the day, and a      *)
(* zone: "utc" for timezone.utc, "none" for a naive datetime.             *)

MaxDays == 999999999
TimeKinds == {"timedelta", "datetime"}
(* A timedelta from any days, seconds and microseconds, carried into range. *)
Delta(d, s, us) ==
  LET s1 == s + FloorDiv(us, 1000000)
      d1 == d + FloorDiv(s1, 86400)
  IN IF d1 > MaxDays \/ d1 < -MaxDays THEN Err("OverflowError", "days=" \o ToString(d1) \o "; must have magnitude <= " \o ToString(MaxDays))
     ELSE [t |-> "timedelta", d |-> d1, s |-> s1 % 86400, us |-> us % 1000000]

DaysBeforeYear(y) == LET y1 == y - 1 IN y1 * 365 + y1 \div 4 - y1 \div 100 + y1 \div 400
IsLeap(y) == y % 4 = 0 /\ (y % 100 # 0 \/ y % 400 = 0)
MonthDays(y, m) == IF m = 2 THEN (IF IsLeap(y) THEN 29 ELSE 28) ELSE IF m \in {4, 6, 9, 11} THEN 30 ELSE 31
DaysBeforeMonth(y, m) == LET before == <<0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334>> IN before[m] + (IF m > 2 /\ IsLeap(y) THEN 1 ELSE 0)
Ordinal(y, m, d) == DaysBeforeYear(y) + DaysBeforeMonth(y, m) + d
MaxOrdinal == 3652059
(* CPython's _ord2ymd: the year, month and day of an ordinal. *)
YMD(o) ==
  LET n0 == o - 1
      n400 == n0 \div 146097  r400 == n0 % 146097
      n100 == r400 \div 36524  r100 == r400 % 36524
      n4 == r100 \div 1461     r4 == r100 % 1461
      n1 == r4 \div 365        n == r4 % 365
      year == n400 * 400 + 1 + n100 * 100 + n4 * 4 + n1
  IN IF n1 = 4 \/ n100 = 4 THEN [y |-> year - 1, m |-> 12, d |-> 31]
     ELSE LET leap == n1 = 3 /\ (n4 # 24 \/ n100 = 3)
              guess == (n + 50) \div 32
              before(m) == <<0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334>>[m] + (IF m > 2 /\ leap THEN 1 ELSE 0)
              month == IF before(guess) > n THEN guess - 1 ELSE guess
          IN [y |-> year, m |-> month, d |-> n - before(month) + 1]

DateTime(o, s, us, tz) ==
  IF o < 1 \/ o > MaxOrdinal THEN Err("OverflowError", "date value out of range") ELSE [t |-> "datetime", o |-> o, s |-> s, us |-> us, tz |-> tz]
(* dt shifted by a signed timedelta. *)
DtShift(dt, td, sign) ==
  LET us == dt.us + sign * td.us
      s == dt.s + sign * td.s + FloorDiv(us, 1000000)
  IN DateTime(dt.o + sign * td.d + FloorDiv(s, 86400), s % 86400, us % 1000000, dt.tz)

TimeAdd(a, b) ==
  CASE a.t = "timedelta" /\ b.t = "timedelta" -> Delta(a.d + b.d, a.s + b.s, a.us + b.us)
    [] a.t = "datetime" /\ b.t = "timedelta" -> DtShift(a, b, 1)
    [] a.t = "timedelta" /\ b.t = "datetime" -> DtShift(b, a, 1)
    [] OTHER -> Err("TypeError", "unsupported operand type(s) for +: '" \o TypeName(a) \o "' and '" \o TypeName(b) \o "'")
TimeSub(a, b) ==
  CASE a.t = "timedelta" /\ b.t = "timedelta" -> Delta(a.d - b.d, a.s - b.s, a.us - b.us)
    [] a.t = "datetime" /\ b.t = "timedelta" -> DtShift(a, b, -1)
    [] a.t = "datetime" /\ b.t = "datetime" ->
         IF a.tz # b.tz THEN Err("TypeError", "can't subtract offset-naive and offset-aware datetimes")
         ELSE Delta(a.o - b.o, a.s - b.s, a.us - b.us)
    [] OTHER -> Err("TypeError", "unsupported operand type(s) for -: '" \o TypeName(a) \o "' and '" \o TypeName(b) \o "'")
TimeMul(td, n) == Delta(td.d * n, td.s * n, td.us * n)
(* Order of two timedeltas or two datetimes: -1, 0 or 1. *)
TimeCmp(a, b) ==
  LET x == IF a.t = "timedelta" THEN <<a.d, a.s, a.us>> ELSE <<a.o, a.s, a.us>>
      y == IF b.t = "timedelta" THEN <<b.d, b.s, b.us>> ELSE <<b.o, b.s, b.us>>
  IN IF x = y THEN 0
     ELSE IF x[1] < y[1] \/ (x[1] = y[1] /\ (x[2] < y[2] \/ (x[2] = y[2] /\ x[3] < y[3]))) THEN -1 ELSE 1

Pad0Str(t, w) == IF Len(t) >= w THEN t ELSE SubSeq("000000000", 1, w - Len(t)) \o t

DeltaText(td) ==
  LET hh == td.s \div 3600 mm == (td.s % 3600) \div 60 ss == td.s % 60
      clock == ToString(hh) \o ":" \o Pad0Str(ToString(mm), 2) \o ":" \o Pad0Str(ToString(ss), 2)
               \o (IF td.us # 0 THEN "." \o Pad0Str(ToString(td.us), 6) ELSE "")
  IN IF td.d = 0 THEN clock
     ELSE ToString(td.d) \o " day" \o (IF td.d = 1 \/ td.d = -1 THEN "" ELSE "s") \o ", " \o clock
DeltaRepr(td) ==
  LET parts == <<IF td.d # 0 THEN "days=" \o ToString(td.d) ELSE "", IF td.s # 0 THEN "seconds=" \o ToString(td.s) ELSE "",
                 IF td.us # 0 THEN "microseconds=" \o ToString(td.us) ELSE "">>
      shown == SelectSeq(parts, LAMBDA p : p # "")
  IN "datetime.timedelta(" \o (IF shown = <<>> THEN "0" ELSE Join(shown)) \o ")"

IsoText(dt, sep) ==
  LET ymd == YMD(dt.o) IN
  Pad0Str(ToString(ymd.y), 4) \o "-" \o Pad0Str(ToString(ymd.m), 2) \o "-" \o Pad0Str(ToString(ymd.d), 2) \o sep
  \o Pad0Str(ToString(dt.s \div 3600), 2) \o ":" \o Pad0Str(ToString((dt.s % 3600) \div 60), 2) \o ":" \o Pad0Str(ToString(dt.s % 60), 2)
  \o (IF dt.us # 0 THEN "." \o Pad0Str(ToString(dt.us), 6) ELSE "") \o (IF dt.tz = "utc" THEN "+00:00" ELSE "")
DateTimeRepr(dt) ==
  LET ymd == YMD(dt.o)
      fields == <<ymd.y, ymd.m, ymd.d, dt.s \div 3600, (dt.s % 3600) \div 60>>
                \o (IF dt.s % 60 # 0 \/ dt.us # 0 THEN <<dt.s % 60>> ELSE <<>>) \o (IF dt.us # 0 THEN <<dt.us>> ELSE <<>>)
  IN "datetime.datetime(" \o Join([i \in DOMAIN fields |-> ToString(fields[i])])
     \o (IF dt.tz = "utc" THEN ", tzinfo=datetime.timezone.utc" ELSE "") \o ")"


RECURSIVE Repr(_)
Repr(x) ==
  CASE IsMember(x) -> x.en.r
    [] x.t = "int" -> ToString(x.v)
    [] x.t = "bool" -> IF x.v THEN "True" ELSE "False"
    [] x.t = "none" -> "None"
    [] x.t = "notimpl" -> "NotImplemented"
    [] x.t = "type" -> "<class '" \o x.n \o "'>"
    [] x.t = "str" -> StrRepr(x.v)
    [] x.t = "bytes" -> "b" \o StrRepr(x.v)
    [] x.t = "float" -> FloatText(x)
    [] x.t = "timedelta" -> DeltaRepr(x)
    [] x.t = "datetime" -> DateTimeRepr(x)
    [] x.t = "tz" -> "datetime.timezone.utc"
    [] x.t = "list" -> "[" \o Join([i \in 1..Len(x.v) |-> Repr(x.v[i])]) \o "]"
    [] x.t = "tuple" /\ "f" \in DOMAIN x ->
         x.n \o "(" \o Join([i \in 1..Len(x.v) |-> x.f[i] \o "=" \o Repr(x.v[i])]) \o ")"
    [] x.t = "tuple" /\ "f" \notin DOMAIN x -> "(" \o Join([i \in 1..Len(x.v) |-> Repr(x.v[i])]) \o (IF Len(x.v) = 1 THEN ",)" ELSE ")")
    [] x.t = "dict" -> "{" \o Join([i \in 1..Len(x.k) |-> Repr(x.k[i]) \o ": " \o Repr(x.v[i])]) \o "}"
    [] x.t = "enum" -> "<" \o x.cls \o "." \o x.n \o ": " \o Repr(x.v) \o ">"
    [] x.t = "ref" -> "<" \o x.cn \o " object>"
    [] OTHER -> "<" \o x.t \o ">"

ExcText(x) == IF x.t = "str" THEN x.v ELSE Repr(x)

RECURSIVE Eq(_, _)
(* == between a plain Enum member and anything: only the same member. A str or int member is a str or an int. *)
EnumEq(a, b) == a.t = b.t /\ a.cls = b.cls /\ a.n = b.n

(* The first two arms are fast paths for the common kinds; the rest is the general rule. *)
Eq(a, b) ==
  IF a.t = "str" THEN b.t = "str" /\ a.v = b.v
  ELSE IF a.t = "int" /\ b.t = "int" THEN a.v = b.v
  ELSE IF a.t = "enum" \/ b.t = "enum" THEN EnumEq(a, b)
  ELSE IF a.t = "ref" /\ b.t = "ref" /\ a.id = b.id THEN TRUE
  ELSE IF (a.t = "ref" /\ a.eq = "custom") \/ (b.t = "ref" /\ b.eq = "custom")
    THEN Assert(FALSE, "tla-py-gap: comparing an object whose class defines __eq__ inside a value")
  ELSE IF a.t = "ref" /\ b.t = "ref"
    THEN a.id = b.id
         \/ (a.cls = b.cls /\ a.eq = "value"
             /\ Assert(FALSE, "tla-py-gap: comparing two objects by value inside a container"))
  ELSE IF IsNum(a) /\ IsNum(b) THEN Num(a) = Num(b)
  ELSE IF IsReal(a) /\ IsReal(b) THEN RealCmp(a, b) = 0
  ELSE IF a.t \in {"set", "frozenset"} /\ b.t \in {"set", "frozenset"}
    THEN (\A x \in a.v : \E y \in b.v : Eq(x, y)) /\ (\A y \in b.v : \E x \in a.v : Eq(x, y))
  ELSE IF a.t # b.t THEN FALSE
  ELSE CASE a.t = "str" -> a.v = b.v
         [] a.t = "none" -> TRUE
         [] a.t \in {"list", "tuple", "range"} ->
              Len(a.v) = Len(b.v) /\ \A i \in 1..Len(a.v) : Eq(a.v[i], b.v[i])
         [] a.t = "dict" ->
              Len(a.k) = Len(b.k)
              /\ \A i \in 1..Len(a.k) : \E j \in 1..Len(b.k) : Eq(a.k[i], b.k[j]) /\ Eq(a.v[i], b.v[j])
         [] OTHER -> a = b

RECURSIVE Hashable(_)
Hashable(x) ==
  \/ x.t \in {"str", "bytes", "int", "bool", "none", "frozenset", "range", "float", "timedelta", "datetime", "tz"}
  \/ x.t = "enum"
  \/ x.t = "ref" /\ (x.hash = "id" \/ (x.hash = "value" /\ Assert(FALSE, "tla-py-gap: hashing an object by value")))
  \/ x.t = "tuple" /\ \A i \in 1..Len(x.v) : Hashable(x.v[i])

Unhashable(x) == Err("TypeError", "unhashable type: '" \o TypeName(x) \o "'")

(* Eq(k, str s) and Eq(k, int n) for a dict key k. *)
StrKeyIs(k, s) == k.t = "str" /\ k.v = s
IntKeyIs(k, n) ==
  \/ IsNum(k) /\ Num(k) = n
  \/ k.t = "float" /\ k.k = 0 /\ k.n = n

(* A str or int key inlines what Eq does for its kind, a hot path.         *)
KeyIndex(ks, key) ==
  IF key.t = "str"
    THEN IF \E i \in 1..Len(ks) : StrKeyIs(ks[i], key.v)
         THEN CHOOSE i \in 1..Len(ks) : StrKeyIs(ks[i], key.v) ELSE 0
  ELSE IF key.t = "int"
    THEN IF \E i \in 1..Len(ks) : IntKeyIs(ks[i], key.v)
         THEN CHOOSE i \in 1..Len(ks) : IntKeyIs(ks[i], key.v) ELSE 0
  ELSE IF \E i \in 1..Len(ks) : Eq(ks[i], key) THEN CHOOSE i \in 1..Len(ks) : Eq(ks[i], key) ELSE 0

SetHas(s, x) == \E y \in s : Eq(y, x)

RECURSIVE Truthy(_)
Truthy(x) ==
  CASE x.t = "enum" -> TRUE
    [] x.t = "bool" -> x.v
    [] x.t = "int" -> x.v # 0
    [] x.t = "float" -> x.n # 0
    [] x.t = "timedelta" -> x # [t |-> "timedelta", d |-> 0, s |-> 0, us |-> 0]
    [] x.t = "none" -> FALSE
    [] x.t = "ref" -> ({"bool", "len"} \cap x.hk = {} \/ Assert(FALSE, "tla-py-gap: the truth of an object whose class defines __bool__ or __len__"))
    [] x.t \in {"str", "bytes"} -> x.v # ""
    [] x.t \in SeqKinds -> x.v # <<>>
    [] x.t = "dict" -> x.k # <<>>
    [] x.t \in {"set", "frozenset"} -> x.v # {}
    [] OTHER -> TRUE

PyLen(x) ==
  CASE x.t \in {"ref", "enum"} -> Gap("len() of an object")
    [] x.t \in {"str", "bytes"} -> PyInt(Len(x.v))
    [] x.t \in SeqKinds -> PyInt(Len(x.v))
    [] x.t = "dict" -> PyInt(Len(x.k))
    [] x.t \in {"set", "frozenset"} -> PyInt(Cardinality(x.v))
    [] OTHER -> Err("TypeError", "object of type '" \o TypeName(x) \o "' has no len()")

----------------------------------------------------------------------------
(* Arithmetic                                                              *)

BinTypeError(op, a, b) ==
  IF IsRef(a) \/ IsRef(b) THEN Gap(op \o " on an object")
  ELSE Err("TypeError", "unsupported operand type(s) for " \o op \o ": '" \o TypeName(a) \o "' and '" \o TypeName(b) \o "'")

RECURSIVE Repeat(_, _)
Repeat(s, n) == IF n <= 0 THEN <<>> ELSE s \o Repeat(s, n - 1)

RECURSIVE RepeatStr(_, _)
RepeatStr(s, n) == IF n <= 0 THEN "" ELSE s \o RepeatStr(s, n - 1)


SetMinus(a, b) == {x \in a : ~SetHas(b, x)}
SetUnion(a, b) == a \cup SetMinus(b, a)
SetInter(a, b) == {x \in a : SetHas(b, x)}
IsSet(x) == x.t = "set" \/ x.t = "frozenset"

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


Add(a, b) ==
  IF IsNum(a) /\ IsNum(b) THEN PyInt(Num(a) + Num(b))
  ELSE IF a.t \in TimeKinds /\ b.t \in TimeKinds THEN TimeAdd(a, b)
  ELSE IF IsReal(a) /\ IsReal(b) THEN LET c == Common(a, b) IN Norm(c.a + c.b, c.k)
  ELSE IF a.t = "str" /\ b.t = "str" THEN PyStr(a.v \o b.v)
  ELSE IF a.t = b.t /\ a.t \in {"list", "tuple", "bytes"} THEN [Plain(a) EXCEPT !.v = a.v \o b.v]
  ELSE IF a.t = "bytes" /\ ~IsRef(b) THEN Err("TypeError", "can't concat " \o TypeName(b) \o " to bytes")
  ELSE BinTypeError("+", a, b)

Sub(a, b) ==
  IF IsNum(a) /\ IsNum(b) THEN PyInt(Num(a) - Num(b))
  ELSE IF a.t \in TimeKinds /\ b.t \in TimeKinds THEN TimeSub(a, b)
  ELSE IF IsReal(a) /\ IsReal(b) THEN LET c == Common(a, b) IN Norm(c.a - c.b, c.k)
  ELSE IF IsSet(a) /\ IsSet(b) THEN [a EXCEPT !.v = SetMinus(a.v, b.v)]
  ELSE BinTypeError("-", a, b)

Mul(a, b) ==
  IF IsNum(a) /\ IsNum(b) THEN PyInt(Num(a) * Num(b))
  ELSE IF a.t = "timedelta" /\ IsNum(b) THEN TimeMul(a, Num(b))
  ELSE IF IsNum(a) /\ b.t = "timedelta" THEN TimeMul(b, Num(a))
  ELSE IF (a.t = "timedelta" /\ b.t = "float") \/ (a.t = "float" /\ b.t = "timedelta") THEN Gap("a timedelta times a float")
  ELSE IF IsReal(a) /\ IsReal(b)
    THEN LET ra == Rat(a) rb == Rat(b) IN
         IF ra.n * rb.n = 0 /\ (ra.n < 0 \/ rb.n < 0) THEN NegZero ELSE Norm(ra.n * rb.n, ra.k + rb.k)
  ELSE IF a.t \in {"list", "tuple"} /\ IsNum(b) THEN [Plain(a) EXCEPT !.v = Repeat(a.v, Num(b))]
  ELSE IF IsNum(a) /\ b.t \in {"list", "tuple"} THEN [Plain(b) EXCEPT !.v = Repeat(b.v, Num(a))]
  ELSE IF a.t = "str" /\ IsNum(b) THEN PyStr(RepeatStr(a.v, Num(b)))
  ELSE IF IsNum(a) /\ b.t = "str" THEN PyStr(RepeatStr(b.v, Num(a)))
  ELSE BinTypeError("*", a, b)

(* td // n for n > 0, by long division over days, seconds and microseconds. *)
DeltaFloorDiv(td, n) ==
  IF n = 0 THEN DivisionByZero("integer division or modulo by zero")
  ELSE IF n < 0 \/ n > 2000 THEN Gap("a timedelta divided by this int")
  ELSE LET seconds == (td.d % n) * 86400 + td.s
           micros == (seconds % n) * 1000000 + td.us
       IN Delta(td.d \div n, seconds \div n, micros \div n)

Div(a, b) ==
  IF a.t = "timedelta" /\ IsNum(b) THEN DeltaFloorDiv(a, Num(b))
  ELSE IF a.t = "timedelta" /\ b.t = "timedelta" THEN Gap("a timedelta divided by a timedelta")
  ELSE IF IsNum(a) /\ IsNum(b)
    THEN IF Num(b) = 0 THEN DivisionByZero("integer division or modulo by zero")
         ELSE PyInt(FloorDiv(Num(a), Num(b)))
  ELSE IF IsReal(a) /\ IsReal(b)
    THEN IF Rat(b).n = 0 THEN DivisionByZero("float floor division by zero")
         ELSE LET c == Common(a, b) IN
              IF FloorDiv(c.a, c.b) = 0 /\ (c.a < 0 \/ c.b < 0) /\ ~(c.a < 0 /\ c.b < 0) THEN NegZero
              ELSE Norm(FloorDiv(c.a, c.b), 0)
  ELSE BinTypeError("//", a, b)

RECURSIVE GcdOf(_, _)
GcdOf(a, b) == IF b = 0 THEN a ELSE GcdOf(b, a % b)
RECURSIVE Log2(_)
(* k with 2^k = n, or -1 when n isn't a power of two. *)
Log2(n) == IF n = 1 THEN 0 ELSE IF n % 2 = 1 THEN -1 ELSE LET l == Log2(n \div 2) IN IF l < 0 THEN -1 ELSE l + 1

(* a / b: a float, exact when the quotient is dyadic. *)
TrueDiv(a, b) ==
  IF a.t = "timedelta" THEN Gap("a timedelta divided with /")
  ELSE IF ~(IsReal(a) /\ IsReal(b)) THEN BinTypeError("/", a, b)
  ELSE IF Rat(b).n = 0 THEN DivisionByZero(IF IsNum(a) /\ IsNum(b) THEN "division by zero" ELSE "float division by zero")
  ELSE LET c == Common(a, b)
           p == IF c.b < 0 THEN -c.a ELSE c.a
           q == IF c.b < 0 THEN -c.b ELSE c.b
           g == GcdOf(IF p < 0 THEN -p ELSE p, q)
           k == Log2(q \div g)
       IN IF p = 0 /\ c.b < 0 THEN NegZero
          ELSE IF k < 0 THEN Gap("a quotient that isn't exactly a float tla-py can hold")
          ELSE Norm(p \div g, k)

Mod(a, b) ==
  IF IsNum(a) /\ IsNum(b)
    THEN IF Num(b) = 0 THEN DivisionByZero("integer modulo by zero")
         ELSE PyInt(Num(a) - Num(b) * FloorDiv(Num(a), Num(b)))
  ELSE IF IsReal(a) /\ IsReal(b)
    THEN IF Rat(b).n = 0 THEN DivisionByZero(IF PythonMinor < 13 THEN "float modulo" ELSE "float modulo by zero")
         ELSE LET c == Common(a, b) r == c.a - c.b * FloorDiv(c.a, c.b) IN
              IF r = 0 /\ c.b < 0 THEN NegZero ELSE Norm(r, c.k)
  ELSE IF a.t = "str" THEN Gap("% string formatting")
  ELSE BinTypeError("%", a, b)

(* An int op on two bools gives a bool, as bool's own operators do. *)
IntOrBool(a, b, n) == IF a.t = "bool" /\ b.t = "bool" THEN PyBool(n = 1) ELSE PyInt(n)

BitOr(a, b) ==
  IF IsSet(a) /\ IsSet(b) THEN [a EXCEPT !.v = SetUnion(a.v, b.v)]
  ELSE IF a.t = "dict" /\ b.t = "dict" THEN Gap("dict | dict")
  ELSE IF IsNum(a) /\ IsNum(b) THEN IntOrBool(a, b, IntOr(Num(a), Num(b)))
  ELSE BinTypeError("|", a, b)

BitAnd(a, b) ==
  IF IsSet(a) /\ IsSet(b) THEN [a EXCEPT !.v = SetInter(a.v, b.v)]
  ELSE IF IsNum(a) /\ IsNum(b) THEN IntOrBool(a, b, IntAnd(Num(a), Num(b)))
  ELSE BinTypeError("&", a, b)

BitXor(a, b) ==
  IF IsSet(a) /\ IsSet(b) THEN [a EXCEPT !.v = SetUnion(SetMinus(a.v, b.v), SetMinus(b.v, a.v))]
  ELSE IF IsNum(a) /\ IsNum(b) THEN IntOrBool(a, b, IntXor(Num(a), Num(b)))
  ELSE BinTypeError("^", a, b)

LShift(a, b) ==
  IF ~(IsNum(a) /\ IsNum(b)) THEN BinTypeError("<<", a, b)
  ELSE IF Num(b) < 0 THEN Err("ValueError", "negative shift count")
  ELSE PyInt(Num(a) * P2(Num(b)))

RShift(a, b) ==
  IF ~(IsNum(a) /\ IsNum(b)) THEN BinTypeError(">>", a, b)
  ELSE IF Num(b) < 0 THEN Err("ValueError", "negative shift count")
  ELSE IF Num(b) >= 31 THEN PyInt(IF Num(a) >= 0 THEN 0 ELSE -1)
  ELSE PyInt(FloorDiv(Num(a), P2(Num(b))))

Invert(a) == IF IsNum(a) THEN PyInt(-Num(a) - 1) ELSE Err("TypeError", "bad operand type for unary ~: '" \o TypeName(a) \o "'")

Neg(a) == IF IsNum(a) THEN PyInt(-Num(a)) ELSE IF a.t = "timedelta" THEN Delta(-a.d, -a.s, -a.us) ELSE IF a.t = "float" THEN (IF a.n = 0 THEN NegZero ELSE [a EXCEPT !.n = -a.n]) ELSE Err("TypeError", "bad operand type for unary -: '" \o TypeName(a) \o "'")
Pos(a) == IF IsNum(a) THEN PyInt(Num(a)) ELSE IF a.t \in {"float", "timedelta"} THEN a ELSE Err("TypeError", "bad operand type for unary +: '" \o TypeName(a) \o "'")
Not(a) == PyBool(~Truthy(a))
Abs(a) == IF IsNum(a) THEN PyInt(IF Num(a) < 0 THEN -Num(a) ELSE Num(a)) ELSE IF a.t = "timedelta" THEN (IF a.d < 0 THEN Delta(-a.d, -a.s, -a.us) ELSE a) ELSE IF a.t = "float" THEN [a EXCEPT !.n = IF a.n < 0 THEN -a.n ELSE a.n] ELSE Err("TypeError", "bad operand type for abs(): '" \o TypeName(a) \o "'")

----------------------------------------------------------------------------
(* Comparison                                                              *)

CompareTypeError(op, a, b) ==
  IF IsRef(a) \/ IsRef(b) THEN Gap(op \o " on an object")
  ELSE Err("TypeError", "'" \o op \o "' not supported between instances of '" \o TypeName(a) \o "' and '" \o TypeName(b) \o "'")

CmpInt(op, x, y) == CASE op = "<" -> x < y [] op = "<=" -> x <= y [] op = ">" -> x > y [] OTHER -> x >= y
CmpStr(op, x, y) == CASE op = "<" -> StrLt(x, y) [] op = "<=" -> ~StrLt(y, x) [] op = ">" -> StrLt(y, x) [] OTHER -> ~StrLt(x, y)
Subset(x, y) == \A e \in x : SetHas(y, e)
CmpSet(op, x, y) ==
  CASE op = "<" -> Subset(x, y) /\ ~Subset(y, x) [] op = "<=" -> Subset(x, y)
    [] op = ">" -> Subset(y, x) /\ ~Subset(x, y) [] OTHER -> Subset(y, x)

RECURSIVE Order(_, _, _)
(* a op b for op in <, <=, >, >=. Sequences compare at their first unequal item, with the same op. *)
Order(op, a, b) ==
  IF IsNum(a) /\ IsNum(b) THEN PyBool(CmpInt(op, Num(a), Num(b)))
  ELSE IF IsReal(a) /\ IsReal(b) THEN PyBool(CmpInt(op, RealCmp(a, b), 0))
  ELSE IF a.t = b.t /\ a.t \in {"str", "bytes"} THEN PyBool(CmpStr(op, a.v, b.v))
  ELSE IF a.t = b.t /\ a.t \in {"list", "tuple"}
    THEN LET n == IF Len(a.v) < Len(b.v) THEN Len(a.v) ELSE Len(b.v)
             diff == {i \in 1..n : ~Eq(a.v[i], b.v[i])}
         IN IF diff = {} THEN PyBool(CmpInt(op, Len(a.v), Len(b.v))) ELSE Order(op, a.v[SetMin(diff)], b.v[SetMin(diff)])
  ELSE IF IsSet(a) /\ IsSet(b) THEN PyBool(CmpSet(op, a.v, b.v))
  ELSE IF a.t = b.t /\ a.t \in TimeKinds
    THEN IF a.t = "datetime" /\ a.tz # b.tz THEN Err("TypeError", "can't compare offset-naive and offset-aware datetimes")
         ELSE PyBool(CmpInt(op, TimeCmp(a, b), 0))
  ELSE CompareTypeError(op, a, b)

Lt(a, b) == Order("<", a, b)
Le(a, b) == Order("<=", a, b)

PyEq(a, b) == PyBool(Eq(a, b))
PyNe(a, b) == PyBool(~Eq(a, b))
PyLt(a, b) == Order("<", a, b)
PyLe(a, b) == Order("<=", a, b)
PyGt(a, b) == Order(">", a, b)
PyGe(a, b) == Order(">=", a, b)

PyIn(x, c) ==
  CASE c.t \in {"ref", "enum"} -> Gap("in on an object")
    [] c.t \in SeqKinds -> PyBool(\E i \in 1..Len(c.v) : Eq(c.v[i], x))
    [] c.t = "dict" -> IF Hashable(x) THEN PyBool(KeyIndex(c.k, x) > 0) ELSE Unhashable(x)
    [] IsSet(c) -> IF Hashable(x) THEN PyBool(SetHas(c.v, x)) ELSE Unhashable(x)
    [] c.t = "str" -> IF x.t # "str" THEN Err("TypeError", "'in <string>' requires string as left operand, not " \o TypeName(x))
                      ELSE PyBool(Find(c.v, x.v) > 0)
    [] c.t = "bytes" -> CASE x.t = "bytes" -> PyBool(Find(c.v, x.v) > 0)
                          [] IsNum(x) -> IF Num(x) < 0 \/ Num(x) > 255 THEN Err("ValueError", "byte must be in range(0, 256)")
                                         ELSE PyBool(Num(x) < 128 /\ Find(c.v, CharOf(Num(x))) > 0)
                          [] OTHER -> Err("TypeError", "a bytes-like object is required, not '" \o TypeName(x) \o "'")
    [] OTHER -> Err("TypeError", "argument of type '" \o TypeName(c) \o "' is not iterable")

PyNotIn(x, c) == LET r == PyIn(x, c) IN IF IsExc(r) THEN r ELSE PyBool(~r.v)

----------------------------------------------------------------------------
(* Containers                                                              *)

RemoveAt(s, j) == SubSeq(s, 1, j - 1) \o SubSeq(s, j + 1, Len(s))
InsertAt(s, j, x) == SubSeq(s, 1, j - 1) \o <<x>> \o SubSeq(s, j, Len(s))

(* Python index n into a sequence of length l: 0-based position, or -1.   *)
Position(n, l) == LET j == IF n < 0 THEN n + l ELSE n IN IF j < 0 \/ j >= l THEN -1 ELSE j

(* d[k] for a str k, the hottest read in most models: Hashable and KeyIndex inlined. *)
GetStrKey(c, i) ==
  IF \E j \in 1..Len(c.k) : StrKeyIs(c.k[j], i.v)
    THEN c.v[CHOOSE j \in 1..Len(c.k) : StrKeyIs(c.k[j], i.v)]
  ELSE Err("KeyError", Repr(i))

GetItem(c, i) ==
  CASE c.t = "dict" /\ i.t = "str" -> GetStrKey(c, i)
    [] c.t = "dict" ->
         IF ~Hashable(i) THEN Unhashable(i)
         ELSE LET j == KeyIndex(c.k, i) IN IF j = 0 THEN Err("KeyError", Repr(i)) ELSE c.v[j]
    [] c.t = "list" \/ c.t = "tuple" \/ c.t = "range" ->
         IF ~IsNum(i) THEN Err("TypeError", c.t \o " indices must be integers or slices, not " \o TypeName(i))
         ELSE LET j == Position(Num(i), Len(c.v)) IN
              IF j < 0 THEN Err("IndexError", c.t \o " index out of range") ELSE c.v[j + 1]
    [] c.t = "str" ->
         IF ~IsNum(i) THEN Err("TypeError", "string indices must be integers, not '" \o TypeName(i) \o "'")
         ELSE LET j == Position(Num(i), Len(c.v)) IN
              IF j < 0 THEN Err("IndexError", "string index out of range") ELSE PyStr(Ch(c.v, j + 1))
    [] c.t = "bytes" ->
         IF ~IsNum(i) THEN Err("TypeError", "byte indices must be integers or slices, not " \o TypeName(i))
         ELSE LET j == Position(Num(i), Len(c.v)) IN
              IF j < 0 THEN Err("IndexError", "index out of range") ELSE PyInt(OrdTab[Ch(c.v, j + 1)])
    [] c.t \in {"ref", "enum"} -> Gap("indexing an object")
    [] OTHER -> Err("TypeError", "'" \o TypeName(c) \o "' object is not subscriptable")

SetItem(c, i, x) ==
  CASE c.t = "list" ->
         IF ~IsNum(i) THEN Err("TypeError", "list indices must be integers or slices, not " \o TypeName(i))
         ELSE LET j == Position(Num(i), Len(c.v)) IN
              IF j < 0 THEN Err("IndexError", "list assignment index out of range") ELSE [c EXCEPT !.v[j + 1] = x]
    [] c.t = "dict" ->
         IF ~Hashable(i) THEN Unhashable(i)
         ELSE LET j == KeyIndex(c.k, i) IN
              IF j = 0 THEN [c EXCEPT !.k = Append(@, i), !.v = Append(@, x)] ELSE [c EXCEPT !.v[j] = x]
    [] OTHER -> Err("TypeError", "'" \o TypeName(c) \o "' object does not support item assignment")

DelItem(c, i) ==
  CASE c.t = "list" ->
         IF ~IsNum(i) THEN Err("TypeError", "list indices must be integers or slices, not " \o TypeName(i))
         ELSE LET j == Position(Num(i), Len(c.v)) IN
              IF j < 0 THEN Err("IndexError", "list assignment index out of range") ELSE [c EXCEPT !.v = RemoveAt(@, j + 1)]
    [] c.t = "dict" ->
         IF ~Hashable(i) THEN Unhashable(i)
         ELSE LET j == KeyIndex(c.k, i) IN
              IF j = 0 THEN Err("KeyError", Repr(i)) ELSE [c EXCEPT !.k = RemoveAt(@, j), !.v = RemoveAt(@, j)]
    [] OTHER -> Err("TypeError", "'" \o TypeName(c) \o "' object doesn't support item deletion")

(* .name and .value of an Enum member, whose class, name and value m holds. *)
MemberField(m, name) ==
  CASE name \in {"value", "_value_"} -> m.v [] name \in {"name", "_name_"} -> PyStr(m.n)
    [] OTHER -> Gap("attribute ." \o name \o " of an Enum member")
(* x.name of a value that isn't an object: dt.year and the like; any other attribute of a built-in value is a gap, never a guess. *)
(* A namedtuple's field by name, or the AttributeError Python raises. *)
NtField(x, name) ==
  IF \E i \in 1..Len(x.f) : x.f[i] = name THEN x.v[CHOOSE i \in 1..Len(x.f) : x.f[i] = name]
  ELSE IF name = "_fields" THEN PyTuple([i \in 1..Len(x.f) |-> PyStr(x.f[i])])
  ELSE Err("AttributeError", "'" \o x.n \o "' object has no attribute '" \o name \o "'")
GetField(x, name) ==
  CASE x.t = "tuple" /\ "f" \in DOMAIN x -> NtField(x, name)
    [] x.t = "enum" -> MemberField(x, name)
    [] IsMember(x) -> MemberField(x.en, name)
    [] x.t = "datetime" /\ name \in {"year", "month", "day"} -> PyInt(YMD(x.o)[CASE name = "year" -> "y" [] name = "month" -> "m" [] OTHER -> "d"])
    [] x.t = "datetime" /\ name = "hour" -> PyInt(x.s \div 3600)
    [] x.t = "datetime" /\ name = "minute" -> PyInt((x.s % 3600) \div 60)
    [] x.t = "datetime" /\ name = "second" -> PyInt(x.s % 60)
    [] x.t = "datetime" /\ name = "microsecond" -> PyInt(x.us)
    [] x.t = "datetime" /\ name = "tzinfo" -> IF x.tz = "utc" THEN [t |-> "tz"] ELSE PyNone
    [] x.t = "timedelta" /\ name = "days" -> PyInt(x.d)
    [] x.t = "timedelta" /\ name = "seconds" -> PyInt(x.s)
    [] x.t = "timedelta" /\ name = "microseconds" -> PyInt(x.us)
    [] OTHER -> Gap("the attribute ." \o name \o " of " \o TypeName(x))


(* The items a for loop visits, or an exception.                           *)
Iter(x) ==
  CASE x.t \in {"ref", "enum"} -> Gap("iterating an object")
    [] x.t = "type" -> Gap("iterating a class, such as an Enum's members")
    [] x.t \in {"iter", "cref"} -> Gap("using up an iterator other than with next() or a for loop")
    [] x.t \in SeqKinds -> PyTuple(x.v)
    [] x.t = "dict" -> PyTuple(x.k)
    [] IsSet(x) -> IF Cardinality(x.v) <= 1 THEN PyTuple(IF x.v = {} THEN <<>> ELSE <<CHOOSE y \in x.v : TRUE>>)
                   ELSE Gap("iterating a set of several items, whose order is hash order")
    [] x.t = "str" -> PyTuple([i \in 1..Len(x.v) |-> PyStr(Ch(x.v, i))])
    [] x.t = "gen" -> IF x.exc.t = "none" THEN PyTuple(x.v) ELSE IF x.v = <<>> THEN x.exc
                      ELSE Gap("using up a generator that raised after it yielded, other than in a for loop")
    [] x.t = "bytes" -> PyTuple([i \in 1..Len(x.v) |-> PyInt(OrdTab[Ch(x.v, i)])])
    [] OTHER -> Err("TypeError", "'" \o TypeName(x) \o "' object is not iterable")

(* What a for loop visits: the items, then the exception a generator raised after yielding them. *)
ForItems(x) ==
  IF IsExc(x) THEN x
  ELSE IF x.t = "gen" THEN [t |-> "items", v |-> x.v, tail |-> x.exc]
  ELSE LET it == Iter(x) IN IF IsExc(it) THEN it ELSE [t |-> "items", v |-> it.v, tail |-> PyNone]

(* The n items of x for a, b = x, or the error Python raises.             *)
Unpack(x, n) ==
  LET it == Iter(x) IN
  IF IsExc(it) THEN it
  ELSE IF Len(it.v) < n
    THEN Err("ValueError", "not enough values to unpack (expected " \o ToString(n) \o ", got " \o ToString(Len(it.v)) \o ")")
  ELSE IF Len(it.v) > n THEN Err("ValueError", "too many values to unpack (expected " \o ToString(n) \o ")")
  ELSE it

(* a, *b, c = x: the before items, a list of the middle, the after items; or the error Python raises. *)
UnpackStar(x, before, after) ==
  LET it == Iter(x) IN
  IF IsExc(it) THEN it
  ELSE IF Len(it.v) < before + after
    THEN Err("ValueError", "not enough values to unpack (expected at least " \o ToString(before + after) \o ", got " \o ToString(Len(it.v)) \o ")")
  ELSE PyTuple(SubSeq(it.v, 1, before) \o <<PyList(SubSeq(it.v, before + 1, Len(it.v) - after))>> \o SubSeq(it.v, Len(it.v) - after + 1, Len(it.v)))

RECURSIVE DedupeSeq(_, _)
DedupeSeq(s, seen) ==
  IF s = <<>> THEN seen
  ELSE DedupeSeq(Tail(s), IF SetHas(seen, Head(s)) THEN seen ELSE seen \cup {Head(s)})

RECURSIVE AllHashable(_)
AllHashable(s) == IF s = <<>> THEN PyNone ELSE IF Hashable(Head(s)) THEN AllHashable(Tail(s)) ELSE Unhashable(Head(s))

ToSet(s) == LET h == AllHashable(s) IN IF IsExc(h) THEN h ELSE PySet(DedupeSeq(s, {}))

RECURSIVE SumSeq(_, _)
SumSeq(s, acc) == IF s = <<>> THEN acc ELSE LET n == Add(acc, Head(s)) IN IF IsExc(n) THEN n ELSE SumSeq(Tail(s), n)

RangeOf(a, b, step) ==
  IF ~(IsNum(a) /\ IsNum(b) /\ IsNum(step)) THEN Err("TypeError", "range() arguments must be integers")
  ELSE IF Num(step) = 0 THEN Err("ValueError", "range() arg 3 must not be zero")
  ELSE LET lo == Num(a)
           s == Num(step)
           count == IF s > 0 THEN (IF Num(b) > lo THEN (Num(b) - lo + s - 1) \div s ELSE 0)
                    ELSE (IF lo > Num(b) THEN (lo - Num(b) - s - 1) \div (-s) ELSE 0)
       IN [t |-> "range", v |-> [i \in 1..count |-> PyInt(lo + (i - 1) * s)]]

----------------------------------------------------------------------------
(* Methods. A mutating method returns MethodResult(new container, result). *)

NoAttribute(x, name) == Err("AttributeError", "'" \o TypeName(x) \o "' object has no attribute '" \o name \o "'")

MAppend(c, x) == IF c.t = "list" THEN MethodResult([c EXCEPT !.v = Append(@, x)], PyNone) ELSE NoAttribute(c, "append")

MExtend(c, it) ==
  IF c.t # "list" THEN NoAttribute(c, "extend")
  ELSE LET items == Iter(it) IN IF IsExc(items) THEN items ELSE MethodResult([c EXCEPT !.v = @ \o items.v], PyNone)

MInsert(c, i, x) ==
  IF c.t # "list" THEN NoAttribute(c, "insert")
  ELSE IF ~IsNum(i) THEN Err("TypeError", "'" \o TypeName(i) \o "' object cannot be interpreted as an integer")
  ELSE LET l == Len(c.v)
           n == IF Num(i) < 0 THEN Num(i) + l ELSE Num(i)
           j == IF n < 0 THEN 0 ELSE IF n > l THEN l ELSE n
       IN MethodResult([c EXCEPT !.v = InsertAt(@, j + 1, x)], PyNone)

MPop0(c) ==
  CASE c.t = "list" ->
         IF c.v = <<>> THEN Err("IndexError", "pop from empty list")
         ELSE MethodResult([c EXCEPT !.v = SubSeq(@, 1, Len(@) - 1)], c.v[Len(c.v)])
    [] IsSet(c) /\ c.t = "set" -> Gap("set.pop, which picks by hash order")
    [] c.t = "dict" -> Err("TypeError", "pop expected at least 1 argument, got 0")
    [] OTHER -> NoAttribute(c, "pop")

MPop1(c, i) ==
  CASE c.t = "list" ->
         IF ~IsNum(i) THEN Err("TypeError", "'" \o TypeName(i) \o "' object cannot be interpreted as an integer")
         ELSE IF c.v = <<>> THEN Err("IndexError", "pop from empty list")
         ELSE LET j == Position(Num(i), Len(c.v)) IN
              IF j < 0 THEN Err("IndexError", "pop index out of range")
              ELSE MethodResult([c EXCEPT !.v = RemoveAt(@, j + 1)], c.v[j + 1])
    [] c.t = "dict" ->
         IF ~Hashable(i) THEN Unhashable(i)
         ELSE LET j == KeyIndex(c.k, i) IN
              IF j = 0 THEN Err("KeyError", Repr(i))
              ELSE MethodResult([c EXCEPT !.k = RemoveAt(@, j), !.v = RemoveAt(@, j)], c.v[j])
    [] OTHER -> NoAttribute(c, "pop")

MPop2(c, k, d) ==
  IF c.t # "dict" THEN NoAttribute(c, "pop")
  ELSE IF ~Hashable(k) THEN Unhashable(k)
  ELSE LET j == KeyIndex(c.k, k) IN
       IF j = 0 THEN MethodResult(c, d)
       ELSE MethodResult([c EXCEPT !.k = RemoveAt(@, j), !.v = RemoveAt(@, j)], c.v[j])

MRemove(c, x) ==
  CASE c.t = "list" ->
         IF \E i \in 1..Len(c.v) : Eq(c.v[i], x)
           THEN LET j == CHOOSE i \in 1..Len(c.v) : Eq(c.v[i], x) /\ \A h \in 1..(i - 1) : ~Eq(c.v[h], x)
                IN MethodResult([c EXCEPT !.v = RemoveAt(@, j)], PyNone)
         ELSE Err("ValueError", "list.remove(x): x not in list")
    [] c.t = "set" ->
         IF ~Hashable(x) THEN Unhashable(x)
         ELSE IF SetHas(c.v, x) THEN MethodResult([c EXCEPT !.v = {y \in @ : ~Eq(y, x)}], PyNone)
         ELSE Err("KeyError", Repr(x))
    [] OTHER -> NoAttribute(c, "remove")

MClear(c) ==
  CASE c.t = "list" -> MethodResult([c EXCEPT !.v = <<>>], PyNone)
    [] c.t = "dict" -> MethodResult([c EXCEPT !.k = <<>>, !.v = <<>>], PyNone)
    [] c.t = "set" -> MethodResult([c EXCEPT !.v = {}], PyNone)
    [] OTHER -> NoAttribute(c, "clear")

MAdd(c, x) ==
  IF c.t # "set" THEN NoAttribute(c, "add")
  ELSE IF ~Hashable(x) THEN Unhashable(x)
  ELSE MethodResult(IF SetHas(c.v, x) THEN c ELSE [c EXCEPT !.v = @ \cup {x}], PyNone)

MDiscard(c, x) ==
  IF c.t # "set" THEN NoAttribute(c, "discard")
  ELSE IF ~Hashable(x) THEN Unhashable(x)
  ELSE MethodResult([c EXCEPT !.v = {y \in @ : ~Eq(y, x)}], PyNone)

MSetDefault(c, k, d) ==
  IF c.t # "dict" THEN NoAttribute(c, "setdefault")
  ELSE IF ~Hashable(k) THEN Unhashable(k)
  ELSE LET j == KeyIndex(c.k, k) IN
       IF j = 0 THEN MethodResult([c EXCEPT !.k = Append(@, k), !.v = Append(@, d)], d)
       ELSE MethodResult(c, c.v[j])

RECURSIVE UpdateSeq(_, _, _)
UpdateSeq(c, ks, vs) == IF ks = <<>> THEN c ELSE UpdateSeq(SetItem(c, Head(ks), Head(vs)), Tail(ks), Tail(vs))

MUpdate(c, other) ==
  IF c.t # "dict" THEN NoAttribute(c, "update")
  ELSE IF other.t # "dict" THEN Gap("dict.update from a non-dict")
  ELSE MethodResult(UpdateSeq(c, other.k, other.v), PyNone)

(* Read-only methods return a plain value.                                 *)
MGet(c, k, d) ==
  IF c.t # "dict" THEN NoAttribute(c, "get")
  ELSE IF ~Hashable(k) THEN Unhashable(k)
  ELSE LET j == KeyIndex(c.k, k) IN IF j = 0 THEN d ELSE c.v[j]

MKeys(c) == IF c.t = "dict" THEN [t |-> "dict_keys", v |-> c.k] ELSE NoAttribute(c, "keys")
MValues(c) == IF c.t = "dict" THEN [t |-> "dict_values", v |-> c.v] ELSE NoAttribute(c, "values")
MItems(c) ==
  IF c.t = "dict" THEN [t |-> "dict_items", v |-> [i \in 1..Len(c.k) |-> PyTuple(<<c.k[i], c.v[i]>>)]]
  ELSE NoAttribute(c, "items")

(* x._replace(name=value, ...): names and values in the order the call gave them. *)
NtReplace(x, names, values) ==
  IF ~(x.t = "tuple" /\ "f" \in DOMAIN x) THEN NoAttribute(x, "_replace")
  ELSE LET unknown == SelectSeq(names, LAMBDA m : ~\E i \in 1..Len(x.f) : x.f[i] = m) IN
       IF unknown # <<>>
       THEN Err(IF PythonMinor < 13 THEN "ValueError" ELSE "TypeError", "Got unexpected field names: [" \o Join([j \in 1..Len(unknown) |-> "'" \o unknown[j] \o "'"]) \o "]")
       ELSE [x EXCEPT !.v = [i \in 1..Len(x.v) |->
              IF \E j \in 1..Len(names) : names[j] = x.f[i] THEN values[CHOOSE j \in 1..Len(names) : names[j] = x.f[i]]
              ELSE x.v[i]]]
NtAsdict(x) ==
  IF ~(x.t = "tuple" /\ "f" \in DOMAIN x) THEN NoAttribute(x, "_asdict")
  ELSE PyDict([i \in 1..Len(x.f) |-> PyStr(x.f[i])], x.v)
MCopy(c) == IF c.t \in {"list", "dict", "set"} THEN Plain(c) ELSE NoAttribute(c, "copy")

MIndex(c, x) ==
  IF c.t \notin {"list", "tuple"} THEN NoAttribute(c, "index")
  ELSE IF \E i \in 1..Len(c.v) : Eq(c.v[i], x)
    THEN PyInt((CHOOSE i \in 1..Len(c.v) : Eq(c.v[i], x) /\ \A h \in 1..(i - 1) : ~Eq(c.v[h], x)) - 1)
  ELSE Err("ValueError", Repr(x) \o " is not in " \o c.t)

MCount(c, x) ==
  IF c.t \notin {"list", "tuple"} THEN NoAttribute(c, "count")
  ELSE PyInt(Cardinality({i \in 1..Len(c.v) : Eq(c.v[i], x)}))

=============================================================================
