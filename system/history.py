"""Site-local date limits for history selectors."""

from datetime import datetime

from django.db.models import Max, Min
from django.utils.timezone import get_default_timezone


def date_range(model):
    """Read both bounds in one query, independently for each dashboard."""
    bounds = model.objects.aggregate(first=Min("time_stamp"), last=Max("time_stamp"))
    if bounds["first"] is None:
        return {"minimum": "", "maximum": "", "value": ""}

    zone = get_default_timezone()
    first = datetime.fromtimestamp(bounds["first"], zone).date()
    last = datetime.fromtimestamp(bounds["last"], zone).date()
    return {"minimum": first.isoformat(), "maximum": last.isoformat(), "value": last.isoformat()}
