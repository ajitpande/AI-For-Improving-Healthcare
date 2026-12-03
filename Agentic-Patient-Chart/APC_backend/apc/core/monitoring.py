"""Monitoring (Layer F): counters and latency, exposed in Prometheus text format at /metrics."""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from contextlib import contextmanager


class Metrics:
    def __init__(self) -> None:
        self.counters: dict[str, float] = defaultdict(float)
        self.latency: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.Lock()

    def inc(self, name: str, value: float = 1.0) -> None:
        with self._lock:
            self.counters[name] += value

    @contextmanager
    def timer(self, name: str):
        t0 = time.perf_counter()
        try:
            yield
        finally:
            with self._lock:
                self.latency[name].append(time.perf_counter() - t0)

    def p95(self, name: str) -> float:
        xs = sorted(self.latency.get(name, []))
        return xs[int(0.95 * (len(xs) - 1))] if xs else 0.0

    def prometheus(self) -> str:
        lines = []
        for k, v in sorted(self.counters.items()):
            lines.append(f"apc_{k}_total {v}")
        for k in sorted(self.latency):
            lines.append(f'apc_latency_seconds{{op="{k}",quantile="0.95"}} {self.p95(k):.4f}')
            lines.append(f'apc_latency_seconds_count{{op="{k}"}} {len(self.latency[k])}')
        return "\n".join(lines) + "\n"


metrics = Metrics()
