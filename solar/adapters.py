"""Read Fronius Solar API inverter and optional meter measurements."""

from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
import re

from django.conf import settings
import requests

from system.observations import AdapterUnavailable, InvalidObservation, Sample, SOLAR_CHANNELS, validate_measurements


HOST_AND_PORT = re.compile(r'(\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::([0-9]{1,5}))?')
DNS_LABEL = re.compile(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?')


def validate_address(address):
    match = HOST_AND_PORT.fullmatch(address)
    if match is None:
        raise ValueError
    host, port = match.groups()
    if port is not None and not 1 <= int(port) <= 65535:
        raise ValueError
    if host.startswith('['):
        IPv6Address(host[1:-1])
        return

    hostname = host.removesuffix('.')
    if re.fullmatch(r'[0-9.]+', hostname):
        IPv4Address(hostname)
    elif len(hostname) > 253 or not all(DNS_LABEL.fullmatch(label) for label in hostname.split('.')):
        raise ValueError


class FroniusAdapter:
    domain = 'solar'
    transport = 'pull'

    meter_fields = {
        'PowerReal_P_Sum': 'grid_power_usage_real',
        'PowerFactor_Sum': 'grid_power_factor',
        'PowerApparent_S_Sum': 'grid_power_apparent',
        'PowerReactive_Q_Sum': 'grid_power_reactive',
        'Voltage_AC_Phase_1': 'grid_ac_voltage',
        'Current_AC_Sum': 'grid_ac_current',
    }
    inverter_fields = {
        'FAC': 'inverter_ac_frequency',
        'IAC': 'inverter_ac_current',
        'UAC': 'inverter_ac_voltage',
        'PAC': 'inverter_ac_power',
        'IDC': 'inverter_dc_current',
        'UDC': 'inverter_dc_voltage',
    }
    channels = {
        name: SOLAR_CHANNELS[name].unit
        for name in (*meter_fields.values(), *inverter_fields.values())
    }

    def __init__(self):
        if not settings.SOLAR_API:
            raise AdapterUnavailable('Set SOLAR_API to enable Fronius polling.')
        host = settings.SOLAR_API
        try:
            validate_address(host)
        except ValueError as exc:
            raise AdapterUnavailable('Set SOLAR_API to a hostname or IP address with an optional port.') from exc
        self.base_url = f'http://{host}/solar_api/v1'

    def _request(self, endpoint, params):
        url = f'{self.base_url}/{endpoint}.cgi'
        for _ in range(2):
            try:
                response = requests.get(url, params=params, timeout=(1, 2), allow_redirects=False)
            except (requests.Timeout, requests.ConnectionError):
                continue
            except requests.RequestException as exc:
                raise AdapterUnavailable('Fronius request failed.') from exc
            if response.status_code >= 500 or response.status_code == 429:
                continue
            if response.status_code in (404, 408):
                # Older firmware can lack one endpoint. A timeout can be retried.
                if response.status_code == 408:
                    continue
                return None
            if response.status_code != 200:
                raise AdapterUnavailable('Fronius returned an unexpected HTTP status.')
            try:
                envelope = response.json()
                head = envelope['Head']
                if head['Status']['Code'] != 0:
                    return None
                timestamp = datetime.fromisoformat(head['Timestamp'])
                fields = envelope['Body']['Data']
                if timestamp.utcoffset() is None or timestamp.microsecond or not isinstance(fields, dict):
                    raise ValueError
            except (KeyError, TypeError, ValueError) as exc:
                raise InvalidObservation('Malformed Fronius response.') from exc
            return timestamp, fields
        return None

    def get_grid_data(self):
        result = self._request('GetMeterRealtimeData', {'Scope': 'System'})
        if result is None:
            return None
        timestamp, fields = result
        meter = fields.get('0', {})
        if not isinstance(meter, dict):
            raise InvalidObservation('Malformed Fronius meter response.')
        return Sample(timestamp, {name: meter[key] for key, name in self.meter_fields.items() if key in meter})

    def get_inverter_data(self):
        result = self._request('GetInverterRealtimeData', {
            'Scope': 'Device', 'DeviceId': '1', 'DataCollection': 'CommonInverterData',
        })
        if result is None:
            return None
        timestamp, fields = result
        values = {}
        for key, name in self.inverter_fields.items():
            field = fields.get(key)
            if field is None:
                continue
            if not isinstance(field, dict) or field.get('Unit') != self.channels[name] or 'Value' not in field:
                raise InvalidObservation(f'Invalid Fronius channel {key}.')
            values[name] = field['Value']
        return Sample(timestamp, values)

    def read(self):
        snapshots = [
            sample for sample in (self.get_grid_data(), self.get_inverter_data())
            if sample and any(value is not None for value in sample.measurements.values())
        ]
        if not snapshots:
            raise AdapterUnavailable('Fronius returned no usable measurements.')
        for sample in snapshots:
            validate_measurements(sample, self.channels, SOLAR_CHANNELS)
        observed_at = max(sample.observed_at for sample in snapshots)
        values = {
            name: value for sample in snapshots
            if (observed_at - sample.observed_at).total_seconds() <= 10
            for name, value in sample.measurements.items()
        }
        return Sample(observed_at, values)
