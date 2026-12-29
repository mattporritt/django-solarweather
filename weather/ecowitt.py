"""Normalise the reviewed WS2910 custom-upload fields for observation storage."""

from datetime import datetime, timezone

from system.conversion import UnitConversion
from system.observations import InvalidObservation, Sample, WEATHER_CHANNELS


FIELDS = {
    'tempinf': ('indoor_temp', UnitConversion.f_to_c),
    'humidityin': ('indoor_humidity', float),
    'baromrelin': ('pressure', UnitConversion.inhg_to_hpa),
    'baromabsin': ('absolute_pressure', UnitConversion.inhg_to_hpa),
    'tempf': ('outdoor_temp', UnitConversion.f_to_c),
    'humidity': ('outdoor_humidity', float),
    'winddir': ('wind_direction', float),
    'windspeedmph': ('wind_speed', UnitConversion.mph_to_kmh),
    'windgustmph': ('wind_gust', UnitConversion.mph_to_kmh),
    'maxdailygust': ('daily_max_gust', UnitConversion.mph_to_kmh),
    'solarradiation': ('solar_radiation', float),
    'uv': ('uv_index', int),
    'rainratein': ('rain_rate', UnitConversion.in_to_mm),
    'eventrainin': ('event_rain', UnitConversion.in_to_mm),
    'hourlyrainin': ('hourly_rain', UnitConversion.in_to_mm),
    'dailyrainin': ('daily_rain', UnitConversion.in_to_mm),
    'weeklyrainin': ('weekly_rain', UnitConversion.in_to_mm),
    'monthlyrainin': ('monthly_rain', UnitConversion.in_to_mm),
    'yearlyrainin': ('yearly_rain', UnitConversion.in_to_mm),
    'totalrainin': ('total_rain', UnitConversion.in_to_mm),
}
CHANNELS = {name: WEATHER_CHANNELS[name].unit for name, _ in FIELDS.values()}


def normalize(payload):
    """Convert decoded form strings to a Sample for validation by ingest()."""
    try:
        observed_at = datetime.strptime(payload['dateutc'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
        measurements = {
            name: convert(int(payload[key]) if convert is int else float(payload[key]))
            for key, (name, convert) in FIELDS.items() if key in payload
        }
        metadata = {'upload_interval_seconds': int(payload['interval'])} if 'interval' in payload else None
    except (KeyError, TypeError, ValueError, OverflowError):
        raise InvalidObservation('Invalid Ecowitt observation.') from None
    return Sample(observed_at, measurements, metadata)
