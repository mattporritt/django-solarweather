"""Replay the reviewed uploads against a fresh weather-only Compose stack."""

import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import time
from subprocess import check_output, run
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / 'weather/test/fixtures/ws2910_reviewed.csv'
PASSKEY = 'ComposeReplayOnly'
SOURCE = 'compose-ecowitt'
PARTIAL_TIME = '2026-12-29 13:00:00'


def main():
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    project = f'sw-ecowitt-{uuid4().hex[:10]}'
    env = {
        **os.environ, 'COMPOSE_PROJECT_NAME': project, 'COMPOSE_PROFILES': '',
        'DJANGO_SECRET_KEY': 'compose-replay-only', 'POSTGRES_PASSWORD': 'compose-replay-app-only',
        'POSTGRES_ADMIN_PASSWORD': 'compose-replay-admin-only',
        'WEB_BIND': '127.0.0.1', 'WEB_PORT': str(port),
        'DJANGO_ALLOWED_HOSTS': '127.0.0.1', 'TIME_ZONE': 'Australia/Melbourne',
        'WEATHER_ADAPTER': 'weather.adapters.EcowittWeatherAdapter', 'WEATHER_SOURCE_ID': SOURCE,
        'ECOWITT_PASSKEY': PASSKEY, 'SOLAR_ADAPTER': '', 'SOLAR_API': '', 'POSTGRES_DB': 'solarweather',
        'POSTGRES_USER': 'solarweather',
    }
    compose = ['docker', 'compose', '--env-file', os.devnull, '-f', 'compose.yaml', '-p', project]

    def compose_run(*args):
        run([*compose, *args], cwd=ROOT, env=env, check=True)

    def sql(statement):
        return check_output(
            [*compose, 'exec', '-T', 'db', 'psql', '-XAt', '-v', 'ON_ERROR_STOP=1',
             '-U', 'postgres', '-d', 'solarweather', '-c', statement], cwd=ROOT, env=env, text=True,
        ).strip()

    def request(path, form=None):
        data = None if form is None else urlencode({'PASSKEY': PASSKEY, **form}).encode()
        http_request = Request(base + path, data)
        try:
            with urlopen(http_request, timeout=15) as response:
                return response.status, response.read()
        except HTTPError as response:
            with response:
                return response.code, response.read()

    def verify_dashboards():
        for path in ('/', '/history/'):
            status, page = request(path)
            assert status == 200 and b'data-metric="rain_rate"' in page, path
        assert request('/solar/')[0] == 404
        status, body = request('/dataajax/?dashboard=weather&history=0')
        assert status == 200
        live = json.loads(body)
        assert live['observation']['timestamp'] == int(
            datetime.fromisoformat(PARTIAL_TIME).replace(tzinfo=timezone.utc).timestamp()
        )
        assert live['outdoor_temp']['latest'] == 20
        assert live['indoor_temp']['latest'] is None
        assert live['rain_rate']['latest'] == 0
        status, body = request('/dataajax/?dashboard=weather&history=1&date=2026-12-29')
        assert status == 200
        dated = json.loads(body)
        assert dated['outdoor_temp']['daily_max'] == 32, dated['outdoor_temp']
        assert dated['outdoor_temp']['latest'] == 32
        assert dated['rain_rate']['latest'] == 0

    with FIXTURE.open(newline='') as stream:
        samples = list(csv.DictReader(stream))
    assert len(samples) == 6
    try:
        compose_run('up', '-d', '--build', '--wait', '--wait-timeout', '150')
        def wait_for_maintenance(expected):
            for _ in range(40):
                code, body = request('/source-health/')
                assert code == 200
                health = json.loads(body)
                if health['maintenance']['state'] == expected:
                    return health
                time.sleep(0.25)
            raise AssertionError(health)

        # The historical migrations install legacy partition bounds. Startup
        # should surface the audit failure while the application stays ready.
        health = wait_for_maintenance('error')
        assert health['maintenance']['error'] == 'partition_check_failed', health
        assert set(health['sources']) == {'weather'}
        assert health['sources']['weather']['transport'] == 'push'
        assert request('/healthz/')[0] == 200

        # Deliver row five late and check that row six still defines the day's latest.
        for sample in (*samples[:4], samples[5], samples[4]):
            assert request('/ecowitt', sample) == (200, b'success')
        assert request('/ecowitt', {**samples[0], 'tempf': '100'}) == (200, b'success')
        assert request('/ecowitt', {**samples[0], 'PASSKEY': 'OtherStation'})[0] == 403
        assert request('/ecowitt', {**samples[0], 'tempf': 'invalid'})[0] == 400
        assert sql("SELECT count(*), min(upload_interval_seconds), max(upload_interval_seconds) "
                   "FROM weather_weatherdata WHERE source_id = 'compose-ecowitt' AND quality = 'complete'") == '6|60|60'

        # Force a real PostgreSQL write failure without interrupting Compose.
        sql('ALTER TABLE weather_weatherdata ADD CONSTRAINT replay_write_failure CHECK (outdoor_temp <> 20)')
        partial = {'dateutc': PARTIAL_TIME, 'tempf': '68', 'rainratein': '0'}
        assert request('/ecowitt', {**partial, 'dateutc': '2026-12-29 12:59:00'}) == (503, b'Storage unavailable')
        assert sql('SELECT count(*) FROM weather_weatherdata') == '6'
        sql('ALTER TABLE weather_weatherdata DROP CONSTRAINT replay_write_failure')
        assert request('/ecowitt', partial) == (200, b'success')
        assert sql("SELECT count(*) FROM weather_weatherdata WHERE quality = 'partial' "
                   'AND indoor_temp IS NULL AND rain_rate = 0') == '1'
        verify_dashboards()

        status, body = request('/source-health/')
        assert status == 200
        health = json.loads(body)['sources']['weather']
        assert health['duplicates'] == 1 and health['rejected'] == 2, health
        assert health['error'] is None and health['last_success_at'], health

        # Ensure an uncovered historical month regardless of the test date.
        assert request('/ecowitt', {'dateutc': '2000-01-01 01:00:00', 'tempf': '77'}) == (200, b'success')
        partition_command = [*compose, 'exec', '-T', 'web', 'python', 'manage.py', 'createpartitions']
        audit = run([*partition_command, '--check'], cwd=ROOT, env=env, capture_output=True, text=True)
        assert audit.returncode == 1, audit.stderr
        assert 'uncovered [' in audit.stdout and 'default month 2000-01: 1 row(s)' in audit.stdout, audit.stdout
        run([*partition_command, '--repair'], cwd=ROOT, env=env, check=True)
        audit = check_output([*partition_command, '--check'], cwd=ROOT, env=env, text=True)
        assert audit.count('default rows=0') == 2, audit
        sql("UPDATE system_collectionstate SET next_due_at = CURRENT_TIMESTAMP WHERE domain = 'partitions'")
        compose_run('restart', 'scheduler')
        health = wait_for_maintenance('ok')
        assert health['maintenance']['last_success_at'], health
        verify_dashboards()

        compose_run('exec', '-T', 'web', 'python', 'manage.py', 'shell', '-c',
                    'from django.core.cache import cache; cache.clear()')
        compose_run('up', '-d', '--no-deps', '--force-recreate', '--wait', '--wait-timeout', '150', 'web')
        verify_dashboards()
        assert request('/ecowitt', samples[-1]) == (200, b'success')
        assert sql('SELECT count(*) FROM weather_weatherdata') == '8'
        print('Ecowitt Compose replay, partition audit and repair, forced write failure and cold-cache restart passed.')
    finally:
        compose_run('down', '--volumes')


if __name__ == '__main__':
    main()
