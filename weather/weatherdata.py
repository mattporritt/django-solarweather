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

from system.freshness import observation_status
from system.charts import chart_series
from system.history import date_range, period_readings
from system.observations import WEATHER_CHANNELS, readings, source_id
from system.summaries import read_periods
from datetime import date, datetime
from django.utils.timezone import get_default_timezone
import math

import logging

# Get an instance of a logger
logger = logging.getLogger('django')


class WeatherData:
    """
    Class to get weather station data and related operations.
    """

    # Metrics we can query and get data for.
    weather_metrics = tuple(WEATHER_CHANNELS)

    # Metrics to get trend data for.
    weather_trends = [
        'indoor_temp',
        'outdoor_temp',
    ]

    @staticmethod
    def get_max(metric: str, period: str, time_obj: dict):
        return WeatherData._period_extremum('max', metric, period, time_obj)

    @staticmethod
    def get_min(metric: str, period: str, time_obj: dict):
        return WeatherData._period_extremum('min', metric, period, time_obj)

    @staticmethod
    def _period_extremum(aggregate, metric, period, time_obj):
        if period not in ('year', 'month', 'week', 'day'):
            return {}
        day = date(time_obj['year'], time_obj.get('month', 1), time_obj.get('day', 1))
        value = read_periods('weather', day, (period,))[period][f'{aggregate}imum'].get(metric)
        return {f'{metric}__{aggregate}': value}

    @staticmethod
    def get_latest(metric: str) -> dict:
        latest = readings('weather').order_by('-time_stamp', '-id').values(metric).first() or {}
        return {f'{metric}_latest': latest.get(metric)}

    @staticmethod
    def get_apparent_temperature(temp: float, humidity: float, wind: float, solar: float) -> float:
        """
        This method returns the Australian Apparent Temperature (AT),
        otherwise known as the "feels like" temperature.

        The formula used for the AT is the same as the one used by the
        Australian Bureau of Meteorology. It is an approximations of the
        value provided by a mathematical model of heat balance in the human body.
        It can includes the effects of temperature, humidity and wind-speed.
        If present it will also take into account solar radiation.

        :param temp: Temperature in degrees celsius.
        :param humidity: Percent relative humidity, e.g. 88(%).
        :param wind: Wind speed in kilometers per hour.
        :param solar: Net radiation absorbed per unit area of body surface (w/m2).
        :return:
        """

        # First convert wind speed from km/h to m/s.
        windms = wind / 3.6

        # Next calculate water vapour pressure.
        # This can be calculated from the temperature and relative humidity.
        exponent_val = (17.27 * temp) / (237.7 + temp)
        vapour = (humidity / 100) * 6.105 * (math.exp(exponent_val))

        # The algorithm is adjusted depending on if we have solar radiation or not.
        if solar > 0:
            at = temp + (0.348 * vapour) - (0.70 * windms) + ((0.70 * solar) / (windms + 10)) - 4.25
        else:
            at = temp + (0.348 * vapour) - (0.70 * windms) - 4.00

        return round(at, 3)

    @staticmethod
    def get_dew_point(temp: float, humidity: float) -> float:
        """
        Calculate the dew point temperature from temp and
        relative humidity.

        :param temp: Temperature in degrees celsius.
        :param humidity: Percent relative humidity, e.g. 88(%).
        :return:
        """

        ln_humid = math.log(humidity / 100)
        k_temp = 243.04 + temp

        dew_point = 243.04 * (ln_humid + ((17.625 * temp) / k_temp)) / (17.625 - ln_humid - ((17.625 * temp) / k_temp))

        return round(dew_point, 3)

    @staticmethod
    def get_data(timestamp: int = 0) -> dict:
        """
        Get all the data needed to display the weather dashboard.
        Data returned for all metrics:
            latest, daily max, daily min,
            monthly max, monthly min,
            yearly max, yearly min.

        :return:
        """

        # If timestamp is not provided default to now.
        if timestamp == 0:
            timestamp = datetime.now().timestamp()

        # Split out timestamp to date components.
        date_object = datetime.fromtimestamp(timestamp, get_default_timezone())
        time_obj = {
            'year': date_object.year,
            'month': date_object.month,
            'day': date_object.day

        }

        observations = readings('weather')
        latest = observations.order_by('-time_stamp', '-id').values('time_stamp', *WeatherData.weather_metrics).first() or {}
        extrema = read_periods('weather', date_object.date(), ('day', 'month', 'year'))
        labels = {'day': 'daily', 'month': 'monthly', 'year': 'yearly'}
        result_data = {'summary_complete': {period: report['complete'] for period, report in extrema.items()}}

        result_data['observation'] = observation_status(latest.get('time_stamp'), source_id('weather'))

        for metric in WeatherData.weather_metrics:
            result_data[metric] = {}
            result_data[metric]['latest'] = latest.get(metric)
            for period, values in extrema.items():
                label = labels[period]
                result_data[metric][f'{label}_min'] = values['minimum'].get(metric)
                result_data[metric][f'{label}_max'] = values['maximum'].get(metric)

            if metric in WeatherData.weather_trends:
                result_data[metric]['daily_trend'] = WeatherData.get_trend(metric, 'day', time_obj)

        return result_data

    @staticmethod
    def get_trend(metric: str, period: str, time_obj: dict) -> list:
        """
        Get the metric trend data for a given time period.

        :param metric: The metric to get the trend for, e.g. indoor_temp
        :param period: The period the trend relates to. i.e. 'year', 'month', 'day'.
        :param time_obj: The object that contains the time data.
        :return: The trend data.
        """

        return chart_series(readings('weather'), metric, period, time_obj)

    @staticmethod
    def get_history(timestamp: int) -> dict:
        """Use the selected day's final observation, never the live cache."""
        local_day = datetime.fromtimestamp(timestamp, get_default_timezone())
        parts = {'year': local_day.year, 'month': local_day.month, 'day': local_day.day}
        observations = readings('weather')
        day_readings = period_readings(observations, 'day', parts)
        last = day_readings.order_by('-time_stamp', '-id').values(*WeatherData.weather_metrics).first()
        extrema = read_periods('weather', local_day.date(), ('day',))['day']
        status = {'summary_complete': {'day': extrema['complete']}}
        if last is None:
            return {} if extrema['complete'] else status
        result = {
            metric: {
                'latest': value,
                'daily_min': extrema['minimum'].get(metric),
                'daily_max': extrema['maximum'].get(metric),
            }
            for metric, value in last.items()
        }
        result.update(status)
        for metric in WeatherData.weather_trends:
            result[metric]['daily_trend'] = chart_series(observations, metric, 'day', parts)
        return result

    @staticmethod
    def get_date_range() -> dict:
        return date_range(readings('weather'))
