"""Expressions whose CPython result PyLib must reproduce exactly: generated over pools of receivers and arguments."""

import itertools

STRINGS = [
    "",
    " ",
    "a",
    "ab",
    " a b ",
    "a,b,,c",
    "Hello World",
    "x'y",
    'q"r',
    "a\\b",
    "__init__",
    "123",
    "-12",
    " +1_000 ",
    "1__0",
    "aaa",
    "AbC dEf",
    "they're bill's",
    "  12  ",
    "a-b_c",
]
SUBS = ["", "a", "b", "aa", ",", " ", "zz", "l", "World"]
INDICES = [None, 0, 1, -1, 2, -3, 5, -10, True]
OTHERS = [0, None, [1], ("a",), ("a", 1), {"a": 1}, {"x"}, (1, 2), [1, "a"], []]


def _lit(value: object) -> str:
    return repr(value)


def _str_cases() -> list[str]:
    cases = []
    for text in STRINGS:
        s = _lit(text)
        cases += [f"{s}.{name}()" for name in ("strip", "lstrip", "rstrip", "lower", "upper", "casefold", "swapcase")]
        cases += [f"{s}.{name}()" for name in ("capitalize", "title", "isdigit", "isdecimal", "isnumeric", "isalpha")]
        cases += [f"{s}.{name}()" for name in ("isalnum", "isspace", "isupper", "islower", "isidentifier", "isascii")]
        cases += [f"{s}.split()", f"{s}.rsplit()", f"{s}.split(None, 1)", f"{s}.rsplit(maxsplit=1)"]
        cases += [f"{s}.split(maxsplit=0)", f"int({s})", f"str({s})", f"repr({s})", f"len({s})", f"list({s})"]
        cases += [f"{s}.strip('a ')", f"{s}.rstrip('_s')", f"{s}.zfill(6)", f"{s}.center(9, '*')"]
        cases += [
            f"{s}.ljust(4)",
            f"{s}.rjust(8, '.')",
            f"{s}.center(8)",
            f"{s}.partition(',')",
            f"{s}.rpartition(' ')",
        ]
        cases += [f"{s}.removeprefix('a')", f"{s}.removesuffix('b ')", f"{s} < 'ab'", f"{s} >= 'Hello'"]
        cases += [f"sorted({s})", f"max({s})", f"{s} * 2", f"', '.join({s})", f"{s}.replace('', '-', 3)"]
        for sub in SUBS:
            t = _lit(sub)
            cases += [f"{t} in {s}", f"{s}.find({t})", f"{s}.rfind({t})", f"{s}.index({t})", f"{s}.rindex({t})"]
            cases += [f"{s}.count({t})", f"{s}.startswith({t})", f"{s}.endswith({t})", f"{s}.replace({t}, 'X')"]
            cases += [f"{s}.split({t})", f"{s}.rsplit({t}, 1)", f"{s}.partition({t})", f"{s}.replace({t}, '', 1)"]
        for start, end in itertools.product(INDICES[:6], INDICES[3:]):
            cases += [f"{s}[{_slice(start, end, None)}]", f"{s}.find('a', {start!r}, {end!r})"]
            cases += [f"{s}.startswith(('b', 'a'), {start!r}, {end!r})", f"{s}.count('a', {start!r}, {end!r})"]
        for step in (-1, 2, -2, 0):
            cases.append(f"{s}[::{step}]")
        for index in INDICES[1:]:
            cases.append(f"{s}[{index!r}]")
    for other in OTHERS:
        o = _lit(other)
        cases += [f"'ab'.strip({o})", f"'ab'.find({o})", f"'ab'.startswith({o})", f"'a,b'.split({o})"]
        cases += [f"'-'.join({o})", f"'ab'.replace({o}, 'x')", f"int({o})", f"str({o})", f"repr({o})"]
        cases += [f"'ab'[{o}]", f"({o}).lower()", f"({o}).strip()", f"'ab'.zfill({o})", f"{o} < 'a'"]
        cases += [f"'ab'.center(5, {o})", f"'ab'.count({o})", f"'ab'.partition({o})", f"({o})[1:]"]
    return cases


