# Local development

Use Python 3.13, Node.js 22 with npm, and PostgreSQL 17 to match [CI](../.github/workflows/ci.yml). PostgreSQL is required for the partition migrations. Keep generated smoke data under `_smoke_test/` in the repository root. The steps below use a local database and work independently of Docker.

## Set up a fresh checkout

Run these commands from the repository root. If using an existing local PostgreSQL installation, choose an unused role and database name. Run the first two commands as a local PostgreSQL administrator. Use the password prompt to set a **development-only** password. Django's test runner needs permission to create a separate database.

```sh
createuser --createdb --pwprompt solarweather_dev
createdb --owner=solarweather_dev solarweather_dev
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pip check
npm ci --ignore-scripts
```

Export the configuration in each new shell. These commands assume Bash or Zsh. The password prompt hides input and avoids placing it in shell history.

```sh
export DJANGO_SECRET_KEY="$(python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())')"
export POSTGRES_DB=solarweather_dev POSTGRES_USER=solarweather_dev
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432
read -rs POSTGRES_PASSWORD
export POSTGRES_PASSWORD
export TIME_ZONE=Australia/Melbourne
```

Use a stable private secret for a persistent installation. Django reads environment variables directly. Compose uses [the example environment](../.env.example) as a starting point. A legacy `solarweather/settings_local.py` still overrides environment settings if present, so review it before running migrations.

| Setting | Local default or purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required, including for management commands |
| `DJANGO_DEBUG` | Disabled. Use `true` only during local development. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hosts, defaults to `localhost,127.0.0.1,[::1]` |
| `TIME_ZONE` | Australia/Melbourne, also assumed by the existing fixtures |
| `POSTGRES_DB`, `POSTGRES_USER` | Both default to `solarweather` |
| `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT` | Empty password, loopback and port 5432 by default |
| `CACHE_DIR` | Writable application cache directory, defaults to `.cache` in the project root |
| `SOLAR_API` | Optional Fronius host without a URL scheme. Set to `inverter.invalid` for a two-dashboard fixture demo without polling. |

See the [device adapter guide](device-adapters.md) for independently configured sources, partial readings and upgrade verification.

## Build and verify

```sh
npm run build
python manage.py collectstatic --noinput
node solarweather/staticfiles/test-bundles.mjs
python manage.py check
python manage.py migrate --noinput
python manage.py makemigrations --check --dry-run
python manage.py test --noinput
python -m unittest discover -s tools
```

Run tests against a dedicated development instance. The standard `manage.py test` command uses `solarweather.test_settings` with an in-memory cache and a placeholder inverter host. Avoid overriding `DJANGO_SETTINGS_MODULE` during tests. Django creates and drops the separate test database. The suite requests the four dashboard pages and follows their CSS and JavaScript URLs through WhiteNoise. The Node check imports the actual hashed modules and registers the chart components.

Use the current `django-postgres-extra` 2.x pin with Django 5.2. Version 3.0.1 automatically changes partitioned model primary keys, triggering `fields.E100` on both existing ID fields. Check migrations and fixture loading before changing that pin.

## Rebuild the reporting cache

`python manage.py rebuildcache` clears the configured cache and reads the current day, week, month and year totals if solar is enabled. Run it with the web process's cache settings to warm that cache. Weather reports are calculated from PostgreSQL. Other solar periods populate on demand, and dashboards recover from an empty cache without a rebuild.

## Dashboard chart series

Live and dated charts query the configured source for the selected site-local day. PostgreSQL filters by half-open Unix-second ranges so it can prune partitions. The existing calendar helper handles 23- and 25-hour days and filters out seconds that belong to another date during a midnight rollback.

The database divides the UTC span into at most 64 equal-width buckets, rounded up to whole seconds. A day's last bucket may be shorter. Days with up to 192 observations return the original samples. On denser days, each bucket retains the actual minimum and maximum readings and their timestamps for each temperature, generation power and signed grid power series. Equal extrema use the earliest minimum and latest maximum. This preserves one-sample peaks and dips, including negative grid values. The database returns at most 192 input rows per series, and the API returns at most 255 points per series.

