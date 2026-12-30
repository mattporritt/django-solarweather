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
from itertools import groupby, pairwise
from operator import itemgetter
from django.conf import settings
from django.utils.timezone import get_default_timezone
from django.db import transaction
from django.db.models import Max
from system.freshness import observation_status
from system.charts import chart_series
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
        """Integrate arbitrary power samples (W) in timestamp order, without a device gap limit."""
        points = sorted(map(itemgetter(time_field, magnitude_field), data_table), key=itemgetter(0))
        totals, _, _ = SolarData.integrate(points, (magnitude_field,))
        return totals[magnitude_field]

    @staticmethod
    def integrate(rows, metrics, ranges=None, max_gap=None):
        """Read ordered (UTC second, watts, ...) tuples once for all channels."""
        watt_seconds = dict.fromkeys(metrics, 0)
        covered = dict.fromkeys(metrics, 0)
        matching = True
        # First sample wins, as at ingestion. Legacy ties are ordered by id.
        unique = (next(group) for _, group in groupby(rows, itemgetter(0)))
        columns = list(enumerate(metrics, start=1))
        for previous, current in pairwise(unique):
            start, end = previous[0], current[0]
            elapsed = end - start
            if max_gap is not None and elapsed > max_gap:
                continue

            bounds = ((start, end),) if ranges is None else ranges
            for lower, upper in bounds:
                if end <= lower or start >= upper:
                    continue
                # A clipped linear ramp has the mean power at its new midpoint.
                seconds, midpoint = elapsed, 0.5
                if start < lower or end > upper:
                    left, right = max(start, lower), min(end, upper)
                    seconds = right - left
                    midpoint = ((left - start) + (right - start)) / (2 * elapsed)
                measured = 0
                for index, metric in columns:
                    first, last = previous[index], current[index]
                    if first is None or last is None:
                        continue
                    mean = first + (last - first) * midpoint
                    watt_seconds[metric] += mean * seconds
                    covered[metric] += seconds
                    measured += 1
                if 0 < measured < len(metrics):
                    matching = False

        totals = {m: watt_seconds[m] / 3600 if covered[m] else None for m in metrics}
        return totals, covered, matching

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
        tz = get_default_timezone()
        # Allow two missed polls, but never interpolate across more than an hour.
        max_gap = min(3 * settings.SOLAR_POLL_SECONDS, 3600)

        key = None
        if usecache and not transaction.get_connection().in_atomic_block:
            # Read the committed revision before reading its inputs. A reader
            # racing a commit can only cache results under its old revision.
            alias = source_id('solar')
            revision = SolarPeriodRevision.objects.filter(
                source_id=alias, period=period, start=start,
            ).values_list('revision', flat=True).first()
            key = ':'.join(map(str, ('solar-energy-v6', alias, tz, period, start, revision, max_gap, *metrics)))
            try:
                if (cached := cache.get(key)) is not None:
                    return cached
            except Exception:
                logger.warning('Unable to read solar energy cache.', exc_info=True)

        rows = readings('solar').values_list('time_stamp', *metrics).order_by('time_stamp', 'id')
        ranges = calendar_ranges(start, period, tz)
        # Include neighbours for interpolation only. Clip each interval to
        # local calendar membership, including dates split by a rollback.
        windows = [(lower - max_gap, upper + max_gap) for lower, upper in ranges]
        samples = readings_in_ranges(rows, windows).iterator(chunk_size=10000)
        totals, covered, matching = SolarData.integrate(samples, metrics, ranges, max_gap)
        totals['coverage'] = {'period_seconds': sum(end - begin for begin, end in ranges), **covered}
        if period == 'day' and metrics == SolarData.accumulated_metrics:
            generated, used = metrics
            # Equal durations alone do not imply the same measured intervals.
            totals['surplus'] = totals[generated] - totals[used] if matching and covered[generated] else None
        if key is not None:
            try:
                cache.set(key, totals, {'day': 600, 'week': 1800}.get(period, 3600))
            except Exception:
                logger.warning('Unable to write solar energy cache.', exc_info=True)
        return totals

    @staticmethod
    def dashboard_energy(date_object):
        """Expose the same totals and measured seconds on live and dated dashboards."""
        energy = {period: SolarData.get_period_energy(period, date_object) for period in ('day', 'week', 'month')}
        data = {
            'energy_balance': {'day': energy['day']['surplus']},
            'energy_coverage': {period: totals['coverage'] for period, totals in energy.items()},
        }
        for metric in SolarData.accumulated_metrics:
            data[metric] = {period: totals[metric] for period, totals in energy.items()}
        return data

    @staticmethod
    def get_trend(metric: str, period: str, time_obj: dict) -> list:
        """
        Get the metric trend data for a given time period.

        :param metric: The metric to get the trend for, e.g. indoor_temp
        :param period: The period the trend relates to. i.e. 'year', 'month', 'day'.
        :param time_obj: The object that contains the time data.
        :return: The trend data.
        """

        return chart_series(readings('solar'), metric, period, time_obj)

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
        result_data = SolarData.dashboard_energy(date_object)

        result_data['observation'] = observation_status(latest.get('time_stamp'), source_id('solar'))

        for metric in SolarData.solar_metrics:
            result_data.setdefault(metric, {})['latest'] = latest.get(metric)

            if metric in SolarData.solar_trends:
                result_data[metric]['daily_trend'] = SolarData.get_trend(metric, 'day', date_object)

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

        result_data = SolarData.dashboard_energy(date_object)

        day = period_readings(readings('solar'), 'day', date_object)
        peaks = day.aggregate(*(Max(metric) for metric in SolarData.solar_metrics))

        for metric in SolarData.solar_metrics:
            result_data.setdefault(metric, {})['daily_max'] = peaks[f'{metric}__max']

            if metric in SolarData.solar_trends:
                result_data[metric]['daily_trend'] = SolarData.get_trend(metric, 'day', date_object)

        return result_data
