"""Latency regression test against the real server over real WebSockets (bench harness).

Excluded from the default run (see pyproject addopts); run with `pytest -m perf`.
Needs requirements-bench.txt. Thresholds are deliberately generous so shared CI runners
don't flake; on a desktop the measured p99 is a few ms (docs/performance.md).
"""

import argparse

import pytest

pytest.importorskip("aiohttp")
pytest.importorskip("psutil")

pytestmark = pytest.mark.perf


def test_8_phones_p99_under_25ms():
    from bench.run import run_point

    args = argparse.Namespace(seconds=4.0, warmup=1.0, rate=60.0, workers=2, tls="http",
                              no_lobby=False, raw=False)
    p = run_point(8, args)
    a = p["apply_ms"]
    print("perf:", {k: p[k] for k in ("sent_per_s", "applied_per_s", "server_cpu_pct")}, a, p["ping_rtt_ms"])
    assert p["client_errors"] == 0, p["client_error_samples"]
    assert p["dropped"] == 0
    assert a["n"] > 1000
    assert a["p99"] < 25.0, a
    assert p["ping_rtt_ms"]["p99"] < 50.0
