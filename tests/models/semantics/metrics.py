"""Prometheus metric calls translate with the checks the client makes; the metrics themselves are no state."""

from typing import Literal

from prometheus_client import CollectorRegistry, Counter, Gauge

registry = CollectorRegistry()
CALLS = Counter("calls", "calls", ["outcome"], registry=registry)
PLAIN = Counter("plain", "plain", registry=registry)
LEVEL = Gauge("level", "level", registry=registry)
count = 0


def call(outcome: Literal["ok", "failed"], amount: Literal[-1, 0, 2]) -> None:
    global count
    CALLS.labels(outcome)
    CALLS.labels(outcome).inc()
    CALLS.labels(outcome=outcome).inc(amount)
    PLAIN.inc()
    LEVEL.set(amount)
    count = (count + 1) % 3


def invariant() -> bool:
    return count < 3
