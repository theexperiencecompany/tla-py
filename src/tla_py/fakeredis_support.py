"""A redis.asyncio client backed by a fakeredis server as a stand-in: every command is I/O, the server is state.

Every command a client or pipeline sends goes through execute_command, immediate_execute_command
(a pipeline in WATCH mode) or execute (a pipeline's MULTI/EXEC or batch), so wrapping those three makes
each round trip one I/O point. Key expiry reads tla-py's logical clock.
"""

import copy
import heapq
import math
from collections.abc import Iterable
from dataclasses import dataclass, field

import redis.asyncio
import redis.exceptions
from fakeredis import FakeServer

from tla_py.fingerprint import fingerprint
from tla_py.realcode import Environment, Fault, Point, _wrap

DEFAULT_FAULTS = (Fault(redis.exceptions.ConnectionError), Fault(redis.exceptions.TimeoutError, after=True))


def _text(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def _command(arguments: tuple[object, ...]) -> str:
    return " ".join(_text(argument) for argument in arguments)


@dataclass
class RedisServerState:
    """The contents of a fakeredis server behind one or more clients."""

    name: str
    server: FakeServer
    clients: list[redis.asyncio.Redis] = field(default_factory=list)
    initial: dict[int, dict[bytes, object]] = field(default_factory=dict)
    # The Lua scripts SCRIPT LOAD (or a registered script's first run) cached: EVALSHA behaves by them.
    initial_scripts: dict[str, object] = field(default_factory=dict)

    # Only what every supported fakeredis has: server.dbs, a database's _dict of items (each with a value and
    # an expireat) and its _watches. Newer releases also index expiries in _expiry_heap, rebuilt on restore.

    def capture(self) -> None:
        self.initial = {index: copy.deepcopy(database._dict) for index, database in self.server.dbs.items()}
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
                heap[:] = [(item.expireat, key) for key, item in database._dict.items() if item.expireat is not None]
                heapq.heapify(heap)
        scripts = self._scripts()
        scripts.clear()
        scripts.update(self.initial_scripts)
        for client in self.clients:
            # Connections from a discarded replay may hold WATCHes or a half-read reply.
            client.connection_pool.reset()

    def _live(self) -> list[tuple[int, list[tuple[bytes, object]]]]:
        from tla_py.realcode import clock

        now = clock.now()
        return [
            (
                index,
                [(key, item) for key, item in database._dict.items() if item.expireat is None or item.expireat >= now],
            )
            for index, database in sorted(self.server.dbs.items())
        ]

    def _scripts(self) -> dict[str, object]:
        scripts = getattr(self.server, "script_cache", None)
        return scripts if isinstance(scripts, dict) else {}

    def key(self) -> object:
        contents = tuple(
            (index, tuple((key, _value_key(item.value), item.expireat) for key, item in items))
            for index, items in self._live()
            if items
        )
        return (contents, tuple(sorted(self._scripts()))) if self._scripts() else contents

    def show(self) -> object:
        from tla_py.realcode import clock

        shown: dict[str, object] = {}
        for index, items in self._live():
            for key, item in items:
                name = _text(key) if index == 0 else f"{index}:{_text(key)}"
                value = _shown_value(item.value)
                if item.expireat is not None:
                    value = Expiring(value, item.expireat - clock.now())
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
    )
    pipeline.immediate_execute_command = _wrap(immediate, pipeline.immediate_execute_command)  # type: ignore[method-assign]

    def describe_execute(_arguments: tuple[object, ...], _keywords: dict[str, object]) -> str:
        queued = "; ".join(_command(arguments) for arguments, _options in pipeline.command_stack)
        kind = "MULTI/EXEC" if pipeline.is_transaction or pipeline.explicit_transaction else "pipeline"
        return f"{name} {kind} [{queued}]"

    execute = Point(f"{name}.execute", faults, True, on_loop=True, describe=describe_execute)
    pipeline.execute = _wrap(execute, pipeline.execute)  # type: ignore[method-assign]
    reset = Point(f"{name}.reset", (), True, is_quiet=True, on_loop=True)
    pipeline.reset = _wrap(reset, pipeline.reset)  # type: ignore[method-assign]
