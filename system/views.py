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

import re
from datetime import date, datetime, time

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.utils.timezone import get_default_timezone, now
from django.views.decorators.http import require_GET

from solar.solardata import SolarData
from system.observations import adapter_class, adapter_path
from weather.weatherdata import WeatherData


DASHBOARDS = {'weather': WeatherData, 'solar': SolarData}


def default_dashboard():
    return next((domain for domain in DASHBOARDS if adapter_path(domain)), None)


def render_dashboard(request, domain, history=False):
    if not adapter_path(domain):
        raise Http404('Dashboard disabled.')

    context = DASHBOARDS[domain]().get_date_range() if history else {}
    context.update(
        dashboard=domain,
        history=history,
        weather_enabled=bool(adapter_path('weather')),
        solar_enabled=bool(adapter_path('solar')),
    )
    if domain == 'weather':
        context['has_rain_rate'] = 'rain_rate' in adapter_class('weather').channels
    if domain == 'solar':
        channels = adapter_class('solar').channels
        context['has_grid'] = 'grid_power_usage_real' in channels
        context['has_usage'] = context['has_grid'] and 'inverter_ac_power' in channels
        context['show_light'] = not history and context['weather_enabled'] and bool(
            {'uv_index', 'solar_radiation'}.intersection(adapter_class('weather').channels)
        )

    template = {
        ('weather', False): 'index',
        ('weather', True): 'history',
        ('solar', False): 'solar',
        ('solar', True): 'solar_history',
    }[domain, history]
    return render(request, f'system/{template}.html', context)


def home(request):
    domain = default_dashboard()
    if domain is None:
        return render(request, 'system/setup.html')
    return render_dashboard(request, domain)


def weather_history(request):
    return render_dashboard(request, 'weather', history=True)


def solar_dashboard(request):
    return render_dashboard(request, 'solar')


def solar_history(request):
    return render_dashboard(request, 'solar', history=True)


def request_timestamp(params):
    if 'date' in params:
        value = params['date']
        if 'timestamp' in params or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', value):
            raise ValueError
        timestamp = datetime.combine(date.fromisoformat(value), time(12), get_default_timezone()).timestamp()
    else:
        value = params.get('timestamp', '0')
        if not re.fullmatch(r'[+-]?[0-9]+', value):
            raise ValueError
        timestamp = int(value) or now().timestamp()
    # Both observation tables store epoch seconds in a PostgreSQL integer.
    if not -(2**31) <= timestamp < 2**31:
        raise ValueError
    return timestamp


@require_GET
def data_ajax(request):
    """Resolve calendar dates on the server so browser timezones do not shift days."""
    dashboard = request.GET.get('dashboard', default_dashboard())
    history = request.GET.get('history', '0')
    if ('dashboard' in request.GET and dashboard not in DASHBOARDS) or history not in ('0', '1'):
        return JsonResponse({'error': 'Invalid dashboard or history flag'}, status=400)

    try:
        if any(len(request.GET.getlist(key)) > 1 for key in ('dashboard', 'history', 'date', 'timestamp')):
            raise ValueError
        timestamp = request_timestamp(request.GET)
    except (ValueError, OverflowError, OSError):
        return JsonResponse({'error': 'Invalid or repeated dashboard parameters'}, status=400)

    if dashboard is None or not adapter_path(dashboard):
        return JsonResponse({'error': 'Dashboard disabled'}, status=404)

    source = DASHBOARDS[dashboard]
    data = source.get_history(timestamp) if history == '1' else source.get_data(timestamp)
    return JsonResponse(data)