def _slice(start: object, end: object, step: object) -> str:
    parts = ["" if part is None else repr(part) for part in (start, end, step)]
    return ":".join(parts[:2]) if step is None else ":".join(parts)


def _format_cases() -> list[str]:
    cases = []
    values = [0, 7, -1234, 1234567, True, False, "ab", "", None, [1, "a"], ("x",), {"k": "v"}, {"s"}, set()]
    specs = [
        "",
        ">5",
        "<4",
        "^6",
        "*^7",
        "05",
        "+",
        " ",
        ",",
        "_",
        "=+8",
        "d",
        "s",
        "-<3",
        "010,",
        "x",
        "X",
        "02X",
        "o",
        ">6b",
        ",x",
    ]
    for value, spec in itertools.product(values, specs):
        cases.append(f"f'{{ {value!r} :{spec}}}'")
        cases.append(f"'<{{:{spec}}}>'.format({value!r})")
    for value in values:
        cases += [f"f'{{ {value!r} !r}}'", f"f'{{ {value!r} !s:>4}}'", f"'{{0}}-{{0!r}}-{{x}}'.format({value!r}, x=1)"]
    cases += ["'{} {}'.format(1)", "'{a}'.format(b=1)", "'{0}{1}'.format('a', 'b')", "'{{}}{}'.format(2)"]
    return cases


def _builtin_cases() -> list[str]:
    lists = ["[]", "[3, 1, 2]", "['b', 'a', 'B']", "[1, 'a']", "[(1, 'b'), (1, 'a'), (0, 'c')]", "[True, 0, 2]"]
    cases = []
    for items in lists:
        cases += [f"sorted({items}, reverse=True)", f"sorted({items}, key=lambda x: -1 if x else 0)"]
        cases += [f"sorted({items}, key=str)", f"sorted({items}, key=repr, reverse=True)"]
        cases += [f"max({items}, default=None)", f"min({items}, key=str, default=-1)", f"max({items}, key=len)"]
        cases += [f"list(enumerate({items}))", f"list(enumerate({items}, 1))", f"list(zip({items}, 'xyz'))"]
        cases += [f"list(reversed({items}))", f"dict(zip({items}, {items}))", f"[i for i, _ in enumerate({items})]"]
        cases += [f"isinstance({items}, list)", f"isinstance({items}[0], (int, str))" if items != "[]" else "0"]
    for value in ["1", "True", "'a'", "None", "[1]", "(1,)", "{1: 2}", "{1}", "frozenset()", "-3"]:
        cases += [f"isinstance({value}, int)", f"isinstance({value}, (str, type(None)))", f"isinstance({value}, bool)"]
        cases += [f"isinstance({value}, (list, tuple, dict, set, frozenset))", f"isinstance({value}, object)"]
        cases += [f"ord({value})", f"chr({value})", f"divmod({value}, 3)", f"divmod(7, {value})", f"pow({value}, 2)"]
        cases += [f"round({value})", f"max({value}, 2)", f"min(2, {value}, key=str)", f"dict({value})"]
    cases += ["dict([('a', 1), ('b', 2)], c=3)", "dict(a=1, a2=2)", "dict([(1, 2, 3)])", "dict([[1, 2]])"]
    cases += ["chr(65)", "chr(10)", "chr(-1)", "ord('ab')", "ord('')", "list(zip())", "list(zip([1], [2, 3], [4]))"]
    cases += ["sorted('bca', key=ord)", "max('a', 'b', key=ord)"]
    return cases


CASES = _str_cases() + _format_cases() + _builtin_cases()

CASES += [
    f"f'<{{ {value} :{spec}}}>'"
    for value in ("5", "-5", "1234", "True", "'ab'")
    for spec in (">05", "<05", "0=8,", "*=8,", "08,", "07,", "+09_", "^06")
]

