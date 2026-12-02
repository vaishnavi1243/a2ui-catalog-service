"""Prometheus text-format metrics, stdlib only.

Counters and one histogram live in memory (per process, reset on restart). Gauges (catalogues, versions, components,
readiness) are computed at scrape time from the live service. Label values are escaped per the exposition format.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Iterable

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

_HELP = {
    "catalog_http_requests_total": ("counter", "HTTP requests by method, route template and status code."),
    "catalog_http_request_duration_seconds": ("histogram", "HTTP request duration in seconds by method and route template."),
    "catalog_auth_failures_total": ("counter", "Rejected authentication or authorisation attempts, by reason (missing, invalid, forbidden)."),
    "catalog_publishes_total": ("counter", "Successful publishes that created something new, by kind (catalogue_version, component)."),
    "catalog_conflicts_total": ("counter", "Write requests answered 409."),
    "catalog_audit_writes_total": ("counter", "Audit records written, by phase (pending, final, denied)."),
    "catalog_audit_failures_total": ("counter", "Audit records that could not be written, by phase."),
    "catalog_rate_limited_total": ("counter", "Write requests refused by the rate limit."),
    "catalog_body_too_large_total": ("counter", "Requests refused because the body exceeded the limit."),
    "catalog_unhandled_errors_total": ("counter", "Requests that ended in an unhandled error (answered 500 or 503)."),
    "catalog_catalogues": ("gauge", "Catalogues served."),
    "catalog_versions": ("gauge", "Published catalogue versions, by catalogue."),
    "catalog_components": ("gauge", "Components in the live catalogue, by catalogue."),
    "catalog_ready": ("gauge", "1 when /ready answers 200, else 0."),
}


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _labels(names: tuple[str, ...], values: tuple[str, ...]) -> str:
    if not names:
        return ""
    return "{" + ",".join(f'{n}="{_escape(v)}"' for n, v in zip(names, values, strict=True)) + "}"


class Metrics:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, dict[tuple[str, ...], float]] = defaultdict(lambda: defaultdict(float))
        self._label_names: dict[str, tuple[str, ...]] = {}
        # (method, route) -> [bucket counts..., +Inf count], sum
        self._hist: dict[tuple[str, str], list[float]] = {}
        self._hist_sum: dict[tuple[str, str], float] = defaultdict(float)

    def inc(self, name: str, labels: dict[str, str] | None = None, amount: float = 1.0) -> None:
        labels = labels or {}
        with self._lock:
            self._label_names.setdefault(name, tuple(labels))
            self._counters[name][tuple(labels.values())] += amount

    def observe_request(self, method: str, route: str, status: int, seconds: float) -> None:
        self.inc("catalog_http_requests_total", {"method": method, "route": route, "status": str(status)})
        key = (method, route)
        with self._lock:
            counts = self._hist.setdefault(key, [0.0] * (len(DURATION_BUCKETS) + 1))
            for i, bound in enumerate(DURATION_BUCKETS):
                if seconds <= bound:
                    counts[i] += 1
            counts[-1] += 1
            self._hist_sum[key] += seconds

    def value(self, name: str, **labels: str) -> float:
        """Current value of one counter series (0 when never incremented); used by tests and diagnostics."""
        with self._lock:
            return self._counters.get(name, {}).get(tuple(labels.values()), 0.0)

    def total(self, name: str) -> float:
        with self._lock:
            return sum(self._counters.get(name, {}).values())

    def render(self, gauges: Iterable[tuple[str, dict[str, str], float]] = ()) -> str:
        lines: list[str] = []
        with self._lock:
            for name in sorted(self._counters):
                kind, text = _HELP.get(name, ("counter", name))
                lines += [f"# HELP {name} {text}", f"# TYPE {name} {kind}"]
                names = self._label_names[name]
                for values, amount in sorted(self._counters[name].items()):
                    lines.append(f"{name}{_labels(names, values)} {_number(amount)}")
            name = "catalog_http_request_duration_seconds"
            if self._hist:
                lines += [f"# HELP {name} {_HELP[name][1]}", f"# TYPE {name} histogram"]
                for (method, route), counts in sorted(self._hist.items()):
                    base = {"method": method, "route": route}
                    for bound, count in zip(DURATION_BUCKETS, counts, strict=False):
                        lines.append(f"{name}_bucket{_labels(('method', 'route', 'le'), (method, route, repr(bound)))} {_number(count)}")
                    lines.append(f"{name}_bucket{_labels(('method', 'route', 'le'), (method, route, '+Inf'))} {_number(counts[-1])}")
                    lines.append(f"{name}_sum{_labels(tuple(base), tuple(base.values()))} {_number(self._hist_sum[(method, route)])}")
                    lines.append(f"{name}_count{_labels(tuple(base), tuple(base.values()))} {_number(counts[-1])}")
        seen: set[str] = set()
        for gauge, labels, amount in gauges:
            if gauge not in seen:
                kind, text = _HELP[gauge]
                lines += [f"# HELP {gauge} {text}", f"# TYPE {gauge} {kind}"]
                seen.add(gauge)
            lines.append(f"{gauge}{_labels(tuple(labels), tuple(labels.values()))} {_number(amount)}")
        return "\n".join(lines) + "\n"


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(float(value))
