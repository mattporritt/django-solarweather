// A missing reading must not be presented as a measured zero.
export const reading = (value, places = 1, divisor = 1) =>
    Number.isFinite(value) ? (value / divisor).toFixed(places) : '—';

export const updateCharts = (charts, data) => {
    const clock = new Intl.DateTimeFormat('en-GB', {
        timeZone: document.documentElement.dataset.timezone,
        hour: '2-digit',
        minute: '2-digit',
    });
    const tooltipClock = new Intl.DateTimeFormat('en-GB', {
        timeZone: document.documentElement.dataset.timezone,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        timeZoneName: 'shortOffset',
    });
    for (const {chartObj, dataLabel, invert} of Object.values(charts)) {
        if (!chartObj) {
            continue;
        }
        const points = data[dataLabel].daily_trend;
        chartObj.options.scales.x.ticks.callback = timestamp => clock.format(timestamp * 1000);
        chartObj.options.plugins.tooltip.callbacks.title = ([point]) => tooltipClock.format(point.parsed.x * 1000);
        chartObj.data.datasets[0].data = points.map(([timestamp, value]) => ({
            x: timestamp,
            y: invert && value !== null ? -value : value,
        }));
        chartObj.update();
    }
};

export const updateObservationStatus = (id, observation) => {
    const status = document.getElementById(id);
    if (!status || !observation) {
        return;
    }
    if (observation.timestamp === null) {
        status.textContent = 'Waiting for the first reading.';
        return;
    }
    const clock = new Intl.DateTimeFormat('en-GB', {
        timeZone: document.documentElement.dataset.timezone,
        dateStyle: 'medium',
        timeStyle: 'long',
    });
    const timestamp = clock.format(observation.timestamp * 1000);
    status.textContent = observation.stale ? `Stale · Last reading: ${timestamp}` : `Last reading: ${timestamp}`;
};

export const revealCards = () => {
    for (const element of document.querySelectorAll('.dashboard-card .loading-spinner, .dashboard-card .overlay')) {
        element.style.display = 'none';
    }
    for (const element of document.querySelectorAll('.dashboard-card .blur')) {
        element.classList.remove('blur');
    }
};
