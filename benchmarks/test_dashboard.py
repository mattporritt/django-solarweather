"""Fast tests for generation and reporting. No database server required."""

import io
from contextlib import redirect_stderr
from unittest import TestCase
from unittest.mock import Mock, patch

from .dashboard import arguments, growth, percentiles, summarise
from .workload import EPOCH, database, midnight, samples


class BenchmarkTests(TestCase):
    def test_reject_configured_application(self):
        with patch("benchmarks.workload.settings", Mock(configured=True)), self.assertRaises(RuntimeError):
            with database():
                self.fail("Should refuse to start in an existing Django app")

    def test_default_cadences(self):
        args = arguments([])
        self.assertEqual(args.clients, [1, 4])
        for day in (1, 31, 365):
            self.assertEqual(len(samples(EPOCH, midnight(day), args.solar)), day * 4320)
            self.assertEqual(len(samples(EPOCH, midnight(day), args.weather)), day * 1440)

    def test_melbourne_dst(self):
        # 6 April and 5 October 2025
        self.assertEqual(midnight(96) - midnight(95), 25 * 3600)
        self.assertEqual(midnight(278) - midnight(277), 23 * 3600)

    def test_batch_boundaries_preserve_source_clock(self):
        left = samples(EPOCH, EPOCH + 60, 17)
        right = samples(EPOCH + 60, EPOCH + 360, 17)
        self.assertEqual([*left, *right], list(range(EPOCH, EPOCH + 360, 17)))

    def test_input_limits(self):
        for argv in (["--clients", "4", "4"], ["--weather", "0"], ["--repeats", "99999"]):
            with self.subTest(argv=argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                arguments(argv)

    def test_nearest_rank(self):
        self.assertEqual(percentiles(list(range(100, 0, -1))), {"p50": 50, "p95": 95})

    def test_failed_requests_are_excluded_and_reported(self):
        row = dict(elapsed_ms=501, sql_ms=5, integration_ms=1, json_ms=2, queries=128, chart_rows=6,
                   raw_energy_rows=50, summary_rows=0, summary_ms=0, response_bytes=100)
        result = summarise([row, {"error": "missing data"}], "weather-live", "warm")
        self.assertEqual(result["failures"], 1)
        self.assertEqual(result["metrics"]["elapsed_ms"]["p95"], 501)
        self.assertEqual(result["metrics"]["chart_rows"]["p95"], 6)
        self.assertEqual(len(result["misses"]), 3)

    def test_growth_threshold(self):
        def day(ms):
            warm = {"metrics": {"elapsed_ms": {"p95": ms}}}
            return {"requests": {"test": {"warm": warm}}}

        self.assertEqual(growth({1: day(10)}), {})
        self.assertFalse(growth({1: day(10), 31: day(15)})["test"]["miss"])
        self.assertTrue(growth({1: day(10), 31: day(16)})["test"]["miss"])
