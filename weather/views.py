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

import logging
import time
from urllib.parse import parse_qsl

from django.db import DatabaseError, transaction
from django.http import HttpResponse, HttpResponseNotAllowed, UnreadablePostError
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET

from system.collection_status import collect_push, reject_push
from system.observations import AdapterUnavailable, InvalidObservation, adapter_class
from weather.adapters import EcowittAccessDenied, EcowittWeatherAdapter


logger = logging.getLogger(__name__)
ECOWITT_MAX_BYTES = 4096
ECOWITT_MAX_FIELDS = 64
FORM_CONTENT_TYPE = 'application/x-www-form-urlencoded'


@require_GET
def index(request):
    started = time.monotonic()
    try:
        if issubclass(adapter_class('weather'), EcowittWeatherAdapter):
            raise AdapterUnavailable
        collect_push(request.GET, started)
    except AdapterUnavailable:
        return HttpResponse('Source unavailable', status=404, content_type='text/plain')
    except InvalidObservation:
        reject_push(started, 'invalid_reading')
        return HttpResponse('Invalid observation', status=400, content_type='text/plain')
    except DatabaseError:
        reject_push(started, 'storage_error')
        return HttpResponse('Storage unavailable', status=503, content_type='text/plain')
    return HttpResponse('success', content_type='text/plain')


@transaction.non_atomic_requests
@csrf_exempt
@sensitive_post_parameters()
@sensitive_variables()
def ecowitt_upload(request):
    started = time.monotonic()
    try:
        if not issubclass(adapter_class('weather'), EcowittWeatherAdapter):
            raise AdapterUnavailable
    except AdapterUnavailable:
        return HttpResponse('Source unavailable', status=404, content_type='text/plain')

    if request.method != 'POST':
        return HttpResponseNotAllowed(['POST'])
    if request.content_type != FORM_CONTENT_TYPE or request.headers.get('Content-Encoding'):
        return HttpResponse('Unsupported upload format', status=415, content_type='text/plain')
    if request.META.get('QUERY_STRING'):
        return HttpResponse('Invalid observation', status=400, content_type='text/plain')

    try:
        size = int(request.META.get('CONTENT_LENGTH', '0'))
        if size > ECOWITT_MAX_BYTES:
            return HttpResponse('Upload too large', status=413, content_type='text/plain')
        if size <= 0:
            raise InvalidObservation
        body = request.read(size)
        if len(body) != size:
            raise InvalidObservation
        pairs = parse_qsl(body.decode('utf-8'), keep_blank_values=True, strict_parsing=True,
                          errors='strict', max_num_fields=ECOWITT_MAX_FIELDS)
        payload = dict(pairs)
        if len(payload) != len(pairs):
            raise InvalidObservation
    except (ValueError, UnreadablePostError):
        return HttpResponse('Invalid observation', status=400, content_type='text/plain')

    try:
        # Acknowledge only after the outermost transaction, including on
        # installations that enable ATOMIC_REQUESTS.
        collect_push(payload, started, durable=True)
    except EcowittAccessDenied:
        return HttpResponse('Access denied', status=403, content_type='text/plain')
    except InvalidObservation:
        reject_push(started, 'invalid_reading')
        return HttpResponse('Invalid observation', status=400, content_type='text/plain')
    except DatabaseError:
        logger.error('Ecowitt observation could not be committed.')
        reject_push(started, 'storage_error')
        return HttpResponse('Storage unavailable', status=503, content_type='text/plain')

    return HttpResponse('success', content_type='text/plain')
