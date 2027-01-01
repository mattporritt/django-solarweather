# Dashboard performance baseline

Use this local replay to compare changes to the Django JSON endpoints against [issue #8](https://github.com/mattporritt/django-solarweather/issues/8). Run the same command and workload before and after a change. Repeat on the shared host under both idle and representative competing load before making a release decision.

## Run

From the repository root use a non-root Linux or macOS account, a Python environment with `requirements.txt` installed, Git, and matching PostgreSQL server tools (`initdb` and `pg_ctl`) on PATH. Leave several GB free for the full year, especially at shorter sample intervals. The tool runs outside Compose and independently of any production services.

```sh
python -m unittest benchmarks.test_dashboard
python -m benchmarks.dashboard --days 1 --clients 1 --repeats 1 --check-responses
python -m benchmarks.dashboard --days 1 31 365 --clients 1 4 --repeats 5 \
    --solar 20 --weather 60 --host-notes "CPU model, RAM, storage, limits and competing workload"
```

The one-day smoke run checks that the database contains the expected 4,320 solar and 1,440 weather observations at the default cadences and that all eight requests return a measurement from the synthetic sources. Use `--check-responses` to make a missing measurement or failed response exit with an error. Performance budget misses remain in the report.

The default run covers days 1 and 31. Specify both days to calculate growth. Cadences are seconds per observation. The runner prints its report path under `_smoke_test/benchmark/`. Each JSON report includes configuration, per-request samples, percentiles, misses, insert lag, resources and query plans. Review machine paths and host notes before sharing extracts. Database setup or row-count failures abort the run.

The runner creates a private Unix-socket PostgreSQL cluster, checks the data directory before migrations, and uses its own Django settings and filesystem cache. It refuses existing Django settings and libpq overrides that could redirect the connection. It accepts no database URL. It stops and removes the temporary cluster on exit. Use a short checkout path if the socket path exceeds the platform limit.

## Method and limits

- One synthetic source per domain, monthly partitions and fixed Melbourne calendar dates in 2025. The benchmark settings select the same synthetic source IDs used for inserts. Bulk seed in weekly transactions. Progress to each requested checkpoint in the same database. An overnight DST change affects the elapsed seconds, not the local calendar day.
- For each client count and endpoint, run a cold set followed by a warm set. Clear the application cache before each cold wave. The last cold wave primes the warm set. Keep PostgreSQL and OS buffers intact. Each wave releases all clients and a database writer together. Parallel requests can share cache entries.
- A wave advances simulated time by the longer sampling interval. At defaults the writer submits three solar samples and one weather sample through the shared ingestion service. The last wave ends at the next local midnight. Verify cumulative row counts after each checkpoint. The report records SQL statements and processing time per domain and lag from the start of the wave. The earlier measurements here used bulk SQL for the timed writes and bypassed ingestion validation and cache invalidation.
- Use real Django test-client requests to `/dataajax/` in one Python process with fixed observation timestamps. This excludes the network, browser, production middleware and Gunicorn worker scheduling. Responses must be successful and contain the expected domain metric. Failed requests appear separately from successful timings.
- Measure elapsed time, SQL cursor execution, Python energy integration including lazy row conversion, summary aggregation, JSON response construction, query counts, rows and response bytes. Per-metric nearest-rank percentiles are independent. Replay the slowest captured SELECT per endpoint and client count after timing using `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)`. Inspect the plan tree for actual rows, shared hits, reads and temporary blocks.
- Resource figures cover the request waves. CPU and block I/O are Python process deltas. Peak RSS is the process lifetime high-water mark. PostgreSQL block and temporary-file counters can lag and include preceding seed work. WAL bytes estimate write volume. OS caching means these counters cannot establish physical disk utilisation. Monitor the host separately during the shared-host trial.

## Initial observations, 28 December 2026

Local Apple M4 Pro, 12 CPUs, 24 GiB RAM, SSD, no explicit CPU or memory quotas, concurrent development. PostgreSQL 14.24 with 128 MiB shared buffers, Python 3.14.0, Django 5.2.20 and django-postgres-extra 2.0.9. Revision `a9cc6a0` with the in-progress build and history fixes. The original weather history API returned HTTP 500 before the fix. These figures include the working history route.

The full command above yielded 600 successful responses, 24 query plans and no count mismatches. Each p95 below covers five samples for one client or twenty for four clients. With this small sample size, single-client p95 is the maximum. All values are milliseconds.

| Clients | Endpoint | Day 1 warm p95 | Day 31 warm p95 | Day 365 warm p95 | Day 1 cold p95 | Day 31 cold p95 | Day 365 cold p95 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Weather live | 150.8 | 165.4 | 88.0 | 191.9 | 181.7 | 183.8 |
| 1 | Weather history | 5.6 | 33.7 | 4.7 | 5.8 | 33.3 | 6.9 |
| 1 | Solar live | 5.4 | 10.9 | 6.1 | 40.3 | 252.8 | 288.9 |
| 1 | Solar history | 12.0 | 18.7 | 16.4 | 32.7 | 234.8 | 250.1 |
| 4 | Weather live | 171.0 | 185.7 | 119.1 | 208.9 | 218.6 | 145.4 |
| 4 | Weather history | 13.2 | 34.2 | 35.3 | 9.1 | 38.3 | 38.5 |
| 4 | Solar live | 15.3 | 14.7 | 14.0 | 73.5 | 776.4 | 863.2 |
| 4 | Solar history | 25.8 | 23.7 | 21.5 | 88.5 | 756.5 | 817.0 |

| Day | Solar / weather rows | Python CPU seconds | Peak RSS MiB | PostgreSQL block reads | Worst insert lag ms |
| ---: | --- | ---: | ---: | ---: | ---: |
| 1 | 4,320 / 1,440 | 2.53 | 85 | 2,465 | 7.9 |
| 31 | 133,920 / 44,640 | 11.37 | 289 | 2,817 | 5.4 |
| 365 | 1,576,800 / 525,600 | 11.41 | 289 | 1,829 | 9.6 |

**Missed budgets.** Live weather used 128 queries and cold solar history reached 11 against a target of 10. Warm day-31/day-one p95 exceeded 1.5× for weather history (6.05× single, 2.58× four), single-client solar live (2.01×) and single-client solar history (1.56×). Warm live p95 stayed below 500 ms and cold/history p95 below 2 seconds. Recheck these results with longer runs on the intended hardware.

**Where to investigate.** The day-31 solar live plan returned 133,920 rows in a Merge Append with 2,967 shared block hits. Single-client cold medians were 232.4 ms total, 49.7 ms in SQL execution, 169.3 ms in integration and row conversion, and 0.093 ms constructing the 4,875-byte response. Prioritise reducing raw rows consumed by energy calculations. The slowest day-31 weather history plan touched 27,636 cached blocks to produce one result. Compare that plan with a daily summary before adding indexes.

## Partition pruning and index costs

For [#17](https://github.com/mattporritt/django-solarweather/issues/17), run the same replay on the base and proposed application revisions. Use the current `benchmarks/dashboard.py` in both disposable checkouts to collect the same evidence.

```sh
python -m benchmarks.dashboard --days 1 31 --clients 1 4 --repeats 5 --check-responses
```

Each report includes `daily_peak_plans` for the same application-level weather and solar queries and `indexes` with physical leaf sizes and scans grouped by parent index. Scan counts are cumulative estimates from PostgreSQL's statistics collector and can lag. A zero in this workload is insufficient evidence for removing an index. Insert lag is measured from the start of the writer's wave. The solar batch runs first and the weather lag also includes the preceding solar insert.

The 29 December 2026 replay compared base `1ecdfe9` with the #17 change on Apple M4 Pro, PostgreSQL 15.19, Python 3.14 and the default 20-second solar and 60-second weather cadences. Each run returned 400 successful responses. Both databases contained 133,920 solar rows and 44,640 weather rows at day 31.

| Day-31 measure | Base | #17 |
| --- | ---: | ---: |
| Daily solar peak relations in plan | 14 | 1 |
| Daily solar peak shared buffers hit | 112 | 120 |
| Daily weather peak relations in plan | 2 | 1 |
| Daily weather peak shared buffers hit | 70 | 3 |
| Solar / weather leaf index sizes | 69.21 / 35.24 MiB | 69.21 / 35.24 MiB |
| Solar / weather index definitions with observed scans | 3 / 3 | 2 / 2 |
| Solar / weather p95 insert lag | 3.82 / 6.65 ms | 3.85 / 6.09 ms |

The daily solar plan switched from the calendar-day index to the timestamp index. The daily weather plan used the indoor-temperature index after pruning the default. The replay keeps the existing indexes. At day 31, four-client cold solar history p95 varied from 454 to 508 ms, and warm weather-live growth still exceeded 1.5× in both runs. These synthetic measurements establish pruning and describe the sampled index and insert costs. The shared-host soak remains a release check.

## Bounded chart queries

For [#16](https://github.com/mattporritt/django-solarweather/issues/16), run the same replay on the base and the chart branch. Copy the chart branch's `benchmarks/dashboard.py` into the disposable base checkout so both runs report `chart_rows`. This counts rows returned to Django by both chart selects combined, separately from SQL rows for latest readings, extrema or energy. Response bytes include the whole JSON response, and peak RSS covers the entire Python benchmark process.

```sh
python -m benchmarks.dashboard --days 1 31 365 --clients 1 4 --repeats 5 --check-responses
```

The [chart series guide](development.md#dashboard-chart-series) defines the point budget and which samples are displayed. The Django regression suite compares both domains and views against a Python reference across sparse and dense series, both Melbourne DST transitions, a narrow spike and dip, a gap, zero and null readings, and the final partial bucket.

The 30 December 2026 replay compared base `8b04020` with chart query `84dcdd1` on Apple Silicon, PostgreSQL 15.19 and Python 3.14. Both used 20-second solar and 60-second weather cadences. At day 31 both databases contained 133,920 solar and 44,640 weather observations. The table shows four-client day-31 p95 from 20 samples per endpoint and cache state.

| Endpoint | Warm chart SQL rows, base → chart | Warm JSON bytes, base → chart | Warm ms, base → chart | Cold ms, base → chart |
| --- | ---: | ---: | ---: | ---: |
| Weather live | 2,820 → 252 | 7,853 → 10,949 | 65.2 → 89.4 | 89.4 → 125.4 |
| Weather history | 2,840 → 256 | 5,608 → 8,775 | 11.3 → 21.5 | 11.7 → 22.5 |
| Solar live | 8,580 → 256 | 5,261 → 7,524 | 56.8 → 68.5 | 514.3 → 579.2 |
| Solar history | 8,640 → 256 | 5,026 → 7,290 | 20.6 → 24.9 | 501.4 → 564.3 |

Day-31 process peak RSS went from 290.4 to 288.6 MiB. Fewer chart rows reached Python, while keeping the extrema increased the point count and JSON size. Database bucketing added latency in the sampled day-31 requests. All eight warm day-31/day-one ratios for the chart branch were within 1.5×, with a maximum of 1.48×. The replay measures synthetic ingestion on a development machine. Shared-host latency and headroom remain part of [#22](https://github.com/mattporritt/django-solarweather/issues/22).

## Daily reporting summaries

[Issue #15](https://github.com/mattporritt/django-solarweather/issues/15) compares the same raw dataset and production ingestion service on base `1331bea` and the daily summary branch. Run both commands on each revision. Copy this revision's `benchmarks/dashboard.py` and `benchmarks/workload.py` to the disposable baseline checkout to collect the same metrics. The seed is bulk SQL. In the summary revision, the runner rebuilds the seeded days before timing dashboard requests.

```sh
python -m benchmarks.dashboard --days 1 31 --clients 1 4 --repeats 5 --check-responses
python -m benchmarks.dashboard --days 1 31 --clients 1 4 --repeats 5 --check-responses --disable-cache
```

The 1 January 2027 run used Python 3.14.0, Django 5.2.20, PostgreSQL 17 in Docker Desktop on an Apple M4 Pro, and concurrent development workloads. The database adapter was pointed at a dedicated loopback PostgreSQL container because the host rejected new PostgreSQL shared-memory segments. All four runs returned 400 successful responses each. Every day-31 database held 133,920 solar and 44,640 weather observations. The table gives day-31 p95 milliseconds for four clients in the warm wave. The disabled-cache run repeats the same workload with Django's dummy cache. Each wave includes ingestion, which invalidates cached reports after commits.

| Endpoint | Cache enabled, base → summary | Cache disabled, base → summary | p95 queries, base → summary |
| --- | ---: | ---: | ---: |
| Weather live | 174.35 → 64.95 | 59.06 → 51.64 | 6 → 6 |
| Weather history | 43.63 → 37.47 | 22.35 → 26.65 | 4 → 5 |
| Solar live | 811.92 → 78.10 | 700.34 → 98.00 | 10 → 7 |
| Solar history | 746.41 → 53.45 | 617.99 → 45.63 | 9 → 5 |

With the application cache enabled and cleared for each cold wave, solar live p95 went from 867.85 to 75.47 ms and solar history from 712.44 to 49.76 ms. New day-31 dashboard requests stayed at or below 10 queries. Several warm month-end/day-one ratios remained above 1.5×. Weather history latency varied with cache and competing work.

Solar live integrated up to 164,071 raw rows across its three periods in the baseline warm wave. The summary version returned zero raw energy rows and at most 31 daily rows. The largest single baseline solar plan returned 133,920 raw rows. The equivalent month values come from daily rows after the change. Weather live read at most 31 summary rows in the day-31 workload and weather history read one. The weather history baseline's raw extrema aggregate touched 108 cached blocks in its captured plan. The summary and rebuild checkpoint lookup touched four. Day chart queries still work from raw observations, with their existing point budget.

At month-end the writer made 5 → 10 SQL statements per weather observation and 18 → 39 statements per group of three solar observations. With cache disabled, p50 write time changed from 12.55 to 9.79 ms for weather and from 32.01 to 67.14 ms for the solar group. These timings include contention with the concurrent dashboard clients. The writer captures both time spent on each domain and lag since the wave began. WAL deltas were sensitive to checkpoints and were too variable to isolate the added write volume on this host. Recheck overhead and latency with the shared-host workload during [#22](https://github.com/mattporritt/django-solarweather/issues/22).

The [summary tests](../system/test/test_summaries.py) use an independent per-second UTC reference for energy and local membership. They cover daily, weekly, monthly and yearly reports, both Melbourne DST transitions, a midnight rollback in Goose Bay, missing days, legacy ties, a late observation crossing midnight, replay, a rebuild interrupted after a committed batch, and a rebuild finishing during a reporting read.
