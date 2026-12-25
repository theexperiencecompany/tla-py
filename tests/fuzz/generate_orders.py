"""Generate random async models whose steps share state in every way two steps can, or in none.

Every model talks to a Redis stand-in, as orders are only skipped between calls to one. In a third of them one request
changes something, waits and changes it back, while another looks at it: something of each kind of state tla-py
keeps (STATE). In others a request cancels its own tasks while they wait, or a rule watches what two requests only set
for a moment. The rest mix all of it. The search that skips orders and the one that takes them all must say the same
about each model.
"""

import random
import re
from collections.abc import Callable

HEADER = """import asyncio
import contextlib
import contextvars
import random
import time
import uuid
from typing import Literal

import fakeredis
from redis.exceptions import RedisError, WatchError

import tests.fuzz.orders_app as app
import tla_py as tla

server = fakeredis.FakeServer()
r = fakeredis.FakeAsyncRedis(server=server, decode_responses=True)


class Store:
    def __init__(self) -> None:
        self.data: dict[str, int] = {}

    async def get(self, k: str) -> int:
        return self.data.get(k, 0)

    async def put(self, k: str, v: int) -> None:
        self.data[k] = v % 3

    def note(self, k: str) -> None:
        self.data[k] = (self.data.get(k, 0) + 1) % 3


class Shelf:
    def __init__(self) -> None:
        self.items: list[int] = []


store = Store()
ledger: list[int] = []
book: dict[str, int] = {}
marks: set[int] = set()
shelf = Shelf()
tla.environment(r, store)
tla.state(ledger, name="ledger")
tla.state(book, name="book")
tla.state(marks, name="marks")
tla.state(shelf, name="shelf")
tla.state(app.items, app.by_name, app.service)
note = contextvars.ContextVar("note", default=())
START = 1_767_225_600.0
lock = asyncio.Lock()
slots = asyncio.Semaphore(1)
ready = asyncio.Event()
inbox: asyncio.Queue = asyncio.Queue()
n = 0
flag = False
is_first_under_way = False
running = 0
counts: dict[str, int] = {}
baskets: dict[str, list[int]] = {}
things: dict[str, object] = {}


class Limits:
    most = 0
    names: list[str] = []


def _peek(key: str) -> str | None:
    return tla.peek(r.get(key))


async def _touch(key: str) -> None:
    global n
    await r.incr(key)
    n = (n + 1) % 4


async def _fail(key: str) -> None:
    if await r.get(key) is None:
        raise LookupError(key)


async def _claim(key: str, was_made: bool) -> None:
    try:
        await r.set(key, "1")
    except asyncio.CancelledError:
        # Cancelled while it waited, the call was made or it wasn't.
        if (await r.get(key) is not None) is was_made:
            await r.set("bad", "1")
        raise


async def _end(task: asyncio.Future) -> None:
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


async def _change_note(key: str) -> None:
    await r.get(key)
    note.get().append(1)
    await r.get(key)
    note.get().clear()


async def _set_note(key: str) -> None:
    await r.get(key)
    note.set([1])
    await r.get(key)
    note.set([])


async def _look_at_note(key: str, was_changed: bool) -> None:
    await r.get(key)
    if bool(note.get()) is was_changed:
        await r.set("bad", "1")


def _all(seen=[]):
    return seen


def _counting():
    def seen(*names, all_names=[].copy()):
        all_names.extend(names)
        return all_names

    return seen


def _turns():
    for name in (1, 2, 3):
        yield name


async def _take_turn(turns: object, key: str) -> None:
    await r.get("x")
    mine = next(turns)
    await r.set(key, mine)
"""

