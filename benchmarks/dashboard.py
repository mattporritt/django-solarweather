"""Run with python -m benchmarks.dashboard. See docs/benchmark.md."""

import argparse
import json
import math
import os
import platform
import re
import resource
import shlex
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from functools import wraps
from time import perf_counter
from unittest.mock import patch

import django
from django.core.cache import cache
from django.db import connection
from django.test import Client

from .workload import EPOCH, OUTPUT, SITE, database, ingest_wave, midnight, prepare, samples, seed

ENDPOINTS = ("weather-live", "weather-history", "solar-live", "solar-history")
CURRENT = threading.local()
# Match the original two-column chart SELECTs as well as their windowed replacement.
RAW_CHART_SELECT = re.compile(
    r'^SELECT "(?:weather_weatherdata|solar_solardata)"\."time_stamp" AS "time_stamp", '
    r'"(?:weather_weatherdata|solar_solardata)"\."'
    r'(indoor_temp|outdoor_temp|grid_power_usage_real|inverter_ac_power)" AS "\1" FROM '
)


def timed(function, key):
    @wraps(function)
    def measure(*args, **kwargs):
        row = getattr(CURRENT, "row", None)
        if row is None:
            return function(*args, **kwargs)
        begin, sql_before = perf_counter(), row["sql_ms"]
        try:
            return function(*args, **kwargs)
        finally:
            # The integration method evaluates a lazy queryset. Do not charge
            # cursor execution to both SQL and Python.
            row[key] += (perf_counter() - begin) * 1000 - (row["sql_ms"] - sql_before)
    return measure


@contextmanager
def instrumentation():
    from solar.solardata import SolarData
    from system import views

    def count_rows(rows, *args, **kwargs):
        def counted():
            for row in rows:
                if (measurement := getattr(CURRENT, "row", None)) is not None:
                    measurement["raw_energy_rows"] += 1
                yield row
        return integrate_raw(counted(), *args, **kwargs)

    integrate_raw = SolarData.integrate
    with ExitStack() as stack:
        stack.enter_context(patch.object(SolarData, "integrate", staticmethod(timed(count_rows, "integration_ms"))))
        stack.enter_context(patch.object(views, "JsonResponse", timed(views.JsonResponse, "json_ms")))
        try:
            from system import summaries
        except ImportError:
            pass  # The baseline application predates daily summaries.
        else:
            stack.enter_context(patch.object(summaries, "aggregate_period", timed(summaries.aggregate_period, "summary_ms")))
        yield


def request(barrier, endpoint, timestamp):
    dashboard, mode = endpoint.split("-")
    params = {"dashboard": dashboard, "history": int(mode == "history"), "timestamp": timestamp}
    row = CURRENT.row = dict(queries=0, sql_ms=0, integration_ms=0, json_ms=0, chart_rows=0,
                             raw_energy_rows=0, summary_rows=0, summary_ms=0)
    slowest = None

    def profile(execute, sql, params, many, context):
        nonlocal slowest
        start = perf_counter()
        result = execute(sql, params, many, context)
        elapsed = (perf_counter() - start) * 1000
        row["queries"] += 1
        row["sql_ms"] += elapsed
        if '"chart_bucket"' in sql or RAW_CHART_SELECT.match(sql):
            row["chart_rows"] += context["cursor"].rowcount
        if 'FROM "system_dailysummary"' in sql:
            row["summary_rows"] += context["cursor"].rowcount
        if sql.lstrip("(").startswith("SELECT") and (not slowest or elapsed > slowest[0]):
            slowest = (elapsed, sql, params)
        return result

    client = Client(raise_request_exception=False)
    barrier.wait()
    with connection.execute_wrapper(profile):
        start = perf_counter()
        response = client.get("/dataajax/", params)
        row["elapsed_ms"] = (perf_counter() - start) * 1000
    row.update(status=response.status_code, response_bytes=len(response.content))
    if response.exc_info:
        row["error"] = str(response.exc_info[1])
    elif response.status_code != 200 or response.headers["Content-Type"] != "application/json":
        row["error"] = "Missing dashboard data"
    else:
        metric = "indoor_temp" if dashboard == "weather" else "inverter_ac_power"
        field = "daily_max" if mode == "history" else "latest"
        if response.json().get(metric, {}).get(field) is None:
            row["error"] = f"Missing dashboard measurement: {metric}.{field}"
    return row, slowest


def explain(query):
    _, sql, params = query
    with connection.cursor() as cursor:
        cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + sql, params)
        plan = cursor.fetchone()[0]
    return {"sql": sql, "params": params, "plan": json.loads(plan) if isinstance(plan, str) else plan}


def percentiles(values):
    ordered = sorted(values)
    return {f"p{p}": round(ordered[math.ceil(len(values) * p / 100) - 1], 3) for p in (50, 95)}


