"""A redis.asyncio client backed by a fakeredis server as a stand-in: every command is I/O, the server is state.

Every command a client or pipeline sends goes through execute_command, immediate_execute_command
(a pipeline in WATCH mode) or execute (a pipeline's MULTI/EXEC or batch), so wrapping those three makes
each round trip one I/O point. Key expiry reads tla-py's logical clock.
"""

import copy
import functools
import heapq
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import redis.asyncio
import redis.exceptions
from fakeredis import FakeServer

from tla_py.determinism import clock
from tla_py.fingerprint import fingerprint
from tla_py.realcode import Access, Environment, Fault, Point, _wrap, current_access

# Commands that read or write only the keys they name and answer by those keys alone. Any other command (SCAN,
# FLUSHDB, EVAL, a blocking or random one, one tla-py doesn't know) may touch every key.
READS = frozenset(
    {
        "get", "mget", "exists", "strlen", "getrange", "getbit", "bitcount", "ttl", "pttl", "expiretime",
        "pexpiretime", "type", "hget", "hmget", "hgetall", "hkeys", "hvals", "hlen", "hexists", "hstrlen", "llen",
        "lrange", "lindex", "lpos", "scard", "sismember", "smismember", "smembers", "sinter", "sunion", "sdiff",
        "zcard", "zscore", "zmscore", "zrank", "zrevrank", "zrange", "zrevrange", "zrangebyscore",
        "zrevrangebyscore", "zcount", "watch", "unwatch",
    }
)  # fmt: skip
WRITES = frozenset(
    {
        "set", "setnx", "setex", "psetex", "getset", "getdel", "getex", "append", "setrange", "setbit", "incr",
        "incrby", "incrbyfloat", "decr", "decrby", "del", "unlink", "mset", "msetnx", "expire", "pexpire",
        "expireat", "pexpireat", "persist", "rename", "renamenx", "hset", "hmset", "hsetnx", "hdel", "hincrby",
        "hincrbyfloat", "lpush", "rpush", "lpushx", "rpushx", "lpop", "rpop", "lset", "linsert", "lrem", "ltrim",
        "rpoplpush", "lmove", "sadd", "srem", "smove", "zadd", "zincrby", "zrem", "zremrangebyscore",
        "zremrangebyrank",
    }
)  # fmt: skip

DEFAULT_FAULTS = (Fault(redis.exceptions.ConnectionError), Fault(redis.exceptions.TimeoutError, after=True))


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def _command(arguments: tuple[object, ...]) -> str:
    return " ".join(_text(argument) for argument in arguments)


# A pool with fewer connections than this may run out, and then one command fails because of another.
ENOUGH_CONNECTIONS = 50


def _note_command(client: redis.asyncio.Redis, arguments: tuple[object, ...], access: Access) -> None:
    word = _text(arguments[0]).lower()
    if word in WRITES:
        access.is_write = True
    elif word not in READS:
        access.whole = access.whole or f"redis {word.upper()}"
    if not all(isinstance(argument, str | bytes | int | float) for argument in arguments):
        # A bytearray, say, which other code can change before the command is sent.
        access.whole = access.whole or f"redis {word.upper()} of an object"
    if client.connection_pool.max_connections < ENOUGH_CONNECTIONS:
        access.whole = access.whole or "a redis client with few connections"


