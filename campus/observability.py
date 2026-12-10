"""Per-process Prometheus counters and controlled JSON application events."""

import json
import logging
from datetime import datetime, timezone
from threading import Lock, Thread
from time import monotonic, sleep


def log_event(logger, level, event, request_id, operation, result, instance):
    logger.log(
        level,
        json.dumps(
            {
                "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "level": logging.getLevelName(level),
                "event": event,
                "operation": operation,
                "result": result,
                "request_id": request_id,
                "instance": instance,
            },
            separators=(",", ":"),
        ),
    )


class RequestMetrics:
    # Each Compose replica runs exactly one Gunicorn worker.
    buckets = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5)

    def __init__(self):
        self.lock = Lock()
        self.requests = {}
        self.durations = [0] * len(self.buckets)
        self.total_time = 0.0
        self.total_count = 0

    def observe(self, route, status, duration):
        status_class = f"{status // 100}xx"
        with self.lock:
            key = (route, status_class)
            self.requests[key] = self.requests.get(key, 0) + 1
            self.total_count += 1
            self.total_time += duration
            for index, threshold in enumerate(self.buckets):
                if duration <= threshold:
                    self.durations[index] += 1

    def expose(self, ready, rooms):
        with self.lock:
            rows = [
                "# HELP campus_http_requests_total HTTP requests by route and status class.",
                "# TYPE campus_http_requests_total counter",
            ]
            rows.extend(
                f'campus_http_requests_total{{route="{route}",status="{status}"}} {count}'
                for (route, status), count in sorted(self.requests.items())
            )
            rows.extend(
                [
                    "# HELP campus_http_request_duration_seconds HTTP request latency.",
                    "# TYPE campus_http_request_duration_seconds histogram",
                ]
            )
            rows.extend(
                f'campus_http_request_duration_seconds_bucket{{le="{limit}"}} {count}'
                for limit, count in zip(self.buckets, self.durations)
            )
            rows.extend(
                [
                    f'campus_http_request_duration_seconds_bucket{{le="+Inf"}} {self.total_count}',
                    f"campus_http_request_duration_seconds_sum {self.total_time:.9f}",
                    f"campus_http_request_duration_seconds_count {self.total_count}",
                    "# HELP campus_ready Application can read the main database tables.",
                    "# TYPE campus_ready gauge",
                    f"campus_ready {int(ready)}",
                    "# HELP campus_rooms Total rooms recorded in the shared database.",
                    "# TYPE campus_rooms gauge",
                ]
            )
            if ready:
                rows.append(f"campus_rooms {rooms}")
        return "\n".join(rows) + "\n"


class DatabaseProbe:
    """Keep the last database sample available without waiting for DNS or SQL."""

    def __init__(self, sample, *, interval=2, max_age=8):
        self.sample = sample
        self.interval = interval
        self.max_age = max_age
        self.lock = Lock()
        self.worker = None
        self.rooms = None
        self.sampled_at = float("-inf")

    def snapshot(self):
        with self.lock:
            if self.worker is None:
                self.worker = Thread(
                    target=self._collect, name="campus-database-probe", daemon=True
                )
                self.worker.start()
            if monotonic() - self.sampled_at >= self.max_age:
                return None
            return self.rooms

    def _collect(self):
        while True:
            rooms = self.sample()
            with self.lock:
                self.rooms = rooms
                self.sampled_at = monotonic()
            sleep(self.interval)
