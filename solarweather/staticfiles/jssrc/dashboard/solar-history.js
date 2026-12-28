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
// @copyright  2022 onwards Matthew Porritt (mattp@catalyst-au.net)
// @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
// ==============================================================================

'use strict';

import {updateCharts} from './measurements.js';

import {setupHistory} from './history.js';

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
    const peakUsageCard = document.getElementById('dashboard-peak-usage-card');
    const peakUsageSpinner = peakUsageCard.querySelector('.loading-spinner');
    const peakUsageOverlay = peakUsageCard.querySelector('.overlay');
    const peakUsageBlur = peakUsageCard.querySelectorAll('.blur');

    const dailyPowerCard = document.getElementById('dashboard-daily-power-card');
    const dailyPowerSpinner = dailyPowerCard.querySelector('.loading-spinner');
    const dailyPowerOverlay = dailyPowerCard.querySelector('.overlay');
    const dailyPowerBlur = dailyPowerCard.querySelectorAll('.blur');

    const energyBalanceCard = document.getElementById('dashboard-energy-balance-card');
    const energyBalanceSpinner = energyBalanceCard.querySelector('.loading-spinner');
    const energyBalanceOverlay = energyBalanceCard.querySelector('.overlay');
    const energyBalanceBlur = energyBalanceCard.querySelectorAll('.blur');

    const solarGenerationCard = document.getElementById('dashboard-solar-generation-card');
    const solarGenerationSpinner = solarGenerationCard.querySelector('.loading-spinner');
    const solarGenerationOverlay = solarGenerationCard.querySelector('.overlay');
    const solarGenerationBlur = solarGenerationCard.querySelectorAll('.blur');

    // Individual elements that we will set.
    const peakUsageNow = document.getElementById('peak-usage-now');
    const peakUsageFromSolar = document.getElementById('peak-usage-from-solar');
    const peakUsageFromGrid = document.getElementById('peak-usage-from-grid');

    const generatedDay = document.getElementById('generated-day');
    const generatedWeek = document.getElementById('generated-week');
    const generatedMonth = document.getElementById('generated-month');
    const usedDay = document.getElementById('used-day');
    const usedWeek = document.getElementById('used-week');
    const usedMonth = document.getElementById('used-month');

    const energyBalanceSurplus = document.getElementById('energy-balance-surplus');

    const solarGenerationTotal = document.getElementById('solar-generation-total');

    // Handle some potential null conditions.
    const peakUsageNowVal = data.power_consumption.daily_max ? data.power_consumption.daily_max : 0;
    const peakUsageFromSolarVal = data.inverter_ac_power.daily_max? data.inverter_ac_power.daily_max : 0;
    const peakUsageFromGridVal = data.grid_power_usage_real.daily_max? data.grid_power_usage_real.daily_max : 0;

    const generatedDayVal = data.inverter_ac_power.day ? data.inverter_ac_power.day : 0;
    const generatedWeekVal = data.inverter_ac_power.week ? data.inverter_ac_power.week : 0;
    const generatedMonthVal = data.inverter_ac_power.month ? data.inverter_ac_power.month : 0;
    const usedDayVal = data.power_consumption.day ? data.power_consumption.day : 0;
    const usedWeekVal = data.power_consumption.week ? data.power_consumption.week : 0;
    const usedMonthVal = data.power_consumption.month ? data.power_consumption.month : 0;

    // Calculations.
    const peakUsageNowValFloat = Number.parseFloat(peakUsageNowVal) / 1000;
    const peakUsageFromSolarValFloat = Number.parseFloat(peakUsageFromSolarVal) / 1000;
    const peakUsageFromGridValFloat = Number.parseFloat(peakUsageFromGridVal) / 1000;

    const generatedDayValFloat = Number.parseFloat(generatedDayVal) / 1000;
    const generatedWeekValFloat = Number.parseFloat(generatedWeekVal) / 1000;
    const generatedMonthValFloat = Number.parseFloat(generatedMonthVal) / 1000;
    const usedDayValFloat = Number.parseFloat(usedDayVal) / 1000;
    const usedWeekValFloat = Number.parseFloat(usedWeekVal) / 1000;
    const usedMonthValFloat = Number.parseFloat(usedMonthVal) / 1000;

    const energyBalanceSurplusVal = generatedDayValFloat - usedDayValFloat;

    // Set the values.
    peakUsageNow.innerHTML = peakUsageNowValFloat.toFixed(3);
    peakUsageFromSolar.innerHTML = peakUsageFromSolarValFloat.toFixed(3);
    peakUsageFromGrid.innerHTML = peakUsageFromGridValFloat.toFixed(3);

    generatedDay.innerHTML = generatedDayValFloat.toFixed(3);
    generatedWeek.innerHTML = generatedWeekValFloat.toFixed(1);
    generatedMonth.innerHTML = generatedMonthValFloat.toFixed(1);
    usedDay.innerHTML = usedDayValFloat.toFixed(3);
    usedWeek.innerHTML = usedWeekValFloat.toFixed(1);
    usedMonth.innerHTML = usedMonthValFloat.toFixed(1);

    energyBalanceSurplus.innerHTML = energyBalanceSurplusVal.toFixed(3);

    solarGenerationTotal.innerHTML = generatedDayValFloat.toFixed(3);

    updateCharts(solarCharts, data);

    // Remove the blur effect etc.
    peakUsageSpinner.style.display = 'none';
    peakUsageOverlay.style.display = 'none';
    peakUsageBlur.forEach((BlurredItem) =>{
        BlurredItem.classList.remove('blur');
    });

    dailyPowerSpinner.style.display = 'none';
    dailyPowerOverlay.style.display = 'none';
    dailyPowerBlur.forEach((BlurredItem) =>{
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
 * Script entry point.
 *
 * @method init
 * @param {Object} chart The chart object.
 */
export const init = (chart) => {
    if (document.getElementById('history-date').disabled) {
        return;
    }
    Chart = chart;

    // Set up the initial charts.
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

    setupHistory('solar', updateDashboard);
};
