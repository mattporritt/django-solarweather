import assert from 'node:assert/strict';
import {execFile, spawn} from 'node:child_process';
import {once} from 'node:events';
import {access, mkdir, mkdtemp, open, readdir, readFile, rm} from 'node:fs/promises';
import {createServer} from 'node:http';
import {join, relative, resolve} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {promisify} from 'node:util';

import {chromium} from 'playwright';

const run = promisify(execFile);
const python = process.env.PYTHON ?? 'python';
const weatherAdapter = 'weather.adapters.LegacyWeatherAdapter';
const solarAdapter = 'solar.adapters.FroniusAdapter';

const hasLocalSettings = await access('solarweather/settings_local.py').then(
    () => true, error => {
        if (error.code === 'ENOENT') return false;
        throw error;
    },
);
assert.ok(!hasLocalSettings, 'Use a checkout without settings_local.py for the disposable browser test.');

await mkdir('_smoke_test', {recursive: true});
const work = await mkdtemp(resolve('_smoke_test/modes-'));
const pgData = join(work, 'pg');
assert.ok(Buffer.byteLength(join(pgData, '.s.PGSQL.5432')) < 104, 'Use a shorter checkout path.');
console.log('Browser test logs:', work);

// Chrome appends a singleton socket path that can exceed Linux's socket path limit.
// Use a short spelling of the same workspace directory for its temporary files.
process.env.TMPDIR = process.platform === 'linux' ? join('/proc/self/cwd', relative(process.cwd(), work)) : work;

const env = {
    ...process.env,
    DJANGO_SETTINGS_MODULE: 'solarweather.settings',
    DJANGO_SECRET_KEY: 'browser-smoke-only',
    DJANGO_DEBUG: 'false',
    DJANGO_ALLOWED_HOSTS: '127.0.0.1',
    TIME_ZONE: 'Australia/Melbourne',
    POLL_SECONDS: '3600', // Historical test samples are one hour apart.
    POSTGRES_HOST: pgData,
    POSTGRES_PORT: '5432',
    POSTGRES_DB: 'postgres',
    POSTGRES_USER: 'browser',
    POSTGRES_PASSWORD: '',
    CACHE_DIR: join(work, 'cache'),
    WEATHER_ADAPTER: weatherAdapter,
    WEATHER_SOURCE_ID: 'legacy-weather',
    SOLAR_ADAPTER: '',
    SOLAR_SOURCE_ID: 'browser-inverter',
    SOLAR_API: '',
};
for (const key of ['PGHOSTADDR', 'PGSERVICE', 'PGOPTIONS']) delete env[key];

const manage = (...args) => run(python, ['manage.py', ...args], {env});
const pg = (command, ...args) => run(command, ['-D', pgData, ...args], {env});

async function until(description, condition) {
    for (let attempt = 0; attempt < 80; attempt++) {
        const result = await condition();
        if (result) return result;
        await delay(250);
    }
    assert.fail(description);
}

async function launch(label, args, settings) {
    const log = join(work, label + '.log');
    const output = await open(log, 'w');
    try {
        const child = spawn(python, args, {env: {...env, ...settings}, stdio: ['ignore', output.fd, output.fd]});
        await once(child, 'spawn');
        return {child, log};
    } finally {
        await output.close();
    }
}

async function stop(process) {
    if (!process) return;
    const {child} = process;
    if (child.exitCode !== null || child.signalCode !== null) return;
    const exited = once(child, 'exit');
    child.kill();
    await exited;
}

