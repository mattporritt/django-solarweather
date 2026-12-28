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

import {reading, updateCharts} from './measurements.js';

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
                labels: [],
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
 */
const updateDashboard = (data) => {
    // Parent card elements.
    const indoorTempCard = document.getElementById('dashboard-indoor-temp-card');
    const indoorTempSpinner = indoorTempCard.querySelector('.loading-spinner');
    const indoorTempOverlay = indoorTempCard.querySelector('.overlay');
    const indoorTempBlur = indoorTempCard.querySelectorAll('.blur');

    const outdoorTempCard = document.getElementById('dashboard-outdoor-temp-card');
    const outdoorTempSpinner = outdoorTempCard.querySelector('.loading-spinner');
    const outdoorTempOverlay = outdoorTempCard.querySelector('.overlay');
    const outdoorTempBlur = outdoorTempCard.querySelectorAll('.blur');

    const humidityCard = document.getElementById('dashboard-humidity-card');
    const humiditySpinner = humidityCard.querySelector('.loading-spinner');
    const humidityOverlay = humidityCard.querySelector('.overlay');
    const humidityBlur = humidityCard.querySelectorAll('.blur');

    const rainCard = document.getElementById('dashboard-rain-card');
    const rainSpinner = rainCard.querySelector('.loading-spinner');
    const rainOverlay = rainCard.querySelector('.overlay');
    const rainBlur = rainCard.querySelectorAll('.blur');

    const pressureCard = document.getElementById('dashboard-pressure-card');
    const pressureSpinner = pressureCard.querySelector('.loading-spinner');
    const pressureOverlay = pressureCard.querySelector('.overlay');
    const pressureBlur = pressureCard.querySelectorAll('.blur');

    const windCard = document.getElementById('dashboard-wind-card');
    const windSpinner = windCard.querySelector('.loading-spinner');
    const windOverlay = windCard.querySelector('.overlay');
    const windBlur = windCard.querySelectorAll('.blur');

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

    const hasData = data.indoor_temp.daily_trend.length > 0;
    const extrema = (value, places) => hasData ? reading(value, places) : '—';

    indoorTempNow.textContent = reading(data.indoor_temp.latest);
    indoorTempNowFeelsLike.textContent = reading(data.indoor_feels_temp.latest);
    indoorTempDayMin.textContent = extrema(data.indoor_temp.daily_min);
    indoorTempDayMax.textContent = extrema(data.indoor_temp.daily_max);

    outdoorTempNow.textContent = reading(data.outdoor_temp.latest);
    outdoorTempNowFeelsLike.textContent = reading(data.outdoor_feels_temp.latest);
    outdoorTempDayMin.textContent = extrema(data.outdoor_temp.daily_min);
    outdoorTempDayMax.textContent = extrema(data.outdoor_temp.daily_max);

    indoorHumidityNow.textContent = reading(data.indoor_humidity.latest, 0);
    indoorHumidityDayMin.textContent = extrema(data.indoor_humidity.daily_min, 0);
    indoorHumidityDayMax.textContent = extrema(data.indoor_humidity.daily_max, 0);
    outdoorHumidityNow.textContent = reading(data.outdoor_humidity.latest, 0);
    outdoorHumidityDayMin.textContent = extrema(data.outdoor_humidity.daily_min, 0);
    outdoorHumidityDayMax.textContent = extrema(data.outdoor_humidity.daily_max, 0);

    rainDay.textContent = reading(data.daily_rain.latest);
    rainRate.textContent = reading(data.rain.latest);
    rainWeek.textContent = reading(data.weekly_rain.latest);
    rainMonth.textContent = reading(data.monthly_rain.latest);

    pressureNow.textContent = reading(data.pressure.latest, 2);
    pressureDayMin.textContent = extrema(data.pressure.daily_min, 2);
    pressureDayMax.textContent = extrema(data.pressure.daily_max, 2);

    windNow.textContent = reading(data.wind_speed.latest);
    const degrees = data.wind_direction.latest;
    windDir.textContent = Number.isFinite(degrees) ? windDegrees[Math.round(degrees / 45) % 8] : '—';
    windDayMin.textContent = extrema(data.wind_speed.daily_min);
    windDayMax.textContent = extrema(data.wind_speed.daily_max);
    windGust.textContent = reading(data.wind_gust.latest);

    updateCharts(weatherCharts, data);

    // Remove the blur effect etc.
    indoorTempSpinner.style.display = 'none';
    indoorTempOverlay.style.display = 'none';
    indoorTempBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    outdoorTempSpinner.style.display = 'none';
    outdoorTempOverlay.style.display = 'none';
    outdoorTempBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    humiditySpinner.style.display = 'none';
    humidityOverlay.style.display = 'none';
    humidityBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    rainSpinner.style.display = 'none';
    rainOverlay.style.display = 'none';
    rainBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    pressureSpinner.style.display = 'none';
    pressureOverlay.style.display = 'none';
    pressureBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    windSpinner.style.display = 'none';
    windOverlay.style.display = 'none';
    windBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });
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
        setupHistory('weather', updateDashboard);
        return;
    }

    // Setup auto retrieving of data.
    setup(getData);

    // Get initial data to kick things off.
    getData();
};

