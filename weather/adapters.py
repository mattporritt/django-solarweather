"""Adapters for legacy station GET and Ecowitt custom server uploads."""

from datetime import datetime, timezone
from hmac import compare_digest

from django.conf import settings
from django.views.decorators.debug import sensitive_variables

from system.conversion import UnitConversion
from system.observations import (
    InvalidObservation, LEGACY_WEATHER_CHANNELS, Sample, validate_measurements,
)
from weather import ecowitt
from weather.weatherdata import WeatherData


class EcowittAccessDenied(Exception):
    pass


class EcowittWeatherAdapter:
    domain = 'weather'
    transport = 'push'
    channels = ecowitt.CHANNELS

    def __init__(self):
        passkey = settings.ECOWITT_PASSKEY
        if not passkey:
            raise InvalidObservation("Set ECOWITT_PASSKEY to the console's PASSKEY.")
        self._passkey = passkey.encode('utf-8')

    @sensitive_variables()
    def read(self, payload):
        supplied = payload.get('PASSKEY', '').encode('utf-8')
        if not compare_digest(self._passkey, supplied):
            raise EcowittAccessDenied
        return ecowitt.normalize(payload)


class LegacyWeatherAdapter:
    domain = 'weather'
    transport = 'push'
    channels = {name: channel.unit for name, channel in LEGACY_WEATHER_CHANNELS.items()}

    fields = {
        'indoortempf': ('indoor_temp', UnitConversion.f_to_c),
        'tempf': ('outdoor_temp', UnitConversion.f_to_c),
        'dewptf': ('dew_point', UnitConversion.f_to_c),
        'windchillf': ('wind_chill', UnitConversion.f_to_c),
        'indoorhumidity': ('indoor_humidity', float),
        'humidity': ('outdoor_humidity', float),
        'windspeedmph': ('wind_speed', UnitConversion.mph_to_kmh),
        'windgustmph': ('wind_gust', UnitConversion.mph_to_kmh),
        'winddir': ('wind_direction', float),
        'absbaromin': ('absolute_pressure', UnitConversion.inhg_to_hpa),
        'baromin': ('pressure', UnitConversion.inhg_to_hpa),
        'rainin': ('rain', UnitConversion.in_to_mm),
        'dailyrainin': ('daily_rain', UnitConversion.in_to_mm),
        'weeklyrainin': ('weekly_rain', UnitConversion.in_to_mm),
        'monthlyrainin': ('monthly_rain', UnitConversion.in_to_mm),
        'solarradiation': ('solar_radiation', float),
        'UV': ('uv_index', int),
    }

    def read(self, payload):
        try:
            timestamp = datetime.strptime(payload.get('dateutc', '').replace('%20', ' '),
                                          '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
            values = {
                name: convert(int(payload[key]) if convert is int else float(payload[key]))
                for key, (name, convert) in self.fields.items() if key in payload
            }
            metadata = {
                name: convert(payload[key])
                for key, name, convert in (
                    ('softwaretype', 'software_type', str), ('action', 'action', str),
                    ('realtime', 'real_time', int), ('rtfreq', 'radio_freq', int),
                ) if key in payload
            }
        except (TypeError, ValueError, OverflowError) as exc:
            raise InvalidObservation('Invalid legacy weather payload.') from exc

        validate_measurements(Sample(timestamp, values), self.channels, LEGACY_WEATHER_CHANNELS)
        for location, wind in (('indoor', 0.1), ('outdoor', values.get('wind_speed'))):
            temp = values.get(f'{location}_temp')
            humidity = values.get(f'{location}_humidity')
            if temp is None or humidity is None:
                continue
            if wind is not None:
                values[f'{location}_feels_temp'] = WeatherData.get_apparent_temperature(
                    temp, humidity, wind, 0
                )
            if humidity > 0:
                values[f'{location}_dew_temp'] = WeatherData.get_dew_point(temp, humidity)
        return Sample(timestamp, values, metadata)
