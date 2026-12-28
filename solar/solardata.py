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

from datetime import datetime, timedelta
from django.utils.timezone import get_default_timezone
from django.db.models import Max
from system.conversion import UnitConversion
from system.history import date_range
from system.observations import period_cache_key, readings
from django.core.cache import cache

import logging

# Get an instance of a logger
logger = logging.getLogger('django')

class SolarData:
    """
    Class to get inverter data and related operations.
    """

    # Metrics we can query and get data for.
    solar_metrics = [
        'grid_power_usage_real',
        'inverter_ac_power',
        'power_consumption',
    ]

    # Metrics to get accumulated data for.
    accumulated_metrics = [
        'inverter_ac_power',
        'power_consumption',
    ]

    # Metrics to get trend data for.
    solar_trends = [
        'grid_power_usage_real',
        'inverter_ac_power',
    ]

    @staticmethod
    def get_date_obj(timestamp: int) -> dict:
        """
        Custom processing to convert a timestamp into components
        used in various processing.

        :param timestamp: The unix timestamp to get the date object for.
        :return time_obj: The date object
        """

        # Split out timestamp to date components.
        date_object = datetime.fromtimestamp(timestamp, get_default_timezone())

        start = date_object - timedelta(days=(date_object.weekday() + 1) % 7)
        end = start + timedelta(days=6)

        time_obj = {
            'year': date_object.year,
            'month': date_object.month,
            'week': date_object.isocalendar()[1],
            'day': date_object.day,
            'week_start_day': start.day,
            'week_end_day': end.day
        }

        return time_obj

    @staticmethod
    def get_latest(metric: str) -> dict:
        latest = readings('solar').order_by('-time_stamp', '-id').values(metric).first() or {}
        return {f'{metric}_latest': latest.get(metric)}

    @staticmethod
    def get_accumulated_area(data_table: list, magnitude_field: str, time_field: str) -> float | None:
        """
        Take a table of time based data and return the accumulated area under the curve.
        Useful for taking instantaneous power readings and using them to calculate,
        the power consumption over time.

        The output will be per hour.

        :param data_table: The table containing the raw data pairs.
        :param magnitude_field: The key value for the magnitude data.
        :param time_field: The key value for the time data.
        :return accumulated_area: The accumulated are per hour.
        """

        accumulated_area = None
        previous = None
        for row in data_table:
            magnitude = row[magnitude_field]
            if magnitude is None:
                previous = None
                continue
            if previous is not None:
                elapsed_hours = (row[time_field] - previous[time_field]) / 3600
                accumulated_area = (accumulated_area or 0) + magnitude * elapsed_hours
                accumulated_area += (magnitude - previous[magnitude_field]) * elapsed_hours * 0.5
            previous = row

        return accumulated_area

    @staticmethod
    def get_accumulated(metric: str, period: str, time_obj: dict, usecache: bool = True) -> float | None:
        """
        Get the accumulated value for a metric for the given period (day, month, week, or year).
        By accumulated we mean the area under the curve. For example the total power generated for a day.
        If the value is not cached it is calculated and then the value is set in the cache

        :param metric: The metric to get the daily value for, e.g. uv_index
        :param period: The period the maximum relates to. i.e. 'year', 'month', 'day'.
        :param time_obj: The object that contains the time data.
        :param usecache: Use max value from cache. False means get from database.
        :return: The accumulated value.
        """

        accum_value = 0

        # Get value from cache.
        # If cache is empty or invalid get value from the database. Then store in cache.
        if period == 'year':
            cache_key = period_cache_key('solar', 'accum', metric, str(time_obj['year']))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                accum_objects = readings('solar')\
                    .filter(time_year=time_obj['year']) \
                    .values('time_stamp', metric) \
                    .order_by('time_stamp')
                accum_value = SolarData.get_accumulated_area(accum_objects, metric, 'time_stamp')
                cache.set(cache_key, accum_value, 3600)
            else:
                accum_value = cache_val
        elif period == 'month':
            cache_key = period_cache_key('solar', 'accum', metric, str(time_obj['year']), str(time_obj['month']))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                accum_objects = readings('solar') \
                    .filter(time_year=time_obj['year'], time_month=time_obj['month']) \
                    .values('time_stamp', metric)\
                    .order_by('time_stamp')
                accum_value = SolarData.get_accumulated_area(accum_objects, metric, 'time_stamp')
                cache.set(cache_key, accum_value, 3600)
            else:
                accum_value = cache_val
        elif period == 'week':
            cache_key = period_cache_key('solar', 'accum', metric, str(time_obj['year']), 'week', str(time_obj['week']))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                accum_objects = readings('solar') \
                    .filter(time_year=time_obj['year'], time_month=time_obj['month'],
                            time_day__gte=time_obj['week_start_day'], time_day__lte=time_obj['week_end_day']) \
                    .values('time_stamp', metric) \
                    .order_by('time_stamp')
                accum_value = SolarData.get_accumulated_area(accum_objects, metric, 'time_stamp')
                cache.set(cache_key, accum_value, 1800)
            else:
                accum_value = cache_val
        elif period == 'day':
            cache_key = period_cache_key('solar', 'accum', metric, str(time_obj['year']), str(time_obj['month']), str(time_obj['day']))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                accum_objects = readings('solar') \
                    .filter(time_year=time_obj['year'], time_month=time_obj['month'], time_day=time_obj['day']) \
                    .values('time_stamp', metric) \
                    .order_by('time_stamp')
                accum_value = SolarData.get_accumulated_area(accum_objects, metric, 'time_stamp')
                cache.set(cache_key, accum_value, 600)
            else:
                accum_value = cache_val

        return accum_value

    @staticmethod
    def get_trend(metric: str, period: str, time_obj: dict) -> list:
        """
        Get the metric trend data for a given time period.

        :param metric: The metric to get the trend for, e.g. indoor_temp
        :param period: The period the trend relates to. i.e. 'year', 'month', 'day'.
        :param time_obj: The object that contains the time data.
        :return: The trend data.
        """

        trend_year = time_obj['year']
        trend_month = time_obj['month']
        trend_day = time_obj['day']

        trend_data = {}

        # TODO: decide if this needs to be cached.
        if period == 'year':
            trend_data = readings('solar').values_list('time_stamp', metric) \
                .filter(time_year=trend_year) \
                .order_by('time_stamp') \
                .all()
        elif period == 'month':
            trend_data = readings('solar').values_list('time_stamp', metric) \
                .filter(time_year=trend_year, time_month=trend_month) \
                .order_by('time_stamp') \
                .all()
        elif period == 'day':
            trend_data = readings('solar').values_list('time_stamp', metric) \
                .filter(time_year=trend_year, time_month=trend_month, time_day=trend_day) \
                .order_by('time_stamp') \
                .all()

        return list(trend_data)

    @staticmethod
    def get_data(timestamp: int = 0) -> dict:
        """
        Get all the data to display the solar dashboard.
        Data returned:
            Current power usage for the house in kWh
            Current power draw from the solar panels in kWh.
            Current power draw from the grid in kWh

        :param timestamp:
        :return:
        """

        # If timestamp is not provided default to now.
        if timestamp == 0:
            timestamp = datetime.now().timestamp()

        # Split out timestamp to date components.
        date_object = SolarData.get_date_obj(timestamp)

        latest = readings('solar').order_by('-time_stamp', '-id').values(*SolarData.solar_metrics).first() or {}
        result_data = {}

        for metric in SolarData.solar_metrics:
            result_data[metric] = {}
            result_data[metric]['latest'] = latest.get(metric)

            if metric in SolarData.accumulated_metrics:
                result_data[metric]['day'] = SolarData.get_accumulated(metric, 'day', date_object)
                result_data[metric]['week'] = SolarData.get_accumulated(metric, 'week', date_object)
                result_data[metric]['month'] = SolarData.get_accumulated(metric, 'month', date_object)

            # Get the trend data.
            if metric in SolarData.solar_trends:
                # We use slicing here to do some quick and dirty down sampling.
                # Down sampling is based on number of elements (told you it was dirty).
                trend_list = SolarData.get_trend(metric, 'day', date_object)
                list_size = len(trend_list)

                if list_size <= 250:
                    result_data[metric]['daily_trend'] = trend_list
                elif (list_size > 250) or (list_size < 100):
                    result_data[metric]['daily_trend'] = UnitConversion.downsample_data(trend_list, 50)
                else:
                    result_data[metric]['daily_trend'] = UnitConversion.downsample_data(trend_list, 100)

        # Get some solar related data from the weather station.
        light = readings('weather').order_by('-time_stamp', '-id').values('solar_radiation', 'uv_index').first() or {}
        for metric in ('solar_radiation', 'uv_index'):
            result_data[metric] = {'latest': light.get(metric)}

        return result_data

    @staticmethod
    def get_date_range() -> dict:
        return date_range(readings('solar'))

    @staticmethod
    def get_max(metric: str, period: str, time_obj: dict, usecache: bool = True):
        """
        Get the maximum value for a given time period.

        :param metric: The metric to get the maximum for, e.g. uv_index
        :param period: The period the maximum relates to. i.e. 'year', 'month', 'day'.
        :param time_obj: The object that contains the time data.
        :param usecache: Use max value from cache. False means get from database.
        :return: The found maximum value.
        """

        max_year = time_obj['year']
        max_month = time_obj['month']
        max_day = time_obj['day']

        max_value = {}
        metric_max = '{0}__max'.format(metric)

        # Get value from cache.
        # If cache is empty or invalid get value from the database. Then store in cache.
        if period == 'year':
            cache_key = period_cache_key('solar', 'max', metric, str(max_year))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                max_value = readings('solar') \
                    .filter(time_year=max_year) \
                    .aggregate(Max(metric))
            else:
                max_value = {metric_max: cache_val}
        elif period == 'month':
            cache_key = period_cache_key('solar', 'max', metric, str(max_year), str(max_month))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                max_value = readings('solar') \
                    .filter(time_year=max_year, time_month=max_month) \
                    .aggregate(Max(metric))
            else:
                max_value = {metric_max: cache_val}
        elif period == 'day':
            cache_key = period_cache_key('solar', 'max', metric, str(max_year), str(max_month), str(max_day))
            cache_val = cache.get(cache_key)
            if (cache_val is None) or (usecache is False):
                max_value = readings('solar') \
                    .filter(time_year=max_year, time_month=max_month, time_day=max_day) \
                    .aggregate(Max(metric))
            else:
                max_value = {metric_max: cache_val}
        return max_value

    @staticmethod
    def get_history(timestamp: int) -> dict:
        """
        Get all the data to display the solar history dashboard.

        :param timestamp:
        :return:
        """

        # Split out timestamp to date components.
        date_object = SolarData.get_date_obj(timestamp)

        result_data = {}

        for metric in SolarData.solar_metrics:
            result_data[metric] = {}
            result_data[metric]['daily_max'] = SolarData.get_max(metric, 'day', date_object).get(
                '{0}__max'.format(metric))

            if metric in SolarData.accumulated_metrics:
                result_data[metric]['day'] = SolarData.get_accumulated(metric, 'day', date_object)
                result_data[metric]['week'] = SolarData.get_accumulated(metric, 'week', date_object)
                result_data[metric]['month'] = SolarData.get_accumulated(metric, 'month', date_object)

            # Get the trend data.
            if metric in SolarData.solar_trends:
                # We use slicing here to do some quick and dirty down sampling.
                # Down sampling is based on number of elements (told you it was dirty).
                trend_list = SolarData.get_trend(metric, 'day', date_object)
                list_size = len(trend_list)

                if list_size <= 250:
                    result_data[metric]['daily_trend'] = trend_list
                elif (list_size > 250) or (list_size < 100):
                    result_data[metric]['daily_trend'] = UnitConversion.downsample_data(trend_list, 50)
                else:
                    result_data[metric]['daily_trend'] = UnitConversion.downsample_data(trend_list, 100)

        return result_data
