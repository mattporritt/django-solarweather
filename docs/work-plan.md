# SolarWeather modernisation work plan

28 December 2026 · Proposed implementation sequence · [GitHub tracker #3](https://github.com/mattporritt/django-solarweather/issues/3)

**First release goal** — Start SolarWeather with Docker Compose, receive local weather observations, open live and historical charts, and recover after a restart with no inverter or MQTT broker configured. Use the same application image for solar-only and combined installations. Keep the current station protocol and Fronius integration usable.

**Current baseline** — Use the [Docker quick start](docker.md), [development guide](development.md) and [measured benchmark](benchmark.md). Stage A has passed [runtime CI](https://github.com/mattporritt/django-solarweather/actions/runs/52196873928) and [Compose CI](https://github.com/mattporritt/django-solarweather/actions/runs/52196955784). The target host still needs validation. See the [agent handoff](agent-handoff.md) for parallel assignments. The history page fixes also make both history endpoints available for benchmarking. Follow the [device trials](device-discovery.md) in parallel with the adapter work. A successful synthetic replay does not establish hardware compatibility.

This document explains the design, sequencing and release tests. GitHub holds current status and task-level acceptance criteria. The numbers below are proposed budgets and deployment choices until measured on the target hardware.

## What changes from the previous installation

The original developer guide describes a manually provisioned Django, Gunicorn, Nginx and PostgreSQL installation. It covers MQTT client settings, scheduled collection, static assets, database backup and the older station format. Carry forward these behaviours selectively.

| Existing behaviour or problem | Decision for this release |
| --- | --- |
| Web and database on separate low-memory boards | Use [shared-host routing](shared-host.md) on one PC. Keep application and database in separate containers with configurable CPU, memory and log limits. |
| Three cron invocations a minute and weekly partition creation | One scheduler owns polling and maintenance. Allow a 20-second Fronius cadence. Configure the interval per source. A push receiver needs no polling job. |
| Local settings module, host-specific paths and a manual asset build | Provide validated environment settings, example configuration, mounted secrets, container logs and a reproducible asset build. |
| Legacy Weather Underground-style GET uploads | Keep a compatibility adapter. Prefer a supported, configurable local upload for Ecowitt. Avoid dependencies on DNS overrides. |
| MQTT credentials and topic settings in the old guide | The current Python code has no publisher. Treat publication to an external broker as optional, with a separate decision for inbound MQTT. |
| Raw observations in PostgreSQL with monthly partitions | Retain raw rows, validate a logical restore and build disposable summaries. Preserve source identity across equipment or site changes. |

The original settings required an untracked local module. In an isolated environment on revision `a9cc6a0`, all 42 Django tests passed, yet the four HTML pages failed after static collection because the Chart.js distribution was missing. The weather history API also called a missing method. A weather read after cache clear and its immediate repeat each used 128 queries. These are fixture results. Production latency and resource usage still need measurement.

## Delivery sequence

| Stage | GitHub issues in suggested order | Evidence required to move on |
| --- | --- | --- |
| A. Runnable baseline | [#4](https://github.com/mattporritt/django-solarweather/issues/4) clean build and CI, [#7](https://github.com/mattporritt/django-solarweather/issues/7) Compose, [#8](https://github.com/mattporritt/django-solarweather/issues/8) benchmark | A fresh checkout serves all pages with fixtures. Archive the initial timings and query plans. |
| B. Independent data sources | [#9](https://github.com/mattporritt/django-solarweather/issues/9) adapter contract, [#10](https://github.com/mattporritt/django-solarweather/issues/10) modes, [#11](https://github.com/mattporritt/django-solarweather/issues/11) history, [#14](https://github.com/mattporritt/django-solarweather/issues/14) durable latest | Replay either domain on its own and both together. Change dates, flush caches and restart without losing the most recent observation. |
| C. Weather trial | [#5](https://github.com/mattporritt/django-solarweather/issues/5) WS2910 upload verification, [#12](https://github.com/mattporritt/django-solarweather/issues/12) Ecowitt adapter | Compare a received sample with the console. Confirm live updates and history with all solar jobs disabled. |
| D. Correct and bounded reporting | [#13](https://github.com/mattporritt/django-solarweather/issues/13) energy arithmetic, [#1](https://github.com/mattporritt/django-solarweather/issues/1) weekly totals, [#15](https://github.com/mattporritt/django-solarweather/issues/15) daily summaries, [#16](https://github.com/mattporritt/django-solarweather/issues/16) charts, [#17](https://github.com/mattporritt/django-solarweather/issues/17) partitions | Reference calculations agree, all points are accounted for, and repeated benchmarks meet the agreed budgets. |
| E. Operational release | [#18](https://github.com/mattporritt/django-solarweather/issues/18) scheduling, [#21](https://github.com/mattporritt/django-solarweather/issues/21) restore drill, [#22](https://github.com/mattporritt/django-solarweather/issues/22) shared-host trial | A restore into an empty volume succeeds. One collector runs through midnight and a busy period without disrupting other work. |
| Independent solar work | [#6](https://github.com/mattporritt/django-solarweather/issues/6) interface discovery, then [#19](https://github.com/mattporritt/django-solarweather/issues/19) replacement adapter | Confirm a supported read-only interface and compare a full day with device records. Defer [#19](https://github.com/mattporritt/django-solarweather/issues/19) if access remains unknown. |
| Optional features | [#20](https://github.com/mattporritt/django-solarweather/issues/20) MQTT publishing, [#2](https://github.com/mattporritt/django-solarweather/issues/2) solar history light peaks | Enable only when a consumer or the necessary weather channels exist. |

Stages overlap. Begin [#13](https://github.com/mattporritt/django-solarweather/issues/13) after [#4](https://github.com/mattporritt/django-solarweather/issues/4). Start [#16](https://github.com/mattporritt/django-solarweather/issues/16) and [#17](https://github.com/mattporritt/django-solarweather/issues/17) after [#8](https://github.com/mattporritt/django-solarweather/issues/8) and [#9](https://github.com/mattporritt/django-solarweather/issues/9), and [#18](https://github.com/mattporritt/django-solarweather/issues/18) after [#7](https://github.com/mattporritt/django-solarweather/issues/7) and [#9](https://github.com/mattporritt/django-solarweather/issues/9). Resolve [#1](https://github.com/mattporritt/django-solarweather/issues/1) before signing off weekly rollups in [#15](https://github.com/mattporritt/django-solarweather/issues/15). The release can proceed without [#19](https://github.com/mattporritt/django-solarweather/issues/19), [#20](https://github.com/mattporritt/django-solarweather/issues/20) or [#2](https://github.com/mattporritt/django-solarweather/issues/2). Record their status in [#3](https://github.com/mattporritt/django-solarweather/issues/3). Keep the older [#1](https://github.com/mattporritt/django-solarweather/issues/1) and [#2](https://github.com/mattporritt/django-solarweather/issues/2) as the records for those changes.

## Runtime and source boundaries

```text
Station pushes ──► HTTP receiver ──┐
                                   ├─► adapter ─► validate and deduplicate ─► PostgreSQL
Scheduled polls ─► device client ──┘                                           │
                                                        latest, chart and daily summaries
                                                                              │
                                               browser ◄── Django pages and JSON
```

Use a small, explicit adapter registry in the existing Django project. Begin with one active weather source and one active solar source. Keep the existing domain tables and isolate protocol parsing from calculations and persistence. The reporting layer only reads stored observations and summaries.

1. Each adapter declares available channels, transport, cadence and required configuration. Validate settings only for enabled sources. Extract the current handlers from [weather](../weather/weatherdata.py) and [solar](../solar/solardata.py) as the first two adapters.
2. Normalise source alias, domain, observation time in UTC, receipt time, measurements, units and quality. Choose a stable sample ID or a documented source/time key suitable for the device resolution. Use explicit source mappings for legacy rows. Do not silently merge data from different sites.
3. Preserve absent values as null or unsupported. Keep real zeroes. Define W for instantaneous power, Wh for energy and positive grid power for import. Derive consumption only when the required flows are known. Preserve the distinction between a rain rate and a cumulative counter.
4. Write once, then update derived state after commit. Older samples can change historical aggregates without moving the latest reading backwards. A cache miss must recover from the database. Replaying a message must be safe.
5. Use the same image for web, one-shot migrations and scheduled tasks. Start on database health and migration completion. Keep PostgreSQL on a private network with a persistent volume. Build for Linux amd64 and arm64 and document actual test coverage. See [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/) and [multi-platform builds](https://docs.docker.com/build/building/multi-platform/).

### Behaviour to test

| Configuration | Expected experience |
| --- | --- |
| Weather only | Weather opens by default. History works without inverter configuration, jobs, requests or navigation. |
| Solar only | Solar opens by default. Hide UV, light and unsupported grid or household usage. Never query the weather source. |
| Both enabled | Both histories have independent date limits. If one source stops, mark its last observation stale and keep the other working. |
| Enabled but empty | Show a waiting state, disable impossible date selections and return predictable JSON. Never convert a null timestamp. |
| Neither configured | Explain how to enable a source. No device calls. |
| Partial, malformed or duplicate observation | Retain supported fields from valid partial samples. Reject invalid payloads and count replays without creating duplicate rows. |

Cover the matrix with fake adapters, HTTP tests and browser checks. Verify a disabled endpoint, invalid timestamp, unknown dashboard, cold cache, unavailable device and restart. Keep generated smoke data in `/_smoke_test/` at the repository root.

## Device decisions

**Ecowitt.** The WS2910 console receives readings from the WS69 array. Follow the [custom server trial](device-discovery.md#ecowitt-ws2910-and-ws69) to verify local uploads, observation units and acknowledgement behaviour before committing to the adapter.

**Replacement inverter.** The equipment labels identify a Solis 4G Series inverter, an EN2-8M logger and a Landis+Gyr E350 U3400 utility meter. The [read-only integration plan](device-discovery.md#solis-and-grid-measurements) separates generation from grid measurements. Confirm the exact inverter variant, firmware and available channels. Keep household consumption unavailable if the required measurements are missing.

**MQTT.** The baseline runs without a broker. If publication is useful, publish committed observations with source alias, timestamp, message ID and explicit units. Use a restricted client on the existing broker. Document TLS, topic mapping and bounded retries. Do not let broker outages block writes. If a device already publishes readings, add a subscriber adapter separately and prevent loops.

## Month-end performance and accuracy

The old polling rate yields 4,320 solar samples per 24 hours, or 133,920 over 31 such days. The current [accumulation path](../solar/solardata.py#L235) loads ordered rows into Python for each metric and period. The [weather dashboard](../weather/weatherdata.py#L524) can issue six aggregates for each of 21 metrics plus two trend queries. More CPU helps, but each refresh still costs more as data grows.

### Bound the work per refresh

- Query by source and indexed timestamp using half-open ranges from local start to the next local boundary. Store UTC instants and calculate elapsed seconds in UTC. Use the configured site timezone, including 23- and 25-hour days. Test with Australia/Melbourne.
- Integrate valid adjacent samples as `(previous_W + current_W) / 2 × elapsed_seconds / 3600`. A linear 0–1,000 W ramp and its reverse each produce 500 Wh over one hour. Split valid cross-midnight intervals once. Flag gaps exceeding a documented per-source tolerance and report coverage.
- Use Sunday as the week start to match the existing date helper. Key the week by the local start date. Test 29 December 2024 through 4 January 2025, with 5 January excluded, and an ordinary Sunday and Monday in the same week.
- Maintain weather extrema and energy totals per source and local day. Combine closed days with the current partial day. Refresh affected intervals and neighbouring days after late arrivals. Make backfill resumable, bounded and safe to repeat. Keep current totals available or mark them incomplete during rebuilds.
- Return bounded time buckets for charts, preserving gaps and the final partial bucket. Test [downsampling](../system/conversion.py#L107) with five values grouped in pairs. Use a separate peak statistic where averaging hides spikes.
- Inspect partition pruning and index cost with representative plans. Reconcile default-partition rows safely before adding ranges. Replace sampled endpoints and last-second cutoffs with exact month boundaries. Test [partition creation](../system/management/commands/createpartitions.py) twice and surface unexpected failures.

### Measurement protocol

Use identical revisions of the workload generator before and after optimisation. Replay deterministic 1-day, 31-day and 365-day datasets. Begin with 20-second solar and 60-second weather samples, then repeat with the verified station cadence. Record source count, sample counts, hardware, storage, limits and build revision. Keep bulky data and raw logs out of Git.

Run live and history requests with ingestion active. Start with one client and repeat with four. Measure first requests after application cache clear separately from warmed runs. Document database buffer state, warm-up time and sample count. Repeat on the host both idle and under its usual competing load. Use a disposable database for query-plan analysis. Record p50/p95, query counts, rows and buffers, response bytes, CPU, peak memory, disk I/O, ingestion lag, missing samples and errors.

| Proposed acceptance measure | Initial target |
| --- | --- |
| Warm live JSON p95 | ≤500 ms |
| Cold live and history JSON p95 | ≤2 seconds each |
| Database work | ≤10 queries per dashboard refresh and no routine raw month scan |
| Growth | Warm day-31 p95 ≤1.5 times day-one p95 under identical load |
| Collection | No unexplained losses or duplicate writes. Keep processing lag below the configured interval under normal load. |
| Coexistence | No missed recordings or observable degradation of existing services during a representative busy period. Record resource headroom. |

Agree budgets against the baseline before tuning. A missed target needs measured evidence and a follow-up decision. Do not use emulated builds as hardware performance results.

## Deployment and rollback

Use one reverse proxy for the host. Choose a unique project name and dedicated hostname using the [shared-host guide](shared-host.md). Remote read-only browser access is [future issue #25](https://github.com/mattporritt/django-solarweather/issues/25). Keep local collection working without it.

1. **Rehearse off-host.** Start from an empty volume, verify asset imports and health, replay both legacy formats, and exercise one-source configurations. Document a fresh installation and an upgrade separately.
2. **Preserve history.** If an archive exists, inventory PostgreSQL versions, extensions, partitions and source aliases. Protect a logical backup off-host and verify its checksum. Restore into an isolated volume. Compare row counts, time ranges, samples, sequence values and the next insert. Rebuild summaries and explain corrected totals. If there is no archive, rehearse on a representative fixture backup.
3. **Set limits.** Measure spare memory, CPU and disk during a typical busy period. Cap worker count, memory and logs. Schedule large backfills outside peak use. Monitor source age, ingestion failures, scheduler failures, partition coverage and disk space separately from web readiness.
4. **Trial one source.** Save its previous configuration. Stop any old writer before enabling its replacement. Verify fresh data and run for at least 24 hours including midnight and competing load. Simulate a month boundary. Keep optional integrations off until independently verified.
5. **Roll back on loss, incorrect totals, failed health checks or host contention.** Stop the new collector, preserve new observations for reconciliation, restore the prior destination and one known-good writer, then verify timestamps and counts. For an incompatible schema, restore the verified backup into a separate volume. Keep the failed volume until reconciliation is complete.

Close [#3](https://github.com/mattporritt/django-solarweather/issues/3) when [#22](https://github.com/mattporritt/django-solarweather/issues/22) passes and the optional items have recorded dispositions. Attach sanitised evidence to each issue. Keep network details, credentials, device identifiers and private deployment notes outside the public repository.