# K and J are redis keys, V a number. The key 'bad' is only written once a request saw what it shouldn't.
KEYS = [
    "await r.set(K, '1')\nawait r.delete(K)",
    "if await r.get(K) is not None:\n    await r.set('bad', '1')",
    "if await r.get(K) is None:\n    await r.set(K, '1')\n    if await r.incr(J) == 2:\n"
    "        await r.set('bad', '1')",
    "await r.set(K, '1', nx=True)",
    "await r.set(K, 'V')",
    "got = await r.get(K)\nif got == '1':\n    await r.set(J, '2')",
    "await r.incr(K)",
    "await r.delete(K)",
    "if not await r.set(K, '1', nx=True):\n    return",
    "got = int(await r.get(K) or 0)\nawait r.set(K, got + 1)",
    "await r.hset('h' + K, 'f', 'V')\ngot = await r.hgetall('h' + K)",
    "await r.rpush('l' + K, 'V')\ngot = await r.lrange('l' + K, 0, -1)\nif len(got) > 1:\n    await r.set(J, '2')",
    "await r.mset({K: '1', J: '2'})",
    "got = await r.mget(K, J)\nif got[0] == got[1]:\n    await r.incr(J)",
    "try:\n    await r.set(K, '1')\nexcept RedisError:\n    await r.delete(J)",
    "for step in range(V + 1):\n    await r.set(f'{K}{step}', '1')",
]
EXPIRY = [
    "await r.set(K, '1', ex=60)",
    "await r.expire(K, 30)",
    "if await r.ttl(K) > 0:\n    n = 2",
    "await r.set(K, '1', ex=60)\nif await r.get(K) is None:\n    await r.set('bad', '1')",
    "if not await r.set(K, '1', nx=True, ex=60):\n    return\nawait r.incr(J)",
]
MODULE = [
    "n = (n + 1) % 4",
    "flag = not flag",
    "if n == V:\n    flag = True",
    "before = n\nawait r.get(K)\nn = (before + 1) % 4",
    "before = n\nawait asyncio.sleep(0)\nn = (before + V) % 4",
    "counts[K] = (counts.get(K, 0) + 1) % 3",
    "n = V",
    "await r.get(K)\nbefore = n\nawait r.get(K)\nif before == V:\n    await r.set('bad', '1')",
    "await asyncio.sleep(0)\nif flag:\n    await r.set(K, '2')",
    "async with lock:\n    before = n\n    await asyncio.sleep(0)\n    n = (before + 1) % 4",
    "async with lock:\n    got = int(await r.get(K) or 0)\n    await r.set(K, got + 1)",
]
SHARED = [
    "basket = baskets.setdefault('b', [])\nawait asyncio.sleep(0)\nif len(basket) < 3:\n    basket.append(V)",
    "basket = baskets.setdefault('b', [])\nawait asyncio.sleep(0)\nbaskets.pop('b', None)\nawait asyncio.sleep(0)\n"
    "if len(basket) < 3:\n    basket.append(V)\nawait asyncio.sleep(0)\nn = len(basket) % 4",
    "basket = baskets.setdefault('b', [])\nawait r.get(K)\nn = len(basket)",
    "basket = baskets.setdefault('b', [])\nawait r.get(K)\nbasket.append(V)\nawait r.get(K)",
    "basket = baskets.pop('b', [])\nawait r.get(K)\nsize = len(basket)\nawait r.get(K)\nif size == 0:\n"
    "    await r.set('bad', '1')",
    "mine = [n]\nawait r.get(K)\nbaskets['b'] = mine\nawait r.get(K)\nmine.append(V)",
    "await store.put(K, V)",
    "got = await store.get(K)\nawait store.put(K, got + 1)",
    "store.note(K)",
    "if await store.get(K) == 1:\n    await r.set(J, '1')",
    "if len(ledger) < 3:\n    ledger.append(V)",
    "size = len(ledger)\nawait r.get(K)\nif len(ledger) == size and size < 3:\n    ledger.append(V)",
    "ledger.append(V)\nawait r.get(K)\nledger.clear()",
    "await r.get(K)\nif ledger:\n    await r.set('bad', '1')",
]
# Something of each kind of state: how one request changes it, how it changes it back, and how another sees it changed.
STATE = {
    "a Redis key": [
        ("await r.set('s', '1')", "await r.delete('s')", "await r.get('s') is not None"),
        ("await r.hset('h', 'f', '1')", "await r.hdel('h', 'f')", "await r.hlen('h') > 0"),
        ("await r.rpush('l', '1')", "await r.lpop('l')", "await r.llen('l') > 0"),
    ],
    "a variable": [
        ("n = 1", "n = 0", "n == 1"),
        ("flag = True", "flag = False", "flag"),
        ("counts['a'] = 1", "counts.pop('a', None)", "'a' in counts"),
    ],
    "a stand-in": [("await store.put('a', 1)", "await store.put('a', 0)", "await store.get('a') == 1")],
    "declared state": [
        ("ledger.append(1)", "ledger.clear()", "bool(ledger)"),
        ("book['a'] = 1", "book.clear()", "bool(book)"),
        ("marks.add(1)", "marks.clear()", "bool(marks)"),
        ("shelf.items.append(1)", "shelf.items.clear()", "bool(shelf.items)"),
    ],
    "another module": [
        ("app.items.append(1)", "app.items.clear()", "bool(app.items)"),
        ("app.by_name['a'] = 1", "app.by_name.clear()", "bool(app.by_name)"),
        ("app.service.jobs.append(1)", "app.service.jobs.clear()", "bool(app.service.jobs)"),
    ],
    "something only a name reaches": [
        ("app.count = 1", "app.count = 0", "app.count == 1"),
        ("Limits.most = 1", "Limits.most = 0", "Limits.most == 1"),
        ("Limits.names.append('a')", "Limits.names.clear()", "bool(Limits.names)"),
        ("_all().append(1)", "_all().clear()", "bool(_all())"),
    ],
    "a queue": [("inbox.put_nowait(1)", "if not inbox.empty():\n    inbox.get_nowait()", "not inbox.empty()")],
    "a lock": [
        ("await lock.acquire()", "lock.release()", "lock.locked()"),
        ("await slots.acquire()", "slots.release()", "slots.locked()"),
        ("ready.set()", "ready.clear()", "ready.is_set()"),
    ],
    "the clock": [("await r.set('s', '1', ex=60)", "await r.get('s')", "time.time() > START + 10")],
    "random numbers": [
        ("await r.set('id', uuid.uuid1().time)", "await r.get('id')", "uuid.uuid1().time < int(await r.get('id') or 0)")
    ],
    # Two tasks share these alone: a key shows only part of each, or shows it as another that is equal.
    "an object two tasks hold": [
        ("ValueError('a')", "thing.add_note('b')", "hasattr(thing, '__notes__')"),
        ("ValueError('a')", "thing.args = ('b',)", "thing.args == ('b',)"),
        ("(lambda: 0)", "thing.seen = 1", "hasattr(thing, 'seen')"),
        ("_counting()", "thing('b')", "bool(thing())"),
        ("[].append", "thing(1)", "bool(thing.__self__)"),
        ("type('Made', (), {'n': 0})", "thing.n = 1", "thing.n == 1"),
        ("asyncio.Event()", "thing.set()", "thing.is_set()"),
    ],
    # A request's own tasks share these: each request has a context of its own.
    "a context variable": [
        ("note.set([])\nawait asyncio.gather(_change_note(K), _look_at_note(J, V == 1))", "", ""),
        (
            "held = contextvars.copy_context()\nawait asyncio.gather(\n"
            "    asyncio.create_task(_set_note(K), context=held),\n"
            "    asyncio.create_task(_look_at_note(J, V == 1), context=held),\n)",
            "",
            "",
        ),
    ],
}
# How to tell from a model's code that it uses each.
USES = {
    "a Redis key": r"await r\.",
    "a variable": r"\b(n|flag|counts|running|baskets) ?(=|\[|\+=)",
    "a stand-in": r"\bstore\.",
    "declared state": r"\b(ledger|book|marks|shelf)\b",
    "another module": r"\bapp\.(items|by_name|service)",
    "something only a name reaches": r"\bLimits\b|_all\(\)|app\.count",
    "a queue": r"\binbox\.",
    "a lock": r"\b(lock|slots|ready)\b",
    "the clock": r"time\.time|ex=60|asyncio\.(sleep\(3|timeout|wait_for)|\.expire",
    "random numbers": r"uuid1|random\.",
    "an object two tasks hold": r"\bthing\b|baskets",
    "a context variable": r"_note\(",
    "a task cancelled while it waits": r"_claim\(",
}
WHOLE = [
    "n = await r.dbsize() % 4",
    "found = await r.keys('*')\nif found[:1] == [K]:\n    flag = True",
    "await r.set(K, '1')\nif (await r.keys('*'))[0] != K:\n    await r.set('bad', '1')",
    "await r.flushdb()",
    "found = [key async for key in r.scan_iter('*')]\nn = len(found) % 4",
    "await r.eval(\"return redis.call('incr', KEYS[1])\", 1, K)",
    "async with r.pipeline() as pipe:\n    pipe.incr(K)\n    pipe.get(J)\n    got = await pipe.execute()\n"
    "if got[1] == '1':\n    flag = True",
    "try:\n    async with r.pipeline() as pipe:\n        await pipe.watch(K)\n"
    "        got = int(await pipe.get(K) or 0)\n"
    "        pipe.multi()\n        pipe.set(K, got + 1)\n        await pipe.execute()\n"
    "except WatchError:\n    flag = True",
    "await r.rename(K, J)",
]
CLOCK = [
    "if time.time() > START + 10:\n    flag = True",
    "await asyncio.sleep(3)\nn = (n + 1) % 4",
    "try:\n    async with asyncio.timeout(5):\n        await r.incr(K)\nexcept TimeoutError:\n    n = 3",
    "await r.set(K, '1', ex=60)\nawait r.get(J)\nif time.time() > START:\n    await r.incr(J)",
    "await r.set(K, '1', ex=60)\nnow = time.time()\nawait r.get(J)\nif now > START:\n    await r.set('bad', '1')",
]
RANDOM = [
    "n = random.randrange(4)",
    "await r.set(random.choice('st'), '1')",
    "await r.get(K)\nn = uuid.uuid1().time % 4",
    "await r.get(K)\nawait r.set('id', uuid.uuid1().time)",
    "await r.get(K)\nmine = uuid.uuid1().time\nif mine < int(await r.get('id') or 0):\n    await r.set('bad', '1')",
]
WAITING = [
    "ready.set()",
    "await ready.wait()\nawait r.set(K, 'V')",
    "async with slots:\n    got = int(await r.get(K) or 0)\n    await r.set(K, got + 1)",
    "inbox.put_nowait(V)",
    "got = await inbox.get()\nawait r.set(K, got)",
    "while not flag:\n    await r.get(K)",
    "while True:\n    await r.get(K)",
    "while await r.get(K) is None:\n    pass\nawait r.set(J, 'V')",
]
TASKS = [
    "await asyncio.gather(_touch(K), _touch(J))",
    "child = asyncio.create_task(_touch(K))\nawait asyncio.sleep(0)\nchild.cancel()",
    "asyncio.create_task(_touch(K))",
    "await asyncio.gather(r.set(K, 'V'), r.get(J))",
    "turns = _turns()\nawait asyncio.gather(_take_turn(turns, K), _take_turn(turns, J))",
    "done, _ = await asyncio.wait(\n    {asyncio.create_task(_touch(K)), asyncio.create_task(_touch(J))},\n"
    "    return_when=asyncio.FIRST_COMPLETED,\n)\nn = len(done)",
    "try:\n    async with asyncio.TaskGroup() as group:\n        group.create_task(_touch(K))\n"
    "        group.create_task(_fail(J))\nexcept* LookupError:\n    flag = True",
    "try:\n    await asyncio.wait_for(r.incr(K), 5)\nexcept TimeoutError:\n    n = 3",
]
# Something that is only there for a moment, or late, and rules that see how two requests' moments meet. Some look at
# a key only once a flag is set, long after the first steps were judged by the keys the rules had read till then.
MOMENTS = [
    "await r.set(K, '1')",
    "for _ in range(V * 3):\n    await r.get('x')\nflag = True",
    "await r.set(K, '1')\nawait r.delete(K)",
    "await r.incr(K)\nawait r.get('x')\nawait r.delete(K)",
    "await r.get('x')\nawait r.set(K, '1', nx=True)\nawait r.delete(K)",
    "flag = True\nawait r.set(K, '1')\nflag = False\nawait r.delete(K)",
]
RULES_ON_TWO = [
    "_peek(K) is None or _peek(J) is None",
    "_peek(K) is None or _peek(J) is None",
    "not flag or _peek(K) is None",
    "not flag or _peek(K) is not None",
    "not flag or _peek(J) is not None",
]
# A task cancelled while its call waits: the call was made or it wasn't, and _claim looks which.
CANCELLED = [
    "child = asyncio.create_task(_claim(K, V == 1))\nawait r.get('x')\nawait _end(child)",
    "_, late = await asyncio.wait(\n    {asyncio.create_task(_claim(K, V == 1)), asyncio.create_task(r.get(J))},\n"
    "    return_when=asyncio.FIRST_COMPLETED,\n)\nfor child in [*late]:\n    await _end(child)",
    "both = asyncio.gather(_claim(K, V == 1), r.get('x'))\nawait r.get(J)\nawait _end(both)",
    "try:\n    async with asyncio.TaskGroup() as group:\n        group.create_task(_claim(K, V == 1))\n"
    "        group.create_task(_fail('x'))\nexcept* LookupError:\n    flag = True",
    "try:\n    async with asyncio.timeout(5):\n        await _claim(K, V == 1)\nexcept TimeoutError:\n    n = 3",
    "try:\n    await asyncio.wait_for(_claim(K, V == 1), 5)\nexcept TimeoutError:\n    n = 3",
]
ERRORS = [
    "if n == 3:\n    raise ValueError('three')",
    "if await r.get(K) == '2':\n    raise RuntimeError('two')",
    "if flag:\n    n = counts['missing']",
]
FAMILIES = [
    (KEYS, 40),
    (EXPIRY, 6),
    (MODULE, 14),
    (SHARED, 12),
    (WHOLE, 6),
    (CLOCK, 4),
    (RANDOM, 3),
    (WAITING, 8),
    (TASKS, 8),
    (CANCELLED, 2),
    (ERRORS, 6),
]  # fmt: skip
RULES = [
    "True",
    "True",
    "_peek(K) != '2'",
    "_peek(K) is None or _peek(J) is None",
    "_peek(K) is None or _peek(J) is not None",
    "_peek(K) is None or _peek(J) is not None",
    "not flag or _peek(K) is not None",
    "flag or _peek(K) is None",
    "n < 2 or _peek(K) == '1'",
    "_peek(K) != '1' or running > 0",
    "n != 3",
    "not (flag and n == 2)",
    "tla.peek(r.dbsize()) < 4",
    "tla.peek(r.keys('*'))[:1] != ['s']",
    "b's' not in server.dbs[0] or b't' not in server.dbs[0]",
    "store.data.get('s', 0) != 2",
    "len(ledger) < 2",
    "running < 2 or not flag",
    "inbox.qsize() < 2 or _peek(K) is None",
    "not ready.is_set() or _peek(K) != '1'",
]
SHARED_KEYS = ["'s'", "'t'"]
MAX_STATES = 1_500