Sparse series retain missing readings. Dense buckets retain the first missing timestamp per channel, and a run of completely empty buckets between recorded buckets adds one null point. Lines break at nulls. Short collection gaps within an occupied bucket can be hidden by this resolution. A zero remains a measured value, and a day without observations has no chart points or time labels. The browser plots elapsed seconds and formats labels in the site timezone. Series spanning less than an hour show seconds on the axis. Tooltips include the UTC offset to distinguish repeated local times.

This is a read-only reporting change. Rolling back uses the prior application and rebuilt assets with the existing database.

## Browser and benchmark smoke checks

After building and collecting the static files, put PostgreSQL's server binaries (`initdb` and `pg_ctl`) on `PATH`. With Google Chrome installed and the development Python environment active, run these commands from a checkout without `solarweather/settings_local.py`.

```sh
BROWSER_CHANNEL=chrome node tests/browser/modes.mjs
python -m benchmarks.dashboard --days 1 --clients 1 --repeats 1 --check-responses
```

Both commands create private PostgreSQL clusters under `_smoke_test/`. The browser check uses a weather fixture, a loopback Fronius simulator and the real scheduler. It checks the live and dated single-source views, empty and setup views, and recovery after the simulated inverter restarts. It also exercises two scheduler replicas with a slow poll, timeout, backoff, graceful shutdown and restart. It replays late readings from a process using a separate cache and compares reports before and after a cache flush, web restart and rebuild. It verifies that each current solar period (day, week, month and year) triggers integration with an empty cache and is served from cache after a rebuild. With solar disabled, it verifies that a rebuild leaves the cache empty. The browser check prints its log directory. If Python is outside your active environment, set `PYTHON` to its executable.

## Run locally

To inspect history on an **empty, disposable** development database, load the two fixtures once. They contain historical readings. Enable both dashboards for the demo using the placeholder below and leave polling stopped.

```sh
export SOLAR_API=inverter.invalid
python manage.py check
python manage.py loaddata weatherdata solardata
python manage.py rebuildsummaries
gunicorn --bind 127.0.0.1:8000 solarweather.wsgi:application
```

