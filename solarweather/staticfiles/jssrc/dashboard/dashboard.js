// ==============================================================================
//
// This file is part of SolarWeather.
//
// SolarWeather is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// SolarWeather is distributed  WITHOUT ANY WARRANTY:
// without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
// See the GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this software.  If not, see <http://www.gnu.org/licenses/>.
// ==============================================================================

// ==============================================================================
//
// @author Matthew Porritt
// @copyright  2021 onwards Matthew Porritt (mattp@catalyst-au.net)
// @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
// ==============================================================================

'use strict';

import {reading, revealCards, updateCharts, updateObservationStatus, updateSummaryStatus} from './measurements.js';

import {setup} from './controls.js';
import {setupHistory} from './history.js';

/**
 * @param {Object} weatherCharts The charts to make.
 */
const weatherCharts = {
    'indoorTemp': {'id': 'indoor-temp-chart', 'chartObj': null, 'dataLabel': 'indoor_temp', 'type': 'line', 'invert': false},
    'outdoorTemp': {'id': 'outdoor-temp-chart', 'chartObj': null, 'dataLabel': 'outdoor_temp', 'type': 'line', 'invert': false},
};

/**
 * This class allows setting up the configuration object
 * that is used in charts.
 *
 * @class WeatherChartConfig
 */
