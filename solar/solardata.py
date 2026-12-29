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

from datetime import date, datetime, timedelta
from itertools import pairwise
from django.utils.timezone import get_default_timezone
from django.db import transaction
from django.db.models import Max
from system.freshness import observation_status
from system.conversion import UnitConversion
from system.history import calendar_ranges, date_range, period_readings, readings_in_ranges
from system.models import SolarPeriodRevision
from system.observations import adapter_path, readings, solar_period_start, source_id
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

        start = solar_period_start(date_object.date(), 'week')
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
        """Return one energy total in Wh for the selected period."""
        metrics = None if metric in SolarData.accumulated_metrics else (metric,)
        return SolarData.get_period_energy(period, time_obj, usecache, metrics)[metric]

    @staticmethod
    def get_period_energy(period: str, time_obj: dict, usecache: bool = True, metrics=None) -> dict:
        """Read the period's observations once for both energy totals and daily balance."""
        year, month, day = (time_obj[part] for part in ('year', 'month', 'day'))
        start = solar_period_start(date(year, month, day), period)
        metrics = metrics or SolarData.accumulated_metrics

        key = None
        if usecache and not transaction.get_connection().in_atomic_block:
            # Read the committed revision before reading its inputs. A reader
            # racing a commit can only cache results under its old revision.
            alias = source_id('solar')
            revision = SolarPeriodRevision.objects.filter(
                source_id=alias, period=period, start=start,
            ).values_list('revision', flat=True).first()
            tz = get_default_timezone()
            key = ':'.join(map(str, ('solar-energy-v5', alias, tz, period, start, revision, *metrics)))
            try:
                if (cached := cache.get(key)) is not None:
                    return cached
            except Exception:
                logger.warning('Unable to read solar energy cache.', exc_info=True)

        rows = readings('solar').values('time_stamp', *metrics).order_by('time_stamp', 'id')
        ranges = calendar_ranges(start, period, get_default_timezone())
        rows = readings_in_ranges(rows, ranges)
        if len(ranges) > 1:
            # Break integration across any interval in a different period.
            samples = list(rows)
            for _, end in ranges[:-1]:
                samples.append(dict.fromkeys(metrics, None) | {'time_stamp': end})
            rows = sorted(samples, key=lambda row: row['time_stamp'])

        totals = {metric: SolarData.get_accumulated_area(rows, metric, 'time_stamp') for metric in metrics}
        if period == 'day' and metrics == SolarData.accumulated_metrics:
            totals['surplus'] = SolarData.get_daily_surplus(rows, totals)
        if key is not None:
            try:
                cache.set(key, totals, {'day': 600, 'week': 1800}.get(period, 3600))
            except Exception:
                logger.warning('Unable to write solar energy cache.', exc_info=True)
        return totals

    @staticmethod
    def get_daily_surplus(rows, totals):
        """A balance requires identical measurement coverage and a shared interval."""
        generated, used = SolarData.accumulated_metrics
        has_coverage = False
        for previous, current in pairwise(rows):
            if previous['time_stamp'] == current['time_stamp']:
                continue
            has_generation = previous[generated] is not None and current[generated] is not None
            has_usage = previous[used] is not None and current[used] is not None
            if has_generation != has_usage:
                return None
            has_coverage |= has_generation
        if has_coverage:
            return totals[generated] - totals[used]
        return None

    @staticmethod
    def get_trend(metric: str, period: str, time_obj: dict) -> list:
        """
        Get the metric trend data for a given time period.

        :param metric: The metric to get the trend for, e.g. indoor_temp
        :param period: The period the trend relates to. i.e. 'year', 'month', 'day'.
        :param time_obj: The object that contains the time data.
        :return: The trend data.
        """

        if period not in ('year', 'month', 'day'):
            return []
        rows = period_readings(readings('solar'), period, time_obj)
        return list(rows.order_by('time_stamp').values_list('time_stamp', metric))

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

        latest = readings('solar').order_by('-time_stamp', '-id').values('time_stamp', *SolarData.solar_metrics).first() or {}
        energy = {period: SolarData.get_period_energy(period, date_object) for period in ('day', 'week', 'month')}
        result_data = {'energy_balance': {'day': energy['day']['surplus']}}

        result_data['observation'] = observation_status(latest.get('time_stamp'), source_id('solar'))

        for metric in SolarData.solar_metrics:
            result_data[metric] = {}
            result_data[metric]['latest'] = latest.get(metric)

            if metric in SolarData.accumulated_metrics:
                result_data[metric].update({period: totals[metric] for period, totals in energy.items()})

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
        light = {}
        weather_source = None
        if adapter_path('weather'):
            weather_source = source_id('weather')
            light = readings('weather').order_by('-time_stamp', '-id').values(
                'time_stamp', 'solar_radiation', 'uv_index',
            ).first() or {}
        result_data['weather_observation'] = observation_status(light.get('time_stamp'), weather_source)
        for metric in ('solar_radiation', 'uv_index'):
            result_data[metric] = {'latest': light.get(metric)}

        return result_data

    @staticmethod
    def get_date_range() -> dict:
        return date_range(readings('solar'))

    @staticmethod
    def get_max(metric: str, period: str, time_obj: dict):
        if period not in ('year', 'month', 'day'):
            return {}
        return period_readings(readings('solar'), period, time_obj).aggregate(Max(metric))

    @staticmethod
    def get_history(timestamp: int) -> dict:
        """
        Get all the data to display the solar history dashboard.

        :param timestamp:
        :return:
        """

        # Split out timestamp to date components.
        date_object = SolarData.get_date_obj(timestamp)

        energy = {period: SolarData.get_period_energy(period, date_object) for period in ('day', 'week', 'month')}
        result_data = {'energy_balance': {'day': energy['day']['surplus']}}

        day = period_readings(readings('solar'), 'day', date_object)
        peaks = day.aggregate(*(Max(metric) for metric in SolarData.solar_metrics))

        for metric in SolarData.solar_metrics:
            result_data[metric] = {}
            result_data[metric]['daily_max'] = peaks[f'{metric}__max']

            if metric in SolarData.accumulated_metrics:
                result_data[metric].update({period: totals[metric] for period, totals in energy.items()})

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
