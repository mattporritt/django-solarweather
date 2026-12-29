"""Describe the age of the committed observation used by a live dashboard."""

from django.utils.timezone import now


def observation_status(timestamp, source_id):
    # A five-minute window tolerates missed polls and station uploads.
    return {
        'timestamp': timestamp,
        'source_id': source_id,
        'stale': timestamp is not None and now().timestamp() - timestamp >= 300,
    }
