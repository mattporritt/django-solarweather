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

import {reading, revealCards, updateCharts, updateEnergyCoverage, updateObservationStatus, updateSummaryStatus} from './measurements.js';

import {setup} from './controls.js';

/**
 * @param {Object} weatherCharts The charts to make.
 */
const solarCharts = {
    'energyBalance': {
        'id': 'energy-balance-chart',
        'chartObj': null,
        'dataLabel': 'grid_power_usage_real',
        'type': 'bar',
        'invert': true,
        'suggestedMinVal': -5000,
        'suggestedMaxVal': 5000,
    },
    'generation': {
        'id': 'solar-generation-chart',
        'chartObj': null,
        'dataLabel': 'inverter_ac_power',
        'type': 'line',
        'invert': false,
        'suggestedMinVal': 0,
        'suggestedMaxVal': 5000,
    },
};

/**
 * This class allows setting up the configuration object
 * that is used in charts.
 *
 * @class SolarChartConfig
 */
class SolarChartConfig {
    /**
     * Constructor method for the class.
     *
     * @param {String} chartType The type of chart. Bar, line, etc.
     * @param {Int} suggestedMinVal The suggested min value for the y scale.
     * @param {Int} suggestedMaxVal The suggested max value for the y scale.
     */
    constructor(chartType, suggestedMinVal, suggestedMaxVal) {
        this.config = {
            type: chartType,
            data: {
                datasets: [{
                    backgroundColor: '#c68200',
                    borderColor: '#FF8C00',
                    data: [],
                    ...(chartType === 'bar' && {barThickness: 3}),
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
                        suggestedMin: -5000,
                        suggestedMax: 5000,
                    },
                },
            },
        };

        if (typeof suggestedMinVal !== 'undefined') {
            this.config.options.scales.y.suggestedMin = suggestedMinVal;
        }

        if (typeof suggestedMaxVal !== 'undefined') {
            this.config.options.scales.y.suggestedMax = suggestedMaxVal;
        }
    }
}

/**
 * @param {Object} Chart The chart object factory.
 */
let Chart;

/**
 * Update the dashboard
 *
 * @param {Object} data The raw data to use to update dashboard.
 */
const updateDashboard = (data) => {
    const setReading = (id, value, places = 3, divisor = 1000) => {
        const element = document.getElementById(id);
        if (element) {
            element.textContent = reading(value, places, divisor);
        }
    };
    const generated = data.inverter_ac_power;
    const used = data.power_consumption;
    updateSummaryStatus(data.summary_complete);
    updateObservationStatus('observation-status', data.observation);
    updateObservationStatus('weather-observation-status', data.weather_observation);
    setReading('uv-index', data.uv_index.latest, 0, 1);
    setReading('light-intensity', data.solar_radiation.latest, 2, 1);

    setReading('current-usage-now', used.latest);
    setReading('current-usage-from-solar', generated.latest);
    setReading('current-usage-from-grid', data.grid_power_usage_real.latest);

    setReading('generated-day', generated.day);
    setReading('generated-week', generated.week, 1);
    setReading('generated-month', generated.month, 1);
    setReading('used-day', used.day);
    setReading('used-week', used.week, 1);
    setReading('used-month', used.month, 1);
    setReading('energy-balance-surplus', data.energy_balance.day);
    setReading('solar-generation-total', generated.day);

    updateEnergyCoverage(data.energy_coverage);
    updateCharts(solarCharts, data);
    revealCards();
};

/**
 * Get raw dashboard data.
 *
 * @method getData
 */
const getData = () => {
    fetch('/dataajax/?dashboard=solar')
        .then((response) => response.json())
        .then((data) => updateDashboard(data));
};

/**
 * Script entry point.
 *
 * @method init
 * @param {Object} chart The chart object.
 */
export const init = (chart) => {
    Chart = chart;

    // Setup the initial charts.
    for (const chart of Object.values(solarCharts)) {
        const canvas = document.getElementById(chart.id);
        if (canvas) {
            const config = new SolarChartConfig(chart.type, chart.suggestedMinVal, chart.suggestedMaxVal);
            chart.chartObj = new Chart(canvas, config.config);
        }
    }

    // Setup auto retrieving of data.
    setup(getData);

    // Get initial data to kick things off.
    getData();
};