JSON_VALUES = ["None", "[1, (2, 'x\"y')]", "{'b': 1, 'a': [True, None]}", "{1: None, True: False, None: 'n'}"]
JSON_VALUES += ["{(1,): 2}", "{'a': {1}}", "{'b': 1, 2: 3}", "'a\\\\b/'", "[]", "{}", "-5", "{'k': {'n': [{}]}}"]
CASES += [f"json.dumps({value})" for value in JSON_VALUES]
CASES += [f"json.dumps({value}, sort_keys=True)" for value in JSON_VALUES]
CASES += [f"json.dumps({value}, separators=(',', ':'))" for value in JSON_VALUES]

INTS = ["0", "5", "-6", "True", "False", "12", "-1"]
CASES += [f"{a} {op} {b}" for a in INTS for b in INTS for op in ("&", "|", "^", "<<", ">>")]
CASES += [f"~{a}" for a in INTS] + ["{1, 2} ^ {2, 3}", "{1} & {1, 2}", "'a' | 1", "2 >> 40", "1 << 20"]
CASES += [f"[1, 2] {op} {other}" for op in ("<", "<=", ">", ">=") for other in ("[1]", "[1, 'a']", "[2]", "(1,)")]
CASES += [
    f"{{1}} {op} {other}" for op in ("<", "<=", ">", ">=") for other in ("{1, 2}", "{1}", "set()", "frozenset({1})")
]

LINES = ["'a\\nb'", "'a\\r\\nb\\r'", "'\\n\\nx\\f'", "' \\t a\\tb \\n'", "'x\\ry\\n'", "''"]
# Every ASCII control character is a str a model may hold: \x0b and \x1c-\x1f are whitespace and line breaks too.
CONTROLS = ["'a\\x0bb\\x1c'", "'\\x1f x\\x00'", "'\\x07\\x7f\\x08'", "'\\x1d\\x1e\\x1e'"]


def _line_cases(text: str) -> list[str]:
    return [
        *(f"{text}.splitlines()", f"{text}.splitlines(True)", f"{text}.split()", f"{text}.strip()"),
        *(f"repr({text})", f"json.dumps({text})", f"{text}.isspace()", f"int({text} + '1')", f"ord({text}[:1])"),
        *(f"'\\n'.join([{text}, 'z'])", f"{text}.rsplit(None, 1)", f"{text}.title()", f"chr(10) + {text}"),
    ]


CONTROL_CASES = ["chr(0)", "chr(11)", "chr(127)", "'\\x00' < 'a'", "re.escape('\\x0b\\x00')", "'\\x00a'.find('a')"]
CONTROL_CASES += [case for text in CONTROLS for case in _line_cases(text)]
CASES += [case for text in LINES for case in _line_cases(text)] + CONTROL_CASES

# A character past ASCII the program holds gets a stand-in control: U+FFFD, as tinycss2 writes for NUL.
WIDE = ["'\\ufffd'", "'a\\ufffdb'", "'\\u2014 x'"]
WIDE_CASES = [
    "chr(65533)",
    "ord('\\ufffd')",
    "'\\ufffd' < 'a'",
    "'a' < '\\u2014'",
    "'\\x00'.replace('\\x00', '\\ufffd')",
]
for w in WIDE:
    WIDE_CASES += [f"len({w})", f"repr({w})", f"json.dumps({w})", f"{w}.upper()", f"{w}.split()", f"{w}.isascii()"]
    WIDE_CASES += [f"{w}.find('b')", f"re.findall('.', {w})", f"re.sub('[^a]', '-', {w})", f"{w}.strip()", f"{w}[1:]"]
    WIDE_CASES += [f"re.findall('' + '[^ ]', {w})", f"{w}.isspace()", f"list({w})", f"f'<{{{w}}}>'"]
CASES += WIDE_CASES

