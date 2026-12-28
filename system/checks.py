"""Configuration checks for the active device adapters."""

from django.core.checks import Error, register

from system.observations import (
    AdapterUnavailable, DOMAINS, InvalidObservation, adapter_class, adapter_path, source_id, validate_channels,
)


@register()
def check_sources(app_configs, **kwargs):
    errors = []
    for domain, (_, schema) in DOMAINS.items():
        if not adapter_path(domain):
            continue
        try:
            source_id(domain)
            adapter = adapter_class(domain)
            validate_channels(getattr(adapter, 'channels', None), schema)
            adapter()
        except (AdapterUnavailable, AttributeError, ImportError, InvalidObservation, TypeError) as exc:
            errors.append(Error(f'{domain.capitalize()} source configuration: {exc}', id='system.E001'))
    return errors
