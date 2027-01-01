# Agent handoff

The [tracker](https://github.com/mattporritt/django-solarweather/issues/3) holds progress. The [work plan](work-plan.md) explains the design and release tests. This guide maps the code to individual assignments. Start with one issue and use its acceptance criteria as the scope.

## Pick up a task

1. Check `git status -sb`, `git log -3 --oneline`, `gh issue view NUMBER --comments` and `gh pr list --state open`. Check the base and head of any overlapping PR before editing. Without the GitHub CLI, use the tracker and the repository's PR list.
2. Start from current `origin/main` and check prerequisites against the [delivery sequence](work-plan.md#delivery-sequence). If a prerequisite is still in review, document the base branch and recheck the diff after it merges.
3. Use a separate checkout for concurrent work. For example, from a clean repository with the prerequisites on main, run the following.

   ```sh
   git fetch origin
   git worktree add -b task/9-adapters ../solarweather-9 origin/main
   cd ../solarweather-9
   ```

4. Choose [native development](development.md) for the test suite or [Compose](docker.md) for a running demo. A fresh disposable stack can be started without attached hardware. The following example assumes an unused project name and port in a fresh worktree.

   ```sh
   sh docker/initialise-env.sh
   export COMPOSE_PROJECT_NAME=sw-task-9 WEB_PORT=18009 SOLAR_API=inverter.invalid
   docker compose up -d --build --wait
   docker compose exec -T web python manage.py loaddata weatherdata solardata
   docker compose exec -T web python manage.py rebuildsummaries
   curl -fsS 'http://127.0.0.1:18009/dataajax/?dashboard=weather&history=1&date=2021-06-17'
   docker compose down
   ```

   Load fixtures only once into an empty demo database. They have fixed IDs. The final command retains the project's volumes. Keep the same project name for later starts. The browser history pages use fixture dates, while live readings need an active source.
5. Reproduce the problem before changing it. Keep generated files under `_smoke_test/<task>/`. For performance work, save the command, dataset, revision, client count, cache state and before/after measurements. Compare runs on the same machine.

## Assignment map

| Task and dependencies | Where to start | First independent check |
| --- | --- | --- |
| [#9 Device contract](https://github.com/mattporritt/django-solarweather/issues/9) after #4 | [Device adapter guide](device-adapters.md), `system/observations.py`, `weather/adapters.py`, `solar/adapters.py` | Run `python manage.py test system.test.test_observations --noinput` to exercise replay, late and partial observations, alternate adapters and rollback. |
| [#13 Energy](https://github.com/mattporritt/django-solarweather/issues/13) after #4, coordinate [#1](https://github.com/mattporritt/django-solarweather/issues/1) | [Energy and coverage](device-adapters.md#solar-energy-and-coverage), `SolarData.integrate`, `get_period_energy` | Run `python manage.py test solar.test.test_energy system.test.test_observations --noinput` for ramps, local period splits, partial meters, late readings and the Sunday week across year end. Keep the measured seconds and gap policy when building #15 summaries. |
| [#1 Weekly totals](https://github.com/mattporritt/django-solarweather/issues/1) | `SolarData.dashboard_energy`, `get_period_energy` and `solar_period_start` | Run `python manage.py test solar.test.test_weekly_dashboard --noinput` for live and dated totals, including 29 Dec 2024–4 Jan 2025, both Melbourne DST transitions and cache refresh after a late write. The browser smoke test checks both live weekly cards in kWh. Keep the local Sunday date as the week key and the following Sunday as the exclusive bound for #15. |
| [#5 Station trial](https://github.com/mattporritt/django-solarweather/issues/5) | [Device notes](device-discovery.md#physical-trial-results), `tools/ecowitt_probe.py` | Run `python -m unittest discover -s tools` for synthetic loopback checks. The physical trial succeeded. Finish firmware, options and restoration notes separately. |
| [#6 Solis discovery](https://github.com/mattporritt/django-solarweather/issues/6) | [Interface comparison and operator verification](device-discovery.md#read-only-interface-comparison-for-6) | The installed logger returned read-only AC power and daily generation that matched the display. Use the [physical trial](device-discovery.md#physical-solis-trial) for [#19](https://github.com/mattporritt/django-solarweather/issues/19). Check overnight and outage behaviour, cadence and full-day energy separately. |
| [#10 Independent modes](https://github.com/mattporritt/django-solarweather/issues/10) after #7 and #9 | `system/views.py`, `system/templates/system/`, `solarweather/staticfiles/jssrc/dashboard/` | Run `python manage.py test system.test.test_modes system.test.test_views --noinput` for routing and startup checks, and the [browser smoke check](development.md#browser-and-benchmark-smoke-checks) for live, dated and outage cases. Issue #12 can use the weather-only configuration. |
| [#14 Durable latest](https://github.com/mattporritt/django-solarweather/issues/14) after #9 | [Latest readings and revisions](device-adapters.md#latest-readings-and-reporting-cache), `system/observations.py` and `solar/solardata.py` | Run `python manage.py test system.test.test_observations --noinput` for mixed-timezone weekly invalidation. Run the browser smoke check for separate collector and web caches, restart and rebuild. Apply the revision-table migration before #32. |
| [#31](https://github.com/mattporritt/django-solarweather/issues/31) Ecowitt storage | `weather/models.py`, migrations and adapter contract | Start here with the six filtered [#5](https://github.com/mattporritt/django-solarweather/issues/5) rows. Map all retained keys, check legacy rain semantics and test fresh and upgraded disposable databases. |
| [#12](https://github.com/mattporritt/django-solarweather/issues/12) Ecowitt receiver | [Compose station setup](docker.md#receive-ws2910-uploads-on-a-private-lan), `weather/views.py`, `weather/adapters.py` | Run `python manage.py test weather.test.test_ecowitt_receiver --noinput` and `python3 tests/compose/ecowitt.py` for simulated receipt, write failure and restart. Confirm actual console credential delivery and restoration during [#32](https://github.com/mattporritt/django-solarweather/issues/32). |
| [#32](https://github.com/mattporritt/django-solarweather/issues/32) Physical Docker trial after [#31](https://github.com/mattporritt/django-solarweather/issues/31), [#12](https://github.com/mattporritt/django-solarweather/issues/12) and [#14](https://github.com/mattporritt/django-solarweather/issues/14) | [Compose](docker.md), [device notes](device-discovery.md) | Compare console, database and live dashboard, then verify history across midnight, restart, interrupted delivery and restoration. Reserve shared-host testing for [#22](https://github.com/mattporritt/django-solarweather/issues/22). |
| [#15 Summaries](https://github.com/mattporritt/django-solarweather/issues/15) | [Rebuild and rollback](development.md#rebuild-daily-reporting-summaries), [benchmark](benchmark.md#daily-reporting-summaries), `system/summaries.py` | Run `python manage.py test system.test.test_summaries --noinput` and compare the cache-enabled and cache-disabled replays. Rebuild restored archives during #21 and repeat the performance soak in #22. |
| [#16 Charts](https://github.com/mattporritt/django-solarweather/issues/16) | [Chart series](development.md#dashboard-chart-series), `system/charts.py` | Run `python manage.py test system.test.test_charts system.test.test_conversion --noinput` for the database row budget on live and dated endpoints. Run the [browser smoke check](development.md#browser-and-benchmark-smoke-checks) for empty and single-reading time labels. Validate latency and memory under normal shared-host load in [#22](https://github.com/mattporritt/django-solarweather/issues/22). |
| [#17 Partitions](https://github.com/mattporritt/django-solarweather/issues/17) | [Audit and repair](development.md#maintain-observation-partitions), [benchmark](benchmark.md#partition-pruning-and-index-costs) | Run `python manage.py test system.test.test_partitions --noinput`. Schedule `createpartitions` followed by `--check` as described in the Compose guide. The scheduler uses this check for integrated maintenance. |
| [#18 Scheduling](https://github.com/mattporritt/django-solarweather/issues/18), [#21 restore](https://github.com/mattporritt/django-solarweather/issues/21) and [#22 release](https://github.com/mattporritt/django-solarweather/issues/22) | `system/collection_jobs.py`, [operations](docker.md), [shared host](shared-host.md) | Use a fake inverter and disposable volumes. Keep one writer per device and verify restore before cutover. |
| [#19 Replacement inverter](https://github.com/mattporritt/django-solarweather/issues/19) | [Solis adapter](device-adapters.md#solis-generation-via-solarman-v5), `solar/adapters.py` | Run `python manage.py test solar.test.test_solis system.test.test_observations --noinput`. Apply `solar.0007_inverter_daily_energy`. Follow the [full-day operator procedure](docker.md#poll-solis-generation-on-a-private-lan) to verify energy, cadence and failure recovery on the device. |
| [#20 MQTT](https://github.com/mattporritt/django-solarweather/issues/20), [#2 light peaks](https://github.com/mattporritt/django-solarweather/issues/2), [#25 remote browser](https://github.com/mattporritt/django-solarweather/issues/25) | Read the selected issue and device or proxy notes | Separate optional integrations from the weather release. Public access is disabled by default. |

**Parallel work.** Keep protocol parsing separate from persistence. Agree on sample shape, timestamp and units before modifying shared fixtures. Assign one owner to a migration sequence. Recheck migrations and the combined suite after merging overlapping work.

## WS2910 receiver handoff

The [WS2910 storage mapping](device-adapters.md#ws2910-storage-mapping) defines the channel names and units for [#12](https://github.com/mattporritt/django-solarweather/issues/12). Use `weather.ecowitt.normalize` and `weather.ecowitt.CHANNELS` to pass decoded uploads through the shared ingestion service. Reuse `weather/test/fixtures/ws2910_reviewed.csv` for the six reviewed messages. Storage tests cover first-write-wins, late observations and synthetic resets. Repeat those checks through the HTTP receiver and verify acknowledged writes after restart before handing off to [#32](https://github.com/mattporritt/django-solarweather/issues/32).

The browser smoke check switches between an archived legacy rain amount, a measured zero rate and an unknown rate with a rate-capable adapter configured for the same source alias. This exercises the dated rain card across a station protocol change.

For [#18](https://github.com/mattporritt/django-solarweather/issues/18), run `python manage.py test system.test.test_collection --noinput`, the [browser smoke check](development.md#browser-and-benchmark-smoke-checks) and `python3 tests/compose/ecowitt.py`. The browser check drops the scheduled worker's PostgreSQL session during a simulated read and verifies that a manual poll waits for the reservation to clear. Use `/source-health/` to review receipt cadence, latest device timestamp and maintenance separately from readiness during [#32](https://github.com/mattporritt/django-solarweather/issues/32) and [#22](https://github.com/mattporritt/django-solarweather/issues/22). Run `createpartitions --check` for audit details and use the [maintenance guide](development.md#maintain-observation-partitions) if legacy bounds or default rows require repair.

## Evidence to leave

- Give the base and tested commit, issue, PR, implementation summary and remaining acceptance criteria.
- Identify configuration changes, supported platforms, data migrations and rollback steps. Include a minimal way to reproduce the result without personal environment files.
- Record tests run and skipped, the Actions run link and any observed failures. Include representative numbers and the command for performance changes. Keep generated data local.
- State what the next agent can start, what depends on this change, and what still requires a real device or operator decision. Update the relevant guide and cross-link any follow-up issues.
