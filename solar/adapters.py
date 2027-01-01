"""Read solar inverter and optional meter measurements."""

from datetime import datetime
from ipaddress import IPv4Address, IPv6Address
import logging
from queue import Empty
import re
from struct import error as StructError

from django.conf import settings
from django.utils.timezone import now
from pysolarmanv5 import NoSocketAvailableError, PySolarmanV5, V5FrameError
import requests
from umodbus.client.serial.redundancy_check import CRCError
from umodbus.exceptions import ModbusError

from system.observations import AdapterUnavailable, InvalidObservation, Sample, SOLAR_CHANNELS, validate_measurements


HOST_AND_PORT = re.compile(r'(\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::([0-9]{1,5}))?')
DNS_LABEL = re.compile(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?')
# The client traces logger serials and frame contents at DEBUG.
SOLARMAN_LOGGER = logging.Logger('solar.solarman', level=logging.WARNING)


def validate_address(address):
    match = HOST_AND_PORT.fullmatch(address)
    if match is None:
        raise ValueError
    host, port = match.groups()
    if port is not None and not 1 <= int(port) <= 65535:
        raise ValueError
    if host.startswith('['):
        IPv6Address(host[1:-1])
        return host[1:-1], port

    hostname = host.removesuffix('.')
    if re.fullmatch(r'[0-9.]+', hostname):
        IPv4Address(hostname)
    elif len(hostname) > 253 or not all(DNS_LABEL.fullmatch(label) for label in hostname.split('.')):
        raise ValueError
    return host, port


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


class _SolisClient(PySolarmanV5):
    def _send_receive_modbus_frame(self, request):
        # Validate the input-register reply header before uModbus decodes it.
        response = super()._send_receive_modbus_frame(request)
        unit, function = request[:2]
        if len(response) == 5 and response[:2] == bytes((unit, function | 0x80)):
            return response  # uModbus checks the CRC and raises the Modbus exception.

        quantity = int.from_bytes(request[4:6], 'big')
        if response[:3] != bytes((unit, function, 2 * quantity)):
            raise V5FrameError('Modbus reply does not match the input-register request.')
        return response


class SolisAdapter:
    """Read the verified Solis-1P3K-4G generation block via its EN2-8M logger."""

    domain = 'solar'
    transport = 'pull'
    channels = {'inverter_ac_power': 'W', 'inverter_daily_energy_wh': 'Wh'}

    def __init__(self):
        try:
            self.host, port = validate_address(settings.SOLIS_LOGGER_ADDRESS)
        except ValueError:
            raise AdapterUnavailable('Set SOLIS_LOGGER_ADDRESS to a hostname or IP address with an optional port.') from None
        self.port = int(port) if port else 8899
        serial = settings.SOLIS_LOGGER_SERIAL
        if not re.fullmatch(r'[0-9]{1,10}', serial) or not 1 <= int(serial) <= 0xffffffff:
            raise AdapterUnavailable('Set SOLIS_LOGGER_SERIAL to the decimal serial of the logger.')
        self.serial = int(serial)
        if settings.SOLAR_SOURCE_ID == 'legacy-fronius':
            raise AdapterUnavailable('Set SOLAR_SOURCE_ID to a distinct alias for the Solis inverter.')

    def read(self):
        try:
            client = _SolisClient(
                self.host, self.serial, port=self.port, mb_slave_id=1, socket_timeout=4,
                auto_reconnect=False, logger=SOLARMAN_LOGGER,
            )
            try:
                registers = client.read_input_registers(register_addr=3004, quantity=11)
                # The device supplies no timestamp for this block.
                observed_at = now().replace(microsecond=0)
            finally:
                client.disconnect()
        except (Empty, NoSocketAvailableError, OSError, ModbusError):
            raise AdapterUnavailable('Solis logger returned no generation reading.') from None
        except (V5FrameError, CRCError, StructError, ValueError, IndexError, KeyError):
            raise InvalidObservation('Malformed Solis generation response.') from None

        if not isinstance(registers, list) or len(registers) != 11 or any(
            type(word) is not int or not 0 <= word <= 0xffff for word in registers
        ):
            raise InvalidObservation('Malformed Solis generation register block.')

        # High word first. Negative AC power cannot represent generated power.
        values = {'inverter_daily_energy_wh': registers[10] * 100}
        if registers[0] < 0x8000:
            values['inverter_ac_power'] = (registers[0] << 16) | registers[1]
        return Sample(observed_at, values)
