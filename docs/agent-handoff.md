# Agent handoff

The [tracker](https://github.com/mattporritt/django-solarweather/issues/3) holds progress. The [work plan](work-plan.md) explains the design and release tests. This guide maps the code to individual assignments. Start with one issue and use its acceptance criteria as the scope.

## Pick up a task

1. Check `git status -sb`, `git log -3 --oneline`, `gh issue view NUMBER --comments` and `gh pr list --state open`. Check the base and head of any overlapping PR before editing. Without the GitHub CLI, use the tracker and the repository's PR list.
2. Start from current `origin/main` once prerequisites are merged. During the initial review, the working baseline is stacked. [#23](https://github.com/mattporritt/django-solarweather/pull/23) adds runtime and dashboard fixes. [#24](https://github.com/mattporritt/django-solarweather/pull/24) adds Compose and the benchmark on top. The `solarweather/shared-host-handoff` branch adds the proxy override and this guide. Use the latest unmerged prerequisite as the base if starting early. Record that dependency in the PR. After its parent merges, check the base and diff again before merging.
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
   curl -fsS 'http://127.0.0.1:18009/dataajax/?dashboard=weather&history=1&date=2021-06-17'
   docker compose down
   ```

   Load fixtures only once into an empty demo database. They have fixed IDs. The final command retains the project's volumes. Keep the same project name for later starts. The browser history pages use fixture dates, while live readings need an active source.
5. Reproduce the problem before changing it. Keep generated files under `_smoke_test/<task>/`. For performance work, save the command, dataset, revision, client count, cache state and before/after measurements. Compare runs on the same machine.

## Assignment map

| Task and dependencies | Where to start | First independent check |
| --- | --- | --- |
| [#9 Device contract](https://github.com/mattporritt/django-solarweather/issues/9) after #4 | [Device adapter guide](device-adapters.md), `system/observations.py`, `weather/adapters.py`, `solar/adapters.py` | Run `python manage.py test system.test.test_observations --noinput` to exercise replay, late and partial observations, alternate adapters and rollback. |
| [#13 Energy](https://github.com/mattporritt/django-solarweather/issues/13) after #4, coordinate [#1](https://github.com/mattporritt/django-solarweather/issues/1) | `SolarData.get_accumulated_area`, `get_accumulated`, `get_date_obj` and `solar/test/test_solardata.py` | A valid linear 0 to 1,000 W ramp over an hour and its reverse each yield 500 Wh. Verify Sunday-to-Saturday across a year boundary. Existing exact fixture expectations encode the old arithmetic. |
| [#5 Station trial](https://github.com/mattporritt/django-solarweather/issues/5) and [#6 inverter discovery](https://github.com/mattporritt/django-solarweather/issues/6) | [Device notes](device-discovery.md), `tools/ecowitt_probe.py` | Run `python -m unittest discover -s tools` for synthetic loopback checks. The physical WS2910 trial still needs an operator to capture normal delivery, the result of the one-time HTTP 503, and sanitised samples for #12. |
| [#10 Independent modes](https://github.com/mattporritt/django-solarweather/issues/10) after #7 and #9 | `system/views.py`, `system/templates/system/`, `solarweather/staticfiles/jssrc/dashboard/` | Run `python manage.py test system.test.test_modes system.test.test_views --noinput` for routing and startup checks, and the [browser smoke check](development.md#browser-and-benchmark-smoke-checks) for live, dated and outage cases. Issue #12 can use the weather-only configuration. |
| [#14 Durable latest](https://github.com/mattporritt/django-solarweather/issues/14) after #9 | `system/observations.py` and the two reporting modules | Latest values now come from stored observations. Verify restart behavior and any remaining freshness or derived-state requirements in #14. |
| [#12 Ecowitt](https://github.com/mattporritt/django-solarweather/issues/12) after #5, #9, #10 and #11 | `weather/`, [receiver trial](device-discovery.md) | Compare a sanitised console upload with the normalised stored observation. The test receiver never persists data. |
| [#15 Summaries](https://github.com/mattporritt/django-solarweather/issues/15), [#16 charts](https://github.com/mattporritt/django-solarweather/issues/16) and [#17 partitions](https://github.com/mattporritt/django-solarweather/issues/17) | [Benchmark](benchmark.md), `system/conversion.py`, `system/management/commands/createpartitions.py` | Reproduce #8 before tuning. Keep sample counts, verify day boundaries, measure SQL and Python separately. Check each issue's prerequisites before schema changes. |
| [#18 Scheduling](https://github.com/mattporritt/django-solarweather/issues/18), [#21 restore](https://github.com/mattporritt/django-solarweather/issues/21) and [#22 release](https://github.com/mattporritt/django-solarweather/issues/22) | `docker/poll-inverter.py`, [operations](docker.md), [shared host](shared-host.md) | Use a fake inverter and disposable volumes. Keep one writer per device and verify restore before cutover. |
| [#19 Replacement inverter](https://github.com/mattporritt/django-solarweather/issues/19), [#20 MQTT](https://github.com/mattporritt/django-solarweather/issues/20), [#2 light peaks](https://github.com/mattporritt/django-solarweather/issues/2), [#25 remote browser](https://github.com/mattporritt/django-solarweather/issues/25) | Read the selected issue and device or proxy notes | Separate optional integrations from the weather release. Public access is disabled by default. |

**Parallel work.** The adapter and energy tasks both touch `solar/solardata.py`. Keep transport changes in the collection methods and arithmetic changes in the accumulation methods. Agree on sample shape, timestamp and units before modifying shared fixtures. Assign one owner to a migration sequence. Recheck migrations and the combined suite after merging overlapping work.

## WS2910 receiver handoff

The [WS2910 storage mapping](device-adapters.md#ws2910-storage-mapping) defines the channel names and units for [#12](https://github.com/mattporritt/django-solarweather/issues/12). Use `weather.ecowitt.normalize` and `weather.ecowitt.CHANNELS` to pass decoded uploads through the shared ingestion service. Reuse `weather/test/fixtures/ws2910_reviewed.csv` for the six reviewed messages. Storage tests cover first-write-wins, late observations and synthetic resets. Repeat those checks through the HTTP receiver and verify acknowledged writes after restart before handing off to [#32](https://github.com/mattporritt/django-solarweather/issues/32).

The browser smoke check switches between an archived legacy rain amount, a measured zero rate and an unknown rate with a rate-capable adapter configured for the same source alias. This exercises the dated rain card across a station protocol change.

## Evidence to leave

- Give the base and tested commit, issue, PR, implementation summary and remaining acceptance criteria.
- Identify configuration changes, supported platforms, data migrations and rollback steps. Include a minimal way to reproduce the result without personal environment files.
- Record tests run and skipped, the Actions run link and any observed failures. Include representative numbers and the command for performance changes. Keep generated data local.
- State what the next agent can start, what depends on this change, and what still requires a real device or operator decision. Update the relevant guide and cross-link any follow-up issues.
