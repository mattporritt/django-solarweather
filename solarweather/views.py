from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from system.collection_status import collection_status


@require_safe
def health(request):
    """Report database readiness without exposing connection details."""
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
    except DatabaseError:
        return JsonResponse({'status': 'unavailable'}, status=503)
    return JsonResponse({'status': 'ok'})


@require_safe
@never_cache
def sources(request):
    """Expose operational status without accessing any device."""
    try:
        return JsonResponse(collection_status())
    except DatabaseError:
        return JsonResponse({'status': 'unavailable'}, status=503)
