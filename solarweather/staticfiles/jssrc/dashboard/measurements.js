// A missing reading must not be presented as a measured zero.
export const reading = (value, places = 1, divisor = 1) =>
    Number.isFinite(value) ? (value / divisor).toFixed(places) : '—';

export const updateCharts = (charts, data) => {
    const clock = new Intl.DateTimeFormat('en-GB', {
        timeZone: document.documentElement.dataset.timezone,
        hour: '2-digit',
        minute: '2-digit',
    });
    for (const {chartObj, dataLabel, invert} of Object.values(charts)) {
        const points = data[dataLabel].daily_trend;
        chartObj.data.labels = points.map(([timestamp]) => clock.format(timestamp * 1000));
        chartObj.data.datasets[0].data = points.map(([, value]) => invert && value !== null ? -value : value);
        chartObj.update();
    }
};