class WeatherChartConfig {
    /**
     * Constructor method for the class.
     *
     * @param {String} chartType The type of chart. Bar, line, etc.
     */
    constructor(chartType) {
        this.config = {
            type: chartType,
            data: {
                datasets: [{
                    backgroundColor: '#c68200',
                    borderColor: '#FF8C00',
                    data: [],
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: {
                        display: false,
                    },
                },
                scales: {
                    x: {
                        type: 'linear',
                        grid: {
                            color: 'rgb(255, 255, 255, 0.5)',
                        },
                        ticks: {
                            color: 'rgb(255, 255, 255)',
                        },
                    },
                    y: {
                        grid: {
                            color: 'rgb(255, 255, 255, 0.5)',
                        },
                        ticks: {
                            color: 'rgb(255, 255, 255)',
                        },
                    },
                },
            },
        };
    }
}

/**
 * @param {Object} Chart The chart object factory.
 */
let Chart;

const windDegrees = [
    'N',
    'NE',
    'E',
    'SE',
    'S',
    'SW',
    'W',
    'NW',
];

/**
 * Update the dashboard
 *
 * @param {Object} data The raw data to use to update dashboard.
 * @param {Boolean} history Whether the data is for a selected date.
 */
const updateDashboard = (data, history = false) => {
    updateSummaryStatus(data.summary_complete);
    updateObservationStatus('observation-status', data.observation);

    // Individual elements that we will set.
    const indoorTempNow = document.getElementById('indoor-temp-now');
    const indoorTempNowFeelsLike = document.getElementById('indoor-temp-now-feels-like');
    const indoorTempDayMin = document.getElementById('indoor-temp-day-min');
    const indoorTempDayMax = document.getElementById('indoor-temp-day-max');

    const outdoorTempNow = document.getElementById('outdoor-temp-now');
    const outdoorTempNowFeelsLike = document.getElementById('outdoor-temp-now-feels-like');
    const outdoorTempDayMin = document.getElementById('outdoor-temp-day-min');
    const outdoorTempDayMax = document.getElementById('outdoor-temp-day-max');

    const indoorHumidityNow = document.getElementById('indoor-humidity-now');
    const indoorHumidityDayMin = document.getElementById('indoor-humidity-day-min');
    const indoorHumidityDayMax = document.getElementById('indoor-humidity-day-max');
    const outdoorHumidityNow = document.getElementById('outdoor-humidity-now');
    const outdoorHumidityDayMin = document.getElementById('outdoor-humidity-day-min');
    const outdoorHumidityDayMax = document.getElementById('outdoor-humidity-day-max');

    const rainDay = document.getElementById('rain-day');
    const rainLabel = document.getElementById('rain-reading-label');
    const rainRate = document.getElementById('rain-rate');
    const rainWeek = document.getElementById('rain-week');
    const rainMonth = document.getElementById('rain-month');

    const pressureNow = document.getElementById('pressure-now');
    const pressureDayMin = document.getElementById('pressure-day-min');
    const pressureDayMax = document.getElementById('pressure-day-max');

    const windNow = document.getElementById('wind-now');
    const windDir = document.getElementById('wind-dir');
    const windDayMin = document.getElementById('wind-day-min');
    const windDayMax = document.getElementById('wind-day-max');
    const windGust = document.getElementById('wind-gust');

    indoorTempNow.textContent = reading(data.indoor_temp.latest);
    indoorTempNowFeelsLike.textContent = reading(data.indoor_feels_temp.latest);
    indoorTempDayMin.textContent = reading(data.indoor_temp.daily_min);
    indoorTempDayMax.textContent = reading(data.indoor_temp.daily_max);

    outdoorTempNow.textContent = reading(data.outdoor_temp.latest);
    outdoorTempNowFeelsLike.textContent = reading(data.outdoor_feels_temp.latest);
    outdoorTempDayMin.textContent = reading(data.outdoor_temp.daily_min);
    outdoorTempDayMax.textContent = reading(data.outdoor_temp.daily_max);

    indoorHumidityNow.textContent = reading(data.indoor_humidity.latest, 0);
    indoorHumidityDayMin.textContent = reading(data.indoor_humidity.daily_min, 0);
    indoorHumidityDayMax.textContent = reading(data.indoor_humidity.daily_max, 0);
    outdoorHumidityNow.textContent = reading(data.outdoor_humidity.latest, 0);
    outdoorHumidityDayMin.textContent = reading(data.outdoor_humidity.daily_min, 0);
    outdoorHumidityDayMax.textContent = reading(data.outdoor_humidity.daily_max, 0);

    rainDay.textContent = reading(data.daily_rain.latest);
    let rainMetric = rainRate.dataset.metric;
    if (history) {
        if (Number.isFinite(data.rain_rate.latest)) {
            rainMetric = 'rain_rate';
        } else if (Number.isFinite(data.rain.latest)) {
            rainMetric = 'rain';
        }
    }
    rainLabel.textContent = rainMetric === 'rain_rate' ? 'RATE MM/H' : 'LEGACY AMOUNT MM';
    rainRate.textContent = reading(data[rainMetric].latest);
    rainWeek.textContent = reading(data.weekly_rain.latest);
    rainMonth.textContent = reading(data.monthly_rain.latest);

    pressureNow.textContent = reading(data.pressure.latest, 2);
    pressureDayMin.textContent = reading(data.pressure.daily_min, 2);
    pressureDayMax.textContent = reading(data.pressure.daily_max, 2);

    windNow.textContent = reading(data.wind_speed.latest);
    const degrees = data.wind_direction.latest;
    windDir.textContent = Number.isFinite(degrees) ? windDegrees[Math.round(degrees / 45) % 8] : '—';
    windDayMin.textContent = reading(data.wind_speed.daily_min);
    windDayMax.textContent = reading(data.wind_speed.daily_max);
    windGust.textContent = reading(data.wind_gust.latest);

    updateCharts(weatherCharts, data);

    revealCards();
};

/**
 * Get raw dashboard data.
 *
 * @method getData
 */
const getData = () => {
    fetch('/dataajax/?dashboard=weather')
        .then((response) => response.json())
        .then((data) => updateDashboard(data));
};

/**
 * Script entry point.
 *
 * @method init
 * @param {Object} chart The chart object.
 *
 */
export const init = (chart) => {
    if (document.getElementById('history-date')?.disabled) {
        return;
    }
    Chart = chart;

    // Setup the initial charts.
    for (const chartName in weatherCharts) {
        if ({}.hasOwnProperty.call(weatherCharts, chartName)) {
            const chartConfigObj = new WeatherChartConfig(weatherCharts[chartName].type);
            weatherCharts[chartName].chartObj = new Chart(
                document.getElementById(weatherCharts[chartName].id),
                chartConfigObj.config
            );
        }
    }

    if (document.getElementById('history-date')) {
        setupHistory('weather', (data) => updateDashboard(data, true));
        return;
    }

    // Setup auto retrieving of data.
    setup(getData);

    // Get initial data to kick things off.
    getData();
};