BYTES = ["b''", "b'a/b'", "b' a,b '", "b'%41'"]
BYTES_CASES = ["'ab'.encode()", "'a b'.encode('utf-8', 'strict')", "'a'.encode('ASCII')", "'a'.encode(1)"]
for b in BYTES:
    BYTES_CASES += [f"len({b})", f"not {b}", f"{b} == b'a/b'", f"{b} < b'a'", f"{b} + b'z'", f"{b}[0]", f"{b}[1:]"]
    BYTES_CASES += [f"{b}[::-1]", f"b'a' in {b}", f"97 in {b}", f"300 in {b}", f"list({b})", f"repr({b})", f"str({b})"]
    BYTES_CASES += [f"{b}.strip()", f"{b}.rstrip(b'b')", f"{b}.split(b',')", f"{b}.split(b'/', 1)", f"{b}.rsplit(b',')"]
    BYTES_CASES += [f"b','.join([{b}, b'z'])", f"{b}.startswith(b'a')", f"{b}.endswith(b'b')", f"{b}.upper()"]
    BYTES_CASES += [f"{b}.replace(b'a', b'x')", f"{b}.find(b'b')", f"{b}.count(b'a')", f"{b}.decode()", f"{b}.lower()"]
    BYTES_CASES += [f"{b}.decode('ascii')", f"isinstance({b}, bytes)", f"isinstance({b}, str)", f"{b} + 'a'"]
    BYTES_CASES += [f"{b}.strip('a')", f"{b}.split('a')", f"{b}.find('a')", f"{b}.startswith('a')", f"{{{b}: 1}}[{b}]"]
    BYTES_CASES += [f"{b}[5]", f"{b}['a']", f"b','.join([{b}, 'a'])", f"{b}.replace('a', b'x')", f"{b} == '{b[2:-1]}'"]
CASES += BYTES_CASES

# Patterns the code builds at run time ('' + p is no constant to tla-py): PyLib compiles them when the call runs.
BUILT_PATTERNS = ["a", "a|b", "(a)(b)?", "a*?b", "[a-c]+", "[^a ]", "\\d+", "\\s", "\\w+", "^x", "x$", "(?m)^x"]
BUILT_PATTERNS += ["(?i)A", "(?s)x.", "x.", "a{2}", "a{1,2}?", "(?:ab)+", "\\.", "[\\]a-]", "a{", "b{1,}", "\\bx"]
BUILT_PATTERNS += ["\\Ax|x\\Z", "(?m)x$", "[\\s,]+", "(a|ab)(c|bcd)", "(?ms)^ +", "[0-9A-F]", "a+|c"]
BUILT_TEXTS = ["''", "'ab'", "'xa\\nx'", "' aab,b c '", "'XaBx'", "'a.b{'", "'ABC\\n'", "'abcd ac 0F'"]
BUILT_PATTERN_CASES = [
    case
    for pattern in BUILT_PATTERNS
    for text in BUILT_TEXTS
    for case in (
        f"re.findall('' + {pattern!r}, {text})",
        f"re.sub('' + {pattern!r}, '-', {text})",
        f"re.split('' + {pattern!r}, {text})",
        f"bool(re.match('' + {pattern!r}, {text}))",
        f"bool(re.fullmatch('' + {pattern!r}, {text}, re.I))",
    )
]
# What PyLib's compiler doesn't take: each is a gap, never a different answer.
BUILT_PATTERN_GAPS = [
    f"re.findall('' + {p!r}, 'ab')"
    for p in ("\\x41", "(?P<n>a)", "(", "a**", "*a", "a*", "(?x)a", "[b-a]", "b{,2}", "a+|")
]
CASES += BUILT_PATTERN_CASES[::5] + BUILT_PATTERN_GAPS

FLOATS = ["0.5", "-2.25", "3.0", "1e3", "0.125", "-7.5", "1/4", "5/2", "0.0", "0.375"]
NUMBERS = [*FLOATS, "2", "-3", "True", "0"]
for a in FLOATS:
    CASES += [f"{a}", f"str({a})", f"repr({a})", f"int({a})", f"round({a})", f"math.floor({a})", f"math.ceil({a})"]
    CASES += [f"-({a})", f"abs({a})", f"bool({a})", f"f'{{ {a} :.2f}}'", f"f'{{ {a} :>8.1f}}'", f"f'{{ {a} :.0%}}'"]
    CASES += [f"f'{{ {a} :+,.3f}}'", f"json.dumps([{a}])", f"{{{a}: 1}}.get(int({a}))", f"isinstance({a}, float)"]
    CASES += [f"float({a})", f"[{a}] * 2", f"sorted([{a}, 1, -1])", f"f'{{ {a} }}'"]
    for b in NUMBERS:
        CASES += [f"{a} {op} {b}" for op in ("+", "-", "*", "/", "//", "%", "<", "==", ">=")]
        CASES += [f"{b} {op} {a}" for op in ("/", "//", "%", "-")]
