"""Repeatable 2025 Melbourne weather and solar workloads for an empty database."""

import math
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import django
from django.conf import settings
from django.core.management import call_command, get_commands
from django.db import connection, connections

OUTPUT = Path(__file__).resolve().parents[1] / "_smoke_test" / "benchmark"
SITE = ZoneInfo("Australia/Melbourne")
START = datetime(2025, 1, 1, tzinfo=SITE)
EPOCH = int(START.timestamp())
SOURCE_IDS = {"weather": "benchmark-weather", "solar": "benchmark-solar"}


def midnight(days):
    return int((START + timedelta(days=days)).timestamp())


@contextmanager
def database(poll_seconds=20, cache_enabled=True):
    """Only ever run against a new, private, socket-only PostgreSQL cluster."""
    if settings.configured:
        raise RuntimeError("Run in its own Python process, outside manage.py.")
    # A libpq host address or service entry can supersede the local socket.
    for variable in ("PGSERVICE", "PGHOSTADDR", "PGOPTIONS"):
        if os.getenv(variable):
            raise RuntimeError(f"Unset {variable} before running the benchmark")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    # Keep the private socket path short enough for standard CI checkout paths.
    with tempfile.TemporaryDirectory(dir=OUTPUT.parent, prefix="bench-") as directory:
        root = Path(directory)
        data = root / "pg"
        if len(os.fsencode(data / ".s.PGSQL.5432")) >= 104:
            raise ValueError("Use a shorter checkout path for the private PostgreSQL socket")
        subprocess.run(
            ["initdb", "-D", data, "-U", "bench", "--locale=C", "-E", "UTF8",
             "--auth-local=trust", "--auth-host=reject"],
            check=True, stdout=subprocess.DEVNULL,
        )
        ctl = ["pg_ctl", "-w", "-D", data]
        subprocess.run(
            [*ctl, "-l", root / "postgres.log", "-o", "-k . -h '' -p 5432 -c shared_buffers=128MB", "start"],
            check=True,
        )
        try:
            backend = 'filebased.FileBasedCache' if cache_enabled else 'dummy.DummyCache'
            settings.configure(
                SECRET_KEY="benchmark-only",
                ALLOWED_HOSTS=["testserver"],
                TIME_ZONE=SITE.key,
                USE_TZ=True,
                WEATHER_ADAPTER="weather.adapters.LegacyWeatherAdapter",
                SOLAR_ADAPTER="solar.adapters.FroniusAdapter",
                SOLAR_API="inverter.invalid",
                SOLAR_POLL_SECONDS=poll_seconds,
                WEATHER_SOURCE_ID=SOURCE_IDS["weather"],
                SOLAR_SOURCE_ID=SOURCE_IDS["solar"],
                ROOT_URLCONF="solarweather.urls",
                INSTALLED_APPS=["django.contrib.contenttypes", "django.contrib.postgres",
                                "psqlextra", "system", "solar", "weather"],
                DATABASES={"default": {"ENGINE": "psqlextra.backend", "NAME": "postgres",
                                        "HOST": str(data), "PORT": 5432, "USER": "bench"}},
                CACHES={"default": {"BACKEND": f"django.core.cache.backends.{backend}",
                                    "LOCATION": str(root / "cache")}},
            )
            os.environ["TZ"] = SITE.key
            time.tzset()
            django.setup()
            with connection.cursor() as cursor:
                cursor.execute("SHOW data_directory")
                if not data.samefile(cursor.fetchone()[0]):
                    raise RuntimeError("Refusing to migrate a non-benchmark database")
            call_command("migrate", interactive=False, verbosity=0)
            yield
        finally:
            connections.close_all()
            subprocess.run([*ctl, "stop", "-m", "fast"], check=True)


