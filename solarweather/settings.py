"""Runtime settings shared by local installations, CI and containers."""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', '')
DEBUG = os.getenv('DJANGO_DEBUG', 'false').lower() in {'1', 'true', 'yes'}
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1,[::1]').split(',')
    if host.strip()
]
TIME_ZONE = os.getenv('TIME_ZONE', 'Australia/Melbourne')
USE_TZ = True
SOLAR_API = os.getenv('SOLAR_API', '')
POLL_SECONDS = os.getenv('POLL_SECONDS', '20')
WEATHER_ADAPTER = os.getenv('WEATHER_ADAPTER', 'weather.adapters.LegacyWeatherAdapter')
WEATHER_SOURCE_ID = os.getenv('WEATHER_SOURCE_ID', 'legacy-weather')
ECOWITT_PASSKEY = os.getenv('ECOWITT_PASSKEY', '')
SOLAR_ADAPTER = os.getenv('SOLAR_ADAPTER')
SOLAR_SOURCE_ID = os.getenv('SOLAR_SOURCE_ID', 'legacy-fronius')


def collection_seconds(name, default, *, minimum=1):
    try:
        value = int(os.getenv(name, default))
    except ValueError:
        value = 0 if minimum else -1
    if value < minimum:
        raise ImproperlyConfigured(f'{name} must be an integer greater than or equal to {minimum}.')
    return value


SOLAR_POLL_SECONDS = collection_seconds('POLL_SECONDS', 20)
SOLAR_POLL_TIMEOUT_SECONDS = collection_seconds('POLL_TIMEOUT_SECONDS', 20)
WEATHER_POLL_SECONDS = collection_seconds('WEATHER_POLL_SECONDS', 60)
WEATHER_POLL_TIMEOUT_SECONDS = collection_seconds('WEATHER_POLL_TIMEOUT_SECONDS', 20)
WEATHER_PUSH_SECONDS = collection_seconds('WEATHER_PUSH_SECONDS', 60)
WEATHER_PUSH_JITTER_SECONDS = collection_seconds('WEATHER_PUSH_JITTER_SECONDS', 15, minimum=0)
PARTITION_TIMEOUT_SECONDS = collection_seconds('PARTITION_TIMEOUT_SECONDS', 60)

DATABASES = {
    'default': {
        'ENGINE': 'psqlextra.backend',
        'NAME': os.getenv('POSTGRES_DB', 'solarweather'),
        'USER': os.getenv('POSTGRES_USER', 'solarweather'),
        'PASSWORD': os.getenv('POSTGRES_PASSWORD', ''),
        'HOST': os.getenv('POSTGRES_HOST', '127.0.0.1'),
        'PORT': os.getenv('POSTGRES_PORT', '5432'),
        'OPTIONS': {'connect_timeout': 5},
    },
}

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': os.getenv('CACHE_DIR', str(BASE_DIR / '.cache')),
    },
}

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'solarweather',
    'system',
    'weather',
    'solar',
    'django.contrib.postgres',
    'psqlextra',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'solarweather.urls'
WSGI_APPLICATION = 'solarweather.wsgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# Use only the fresh JS and CSS bundles, never stale outputs from older builds.
ASSETS = BASE_DIR / 'solarweather/staticfiles/assets'
STATICFILES_FINDERS = ['django.contrib.staticfiles.finders.FileSystemFinder']
STATICFILES_DIRS = [
    BASE_DIR / 'frontend-dist',
    ('images', ASSETS / 'images'),
    ('webfonts', ASSETS / 'webfonts'),
    ('js/bootstrap', ASSETS / 'js/bootstrap'),
]
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}
STATIC_ROOT = BASE_DIR / 'static'
STATIC_URL = '/static/'

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'stream': 'ext://sys.stdout'},
    },
    'root': {'handlers': ['console'], 'level': 'INFO'},
    'loggers': {
        'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'django.server': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
    },
}

# Existing installations may still provide local overrides outside version control.
if (BASE_DIR / 'solarweather/settings_local.py').is_file():
    from .settings_local import *  # noqa: F401,F403

if SOLAR_ADAPTER is None:
    SOLAR_ADAPTER = 'solar.adapters.FroniusAdapter' if SOLAR_API else ''

if SOLAR_ADAPTER:
    try:
        POLL_SECONDS = int(POLL_SECONDS)
    except (TypeError, ValueError) as exc:
        raise ImproperlyConfigured('POLL_SECONDS must be a positive integer.') from exc
    if POLL_SECONDS <= 0:
        raise ImproperlyConfigured('POLL_SECONDS must be a positive integer.')
else:
    POLL_SECONDS = 20

if not SECRET_KEY:
    raise ImproperlyConfigured('Set DJANGO_SECRET_KEY before running SolarWeather.')