class _NotingItems(dict[bytes, object]):
    """A database's items, noting each key code looks up or changes, and any look at them all.

    tla-py itself reads them with dict's own methods, which note nothing.
    """

    def __init__(self, items: dict[bytes, object], place: tuple[str, int]) -> None:
        super().__init__(items)
        self.place = place

    def expires(self, key: object) -> bool:
        item = dict.get(self, key)
        if item is None or (item.expireat is not None and item.expireat < clock.moment):
            # It is gone for good: fakeredis only drops it once someone looks it up.
            return False
        # A key expires, or a field of the hash it holds does.
        return item.expireat is not None or bool(getattr(item.value, "_expirations", None))

    def _note(self, key: bytes) -> None:
        if (access := current_access()) is not None:
            access.keys[(*self.place, key)] = self
            access.reads_clock = access.reads_clock or self.expires(key)

    def _note_all(self) -> None:
        if (access := current_access()) is not None:
            access.whole = access.whole or "a look at every key of a redis server"

    def __getitem__(self, key: bytes) -> object:
        self._note(key)
        return super().__getitem__(key)

    def get(self, key: bytes, default: object = None) -> object:  # type: ignore[override]
        self._note(key)
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        self._note(key)  # type: ignore[arg-type]
        return super().__contains__(key)

    def __setitem__(self, key: bytes, value: object) -> None:
        super().__setitem__(key, value)
        self._note(key)

    def __delitem__(self, key: bytes) -> None:
        self._note(key)
        super().__delitem__(key)

    def __len__(self) -> int:
        # fakeredis compares the number of keys with that of the expiries it holds as it writes one.
        if (access := current_access()) is not None and not access.is_write:
            self._note_all()
        return super().__len__()


def _whole(name: str) -> Callable[..., object]:
    def call(self: _NotingItems, *arguments: object, **keywords: object) -> object:
        self._note_all()
        return getattr(dict, name)(self, *arguments, **keywords)

    return call


for _name in (
    "__iter__", "__reversed__", "__repr__", "__eq__", "__ne__", "__or__", "__ror__", "__ior__", "keys", "values",
    "items", "copy", "clear", "pop", "popitem", "setdefault", "update",
):  # fmt: skip
    setattr(_NotingItems, _name, _whole(_name))