Visit [weather history](http://127.0.0.1:8000/history/) and [solar history](http://127.0.0.1:8000/solar/history/). The [health endpoint](http://127.0.0.1:8000/healthz/) checks database connectivity without contacting devices. Django logs to standard output.

For template or Python changes use `python manage.py runserver --nostatic` to reload code while WhiteNoise serves collected files. After editing `solarweather/staticfiles/jssrc/` or `solarweather/staticfiles/scss/`, rerun the first three build commands and restart the server. Dart Sass and esbuild generate `frontend-dist/`. WhiteNoise processes those bundles and selected images, fonts and Bootstrap files into `static/`. Keep both directories out of version control. Older generated dashboard files under `assets/` are excluded from the build.

## Rebuild daily reporting summaries

[Issue #15](https://github.com/mattporritt/django-solarweather/issues/15) stores extrema and observation counts for each source, site timezone and local date. Solar summaries also store the Wh and measured seconds contributed by intervals of each duration. Reports merge the daily rows and apply the configured gap limit. A week starts on Sunday and ends before the following Sunday. DST changes a day's measured duration. A sample is assigned to one local date, and an interval crossing midnight is clipped and counted once on each side.

Apply migration `system.0003_daily_summaries` before starting the updated web and collection processes. A fresh installation summarizes new observations as they arrive. After an upgrade with historical data, a restore, or a direct fixture import, run:

```sh
python manage.py rebuildsummaries
python manage.py rebuildsummaries --domain solar --source legacy-fronius \
  --start 2025-01-01 --end 2025-12-31 --batch-days 3
```

Omit the dates to use the local date range covered by the source's observations and solar intervals. Both explicit dates are inclusive. Processes can keep serving and collecting during a rebuild. Each batch commits its summaries and the next date together. Run the same command after an interruption to resume. Use `--max-batches` to stop after a predictable amount of work, `--batch-days 1` to shorten each source lock, or `--restart` to recompute a completed range after changing its raw data. Start a rebuild in the new `TIME_ZONE` after changing the site timezone. Changing the solar poll interval alone uses the Wh and coverage already stored by interval duration.

After a direct solar import or correction, use `rebuildsummaries --domain solar --restart` to rebuild the automatically selected archive. If you supply an explicit range to include deleted observations or limit the rebuild, include any neighboring dates affected by an interval crossing its boundaries. For an ordinary midnight, include the preceding and following dates when samples within an hour of midnight changed. An affected date can contain energy from an interval even when all its observations are on another date.

Live and dated API responses include a `summary_complete` map for the displayed periods. A false value means the report may contain a partial total or extremum. A true value means the summary covers known raw inputs, even if there were gaps in device coverage. The dashboard displays a notice for incomplete summaries and continues to show latest values and charts. The `rebuildcache` command only clears and warms cached reads. Use `rebuildsummaries` to reconstruct the stored data.

For rollback, stop the updated web and collection processes, run `python manage.py migrate system 0002`, and restart the previous application revision. This drops only the three derived tables. The raw partitioned tables and the earlier solar cache revisions remain available. Reapply the migration and rebuild when returning to the new version. See the [dashboard benchmark](benchmark.md#daily-reporting-summaries) for validation and performance results.

## Maintain observation partitions

Use the installation's site `TIME_ZONE`. Run the audit before changing an existing PostgreSQL database.

```sh
python manage.py createpartitions --dry-run
python manage.py createpartitions --check
```

Both commands report the default row count by table and intended physical month, uncovered Unix ranges and legacy partitions that overlap the proposed month bounds. The audit groups rows by the same Unix boundaries the command uses to create partitions, even when Django and PostgreSQL have different timezone data. A gap between months with no rows is informational. The check exits nonzero if a representable current or next month is missing, legacy bounds need repair, or rows remain in the default. PostgreSQL enforces nonoverlap between attached partitions.

Run `python manage.py createpartitions` to provision current and next month, including on a fresh installation. Each physical range starts at the first instant of the local month and ends just before the first instant of the next month. If the clock moves back into the previous month after midnight, those repeated seconds route to the new physical partition. Calendar reports select the repeated seconds for their local date using separate timestamp ranges where needed. An upcoming month obstructed by a legacy range or populated default requires the repair below.

The timestamp column covers Unix seconds −2147483648 through 2147483647. The first and last representable months use PostgreSQL's `MINVALUE` and `MAXVALUE` bounds. Audit output shows the effective integer range with an exclusive upper bound of 2147483648. Maintenance skips months outside that range.

### Repair legacy and default rows

1. Run the dry run and check the proposed ranges. Review custom objects on any child tables listed for replacement. The operation recreates the project's standard children and their inherited indexes. Site-specific child grants, triggers, indexes or other objects need a separate plan.
2. Pause ingestion and take a verified custom-format `pg_dump` of the installation database. Rehearse `pg_restore` into an empty disposable database, including checking fixture or archive counts. Budget disk for staged rows, recreated indexes and WAL. Both parents are locked exclusively during repair, including during the copies.
3. Run `python manage.py createpartitions --repair`. It replaces sampled legacy ranges, creates month partitions for default rows and routes the staged observations through the parents with their existing IDs and values. It checks moved row counts and requires the defaults to be empty before committing. A competing command exits immediately. The lock wait is bounded to five seconds per acquisition. Errors roll back DDL and row moves across both tables.
4. Run `--check`, compare row counts, time ranges and representative reports with the pre-repair values, then resume ingestion. Reports use timestamps in the configured site timezone, so a legacy row whose stored calendar fields disagree with its timestamp appears in the timestamp's period.

There is no Django migration. A successful repair keeps the same parent schema and can be read by the prior application release. For a full rollback of the layout, keep writers paused, restore the verified pre-repair dump into a separate database and check its counts and bounds before switching the application back. If ingestion has resumed, keep the repaired database and reconcile subsequent observations before switching.
