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
    // Parent card elements.
    const currentUsageCard = document.getElementById('dashboard-current-usage-card');
    const currentUsageSpinner = currentUsageCard.querySelector('.loading-spinner');
    const currentUsageOverlay = currentUsageCard.querySelector('.overlay');
    const currentUsageBlur = currentUsageCard.querySelectorAll('.blur');

    const dailyPowerCard = document.getElementById('dashboard-daily-power-card');
    const dailyPowerSpinner = dailyPowerCard.querySelector('.loading-spinner');
    const dailyPowerOverlay = dailyPowerCard.querySelector('.overlay');
    const dailyPowerBlur = dailyPowerCard.querySelectorAll('.blur');

    const lightCard = document.getElementById('dashboard-light-card');
    const lightSpinner = lightCard.querySelector('.loading-spinner');
    const lightOverlay = lightCard.querySelector('.overlay');
    const lightBlur = lightCard.querySelectorAll('.blur');

    const energyBalanceCard = document.getElementById('dashboard-energy-balance-card');
    const energyBalanceSpinner = energyBalanceCard.querySelector('.loading-spinner');
    const energyBalanceOverlay = energyBalanceCard.querySelector('.overlay');
    const energyBalanceBlur = energyBalanceCard.querySelectorAll('.blur');

    const solarGenerationCard = document.getElementById('dashboard-solar-generation-card');
    const solarGenerationSpinner = solarGenerationCard.querySelector('.loading-spinner');
    const solarGenerationOverlay = solarGenerationCard.querySelector('.overlay');
    const solarGenerationBlur = solarGenerationCard.querySelectorAll('.blur');

    // Individual elements that we will set.
    const currentUsageNow = document.getElementById('current-usage-now');
    const currentUsageFromSolar = document.getElementById('current-usage-from-solar');
    const currentUsageFromGrid = document.getElementById('current-usage-from-grid');

    const generatedDay = document.getElementById('generated-day');
    const generatedWeek = document.getElementById('generated-week');
    const generatedMonth = document.getElementById('generated-month');
    const usedDay = document.getElementById('used-day');
    const usedWeek = document.getElementById('used-week');
    const usedMonth = document.getElementById('used-month');

    const currentUvIndex = document.getElementById('uv-index');
    const currentLightIntensity = document.getElementById('light-intensity');

    const energyBalanceSurplus = document.getElementById('energy-balance-surplus');

    const solarGenerationTotal = document.getElementById('solar-generation-total');

    const generated = data.inverter_ac_power;
    const used = data.power_consumption;
    const hasData = generated.daily_trend.length > 0;

    currentUsageNow.textContent = reading(used.latest, 3, 1000);
    currentUsageFromSolar.textContent = reading(generated.latest, 3, 1000);
    currentUsageFromGrid.textContent = reading(data.grid_power_usage_real.latest, 3, 1000);

    generatedDay.textContent = hasData ? reading(generated.day, 3, 1000) : '—';
    generatedWeek.textContent = reading(generated.week, 1, 1000);
    generatedMonth.textContent = reading(generated.month, 1, 1000);
    usedDay.textContent = hasData ? reading(used.day, 3, 1000) : '—';
    usedWeek.textContent = reading(used.week, 1, 1000);
    usedMonth.textContent = reading(used.month, 1, 1000);

    currentUvIndex.textContent = reading(data.uv_index.latest, 0);
    currentLightIntensity.textContent = reading(data.solar_radiation.latest, 2);
    const surplus = Number.isFinite(generated.day) && Number.isFinite(used.day)
        ? generated.day - used.day : null;
    energyBalanceSurplus.textContent = reading(surplus, 3, 1000);
    solarGenerationTotal.textContent = generatedDay.textContent;

    updateCharts(solarCharts, data);

    // Remove the blur effect etc.
    currentUsageSpinner.style.display = 'none';
    currentUsageOverlay.style.display = 'none';
    currentUsageBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    dailyPowerSpinner.style.display = 'none';
    dailyPowerOverlay.style.display = 'none';
    dailyPowerBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    lightSpinner.style.display = 'none';
    lightOverlay.style.display = 'none';
    lightBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    energyBalanceSpinner.style.display = 'none';
    energyBalanceOverlay.style.display = 'none';
    energyBalanceBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    solarGenerationSpinner.style.display = 'none';
    solarGenerationOverlay.style.display = 'none';
    solarGenerationBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });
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
    for (const chartName in solarCharts) {
        if ({}.hasOwnProperty.call(solarCharts, chartName)) {
            const chartConfigObj = new SolarChartConfig(
                solarCharts[chartName].type, solarCharts[chartName].suggestedMinVal, solarCharts[chartName].suggestedMaxVal);
            solarCharts[chartName].chartObj = new Chart(
                document.getElementById(solarCharts[chartName].id),
                chartConfigObj.config
            );
        }
    }

    // Setup auto retrieving of data.
    setup(getData);

    // Get initial data to kick things off.
    getData();
};

