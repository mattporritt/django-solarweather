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

Open [the weather dashboard](http://127.0.0.1:8000/) or [the solar dashboard](http://127.0.0.1:8000/solar/). The default stack starts with an empty database. It needs no device, cloud service or MQTT broker. A healthy response confirms that the application can query PostgreSQL. It does not imply that any observations have arrived.

### Check a disposable installation with example data

Use a fresh checkout with the default Compose file for this example. Only load fixtures into an empty, disposable project. They have fixed IDs and historical timestamps. For example, use another Compose project and host port to keep trial data separate from a real installation.

```sh
WEB_PORT=18000 docker compose -p solarweather-demo up -d --build --wait
docker compose -p solarweather-demo exec web python manage.py loaddata weatherdata solardata
```

Use [weather history](http://127.0.0.1:18000/history/) for 17 June 2021 and [solar history](http://127.0.0.1:18000/solar/history/) for 17 September 2021. Remove the demo containers with `docker compose -p solarweather-demo down`. The demo volumes remain for future runs.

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

Only enable this for the legacy Fronius API. Set `SOLAR_API` to a reachable hostname or address, optionally followed by a port, without an HTTP scheme or path. Stop any earlier cron collector before starting this one.

```sh
docker compose --profile solar up -d --build --wait
docker compose --profile solar logs --tail 30 scheduler
docker compose --profile solar stop scheduler
```

The scheduler runs one `queryinverter` command at a time and terminates a slow command after `POLL_SECONDS` (default 20). Run a single scheduler per installation. Re-enable it explicitly after stopping it or restarting the Docker daemon. Station uploads need no polling process. This profile provides the existing inverter poll only. See [the work plan](work-plan.md) for additional adapters, scheduled partition maintenance and collector recovery.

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