// Use the same loopback address before and after the outage, with no meter attached.
async function startInverter(port, watts, ageSeconds = 0, beforeReading = async () => {}) {
    const server = createServer(async (request, response) => {
        const path = new URL(request.url, 'http://127.0.0.1').pathname;
        if (path !== '/solar_api/v1/GetInverterRealtimeData.cgi') {
            response.writeHead(404).end();
            return;
        }
        response.writeHead(200, {'Content-Type': 'application/json'});
        await beforeReading(response);
        const timestamp = new Date(Date.now() - ageSeconds * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z');
        response.end(JSON.stringify({
            Head: {Timestamp: timestamp, Status: {Code: 0}},
            Body: {Data: {PAC: {Unit: 'W', Value: watts}}},
        }));
    });
    server.listen(port, '127.0.0.1');
    await once(server, 'listening');
    return server;
}

const closeServer = server => promisify(server.close.bind(server))();
let clusterStarted = false;
let browser;
let web;
let scheduler;
let replica;
let inverter;
let base;

async function startWeb(mode, settings = {}) {
    await stop(web);
    web = await launch(mode, ['-m', 'gunicorn', '--bind', '127.0.0.1:0', '--workers', '1',
        '--no-control-socket', 'solarweather.wsgi:application'], settings);
    base = await until(`Gunicorn did not bind. See ${web.log}.`, async () => {
        assert.equal(web.child.exitCode, null, `Gunicorn exited. See ${web.log}.`);
        const address = (await readFile(web.log, 'utf8')).match(/Listening at: (http:\/\/127\.0\.0\.1:\d+)/);
        if (!address) return;
        const response = await fetch(address[1] + '/healthz/').catch(() => null);
        if (response?.ok) return address[1];
    });
}

async function visit(label, check) {
    const page = await browser.newPage();
    page.setDefaultTimeout(10_000);
    const requests = [];
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('request', request => {
        const url = new URL(request.url());
        if (url.pathname === '/dataajax/') {
            requests.push([url.searchParams.get('dashboard'), url.searchParams.get('history') ?? '0']);
        }
    });
    const openPage = async path => assert.equal((await page.goto(base + path)).status(), 200, path);
    const visibleText = (selector, pattern) => page.waitForFunction(
        ([element, regex]) => new RegExp(regex).test(document.querySelector(element)?.textContent ?? ''),
        [selector, pattern.source],
    );

    try {
        await check(page, openPage, visibleText, requests);
        assert.deepEqual(errors, []);
        console.log('Browser mode passed:', label);
    } finally {
        await page.close();
    }
}

async function assertTimeChart(page, id, expected = 'populated') {
    await until(`Expected ${expected} time chart in #${id}`, () =>
        page.evaluate(async ([canvasId, state]) => {
            const chartModule = performance.getEntriesByType('resource').find(
                entry => /\/chart\.esm(?:\.[a-f0-9]+)?\.js$/.test(entry.name),
            );
            if (!chartModule) return false;
            const {Chart} = await import(chartModule.name);
            const chart = Chart.getChart(canvasId);
            if (chart?.scales.x.type !== 'linear') return false;
            const points = chart.data.datasets[0].data;
            const labels = chart.scales.x.ticks.map(tick => tick.label);
            if (state === 'empty') return points.length === 0 && labels.length === 0;
            if (state === 'single') {
                return points.length === 1 && Number.isFinite(points[0].y) &&
                    labels.length > 1 && labels.every(label => /^\d{2}:\d{2}:\d{2}$/.test(label)) &&
                    new Set(labels).size === labels.length;
            }
            return points.some(point => Number.isFinite(point.x) && Number.isFinite(point.y));
        }, [id, expected]));
}

async function waitForPower(watts) {
    await until(`Scheduler did not store ${watts} W. See ${scheduler.log}.`, async () => {
        assert.equal(scheduler.child.exitCode, null, 'The scheduler exited');
        assert.equal(scheduler.child.signalCode, null, 'The scheduler was stopped');
        const response = await fetch(base + '/dataajax/?dashboard=solar');
        assert.equal(response.status, 200);
        return (await response.json()).inverter_ac_power.latest === watts;
    });
}

try {
    await pg('initdb', '-U', 'browser', '--locale=C', '-E', 'UTF8', '--auth-local=trust', '--auth-host=reject');
    await pg('pg_ctl', '-w', '-l', join(work, 'postgres.log'), '-o', "-k . -h '' -p 5432", 'start');
    clusterStarted = true;
    await manage('migrate', '--noinput');
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL, env});
    await startWeb('weather');
    await visit('empty weather source', async (page, openPage, text, requests) => {
        await openPage('/');
        await text('#observation-status', /^Waiting for the first reading\.$/);
        assert.equal(await page.locator('#outdoor-temp-now').textContent(), '—');
        await assertTimeChart(page, 'indoor-temp-chart', 'empty');
        await openPage('/history/');
        assert.ok(await page.locator('#history-date').isDisabled());
        assert.deepEqual(requests, [['weather', '0']]);
    });

    await manage('loaddata', 'weatherdata');
    await visit('archive before summary rebuild', async (page, openPage, text) => {
        await openPage('/history/');
        await text('#summary-status', /^Reporting summaries incomplete \(day\)$/);
        assert.ok(await page.locator('#summary-status').isVisible());
    });
    await manage('rebuildsummaries', '--domain', 'weather');
    await visit('weather only', async (page, openPage, text, requests) => {
        await openPage('/');
        await text('#observation-status', /Last reading:/);
        assert.equal(await page.locator('a[href^="/solar/"]').count(), 0);
        await openPage('/history/');
        await page.locator('#history-cards').waitFor({state: 'visible'});
        assert.equal(await page.locator('#history-date').inputValue(), '2021-06-17');
        assert.ok(await page.locator('#summary-status').isHidden());
        await assertTimeChart(page, 'indoor-temp-chart');
        assert.deepEqual(requests, [['weather', '0'], ['weather', '1']]);
    });

    const legacyRain = await fetch(base + '/weatherstation/updateweatherstation.php?' +
        new URLSearchParams({dateutc: '2021-06-18 02:00:00', tempf: '60', rainin: '0.05'}));
    assert.equal(legacyRain.status, 200);
    assert.equal((await legacyRain.text()).trim(), 'success');
    // Store synthetic Ecowitt readings through the shared service. The HTTP receiver is tracked separately.
    await manage('shell', '-c', `
from django.utils.timezone import now

from system.observations import ingest
from weather.ecowitt import CHANNELS, normalize

for payload in (
    {'dateutc': '2021-06-19 02:00:00', 'tempf': '60', 'rainratein': '0'},
    {'dateutc': '2021-06-20 02:00:00', 'tempf': '60'},
):
    ingest('weather', 'legacy-weather', CHANNELS, normalize(payload), now())
`);
    await startWeb('rate-capable-weather', {WEATHER_ADAPTER: 'weather.test.test_ecowitt.ReviewedWeatherAdapter'});
    await visit('dated rain across station formats', async (page, openPage) => {
        await openPage('/history/');
        await page.locator('#history-cards').waitFor({state: 'visible'});
        const picker = page.locator('#history-date');
        const label = page.locator('#dashboard-rain-card .dashboard-card-titles').nth(1);
        for (const [date, value, units] of [
            ['2021-06-18', '1.3', 'LEGACY AMOUNT MM'],
            ['2021-06-19', '0.0', 'RATE MM/H'],
            ['2021-06-20', '—', 'RATE MM/H'],
        ]) {
            await picker.fill(date);
            await page.locator('#history-cards').waitFor({state: 'visible'});
            assert.equal(await page.locator('#rain-rate').textContent(), value, date);
            assert.equal(await label.textContent(), units, date);
            if (date === '2021-06-18') await assertTimeChart(page, 'outdoor-temp-chart', 'single');
        }
    });

    await startWeb('setup', {WEATHER_ADAPTER: ''});
    await visit('no sources', async (page, openPage, text, requests) => {
        await openPage('/');
        await text('body', /Enable a source in your environment/);
        assert.deepEqual(requests, []);
    });

    inverter = await startInverter(0, 0, 360);
    const port = inverter.address().port;
    const solar = {SOLAR_ADAPTER: solarAdapter, SOLAR_API: `127.0.0.1:${port}`};
    scheduler = await launch('scheduler', ['manage.py', 'runcollector'], {
        ...solar, WEATHER_ADAPTER: '', POLL_SECONDS: '3', CACHE_DIR: join(work, 'collector-cache'),
    });
    await startWeb('solar', {...solar, WEATHER_ADAPTER: ''});
    await waitForPower(0);
    await visit('solar only', async (page, openPage, text, requests) => {
        await openPage('/');
        await text('#current-usage-from-solar', /^0\.000$/);
        await assertTimeChart(page, 'solar-generation-chart');
        assert.equal(await page.locator('a[href="/history/"], #dashboard-light-card').count(), 0);
        assert.equal(await page.locator('#current-usage-from-grid').textContent(), '—');
        await openPage('/solar/history/');
        await page.locator('#history-cards').waitFor({state: 'visible'});
        assert.equal(await page.locator('#peak-usage-from-solar').textContent(), '0.000');
        await assertTimeChart(page, 'solar-generation-chart');
        assert.deepEqual(requests, [['solar', '0'], ['solar', '1']]);
    });

    await closeServer(inverter);
    inverter = undefined;
    await until('Scheduler did not report the inverter outage.', async () =>
        (await readFile(scheduler.log, 'utf8')).includes('device_unavailable'));
    await startWeb('combined', solar);
    const timestamp = new Date().toISOString().slice(0, 19).replace('T', ' ');
    const upload = await fetch(base + '/weatherstation/updateweatherstation.php?' +
        new URLSearchParams({dateutc: timestamp, tempf: '32'}));
    assert.equal(upload.status, 200);
    assert.equal((await upload.text()).trim(), 'success');
    await visit('combined outage and recovery', async (page, openPage, text) => {
        await openPage('/');
        await text('#observation-status', /^Last reading:/);
        assert.equal(await page.locator('#outdoor-temp-now').textContent(), '0.0');
        assert.ok(await page.getByRole('link', {name: 'Solar', exact: true}).isVisible());
        await openPage('/solar/');
        await text('#observation-status', /^Stale/);
        assert.equal(await page.locator('#current-usage-from-solar').textContent(), '0.000');
        assert.match(await page.locator('#weather-observation-status').textContent(), /^Last reading:/);

        inverter = await startInverter(port, 250);
        await waitForPower(250);
        assert.equal((await page.reload()).status(), 200);
        await text('#current-usage-from-solar', /^0\.250$/);
        assert.match(await page.locator('#observation-status').textContent(), /^Last reading:/);
    });

    await stop(scheduler);
    await closeServer(inverter);
    let sessionLossReads = 0;
    const {promise: releaseReading, resolve: releasePoll} = Promise.withResolvers();
    inverter = await startInverter(0, 400, 0, async response => {
        if (++sessionLossReads !== 1) return;
        // Keep the first HTTP read active without hitting the adapter's idle timeout.
        const heartbeat = setInterval(() => response.write(' '), 250);
        try {
            await releaseReading;
        } finally {
            clearInterval(heartbeat);
        }
    });
    const sessionLoss = {
        ...env, ...solar, SOLAR_API: `127.0.0.1:${inverter.address().port}`,
        WEATHER_ADAPTER: '', SOLAR_SOURCE_ID: 'browser-session-loss', PGAPPNAME: 'browser-session-loss',
    };
    const manualPoll = () => run(python, ['manage.py', 'queryinverter'], {env: sessionLoss, timeout: 10_000});
    try {
        scheduler = await launch('scheduler-session-loss', ['manage.py', 'runcollector'], sessionLoss);
        await until('The scheduled inverter read did not start.', () => sessionLossReads === 1);
        const {stdout} = await run('psql', ['-h', pgData, '-p', env.POSTGRES_PORT, '-U', env.POSTGRES_USER,
            '-d', env.POSTGRES_DB, '-XAt', '-v', 'ON_ERROR_STOP=1', '-c', `
                SELECT pg_terminate_backend(pid, 2000)
                FROM pg_locks JOIN pg_stat_activity USING (pid)
                WHERE application_name = 'browser-session-loss' AND locktype = 'advisory' AND granted
                    AND objsubid = 1 AND (classid::bigint << 32 | objid::bigint) =
                        hashtextextended('solarweather:collection:solar:browser-session-loss', 0)
            `], {env});
        assert.equal(stdout.trim(), 't', 'Exactly one in-flight worker lost its database session');
        await assert.rejects(manualPoll(), {stderr: /Another collection job is running for this source/});
        assert.equal(sessionLossReads, 1, 'The busy manual poll must not contact the inverter');
        await stop(scheduler);
    } finally {
        releasePoll();
    }
    assert.match((await manualPoll()).stdout, /Successfully processed data/);
    assert.equal(sessionLossReads, 2, 'One manual poll must run after the worker exits');
    await closeServer(inverter);
    console.log('Manual polling after scheduled database session loss passed.');

    let slowReads = 0;
    inverter = await startInverter(port, 500, 0, async () => {
        slowReads++;
        await delay(1500);
    });
    const shortTimeout = {...solar, WEATHER_ADAPTER: '', POLL_SECONDS: '3', POLL_TIMEOUT_SECONDS: '1'};
    scheduler = await launch('scheduler-slow', ['manage.py', 'runcollector'], shortTimeout);
    replica = await launch('scheduler-replica', ['manage.py', 'runcollector'], shortTimeout);

    async function schedulerHealth() {
        const response = await fetch(base + '/source-health/');
        assert.equal(response.status, 200);
        return (await response.json()).sources.solar;
    }

    await until('The slow poll did not time out.', async () => (await schedulerHealth()).error === 'timeout');
    assert.equal(slowReads, 1, 'Only one scheduler may poll during the first deadline');
    assert.equal((await fetch(base + '/healthz/')).status, 200);
    await until('The next poll did not start after backoff.', () => slowReads >= 2);
    assert.equal(slowReads, 2);
    await Promise.all([stop(scheduler), stop(replica)]);
    assert.equal((await schedulerHealth()).error, 'interrupted');
    await closeServer(inverter);
    inverter = await startInverter(port, 600);
    scheduler = await launch('scheduler-restarted', ['manage.py', 'runcollector'], shortTimeout);
    await waitForPower(600);
    const recovered = await schedulerHealth();
    assert.ok(recovered.last_success_at);
    assert.equal(recovered.error, null);
    assert.equal(slowReads, 2);
    await stop(scheduler);
    console.log('Scheduler replicas, timeout, shutdown and restart passed.');

    async function data(dashboard, dated = false) {
        const query = new URLSearchParams({dashboard});
        if (dated) {
            query.set('history', '1');
            query.set('date', '2024-02-16');
        }
        const response = await fetch(base + '/dataajax/?' + query);
        assert.equal(response.status, 200);
        return response.json();
    }
    async function collectHistorical(samples) {
        await run(python, ['manage.py', 'shell', '-c', `
from datetime import datetime
from django.utils.timezone import now
from system.observations import Sample, ingest, source_id
for domain, metric, unit, hour, value in ${JSON.stringify(samples)}:
    observed = datetime.fromisoformat(f'2024-02-16T0{hour}:00:00+11:00')
    ingest(domain, source_id(domain), {metric: unit}, Sample(observed, {metric: value}), now())
`], {env: {...env, CACHE_DIR: join(work, 'collector-cache')}});
    }

    await collectHistorical([
        ['weather', 'outdoor_temp', '°C', 2, 20],
        ['solar', 'inverter_ac_power', 'W', 2, 100],
        ['solar', 'inverter_ac_power', 'W', 3, 100],
    ]);
    assert.equal((await data('solar', true)).inverter_ac_power.day, 100);
    assert.equal((await data('weather', true)).outdoor_temp.daily_max, 20);
    await collectHistorical([
        ['weather', 'outdoor_temp', '°C', 1, 30],
        ['weather', 'outdoor_temp', '°C', 2, 40],
        ['solar', 'inverter_ac_power', 'W', 1, 100],
        ['solar', 'inverter_ac_power', 'W', 3, 200],
    ]);

    const snapshot = () => Promise.all([
        data('weather'), data('solar'), data('weather', true), data('solar', true),
    ]);
    const warm = await snapshot();
    assert.equal(warm[3].inverter_ac_power.day, 200);
    assert.equal(warm[0].observation.source_id, 'legacy-weather');
    assert.equal(warm[1].observation.source_id, 'browser-inverter');
    assert.equal(warm[0].outdoor_temp.latest, 0);
    assert.equal(warm[1].inverter_ac_power.latest, 600);
    assert.equal(warm[2].outdoor_temp.latest, 20);
    assert.equal(warm[2].outdoor_temp.daily_max, 30);

    await visit('partial solar totals', async (page, openPage, text) => {
        await openPage('/solar/history/');
        await page.locator('#history-cards').waitFor({state: 'visible'});
        await page.locator('#history-date').fill('2024-02-16');
        await text('#generated-week', /^0\.2$/);
        assert.equal(await page.locator('#generated-day').textContent(), '0.200');
        assert.equal(await page.locator('#used-day').textContent(), '—');
        assert.equal(await page.locator('#energy-coverage').textContent(), 'Partial coverage (day, week, month)');
    });

    await stop(web);
    await rm(env.CACHE_DIR, {recursive: true, force: true});
    await startWeb('combined-restarted', solar);
    assert.deepEqual(await snapshot(), warm);
    await run(python, ['manage.py', 'shell', '-c', `
from unittest import TestCase
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.utils.timezone import localtime

from solar.solardata import SolarData

today = localtime()
period_date = {'year': today.year, 'month': today.month, 'day': today.day}
reports = (lambda: SolarData.dashboard_summaries(period_date),
           lambda: SolarData.get_period_energy('year', period_date))

cache.clear()
for report in reports:
    with patch('system.summaries.aggregate_period', side_effect=AssertionError('Solar summary cache miss')):
        with TestCase().assertRaisesRegex(AssertionError, 'Solar summary cache miss'):
            report()

with patch('system.management.commands.rebuildcache.localtime', return_value=today):
    call_command('rebuildcache')
for report in reports:
    with patch('system.summaries.aggregate_period', side_effect=AssertionError('Solar summary cache miss')):
        report()
`], {env: {...env, ...solar}});
    assert.deepEqual(await snapshot(), warm);

    const weeklySolar = {...solar, WEATHER_ADAPTER: '', SOLAR_SOURCE_ID: 'browser-weekly'};
    await run(python, ['manage.py', 'shell', '-c', `
from datetime import timedelta

from django.utils.timezone import localtime

from system.observations import Sample, ingest, source_id

today = localtime()
sunday = (today - timedelta(days=(today.weekday() + 1) % 7)).replace(
    hour=0, minute=0, second=0, microsecond=0,
)
measurements = {'inverter_ac_power': 1200, 'grid_power_usage_real': 400}
channels = dict.fromkeys(measurements, 'W')
# Include next week so a run across Sunday midnight gives the same result.
for offset in (0, 7):
    for hour in (0, 1):
        observed = sunday + timedelta(days=offset, hours=hour)
        ingest('solar', source_id('solar'), channels, Sample(observed, measurements), today)
`], {env: {...env, ...weeklySolar}});
    await startWeb('weekly-solar', weeklySolar);
    await visit('live solar weekly generation and use', async (page, openPage, text) => {
        await openPage('/solar/');
        // One hour at 1,200 W generated and 1,600 W used, displayed in kWh.
        await text('#generated-week', /^1\.2$/);
        await text('#used-week', /^1\.6$/);
    });

    await startWeb('weather-restarted');
    await manage('rebuildcache');
    assert.deepEqual(await readdir(env.CACHE_DIR), []);
    assert.deepEqual(await data('weather', true), warm[2]);
    assert.equal((await fetch(base + '/dataajax/?dashboard=solar')).status, 404);
    console.log('Durable reports passed across separate collector caches, restart, and rebuild.');
} finally {
    await Promise.allSettled([browser?.close(), stop(web), stop(scheduler), stop(replica), inverter && closeServer(inverter)]);
    if (clusterStarted) {
        await pg('pg_ctl', '-w', '-m', 'fast', 'stop');
    }
    await rm(pgData, {recursive: true, force: true});
}