def uses(source: str) -> list[str]:
    """The kinds of state a model's requests use, and whether one cancels a task that waits."""
    code = source.removeprefix(HEADER)
    return [kind for kind, pattern in USES.items() if re.search(pattern, code)]


def generate_orders(seed: int) -> tuple[str, dict[str, object]]:
    """Return the source of one random model and the settings to check it with."""
    rng = random.Random(seed)
    # How likely a key is one other requests use: in some models never, in some always.
    sharing = rng.choice([0.0, 0.2, 0.2, 0.5, 1.0])
    families = [family for family, _ in FAMILIES]
    weights = [weight for _, weight in FAMILIES]
    focus = rng.random()
    if focus < 0.3:
        families, weights = [KEYS], [1]
    elif focus < 0.6:
        # Two requests that do the same kind of thing to the same keys.
        families, weights, sharing = [rng.choice(families)], [1], 1.0
    # Some shapes are too rare among all these to count on, and most models of one that also does more are too large.
    shape = rng.choices(["any", "shares", "cancels", "tasks", "watched"], [38, 36, 12, 7, 7])[0]
    bodies: list[str] = []
    if shape == "shares":
        kind = rng.choice(list(STATE))
        bodies, sharing = _sharing_bodies(kind, rng), 0.0
    elif shape in ("cancels", "tasks"):
        # One request and its own tasks.
        families, weights = [CANCELLED if shape == "cancels" else TASKS, KEYS], [6, 1]
    elif shape == "watched":
        families, weights, sharing = [MOMENTS], [1], 0.0
    is_alone = shape in ("cancels", "tasks") or len(bodies) == 1
    count = 1 if is_alone else rng.choice([1, 2, 2, 2, 3]) if shape == "any" else 2
    # Requests that do nothing unless the first is under way only ever meet it half done.
    is_gated = count > 1 and rng.random() < (0.3 if shape == "any" else 0.5)
    lines = [HEADER]
    used: list[str] = []
    for index in range(count):
        has_user = rng.random() < 0.1
        own = [f"'a{index}'", f"'b{index}'"] if not has_user else ["f'a{user}'", "f'b{user}'"]

        def key(own: list[str] = own, has_user: bool = has_user) -> str:
            is_shared = rng.random() < sharing
            chosen = rng.choice(SHARED_KEYS if is_shared else own)
            if is_shared or not has_user:
                used.append(chosen)
            return chosen

        many = rng.choice([1, 1, 2]) if count < 3 else 1
        body = [] if bodies else [rng.choice(rng.choices(families, weights)[0]) for _ in range(many)]
        body = [line for item in bodies[index : index + 1] or body for line in _filled(item, rng, key).split("\n")]
        lines += ["", "", f"@tla.max_calls({2 if (count == 1 and not is_alone) or rng.random() < 0.15 else 1})"]
        lines += [f"async def act{index}({'user: Literal[1, 2]' if has_user else ''}) -> None:"]
        lines += ["    global n, flag, running, is_first_under_way"]
        if is_gated:
            lines += (
                ["    is_first_under_way = True"]
                if index == 0
                else ["    if not is_first_under_way:", "        return"]
            )
        if shape in ("any", "tasks") and rng.random() < 0.3:
            lines += ["    running += 1", "    try:", *("        " + line for line in body)]
            lines += ["    finally:", "        running -= 1"]
        else:
            lines += ["    " + line for line in body]
    if rng.random() < 0.15:
        lines += ["", "", "@tla.max_calls(1)", "def poke() -> None:", "    global n, flag"]
        lines += ["    n = (n + 1) % 4", "    flag = not flag"]
    if rng.random() < 0.05:
        lines += ["", "", "def flip() -> None:", "    global flag", "    flag = not flag"]

    def any_key() -> str:
        return rng.choice(used or SHARED_KEYS)

    rules = [_filled(rng.choice(RULES), rng, any_key) for _ in range(rng.choice([1, 1, 2]))]
    if any(re.search(r"'bad'|_claim\(|_look_at_note\(", line) for line in lines[1:]) and (
        shape in ("cancels", "shares") or rng.random() < 0.8
    ):
        rules = ["_peek('bad') is None"]
    if shape == "watched" and len(used) > 1:
        # Each statement takes a key for K and then one for J, of which these use the first.
        both = {"K": used[0], "J": used[-2]}
        rules = [re.sub(r"\b[KJ]\b", lambda found: both[found[0]], rng.choice(RULES_ON_TWO))]
    for index, rule in enumerate(rules):
        lines += ["", "", f"def rule{index}() -> bool:", f"    return {rule}"]
    if rng.random() < 0.08:
        lines += ["", "", "@tla.constraint", "def bounded() -> bool:", "    return n < 3"]
    settings: dict[str, object] = {
        "is_strict_throws": rng.random() < 0.1,
        "should_check_deadlock": rng.random() < 0.15,
        "crashes": rng.random() < 0.15,
        "max_states": MAX_STATES,
        "max_tasks": count if count > 1 else 2,
        # A call that fails leaves the same behind as one that is cancelled before it is made.
        "max_faults": 0 if shape == "cancels" else rng.choice([0, 0, 1]),
        "max_clock_steps": 1 if shape in ("cancels", "shares") else rng.choice([0, 1]),
    }
    return "\n".join(lines) + "\n", settings


