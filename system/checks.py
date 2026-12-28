"""Configuration checks for the active device adapters."""

from django.core.checks import Error, register

from system.observations import AdapterUnavailable, DOMAINS, InvalidObservation, adapter_class, adapter_path, source_id


@register()
def check_sources(app_configs, **kwargs):
    errors = []
    for domain in DOMAINS:
        if not adapter_path(domain):
            continue
        try:
            source_id(domain)
            adapter_class(domain)()
        except (AdapterUnavailable, AttributeError, ImportError, InvalidObservation, TypeError) as exc:
            errors.append(Error(f'{domain.capitalize()} source configuration: {exc}', id='system.E001'))
    return errors