def summarise(rows, endpoint, phase):
    errors = [row["error"] for row in rows if "error" in row]
    good = [row for row in rows if "error" not in row]
    metrics = {}
    if good:
        for key in ("elapsed_ms", "sql_ms", "integration_ms", "json_ms", "queries", "chart_rows",
                    "raw_energy_rows", "summary_rows", "summary_ms", "response_bytes"):
            metrics[key] = percentiles([row[key] for row in good])
    limit = 500 if phase == "warm" and endpoint.endswith("-live") else 2000
    misses = []
    if errors:
        misses.append(f"{len(errors)} failed responses")
    if good and metrics["elapsed_ms"]["p95"] > limit:
        misses.append(f"p95 > {limit} ms")
    if any(row["queries"] > 10 for row in good):
        misses.append("over 10 queries")
    return dict(count=len(rows), failures=len(errors), metrics=metrics, misses=misses, samples=rows)


def measure(pool, endpoint, clients, repeats, sources, t, step):
    results = {}
    slowest = None
    for phase in ("cold", "warm"):
        rows, writes = [], []
        for _ in range(repeats):
            if phase == "cold":
                cache.clear()
            barrier = threading.Barrier(clients + 1, timeout=30)
            futures = [pool.submit(request, barrier, endpoint, t) for _ in range(clients)]
            barrier.wait()
            wave_started = perf_counter()
            for name, (_, cadence, _) in sources.items():
                queries = 0

                def count_queries(execute, sql, params, many, context):
                    nonlocal queries
                    queries += 1
                    return execute(sql, params, many, context)

                started = perf_counter()
                with connection.execute_wrapper(count_queries):
                    count = ingest_wave(name, t, t + step, cadence)
                writes.append(dict(source=name, count=count, ms=(perf_counter() - started) * 1000,
                                   lag_ms=(perf_counter() - wave_started) * 1000, queries=queries))
            t += step
            for future in futures:
                row, query = future.result()
                rows.append(row)
                if query and (not slowest or query[0] > slowest[0]):
                    slowest = query
        results[phase] = summarise(rows, endpoint, phase)
        results[phase]["inserts"] = writes
        results[phase]["insert_lag_ms"] = percentiles([w["lag_ms"] for w in writes])
        if any(w["lag_ms"] >= sources[w["source"]][1] * 1000 for w in writes):
            results[phase]["misses"].append("insert lag exceeded a sample interval")
    return results, slowest, t


