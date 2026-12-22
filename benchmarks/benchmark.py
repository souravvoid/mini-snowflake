"""Measure Snowflake ID generation throughput and latency.

Run with: uv run python -m benchmarks.benchmark [--core-ids N] [--http-requests N]

Core generation and FastAPI HTTP requests are measured separately. HTTP uses
FastAPI's in-process TestClient (ASGI stack, no TCP/network, no Uvicorn), so
those numbers are not real-world network latency.
"""

from __future__ import annotations

import argparse
import math
import os
import platform
import time

from fastapi.testclient import TestClient

from app.core.generator import (
    DEFAULT_EPOCH_MS,
    DEFAULT_MAX_ROLLBACK_MS,
    SnowflakeGenerator,
)
from app.main import app, get_generator


def percentile_ns(sorted_samples: list[int], p: float) -> float:
    """Nearest-rank percentile: smallest sample with >= p% of samples <= it."""
    if not sorted_samples:
        raise ValueError("no latency samples")
    index = max(0, math.ceil(p / 100 * len(sorted_samples)) - 1)
    return float(sorted_samples[index])


def format_report(
    title: str, total_ids: int, elapsed_s: float, latencies_ns: list[int]
) -> str:
    """Render one benchmark section from raw nanosecond measurements."""
    ordered = sorted(latencies_ns)
    average_ms = (sum(ordered) / len(ordered)) / 1_000_000
    return "\n".join(
        [
            title,
            f"  Total IDs:       {total_ids:,}",
            f"  Elapsed:         {elapsed_s:.3f} s",
            f"  IDs/sec:         {total_ids / elapsed_s:,.0f}",
            f"  Average latency: {average_ms:.4f} ms",
            f"  p50 latency:     {percentile_ns(ordered, 50) / 1_000_000:.4f} ms",
            f"  p95 latency:     {percentile_ns(ordered, 95) / 1_000_000:.4f} ms",
            f"  p99 latency:     {percentile_ns(ordered, 99) / 1_000_000:.4f} ms",
            f"  Max latency:     {ordered[-1] / 1_000_000:.4f} ms",
        ]
    )


def benchmark_core(total_ids: int, worker_id: int) -> tuple[int, float, list[int]]:
    """Time each generate() call; zero persistence, real system clock."""
    generator = SnowflakeGenerator(worker_id)
    latencies_ns: list[int] = []
    previous = 0
    start = time.perf_counter()
    for _ in range(total_ids):
        call_start = time.perf_counter_ns()
        id_ = generator.generate()
        latencies_ns.append(time.perf_counter_ns() - call_start)
        if id_ <= previous:
            raise RuntimeError("core benchmark generated non-increasing IDs")
        previous = id_
    elapsed_s = time.perf_counter() - start
    return total_ids, elapsed_s, latencies_ns


def benchmark_http(requests: int, worker_id: int) -> tuple[int, float, list[int]]:
    """Time GET /id via in-process TestClient (one ID per request)."""
    benchmark_generator = SnowflakeGenerator(worker_id)
    app.dependency_overrides[get_generator] = lambda: benchmark_generator
    latencies_ns: list[int] = []
    previous = 0
    try:
        # Context manager reuses one AnyIO portal instead of starting one per request.
        with TestClient(app) as client:
            start = time.perf_counter()
            for _ in range(requests):
                call_start = time.perf_counter_ns()
                response = client.get("/id")
                latencies_ns.append(time.perf_counter_ns() - call_start)
                if response.status_code != 200:
                    raise RuntimeError(f"GET /id returned HTTP {response.status_code}")
                id_ = response.json()["id"]
                if id_ <= previous:
                    raise RuntimeError("HTTP benchmark generated non-increasing IDs")
                previous = id_
            elapsed_s = time.perf_counter() - start
    finally:
        app.dependency_overrides.clear()
    return requests, elapsed_s, latencies_ns


def cpu_model() -> str:
    """Return a human-readable CPU model, falling back to /proc/cpuinfo on Linux."""
    model = platform.processor()
    if model:
        return model
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return "unknown"


def environment_info(core_ids: int, http_requests: int) -> str:
    """Describe the host and benchmark configuration for reproducible results."""
    python = f"{platform.python_version()} ({platform.python_implementation()})"
    os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
    cpu = f"{cpu_model()}, cores: {os.cpu_count()}"
    config = (
        f"worker_id=0, epoch_ms={DEFAULT_EPOCH_MS}, "
        f"max_rollback_ms={DEFAULT_MAX_ROLLBACK_MS}, state_store=None"
    )
    return "\n".join(
        [
            "Environment:",
            f"  Python:        {python}",
            f"  OS:            {os_info}",
            f"  CPU:           {cpu}",
            f"  Config:        {config}",
            f"  Core IDs:      {core_ids:,}",
            f"  HTTP requests: {http_requests:,} (in-process TestClient, no network)",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--core-ids", type=int, default=1_000_000)
    parser.add_argument("--http-requests", type=int, default=5_000)
    args = parser.parse_args()
    if args.core_ids < 1 or args.http_requests < 1:
        parser.error("--core-ids and --http-requests must be >= 1")

    print(environment_info(args.core_ids, args.http_requests))
    print()
    core = benchmark_core(args.core_ids, worker_id=0)
    print(format_report("Core SnowflakeGenerator.generate() (no persistence)", *core))
    print()
    http = benchmark_http(args.http_requests, worker_id=0)
    print(format_report("FastAPI GET /id via in-process TestClient", *http))
    print()
    print("Latency includes perf_counter_ns() calls; HTTP excludes TCP/Uvicorn.")


if __name__ == "__main__":
    main()
