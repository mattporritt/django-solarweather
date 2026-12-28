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

from django.shortcuts import render
from django.http import JsonResponse
from django.utils.timezone import get_default_timezone
from django.views.decorators.http import require_GET
from weather.weatherdata import WeatherData
from solar.solardata import SolarData
from datetime import datetime
import logging

# Get an instance of a logger
logger = logging.getLogger('django')


def weather_dashboard(request):
    """
    This is the view that render the weather dashboard.
    :param request:
    :return:
    """

    context = {}

    # Pass the context to a template
    return render(request, 'system/index.html', context)


def weather_history(request):
    """
    This is the view that render the weather history.
    :param request:
    :return:
    """

    weather_data = WeatherData()
    context = weather_data.get_date_range()

    # Pass the context to a template
    return render(request, 'system/history.html', context)


def solar_dashboard(request):
    """
    This is the view that render the solar dashboard.
    :param request:
    :return:
    """

    context = {}

    # Pass the context to a template
    return render(request, 'system/solar.html', context)


def solar_history(request):
    """
    This is the view that render the solar history.
    :param request:
    :return:
    """

    solar_data = SolarData()
    context = solar_data.get_date_range()

    # Pass the context to a template
    return render(request, 'system/solar_history.html', context)


@require_GET
def data_ajax(request):
    """Resolve calendar dates on the server so browser timezones do not shift days."""
    dashboard = request.GET.get('dashboard', 'weather')
    source = {'weather': WeatherData, 'solar': SolarData}.get(dashboard)
    history = request.GET.get('history', '0')
    if source is None or history not in ('0', '1'):
        return JsonResponse({'error': 'Invalid dashboard or history flag'}, status=400)

    try:
        if 'date' in request.GET:
            selected = datetime.strptime(request.GET['date'], '%Y-%m-%d')
            timestamp = selected.replace(hour=12, tzinfo=get_default_timezone()).timestamp()
        else:
            timestamp = int(request.GET.get('timestamp', 0)) or datetime.now().timestamp()
        # Both observation tables store epoch seconds in a PostgreSQL integer.
        if not -(2**31) <= timestamp < 2**31:
            raise ValueError
    except (ValueError, OverflowError, OSError):
        return JsonResponse({'error': 'Invalid date or timestamp'}, status=400)

    data = source.get_history(timestamp) if history == '1' else source.get_data(timestamp)
    return JsonResponse(data)
