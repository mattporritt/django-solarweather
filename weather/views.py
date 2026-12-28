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

from django.http import HttpResponse
from django.views.decorators.http import require_GET

from system.observations import AdapterUnavailable, InvalidObservation, collect


@require_GET
def index(request):
    try:
        collect('weather', 'push', request.GET)
    except AdapterUnavailable:
        return HttpResponse('Source unavailable', status=404, content_type='text/plain')
    except InvalidObservation:
        return HttpResponse('Invalid observation', status=400, content_type='text/plain')
    return HttpResponse('success', content_type='text/plain')
