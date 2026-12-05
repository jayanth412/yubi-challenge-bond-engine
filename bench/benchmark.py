"""Latency percentiles and batch throughput. Usage: python bench/benchmark.py"""

import json
import os
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from bondengine.api import parse_bond  # noqa: E402
from bondengine.service import handle_json, price_lines  # noqa: E402
from bondengine.yields import flow_set, price_from_yield, yield_from_price  # noqa: E402

SAMPLES = {r["id"]: r for r in json.loads((ROOT / "sample_data" / "portfolio.json").read_text())}


def percentiles(fn, n):
    fn()  # warm the caches
    times = []
    for _ in range(n):
        start = time.perf_counter()
        fn()
        times.append((time.perf_counter() - start) * 1e3)
    times.sort()
    return tuple(times[min(int(q * n), n - 1)] for q in (0.50, 0.95, 0.99))


def main():
    cpus = os.cpu_count()
    print(f"Python {platform.python_version()}, {platform.system()} {platform.machine()}, {cpus} CPUs")

    request = SAMPLES["fixed-semi-30360"]
    bond = parse_bond(request["bond"])
    settlement = parse_bond.__globals__["date"].fromisoformat(request["settlement"])
    flows = flow_set(bond, settlement)

    cases = [
        ("kernel: price from yield", lambda: price_from_yield(flows, 0.073), 20000),
        ("kernel: yield from price", lambda: yield_from_price(flows, 102.5), 10000),
    ]
    for name, key, extra, n in (
        ("request: price -> yields, risk (no curve)", "fixed-semi-30360", {"curve": None, "key_rates": False}, 2000),
        ("request: full curve analytics", "fixed-semi-30360", {"key_rates": False}, 500),
        ("request: + key-rate durations", "fixed-semi-30360", {}, 300),
        ("request: callable, 200-step lattice + OAS", "callable", {}, 30),
    ):
        text = json.dumps({**SAMPLES[key], **extra})
        assert handle_json(text)[0] == 200
        cases.append((name, lambda t=text: handle_json(t), n))

    print(f"{'operation':<44}{'p50 ms':>10}{'p95 ms':>10}{'p99 ms':>10}")
    for name, fn, n in cases:
        p50, p95, p99 = percentiles(fn, n)
        print(f"{name:<44}{p50:>10.4f}{p95:>10.4f}{p99:>10.4f}  (n={n})")

    base = {**SAMPLES["fixed-semi-30360"], "curve": None, "key_rates": False}
    lines = [json.dumps({**base, "price": 95 + (i % 1000) / 100}) for i in range(20000)]
    outputs = None
    for workers in sorted({1, 2, cpus}):
        start = time.perf_counter()
        result = price_lines(lines, workers)
        rate = len(lines) / (time.perf_counter() - start)
        assert outputs is None or result == outputs, "output depends on worker count"
        outputs = result
        print(f"batch, {workers} worker(s): {rate:,.0f} requests/s (outputs identical)")


if __name__ == "__main__":
    main()