CASES += ["1 / 3", "7 / 2", "1 / 0", "1.0 / 0", "0.0 / -1", "0 * -1.5", "float('1.5')", "float([])", "float()"]
# float() of a str: CPython's grammar and its error, exactly; what a float only rounds to is a gap.
FLOAT_TEXTS = ["'1.5'", "' -2.25\\n'", "'+.5'", "'5.'", "'1e3'", "'1E+2'", "'2.5e-1'", "'1_0.2_5'", "'1e0_1'"]
FLOAT_TEXTS += ["'00.125'", "'0e-999'", "'1000000000e-9'", "'.0'", "'0'", "'7'", "'-0.0625'", "'\\t3\\x0c'"]
FLOAT_TEXT_ERRORS = ["''", "' '", "'.'", "'e5'", "'1e'", "'1e+'", "'.e1'", "'1_e1'", "'1_.5'", "'1._5'", "'_1'"]
FLOAT_TEXT_ERRORS += ["'1__0'", "'1.2.3'", "'0x10'", "'1e1.5'", "'--1'", "'+-1'", "'\\x1c5'", "'5 5'", "'in f'"]
FLOAT_TEXT_ERRORS += ["'\\ufffd'"]
FLOAT_TEXT_CASES = [f"float({t})" for t in FLOAT_TEXTS + FLOAT_TEXT_ERRORS] + ["float('2.5') + 1", "int(float('1e2'))"]
FLOAT_TEXT_GAPS = [f"float({t})" for t in ("'0.1'", "'inf'", "'-Infinity'", "'nan'", "'-0'", "'1e10'", "'1e400'")]
FLOAT_TEXT_GAPS += [f"float({t})" for t in ("'1234567890'", "'1e-999'", "'3e-13'")]
CASES += FLOAT_TEXT_CASES + FLOAT_TEXT_GAPS
CASES += ["f'{1/3:.2f}'", "f'{5:.2f}'", "f'{5:.1}'", "f'{2.5:e}'", "f'{0.1:.2f}'", "round(2.5)", "round(-0.5)"]
CASES += [f"{a} ** {b}" for a in ("2", "-3", "0", "0.5", "-1.5", "True") for b in ("0", "3", "-2", "0.5", "False")]

DELTAS = ["timedelta(days=1, hours=2)", "timedelta(seconds=-1)", "timedelta(minutes=90, microseconds=5)", "timedelta()"]
DELTAS += ["timedelta(weeks=1, milliseconds=1500)", "timedelta(days=-2, seconds=30)", "timedelta(hours=1)"]
TIMES = ["datetime.datetime(2026, 2, 28, 23, 30)", "datetime.datetime(2024, 2, 29, tzinfo=UTC)"]
TIMES += ["datetime.datetime(1999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc)", "datetime.datetime(2026, 1, 1)"]
for delta in DELTAS:
    CASES += [f"str({delta})", f"repr({delta})", f"{delta}.days", f"{delta}.seconds", f"{delta}.total_seconds()"]
    CASES += [
        f"-{delta}",
        f"abs({delta})",
        f"{delta} * 3",
        f"{delta} // 4",
        f"bool({delta})",
        f"{delta} < timedelta(0)",
    ]
    CASES += [f"{delta} + {other}" for other in DELTAS[:3]] + [f"{delta} - timedelta(hours=1)", f"{delta} == {delta}"]
    for time in TIMES:
        CASES += [f"({time} + {delta}).isoformat()", f"str({time} - {delta})", f"repr({time} + {delta})"]