@dataclass
class RedisServerState:
    """The contents of a fakeredis server behind one or more clients."""

    name: str
    server: FakeServer
    clients: list[redis.asyncio.Redis] = field(default_factory=list)
    initial: dict[int, dict[bytes, object]] = field(default_factory=dict)
    # The Lua scripts SCRIPT LOAD (or a registered script's first run) cached: EVALSHA behaves by them.
    initial_scripts: dict[str, object] = field(default_factory=dict)
    # Whether two servers that hold the same keys, made in another order, are the same state: only SCAN, KEYS and
    # the like can tell them apart.
    ignores_key_order: bool = False

    # Only what every supported fakeredis has: server.dbs, a database's _dict of items (each with a value and
    # an expireat) and its _watches. Newer releases also index expiries in _expiry_heap, rebuilt on restore.

    def tell_keys_apart(self, is_on: bool, *, ignores_order: bool) -> None:
        self.ignores_key_order = ignores_order
        for client in self.clients:
            # fakeredis makes a database when a client first uses it.
            self.server.dbs[client.connection_pool.connection_kwargs.get("db", 0)]
        for index, database in self.server.dbs.items():
            items = dict(dict.items(database._dict))
            database._dict = _NotingItems(items, (self.name, index)) if is_on else items

    def watchers(self) -> frozenset[tuple[object, ...]]:
        return frozenset(
            (self.name, index, key, id(socket))
            for index, database in self.server.dbs.items()
            for key, sockets in database._watches.items()
            for socket in sockets
        )

    def capture(self) -> None:
        self.initial = {
            index: copy.deepcopy(dict(dict.items(database._dict))) for index, database in self.server.dbs.items()
        }
        self.initial_scripts = dict(self._scripts())

    def restore(self) -> None:
        for index in list(self.server.dbs):
            if index not in self.initial:
                del self.server.dbs[index]
        for index, items in self.initial.items():
            database = self.server.dbs[index]
            database._dict.clear()
            database._dict.update(copy.deepcopy(items))
            database._watches.clear()
            heap = getattr(database, "_expiry_heap", None)
            if isinstance(heap, list):
                heap[:] = [(item.expireat, key) for key, item in items.items() if item.expireat is not None]
                heapq.heapify(heap)
        scripts = self._scripts()
        scripts.clear()
        scripts.update(self.initial_scripts)
        for client in self.clients:
            # Connections from a discarded replay may hold WATCHes or a half-read reply.
            client.connection_pool.reset()

    def _live(self) -> list[tuple[int, list[tuple[bytes, object]]]]:
        now = clock.moment
        return [
            (
                index,
                [
                    (key, item)
                    for key, item in dict.items(database._dict)
                    if item.expireat is None or item.expireat >= now
                ],
            )
            for index, database in sorted(self.server.dbs.items())
        ]

    def _scripts(self) -> dict[str, object]:
        scripts = getattr(self.server, "script_cache", None)
        return scripts if isinstance(scripts, dict) else {}

    def key(self) -> object:
        contents = tuple(
            (index, tuple((key, _value_key(item.value), item.expireat) for key, item in self._ordered(index, items)))
            for index, items in self._live()
            if items
        )
        return (contents, tuple(sorted(self._scripts()))) if self._scripts() else contents

    def _ordered(self, index: int, items: list[tuple[bytes, object]]) -> list[tuple[bytes, object]]:
        # Only where a look at every key would be noticed.
        is_watched = isinstance(self.server.dbs[index]._dict, _NotingItems)
        return sorted(items, key=lambda item: item[0]) if self.ignores_key_order and is_watched else items

    def show(self) -> object:
        shown: dict[str, object] = {}
        for index, items in self._live():
            for key, item in items:
                name = _text(key) if index == 0 else f"{index}:{_text(key)}"
                value = _shown_value(item.value)
                if item.expireat is not None:
                    value = Expiring(value, item.expireat - clock.moment)
                shown[name] = value
        return shown

    def deadlines(self) -> Iterable[float]:
        # fakeredis drops a key once now is past its expiry, so the first moment it is gone is just after it.
        return [
            math.nextafter(item.expireat, math.inf)
            for _, items in self._live()
            for _, item in items
            if item.expireat is not None
        ]

    def key_object(self, value: object) -> object | None:
        if value is self.server or any(value is client for client in self.clients):
            return ("stand-in", self.name)
        if isinstance(value, redis.asyncio.client.Pipeline) and _server_of(value) is self.server:
            return self._pipeline_key(value)
        return None

    def owns(self, value: object) -> bool:
        return self.key_object(value) is not None

    def _pipeline_key(self, pipeline: redis.asyncio.client.Pipeline) -> object:
        socket = None if pipeline.connection is None else _socket_of(pipeline.connection)
        watches = () if socket is None else tuple(sorted(key for key, _database in socket._watches))
        notified = False if socket is None else socket._watch_notified
        stack = tuple(fingerprint(tuple(arguments)) for arguments, _options in pipeline.command_stack)
        return ("pipeline", self.name, pipeline.watching, pipeline.explicit_transaction, stack, watches, notified)


@dataclass(frozen=True)
class Expiring:
    """A value with a TTL, shown with the seconds it has left."""

    value: object
    seconds_left: float

    def __repr__(self) -> str:
        return f"{self.value!r} (ttl {self.seconds_left:g}s)"


def _socket_of(connection: object) -> object:
    """The fake socket behind a connection: it holds the WATCHed keys and whether one was written since."""
    if not hasattr(connection, "_sock"):
        raise TypeError(f"tla-py can't find the fake socket of a {type(connection).__qualname__}")
    socket = connection._sock
    if socket is not None and not (hasattr(socket, "_watches") and hasattr(socket, "_watch_notified")):
        raise TypeError(
            f"tla-py can't read the WATCH state of a {type(connection).__qualname__} on this fakeredis version"
        )
    return socket


def _server_of(client: object) -> object:
    return client.connection_pool.connection_kwargs.get("server")  # type: ignore[attr-defined]


def _value_key(value: object) -> object:
    values = getattr(value, "_values", None)
    if isinstance(values, dict):  # a hash: field order is what HGETALL returns
        return ("hash", tuple(values.items()), tuple(sorted(getattr(value, "_expirations", {}).items())))
    by_member = getattr(value, "_bylex", None)
    if isinstance(by_member, dict):  # a sorted set
        return ("zset", tuple(sorted(by_member.items())))
    return fingerprint(value)