def postgres_io():
    # The server is dedicated to this replay. Counters are cumulative since
    # startup and can lag slightly, especially on PostgreSQL 14.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT blks_hit, blks_read, temp_bytes,
                   pg_wal_lsn_diff(pg_current_wal_insert_lsn(), '0/0')::bigint
            FROM pg_stat_database WHERE datname = current_database()
        """)
        return dict(zip(("pg_hits", "pg_reads", "pg_temp_bytes", "pg_wal_bytes"), cursor.fetchone()))


def index_inventory():
    """Sizes and scans for leaf indexes, rolled up by parent definition."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT parent_table.relname, parent_index.relname,
                   count(*), sum(pg_relation_size(child.inhrelid))::bigint, sum(stats.idx_scan)::bigint
            FROM pg_inherits AS child
            JOIN pg_index AS parent ON parent.indexrelid = child.inhparent
            JOIN pg_class AS parent_table ON parent_table.oid = parent.indrelid
            JOIN pg_class AS parent_index ON parent_index.oid = parent.indexrelid
            JOIN pg_stat_user_indexes AS stats ON stats.indexrelid = child.inhrelid
            WHERE parent.indrelid IN ('solar_solardata'::regclass, 'weather_weatherdata'::regclass)
            GROUP BY 1, 2 ORDER BY 1, 2
        """)
        fields = ('table', 'index', 'leaf_indexes', 'bytes', 'scans')
        return [dict(zip(fields, row)) for row in cursor.fetchall()]


def daily_peak_plans(timestamp):
    """Capture the same reporting operation on either side of a change."""
    from solar.solardata import SolarData
    from weather.weatherdata import WeatherData

    day = datetime.fromtimestamp(timestamp, SITE)
    parts = {'year': day.year, 'month': day.month, 'day': day.day}
    plans = {}
    for domain, report, metric in (
        ('solar', SolarData, 'inverter_ac_power'), ('weather', WeatherData, 'indoor_temp'),
    ):
        selects = []

        def capture(execute, sql, params, many, context):
            if sql.lstrip('(').startswith('SELECT'):
                selects.append((0, sql, params))
            return execute(sql, params, many, context)

        with connection.execute_wrapper(capture):
            report.get_max(metric, 'day', parts)
        report_sql = next((query for query in selects if "system_dailysummary" in query[1]), selects[0])
        plans[domain] = explain(report_sql)
    return plans


def run_day(args, sources, previous, day):
    stop = midnight(day)
    step = max(args.weather, args.solar)
    t = stop - step * len(ENDPOINTS) * len(args.clients) * args.repeats * 2
    print(f"Loading day {day}", flush=True)
    seed(sources, previous, t)
    result, plans = {}, {}
    io = postgres_io()
    before = resource.getrusage(resource.RUSAGE_SELF)
    with ThreadPoolExecutor(max_workers=max(args.clients)) as pool:
        for clients in args.clients:
            for endpoint in ENDPOINTS:
                key = f"{clients}/{endpoint}"
                metrics, query, t = measure(pool, endpoint, clients, args.repeats, sources, t, step)
                result[key] = metrics
                if query:
                    plans[key] = query
                for phase, detail in metrics.items():
                    print(day, key, phase, detail["metrics"].get("elapsed_ms"), detail["misses"], flush=True)
    after = resource.getrusage(resource.RUSAGE_SELF)
    usage = {
        "python_cpu_s": after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime,
        "python_peak_rss_bytes": after.ru_maxrss * (1 if sys.platform == "darwin" else 1024),
        "python_block_reads": after.ru_inblock - before.ru_inblock,
        "python_block_writes": after.ru_oublock - before.ru_oublock,
        **{key: value - io[key] for key, value in postgres_io().items()},
    }
    counts = {}
    for name, (_, cadence, _) in sources.items():
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT count(*) FROM {name}_{name}data")
            counts[name] = cursor.fetchone()[0]
        if counts[name] != len(samples(EPOCH, stop, cadence)):
            raise RuntimeError(f"{name} count mismatch")
    indexes = index_inventory()
    return dict(counts=counts, usage=usage, requests=result, indexes=indexes,
                plans={k: explain(v) for k, v in plans.items()}, daily_peak_plans=daily_peak_plans(stop - 1))


def growth(days):
    if 1 not in days or 31 not in days:
        return {}
    ratios = {}
    for key in days[1]["requests"]:
        try:
            first, last = (days[d]["requests"][key]["warm"]["metrics"]["elapsed_ms"]["p95"] for d in (1, 31))
        except KeyError:
            ratios[key] = {"status": "failed response"}
        else:
            ratios[key] = {"ratio": round(last / first, 3), "miss": last > first * 1.5}
    return ratios


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", nargs="+", type=int, choices=(1, 31, 365), default=[1, 31])
    parser.add_argument("--clients", nargs="+", type=int, choices=(1, 4), default=[1, 4])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--solar", type=int, default=20, help="solar interval in seconds")
    parser.add_argument("--weather", type=int, default=60, help="weather interval in seconds")
    parser.add_argument("--host-notes", default="unrestricted local run")
    parser.add_argument("--disable-cache", action="store_true", help="use Django DummyCache for every request")
    parser.add_argument("--check-responses", action="store_true", help="fail if any dashboard response lacks data")
    args = parser.parse_args(argv)
    if min(args.solar, args.weather) < 5 or args.repeats < 1:
        parser.error("Set both intervals to at least five seconds and repeats to at least one")
    if len(set(args.clients)) != len(args.clients):
        parser.error("Specify each client count once")
    if args.repeats * 2 * len(ENDPOINTS) * len(args.clients) * max(args.solar, args.weather) > 43200:
        parser.error("The write replay would occupy more than half of the last day. Reduce repeats or intervals.")
    args.days = sorted(set(args.days))
    return args


def main():
    args = arguments(sys.argv[1:])
    with database(args.solar, not args.disable_cache), instrumentation():
        report = {
            "revision": subprocess.check_output(["git", "describe", "--always", "--dirty"], text=True).strip(),
            "command": shlex.join([sys.executable, "-m", "benchmarks.dashboard", *sys.argv[1:]]),
            "platform": platform.platform(), "cpus": os.cpu_count(), "python": platform.python_version(),
            "django": django.get_version(), "postgres": connection.pg_version, "timezone": SITE.key,
            "config": vars(args), "days": {},
        }
        path = OUTPUT / datetime.now(timezone.utc).strftime("results-%Y%m%dT%H%M%S%fZ.json")
        print(path, flush=True)
        sources = prepare({"solar": args.solar, "weather": args.weather}, max(args.days))
        previous = EPOCH
        for day in args.days:
            report["days"][day] = run_day(args, sources, previous, day)
            previous = midnight(day)
            report["growth"] = growth(report["days"])
            path.write_text(json.dumps(report, indent=2, default=str) + "\n")
        print("Warm p95 month-end/day-one", report["growth"])
        if args.check_responses and any(
            phase["failures"]
            for day in report["days"].values()
            for endpoint in day["requests"].values()
            for phase in endpoint.values()
        ):
            raise SystemExit("Benchmark dashboard smoke check failed")


if __name__ == "__main__":
    main()
