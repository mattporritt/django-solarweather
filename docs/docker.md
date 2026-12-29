# Running SolarWeather with Docker Compose

Use Docker with BuildKit and the Compose plugin supporting `up --wait`. Run these commands from the project root. The first build downloads Python, Node and PostgreSQL images and locked dependencies. Local Python and Node installations are unnecessary.

On a [shared Docker host](shared-host.md), choose the project name, network and reverse proxy configuration first. The proxy override is optional.

## Start a new installation

```sh
sh docker/initialise-env.sh
docker compose up -d --build --wait
docker compose ps -a
curl -fsS http://127.0.0.1:8000/healthz/
```

The setup script requires OpenSSL and creates a private `.env` with three random secrets. It refuses to overwrite an existing file. Alternatively copy [the template](../.env.example), set permissions to 0600 and provide three distinct random secrets. Keep an encrypted copy with your backups. Anyone with Docker administrator access can read container environment values.

Open [the weather dashboard](http://127.0.0.1:8000/). The default stack enables weather and starts with an empty database. The health endpoint confirms PostgreSQL connectivity. The dashboard shows a waiting message until the first observation arrives.

## Choose an installation mode

Set these values in the private `.env` or export them for local Django. An explicitly blank adapter disables its source even if other settings still exist. Replace `inverter.example` with the host of your Fronius inverter. Run `python manage.py check` to validate the enabled adapters. Compose checks them before migrating and starting the web service.

| Mode | `WEATHER_ADAPTER` | `SOLAR_ADAPTER` | `SOLAR_API` | Compose startup |
| --- | --- | --- | --- | --- |
| Weather only, legacy station | `weather.adapters.LegacyWeatherAdapter` | Empty | Empty | `docker compose up -d --build --wait` |
| Weather only, Ecowitt station | `weather.adapters.EcowittWeatherAdapter` | Empty | Empty | `docker compose up -d --build --wait` |
| Solar only | Empty | `solar.adapters.FroniusAdapter` | `inverter.example` | `docker compose --profile solar up -d --build --wait` |
| Combined | `weather.adapters.LegacyWeatherAdapter` | `solar.adapters.FroniusAdapter` | `inverter.example` | `docker compose --profile solar up -d --build --wait` |

When you disable solar on an existing Compose installation, run `docker compose --profile solar stop scheduler` before restarting with the new settings. For an installation with both adapters blank, `/` shows setup instructions. When weather is enabled, `/` shows weather. Otherwise it shows solar if enabled.

Disabled pages and disabled legacy weather uploads return HTTP 404. A valid `/dataajax/` request for a disabled dashboard returns HTTP 404 with `{"error":"Dashboard disabled"}`. Omit `dashboard` to use the same selection as `/`. If supplied, use `dashboard=weather` or `dashboard=solar`, and use `history=0` (live) or `history=1` (dated). Supply a `date=YYYY-MM-DD` in the site timezone or a signed 32-bit integer `timestamp` in epoch seconds. An omitted or zero timestamp uses the current time. Invalid, repeated or conflicting parameters return HTTP 400.

Live dashboards show each source's last observation time in the site's timezone. Observations at least five minutes old are marked stale. A source that resumes reporting clears the stale marker on the next dashboard refresh after a fresh observation is stored. The live JSON includes `observation` with a Unix-seconds `timestamp` or null, and a boolean `stale`. The live solar response also includes `weather_observation` for its optional light readings. Missing readings display as an em dash, and a measured zero displays as zero. The live solar dashboard hides the light card when weather is disabled. Solar adapters that declare only generation do not show the grid or household usage sections. Date selectors use the stored range for their own source and are disabled while that source has no readings.

### Check a disposable installation with example data

Use a fresh checkout with the default Compose file for this example. Only load fixtures into an empty, disposable project. They have fixed IDs and historical timestamps. For example, use another Compose project and host port to keep trial data separate from a real installation.

```sh
SOLAR_API=inverter.invalid WEB_PORT=18000 docker compose -p solarweather-demo up -d --build --wait
docker compose -p solarweather-demo exec web python manage.py loaddata weatherdata solardata
```

Use [weather history](http://127.0.0.1:18000/history/) for 17 June 2021 and [solar history](http://127.0.0.1:18000/solar/history/) for 17 September 2021. Remove the demo containers with `docker compose -p solarweather-demo down`. The demo volumes remain for future runs.

Use the [browser smoke check](development.md#browser-and-benchmark-smoke-checks) to repeat the mode matrix and the simulated outage and recovery through the same scheduler.

The mode change adds no database migration. For rollback, restore the previous application revision and source environment and recreate the affected services using the same volumes.

### Receive WS2910 uploads on a private LAN

1. In the console's custom server settings, use the Ecowitt protocol with path `/ecowitt` and a 60-second interval. The [physical probe trial](device-discovery.md#physical-trial-results) verified form-encoded HTTP POSTs at that path and cadence. Before changing the console, save the previous destination and enabled state privately. Confirm the installed firmware's options and obtain the console's `PASSKEY` from a private local upload if needed. Keep the passkey, station identifiers and raw form data out of terminal output, proxy logs and published evidence.
2. Set `WEATHER_ADAPTER=weather.adapters.EcowittWeatherAdapter`, a distinct `WEATHER_SOURCE_ID` such as `garden-ecowitt`, and `ECOWITT_PASSKEY` in the private `.env`. For weather-only operation, set `SOLAR_ADAPTER=` and `SOLAR_API=`, and start Compose without the solar profile. Run `docker compose up -d --build --wait`. The startup check rejects an enabled Ecowitt adapter without a valid passkey.
3. Keep the normal web binding on loopback. Give the console a separate LAN route, limited to its source address and to `POST /ecowitt`, using a local proxy or firewall and a path-restricting proxy. Point the console at that LAN listener. Keep `/ecowitt` and `/weatherstation/` off the browser listener and the public internet. See [shared host routing](shared-host.md). Apply the 4 KiB body limit at the proxy too and omit query strings and bodies from upload logs. HTTP carries the passkey in plaintext, so use a trusted local network.
4. Expect plain-text `success` with HTTP 200 after the observation commits or an existing observation is confirmed. A database failure returns 503. The probe saw subsequent newer observations after a 503. Plan for a gap when delivery fails. Replay sanitised samples first, then verify the actual console, including credential delivery and destination restoration, in [#32](https://github.com/mattporritt/django-solarweather/issues/32) after [#14](https://github.com/mattporritt/django-solarweather/issues/14).
5. To roll back, restore the console's prior destination and enabled state, confirm reporting there, and remove the dedicated upload route. Restore the previous adapter and source settings and recreate the application services with the same volumes. The receiver adds no migration. Keep its stored observations under their existing source alias.

The [Compose CI job](../.github/workflows/ci.yml) runs the simulated trial. To reproduce it in a clean checkout, run `sh docker/initialise-env.sh` once, then `python3 tests/compose/ecowitt.py`. The script creates a unique loopback-only project, replays all six reviewed uploads, forces a PostgreSQL write failure, and checks live and dated readings after clearing the cache and recreating the web container. It removes only its own disposable volumes.

## Services and limits

| Service | Purpose |
| --- | --- |
| `db` | PostgreSQL 17 on the Compose network only. A named volume holds the database. First-time initialisation creates the application role as database owner without cluster superuser privileges. |
| `migrate` | Waits for PostgreSQL, runs Django migrations once, then exits with status 0. A failure prevents web and scheduler startup. Check `docker compose logs migrate`, correct the issue and repeat startup. |
| `web` | Gunicorn serves Django on container port 8000. WhiteNoise serves the bundled styles, Chart.js, dashboard modules and fonts. |
| `scheduler` | Optional Fronius polling process, independent of the web workers. |

All application services run as UID 10001 from the same image with a read-only root filesystem. The writable cache volume is shared across workers. The database and cache volume names depend on the Compose project name. Keep that name stable if moving the checkout.

Set `TIME_ZONE` to the site's IANA timezone before ingesting observations. Leave `WEB_BIND=127.0.0.1` for a host-local reverse proxy. For LAN access, set a specific LAN address and add the address or hostname to `DJANGO_ALLOWED_HOSTS` while keeping `127.0.0.1` for health checks. Use `WEB_PORT` to avoid service conflicts. Limit access to trusted devices. The existing station endpoint accepts writes and the dashboards have no built-in authentication.

Web and database services each default to one CPU and 512 MiB, with two web workers. The migration process uses the web limits. The optional scheduler gets half a CPU and 256 MiB. Adjust `WEB_CONCURRENCY`, `*_CPUS` and `*_MEMORY` in `.env` after observing `docker stats` during peak load. Each service rotates three local log files of up to 10 MiB each. Watch database disk growth separately.

## Optional Fronius polling

Use the solar profile for a pull adapter. For the legacy Fronius API, set `SOLAR_API` to a reachable hostname, IPv4 address or bracketed IPv6 address, optionally followed by a port. Use the address alone, such as `[2001:db8::1]:8080`. Stop any earlier cron collector before starting this one.

```sh
docker compose --profile solar up -d --build --wait
docker compose --profile solar logs --tail 30 scheduler
docker compose --profile solar stop scheduler
```

The scheduler runs one `queryinverter` command at a time and terminates a slow command after `POLL_SECONDS` (default 20). Run a single scheduler per installation. Re-enable it explicitly after stopping it or restarting the Docker daemon. Station uploads need no polling process. A disabled solar adapter causes the scheduler to exit before starting a poll. See the [device adapter guide](device-adapters.md) for source settings, replay and migration guidance.

## Check partition coverage

Run partition maintenance from the installation directory, using the same Compose project and site timezone as the web service. The commands work in weather-only mode. For a new or upgraded database, follow the [repair and rollback procedure](development.md#repair-legacy-and-default-rows), using `docker compose exec -T web` before the Django commands.

Schedule the two commands below daily in the host's job runner during a quiet period. Capture stdout and alert on nonzero exit status, including when the apply step fails. Use the installation directory as the job's working directory.

```sh
docker compose exec -T web python manage.py createpartitions
docker compose exec -T web python manage.py createpartitions --check
```

The check logs uncovered timestamp ranges and default row counts, and fails for actionable gaps or default rows. Run `--repair` during a planned maintenance window after reviewing the audit and backup. See [#18](https://github.com/mattporritt/django-solarweather/issues/18) for integrated scheduling and source health.

## Maintenance and recovery

- Stop and remove containers while retaining data with `docker compose --profile solar down`. Avoid the `--volumes` flag on a real installation.
- To restart, use the startup command above and include `--profile solar` if required. Migrations already applied will be skipped.
- Database role and password settings initialise a new volume once. Editing `.env` alone cannot rotate credentials on existing volumes. Keep the existing configuration during upgrades.
- Before upgrading, record the running revision and set `BACKUP` to a new absolute archive path outside the source tree. Stop active writers and create a logical backup from the repository root.

```sh
umask 077
docker compose --profile solar stop scheduler web
docker compose exec -T db sh -c 'pg_dump -U postgres -Fc "$POSTGRES_DB"' > "${BACKUP:?Set BACKUP to a new archive path}"
docker compose exec -T db pg_restore --list < "$BACKUP"
```

Check that the dump completed successfully and rehearse a restore into a separate empty database before relying on it. Keep a copy off-host. Select the desired code revision and rerun the startup command. Check the migration log, health endpoint, history dates and record counts before resuming polling.

For rollback with a compatible schema, stop the stack, return to the previous revision and rebuild using the same project name and volumes. If a migration is incompatible, keep the failed volume untouched, start a separate database with a new project name and restore the backup there before starting the previous application. Reconcile new observations and verify the restored data before switching the collector. Never start two writers for one device.

## Architecture checks

Compose builds for the local machine by default. On an engine with a multi-platform image store and cross-architecture support, this command builds both Linux variants.

```sh
docker buildx build --platform linux/amd64,linux/arm64 --load -t solarweather-check:local .
```

The December 2026 smoke test used Docker Desktop on Apple Silicon. The Linux ARM64 stack passed startup, fixture loading, dashboard and static asset requests, a simulated Fronius poll and container recreation with 321 fixture rows retained. Both image variants built. The AMD64 image ran Django's migration check under emulation against the ARM64 database. Native x86 performance and live equipment still need validation.