for time in TIMES:
    CASES += [f"{time}.isoformat()", f"{time}.isoformat(' ')", f"str({time})", f"repr({time})", f"{time}.year"]
    CASES += [f"{time}.strftime('%Y-%m-%d %H:%M:%S.%f %a %A %b %B %p %I %j %y %z %Z %%')", f"{time}.weekday()"]
    CASES += [f"{time}.replace(tzinfo=UTC).isoformat()", f"{time}.replace(day=30)", f"{time}.timestamp()"]
    CASES += [f"{time}.tzinfo", f"{time}.month + {time}.day", f"{time}.isoweekday()", f"{time}.strftime('%e')"]
    CASES += [f"{time} - {other}" for other in TIMES] + [f"{time} < {other}" for other in TIMES]
    CASES += [f"{time} == {other}" for other in TIMES] + [f"isinstance({time}, datetime.date)"]
CASES += ["datetime.datetime(2026, 2, 29)", "datetime.datetime(0, 1, 1)", "datetime.datetime(2026, 13, 1)"]
CASES += ["datetime.datetime(2026, 1, 1, 24)", "datetime.datetime('2026', 1, 1)", "timedelta(days='1')"]
CASES += ["timedelta(days=1) // 0", "timedelta(days=10**9)", "datetime.datetime(9999, 12, 31) + timedelta(days=1)"]
CASES += ["datetime.datetime(2026, 1, 1, tzinfo=1)", "str(timezone.utc)", "repr(UTC)", "timedelta(days=1) * 1.5"]


PATTERNS = [r"a+b", r"(\w+)@(\w+)\.com", r"^\s*(\d+)-(\d+)?$", r"(?i)HELLO|wor(ld)?", r"[^,]+", r"(?P<k>\w)=(?P<v>\d*)"]
PATTERNS += [r"a.c", r"x*?y", r"\bis\b", r"(a|ab)(c|bcd)(d*)", r"[A-Z][a-z]{1,3}", r"\$\d+(\.\d\d)?"]
SUBJECTS = ["aab ab b", "me@site.com, you@x.com", " 12-34", "hello World", "a,b,,c", "k=1 j= m=22"]
SUBJECTS += ["abc a\nc", "xxy y", "this is it", "abcd", "Hello Wonderful Abcde", "$5 $12.50 $"]
for pattern in PATTERNS:
    for subject in SUBJECTS:
        for how in ("search", "match", "fullmatch"):
            CASES.append(f"bool(re.{how}({pattern!r}, {subject!r}))")
        CASES += [f"re.findall({pattern!r}, {subject!r})", f"re.sub({pattern!r}, '<\\\\g<0>>', {subject!r})"]
        CASES += [f"re.split({pattern!r}, {subject!r})", f"re.sub({pattern!r}, '#', {subject!r}, count=1)"]
        CASES += [f"re.search({pattern!r}, {subject!r}).group(0)", f"re.search({pattern!r}, {subject!r}).groups()"]
        CASES += [f"re.search({pattern!r}, {subject!r}).span()", f"re.match({pattern!r}, {subject!r}).group(1)"]
CASES += [f"re.escape({text!r})" for text in ("a.b*c", "x y\t\n", "#&~-", "plain")]
CASES += ["re.sub(r'(\\w)(\\w)', r'\\2\\1', 'abcd')", "re.findall(r'(a)(b)?', 'ab a')", "re.search('a', 1)"]
CASES += ["dict.fromkeys('aba')", "dict.fromkeys([1, True, 2], 0)", "dict.fromkeys([[1]])", "dict.fromkeys(3)"]
CASES += [
    f"type({value}).__name__" for value in ("1", "True", "'a'", "None", "[1]", "(1,)", "{1: 2}", "{1}", "range(2)")
]
CASES += ["type(ValueError('x')).__qualname__", "type({}.keys()).__name__", "type(frozenset()).__name__"]
CASES += [
    "re.sub('a+', 'b' if len('x') else '', 'caab')",
    "re.sub('a', ''.join(['<', '>']), 'aa', 1)",
    "re.sub('a', 3 * 'z', 'xa')",
]
CASES = list(dict.fromkeys(CASES))
