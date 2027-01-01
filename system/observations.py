"""Validate and store observations from push receivers and scheduled pollers."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as datetime_timezone
import math
import re
from uuid import uuid4

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string
from django.utils.timezone import get_default_timezone, is_aware, now

from solar.models import SolarData
from system.models import SolarPeriodRevision
from weather.models import WeatherData


class InvalidObservation(ValueError):
    pass


class AdapterUnavailable(ValueError):
    pass


@dataclass(frozen=True)
class Channel:
    unit: str
    minimum: float | None = None
    maximum: float | None = None
    integer: bool = False


TEMPERATURE = Channel('°C', -150, 150)
HUMIDITY = Channel('%', 0, 100)
POWER = Channel('W', 0)
LEGACY_WEATHER_CHANNELS = {
    'indoor_temp': TEMPERATURE,
    'outdoor_temp': TEMPERATURE,
    'indoor_feels_temp': TEMPERATURE,
    'outdoor_feels_temp': TEMPERATURE,
    'indoor_dew_temp': TEMPERATURE,
    'outdoor_dew_temp': TEMPERATURE,
    'dew_point': TEMPERATURE,
    'wind_chill': TEMPERATURE,
    'indoor_humidity': HUMIDITY,
    'outdoor_humidity': HUMIDITY,
    'wind_speed': Channel('km/h', 0),
    'wind_gust': Channel('km/h', 0),
    'wind_direction': Channel('°', 0, 360),
    'absolute_pressure': Channel('hPa', 0),
    'pressure': Channel('hPa', 0),
    'rain': Channel('mm', 0),
    'daily_rain': Channel('mm', 0),
    'weekly_rain': Channel('mm', 0),
    'monthly_rain': Channel('mm', 0),
    'solar_radiation': Channel('W/m²', 0),
    'uv_index': Channel('index', 0, 2147483647, integer=True),
}
WEATHER_CHANNELS = {
    **LEGACY_WEATHER_CHANNELS,
    'daily_max_gust': Channel('km/h', 0),
    'rain_rate': Channel('mm/h', 0),
    'event_rain': Channel('mm', 0),
    'hourly_rain': Channel('mm', 0),
    'yearly_rain': Channel('mm', 0),
    'total_rain': Channel('mm', 0),
}
SOLAR_CHANNELS = {
    'grid_power_usage_real': Channel('W'),
    'grid_power_factor': Channel('ratio', -1, 1),
    'grid_power_apparent': Channel('VA', 0),
    'grid_power_reactive': Channel('var'),
    'grid_ac_voltage': Channel('V', 0),
    'grid_ac_current': Channel('A'),
    'inverter_ac_frequency': Channel('Hz', 0),
    'inverter_ac_current': Channel('A', 0),
    'inverter_ac_voltage': Channel('V', 0),
    'inverter_ac_power': POWER,
    'inverter_daily_energy_wh': Channel('Wh', 0, 2147483647, integer=True),
    'inverter_dc_current': Channel('A', 0),
    'inverter_dc_voltage': Channel('V', 0),
    'power_consumption': POWER,
}
DOMAINS = {
    'weather': (WeatherData, WEATHER_CHANNELS),
    'solar': (SolarData, SOLAR_CHANNELS),
}


@dataclass(frozen=True)
class Sample:
    observed_at: datetime
    measurements: Mapping[str, float | None]
    metadata: Mapping[str, str | int] | None = None


def validate_source_id(alias):
    if not isinstance(alias, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', alias):
        raise InvalidObservation('Invalid source alias.')
    return alias


def source_id(domain):
    return validate_source_id(getattr(settings, f'{domain.upper()}_SOURCE_ID'))


def readings(domain):
    model, _ = DOMAINS[domain]
    return model.objects.filter(source_id=source_id(domain))


def adapter_path(domain):
    return getattr(settings, f'{domain.upper()}_ADAPTER')


def adapter_class(domain):
    path = adapter_path(domain)
    if not path:
        raise AdapterUnavailable('Source is disabled.')
    adapter = import_string(path)
    if adapter.domain != domain or adapter.transport not in ('push', 'pull'):
        raise AdapterUnavailable('Adapter has an invalid domain or transport.')
    return adapter


def collect(domain, transport, payload=None):
    """Resolve the configured source and pass its normalized sample to storage."""
    configured_adapter = adapter_class(domain)
    if configured_adapter.transport != transport:
        raise AdapterUnavailable('Source does not support this collection method.')

    alias = source_id(domain)
    adapter = configured_adapter()
    received_at = now()
    if transport == 'push':
        sample = adapter.read(payload)
    else:
        sample = adapter.read()
        received_at = now()
    return ingest(domain, alias, adapter.channels, sample, received_at)


def validate_channels(channels, schema):
    if not isinstance(channels, Mapping) or not channels:
        raise InvalidObservation('Adapter must declare a nonempty mapping of channels to units.')
    for name, unit in channels.items():
        if name not in schema or schema[name].unit != unit:
            raise InvalidObservation(f'Unsupported channel or unit for {name}.')


def validate_measurements(sample, channels, schema):
    validate_channels(channels, schema)
    if not isinstance(sample.measurements, Mapping) or sample.measurements.keys() - channels.keys():
        raise InvalidObservation('Sample contains undeclared channels.')

    values = {}
    for name, value in sample.measurements.items():
        if value is None:
            continue
        channel = schema[name]
        if (type(value) not in (int, float) or abs(value) > 1e12 or not math.isfinite(value)
                or (channel.integer and type(value) is not int)
                or (channel.minimum is not None and value < channel.minimum)
                or (channel.maximum is not None and value > channel.maximum)):
            raise InvalidObservation(f'Invalid measurement for {name}.')
        values[name] = value
    if not values:
        raise InvalidObservation('Sample contains no measurements.')
    return values


def solar_period_start(day, period):
    if period == 'week':
        return day - timedelta(days=(day.weekday() + 1) % 7)
    if period == 'month':
        return day.replace(day=1)
    if period == 'year':
        return day.replace(month=1, day=1)
    return day


def _revise_solar_periods(alias, utc_day):
    # Reports use timestamps in the reader's timezone. An observation can
    # map to the UTC day or an adjacent local date, depending on the reader.
    days = [utc_day + timedelta(days=offset) for offset in (-1, 0, 1)]
    periods = sorted({
        (period, solar_period_start(day, period))
        for day in days for period in ('day', 'week', 'month', 'year')
    })

    # Publish revisions in the same commit as the observation. Cache readers
    # in other processes see the change even if the cache backend is down.
    revision = uuid4()
    SolarPeriodRevision.objects.bulk_create(
        [
            SolarPeriodRevision(
                source_id=alias, period=period, start=start, revision=revision,
            )
            for period, start in periods
        ],
        update_conflicts=True, update_fields=('revision',), unique_fields=('source_id', 'period', 'start'),
    )


def ingest(domain, alias, channels, sample, received_at):
    """First valid sample wins at the device's whole-second resolution."""
    model, schema = DOMAINS[domain]
    validate_source_id(alias)
    if not isinstance(received_at, datetime) or not is_aware(received_at):
        raise InvalidObservation('Receipt time must include a UTC offset.')
    observed_at = sample.observed_at
    if not isinstance(observed_at, datetime) or not is_aware(observed_at):
        raise InvalidObservation('Observation time must include a UTC offset.')
    observed_at = observed_at.astimezone(datetime_timezone.utc)
    if observed_at.microsecond or not 0 <= observed_at.timestamp() <= 2147483647:
        raise InvalidObservation('Observation time must be a whole UTC second in the supported range.')

    values = validate_measurements(sample, channels, schema)
    quality = 'partial' if channels.keys() - values.keys() else 'complete'
    local_time = observed_at.astimezone(get_default_timezone())
    if domain == 'weather':
        metadata = sample.metadata or {}
        for name, value in metadata.items():
            if (name in ('software_type', 'action') and isinstance(value, str)
                    and len(value) <= 100 and '\x00' not in value):
                values[name] = value
            elif name in ('real_time', 'radio_freq') and type(value) is int and 0 <= value <= 2147483647:
                values[name] = value
            elif name == 'upload_interval_seconds' and type(value) is int and 1 <= value <= 2147483647:
                values[name] = value
            else:
                raise InvalidObservation('Invalid weather protocol metadata.')
        values['date_utc'] = observed_at
    elif 'inverter_ac_power' in values and 'grid_power_usage_real' in values:
        values['power_consumption'] = abs(values['inverter_ac_power'] + values['grid_power_usage_real'])

    values.update(received_at=received_at, quality=quality, time_year=local_time.year,
                  time_month=local_time.month, time_day=local_time.day)
    from system.summaries import source_lock, update_for_observation

    with transaction.atomic():
        source_lock(domain, alias)
        matching = model.objects.filter(source_id=alias, time_stamp=int(observed_at.timestamp()))
        # Historical collisions may contain different readings. Keep the raw
        # rows, and acknowledge replays without appending a new row.
        legacy = matching.filter(quality='legacy').order_by('id').first()
        if legacy is not None:
            return legacy, False
        row, created = matching.exclude(quality='legacy').get_or_create(
            source_id=alias, time_stamp=int(observed_at.timestamp()), defaults=values
        )
        if created:
            update_for_observation(domain, alias, row)
            if domain == 'solar':
                _revise_solar_periods(alias, observed_at.date())
    return row, created