def _shown_value(value: object) -> object:
    if isinstance(value, bytes):
        return _text(value)
    values = getattr(value, "_values", None)
    if isinstance(values, dict):
        return {_text(key): _text(item) for key, item in values.items()}
    by_member = getattr(value, "_bylex", None)
    if isinstance(by_member, dict):
        return {_text(key): score for key, score in by_member.items()}
    if isinstance(value, list | set):
        return type(value)(_text(item) for item in value)
    return value


def declare(
    client: redis.asyncio.Redis, faults: tuple[Fault, ...] | None, name: str, declared: Environment
) -> RedisServerState | None:
    """Wrap a fakeredis-backed client's round trips as I/O points; return a stand-in for a server not yet declared."""
    server = _server_of(client)
    if not isinstance(server, FakeServer):
        raise TypeError(
            "tla-py checks against a fakeredis server, not a live Redis: pass fakeredis.FakeAsyncRedis(server=...)"
        )
    for stand_in in declared.stand_ins:
        if isinstance(stand_in, RedisServerState) and stand_in.server is server:
            stand_in.clients.append(client)
            _wrap_client(client, faults or DEFAULT_FAULTS, stand_in.name, declared)
            return None
    _wrap_client(client, faults or DEFAULT_FAULTS, name, declared)
    return RedisServerState(name, server, [client])


def _wrap_client(client: redis.asyncio.Redis, faults: tuple[Fault, ...], name: str, declared: Environment) -> None:
    command = Point(
        f"{name}.execute_command",
        faults,
        True,
        on_loop=True,
        describe=lambda arguments, _: f"{name} {_command(arguments)}",
        note=functools.partial(_note_command, client),
    )
    client.execute_command = _wrap(command, client.execute_command)  # type: ignore[method-assign]
    declared.points.append(command)
    make_pipeline = client.pipeline

    def pipeline(*arguments: object, **keywords: object) -> redis.asyncio.client.Pipeline:
        created = make_pipeline(*arguments, **keywords)
        _wrap_pipeline(created, faults, name)
        return created

    client.pipeline = pipeline  # type: ignore[method-assign]


def _wrap_pipeline(pipeline: redis.asyncio.client.Pipeline, faults: tuple[Fault, ...], name: str) -> None:
    immediate = Point(
        f"{name}.immediate_execute_command",
        faults,
        True,
        on_loop=True,
        describe=lambda arguments, _: f"{name} {_command(arguments)}",
        note=functools.partial(_note_command, pipeline),
    )
    pipeline.immediate_execute_command = _wrap(immediate, pipeline.immediate_execute_command)  # type: ignore[method-assign]

    def describe_execute(_arguments: tuple[object, ...], _keywords: dict[str, object]) -> str:
        queued = "; ".join(_command(arguments) for arguments, _options in pipeline.command_stack)
        kind = "MULTI/EXEC" if pipeline.is_transaction or pipeline.explicit_transaction else "pipeline"
        return f"{name} {kind} [{queued}]"

    def note_execute(_arguments: tuple[object, ...], access: Access) -> None:
        for arguments, _options in pipeline.command_stack:
            _note_command(pipeline, tuple(arguments), access)
        # Whether the transaction runs depends on every key it watches.
        socket = None if pipeline.connection is None else _socket_of(pipeline.connection)
        for key, database in () if socket is None else socket._watches:  # type: ignore[attr-defined]
            database._dict.get(key)

    execute = Point(f"{name}.execute", faults, True, on_loop=True, describe=describe_execute, note=note_execute)
    pipeline.execute = _wrap(execute, pipeline.execute)  # type: ignore[method-assign]
    reset = Point(f"{name}.reset", (), True, is_quiet=True, on_loop=True)
    pipeline.reset = _wrap(reset, pipeline.reset)  # type: ignore[method-assign]
