import {updateSummaryStatus} from './measurements.js';

// Date input values are calendar dates in the station's timezone.
export const setupHistory = (dashboard, render) => {
    const picker = document.getElementById('history-date');
    const cards = document.getElementById('history-cards');
    const status = document.getElementById('history-status');
    let pending;

    const refresh = async () => {
        pending?.abort();
        cards.hidden = true;
        updateSummaryStatus();
        if (!picker.value || !picker.validity.valid) {
            status.textContent = 'Select a date in the available range.';
            return;
        }
        pending = new AbortController();
        const {signal} = pending;
        const params = new URLSearchParams({dashboard, history: '1', date: picker.value});
        status.textContent = 'Loading…';
        try {
            const response = await fetch('/dataajax/?' + params, {signal});
            if (!response.ok) {
                throw new Error('History request failed');
            }
            const data = await response.json();
            if (signal.aborted) {
                return;
            }
            updateSummaryStatus(data.summary_complete);
            const trend = dashboard === 'weather' ? data.indoor_temp : data.inverter_ac_power;
            if (!trend?.daily_trend.length) {
                status.textContent = 'No readings for this date.';
                return;
            }
            cards.hidden = false;
            render(data);
            status.textContent = '';
        } catch (error) {
            if (!signal.aborted) {
                cards.hidden = true;
                status.textContent = 'Unable to load history. Try again.';
            }
        }
    };

    picker.addEventListener('change', refresh);
    refresh();
};
