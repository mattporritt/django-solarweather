# SolarWeather

A Django application for collecting solar inverter and weather station readings, with live dashboards and date-based history.

## Run locally with Docker Compose

From a fresh checkout with Docker Compose and OpenSSL installed, run

```sh
sh docker/initialise-env.sh
docker compose up -d --build --wait
```

Open [weather](http://127.0.0.1:8000/) or [solar](http://127.0.0.1:8000/solar/). The setup script creates a private `.env` once. On later starts run only the Compose command. The default deployment binds to loopback and starts with no readings. Use the [disposable fixture example](docs/docker.md#check-a-disposable-installation-with-example-data) to explore historical data without hardware.

For a machine serving several applications, choose the [shared-host setup](docs/shared-host.md) before first startup. The optional proxy configuration leaves all host ports unpublished.

## Guides

- [Agent handoff and task map](docs/agent-handoff.md) and [repository instructions](AGENTS.md)
- [Docker deployment, backups and recovery](docs/docker.md)
- [Development setup, asset build and tests](docs/development.md)
- [WS2910 upload trial and Solis telemetry options](docs/device-discovery.md)
- [Reproducible dashboard benchmark and results](docs/benchmark.md)
- [Work plan](docs/work-plan.md) and [GitHub tracker](https://github.com/mattporritt/django-solarweather/issues/3)

The existing collector supports legacy weather station GET uploads and optional Fronius polling. Ecowitt and Solis production adapters are still planned. Review network access before changing the bind address. The dashboards and legacy ingestion endpoint do not require authentication.
