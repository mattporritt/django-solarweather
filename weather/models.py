# ==============================================================================
#
# This file is part of SolarWeather.
#
# SolarWeather is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# SolarWeather is distributed  WITHOUT ANY WARRANTY:
# without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
# See the GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this software.  If not, see <http://www.gnu.org/licenses/>.
# ==============================================================================

# ==============================================================================
#
# @author Matthew Porritt
# @copyright  2021 onwards Matthew Porritt (mattp@catalyst-au.net)
# @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
# ==============================================================================

from django.db import models
from psqlextra.types import PostgresPartitioningMethod
from psqlextra.models import PostgresPartitionedModel

class WeatherData(PostgresPartitionedModel):
    """
    This model stores the data received from the weather station.
    """
    class PartitioningMeta:
        method = PostgresPartitioningMethod.RANGE
        key = ['time_stamp']

    source_id = models.CharField(max_length=64, default='legacy-weather')
    received_at = models.DateTimeField(null=True, blank=True)
    quality = models.CharField(max_length=8, default='legacy')

    indoor_temp = models.FloatField(null=True, blank=True)
    outdoor_temp = models.FloatField(null=True, blank=True)
    indoor_feels_temp = models.FloatField(null=True, blank=True)
    outdoor_feels_temp = models.FloatField(null=True, blank=True)
    indoor_dew_temp = models.FloatField(null=True, blank=True)
    outdoor_dew_temp = models.FloatField(null=True, blank=True)
    dew_point = models.FloatField(null=True, blank=True)
    wind_chill = models.FloatField(null=True, blank=True)
    indoor_humidity = models.FloatField(null=True, blank=True)
    outdoor_humidity = models.FloatField(null=True, blank=True)
    wind_speed = models.FloatField(null=True, blank=True)
    wind_gust = models.FloatField(null=True, blank=True)
    wind_direction = models.FloatField(null=True, blank=True)
    absolute_pressure = models.FloatField(null=True, blank=True)
    pressure = models.FloatField(null=True, blank=True)
    rain = models.FloatField(null=True, blank=True)
    daily_rain = models.FloatField(null=True, blank=True)
    weekly_rain = models.FloatField(null=True, blank=True)
    monthly_rain = models.FloatField(null=True, blank=True)
    solar_radiation = models.FloatField(null=True, blank=True)
    uv_index = models.IntegerField(null=True, blank=True)
    daily_max_gust = models.FloatField(null=True, blank=True)
    rain_rate = models.FloatField(null=True, blank=True)
    event_rain = models.FloatField(null=True, blank=True)
    hourly_rain = models.FloatField(null=True, blank=True)
    yearly_rain = models.FloatField(null=True, blank=True)
    total_rain = models.FloatField(null=True, blank=True)
    upload_interval_seconds = models.PositiveIntegerField(null=True, blank=True)
    date_utc = models.DateTimeField()
    time_stamp = models.IntegerField(db_index=True)
    time_year = models.IntegerField(db_index=True)
    time_month = models.IntegerField(db_index=True)
    time_day = models.IntegerField(db_index=True)
    software_type = models.CharField(max_length=100, null=True, blank=True)
    action = models.CharField(max_length=100, null=True, blank=True)
    real_time = models.IntegerField(null=True, blank=True)
    radio_freq = models.IntegerField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['source_id', 'time_stamp'],
                condition=~models.Q(quality='legacy'),
                name='weather_canonical_observation',
            ),
        ]
        indexes = [
            models.Index(fields=['indoor_temp', 'time_year']),
            models.Index(fields=['outdoor_temp', 'time_year']),
            models.Index(fields=['indoor_feels_temp', 'time_year']),
            models.Index(fields=['outdoor_feels_temp', 'time_year']),
            models.Index(fields=['indoor_dew_temp', 'time_year']),
            models.Index(fields=['outdoor_dew_temp', 'time_year']),
            models.Index(fields=['dew_point', 'time_year']),
            models.Index(fields=['wind_chill', 'time_year']),
            models.Index(fields=['indoor_humidity', 'time_year']),
            models.Index(fields=['outdoor_humidity', 'time_year']),
            models.Index(fields=['wind_speed', 'time_year']),
            models.Index(fields=['wind_gust', 'time_year']),
            models.Index(fields=['wind_direction', 'time_year']),
            models.Index(fields=['absolute_pressure', 'time_year']),
            models.Index(fields=['pressure', 'time_year']),
            models.Index(fields=['rain', 'time_year']),
            models.Index(fields=['daily_rain', 'time_year']),
            models.Index(fields=['weekly_rain', 'time_year']),
            models.Index(fields=['monthly_rain', 'time_year']),
            models.Index(fields=['solar_radiation', 'time_year']),
            models.Index(fields=['uv_index', 'time_year']),
        ]