def _sharing_bodies(kind: str, rng: random.Random) -> list[str]:
    """What the request that changes something does, and the one that looks at it; or one request with tasks of both."""
    change, undo, has_changed = rng.choice(STATE[kind])
    if not has_changed:
        return [change]
    looks_for_thing = ""
    if kind == "an object two tasks hold":
        change, undo = f"thing = things.setdefault('t', {change})\nawait r.get(K)\n{undo}", ""
        looks_for_thing = "if 't' not in things:\n    return\nthing = things.pop('t')\n"
    if kind == "something only a name reaches":
        # No replay puts it back, so the request does, however it ends.
        change, undo = f"try:\n    {change}\n    await r.get(K)\nfinally:\n    {undo}", ""
    waits = [rng.choice(["", "await r.get(K)\n", "await r.set(K, 'V')\nawait r.get(J)\n"]) for _ in range(3)]
    changes = f"{waits[0]}{change}\nawait r.get(K)" + (f"\n{undo}" if undo and rng.random() < 0.8 else "")
    looks = f"{looks_for_thing}{waits[1]}has_changed = {has_changed}\n{waits[2]}if has_changed is (V == 1):\n"
    return [changes, f"{looks}    await r.set('bad', '1')"]


def _filled(statement: str, rng: random.Random, key: Callable[[], str]) -> str:
    """The statement with its keys and number filled in, each one the same wherever it stands."""
    chosen = {"K": key(), "J": key(), "V": str(rng.randint(1, 2))}
    return re.sub(r"\b[KJV]\b", lambda found: chosen[found[0]], statement)