# Vary power and temperature with a daily cycle, and generate stable values for
# the other channels. These are synthetic load samples, not physical predictions.
VALUES = {
    "time_stamp": "t",
    "date_utc": "to_timestamp(t)",
    "received_at": "to_timestamp(t)",
    "source_id": "%s",
    "quality": "'complete'",
    "time_year": "extract(year from local_time)",
    "time_month": "extract(month from local_time)",
    "time_day": "extract(day from local_time)",
    "software_type": "'synthetic'",
    "action": "'replay'",
    "radio_freq": "1",
    "real_time": "1",
    "uv_index": "round(8 * light)",
    "solar_radiation": "800 * light",
    "indoor_temp": "20 + 4 * light",
    "outdoor_temp": "10 + 15 * light",
    "inverter_ac_power": "3500 * light",
    "power_consumption": "500 + load",
    "grid_power_usage_real": "500 + load - 3500 * light",
}


def insert_statement(model):
    fields = [field.column for field in model._meta.fields if not field.primary_key]
    columns = ", ".join(connection.ops.quote_name(name) for name in fields)
    values = ", ".join(VALUES.get(name, f"mod(t, {i + 11})") for i, name in enumerate(fields))
    table = connection.ops.quote_name(model._meta.db_table)
    return f"""
        INSERT INTO {table} ({columns})
        SELECT {values}
        FROM (
            SELECT t, local_time, mod(t, 503) AS load,
                   greatest(0, -cos(extract(epoch from local_time::time) * pi() / 43200)) AS light
            FROM (
                SELECT t, to_timestamp(t) AT TIME ZONE %s AS local_time
                FROM generate_series(%s, %s, %s) AS t
            ) AS samples
        ) AS measurements
    """


def samples(start, stop, step):
    """Keep each source on its own clock even across uneven batch boundaries."""
    return range(start + (EPOCH - start) % step, stop, step)


def insert(source, start, stop):
    statement, step, alias = source
    rows = samples(start, stop, step)
    if not rows:
        return 0
    with connection.cursor() as cursor:
        cursor.execute(statement, [alias, SITE.key, rows.start, rows.stop - 1, step])
        if cursor.rowcount != len(rows):
            raise RuntimeError("Unexpected row count")
        return cursor.rowcount


def ingest_wave(domain, start, stop, step):
    """Use the shared ingestion service for the writes timed during requests."""
    from system.observations import DOMAINS, Sample, ingest

    rows = samples(start, stop, step)
    for timestamp in rows:
        instant = datetime.fromtimestamp(timestamp, timezone.utc)
        local = instant.astimezone(SITE)
        seconds = local.hour * 3600 + local.minute * 60 + local.second
        light = max(0, -math.cos(seconds * math.pi / 43200))
        if domain == 'solar':
            power = 3500 * light
            values = {'inverter_ac_power': power, 'grid_power_usage_real': 500 + timestamp % 503 - power}
        else:
            values = {
                'outdoor_temp': 10 + 15 * light, 'indoor_temp': 20 + 4 * light,
                'solar_radiation': 800 * light, 'uv_index': round(8 * light),
            }
        schema = DOMAINS[domain][1]
        units = {name: schema[name].unit for name in values}
        _, created = ingest(domain, SOURCE_IDS[domain], units, Sample(instant, values), instant)
        if not created:
            raise RuntimeError('Synthetic write unexpectedly replayed an observation')
    return len(rows)


def seed(sources, start, stop):
    """Limit each initial load transaction to one week."""
    for t in range(start, stop, 7 * 86400):
        for source in sources.values():
            insert(source, t, min(stop, t + 7 * 86400))
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE solar_solardata")
        cursor.execute("ANALYZE weather_weatherdata")
    if 'rebuildsummaries' in get_commands():
        first = datetime.fromtimestamp(start, SITE).date()
        last = datetime.fromtimestamp(stop - 1, SITE).date()
        call_command('rebuildsummaries', start=first, end=last, verbosity=0)


def prepare(cadences, last_day):
    from solar.models import SolarData
    from weather.models import WeatherData

    sources = {}
    for name, model in (("solar", SolarData), ("weather", WeatherData)):
        for month in range(1, 13):
            lower = START.replace(month=month)
            if lower.timestamp() >= midnight(last_day):
                break
            upper = (lower + timedelta(days=32)).replace(day=1)
            with connection.schema_editor() as editor:
                editor.add_range_partition(model, f"2025_{month:02}", int(lower.timestamp()), int(upper.timestamp()))
        sources[name] = (insert_statement(model), cadences[name], SOURCE_IDS[name])
    return sources
