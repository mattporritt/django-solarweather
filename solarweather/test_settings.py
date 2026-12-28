"""Keep the test suite's cache.clear() calls away from live station data."""
from .settings import *  # noqa: F401,F403

CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
SOLAR_API = 'inverter.invalid'
SOLAR_ADAPTER = 'solar.adapters.FroniusAdapter'
