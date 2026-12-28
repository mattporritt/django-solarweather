// Verify the actual collected modules, including any imports emitted by the bundler.
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

const root = new URL('../../static/', import.meta.url);
const {paths} = JSON.parse(await readFile(new URL('staticfiles.json', root), 'utf8'));

const {Chart, registerables} = await import(new URL(paths['js/chart.js/dist/chart.esm.js'], root));
Chart.register(...registerables);
for (const name of ['dashboard', 'solar-dashboard', 'solar-history']) {
    const dashboard = await import(new URL(paths[`js/dashboard/${name}.js`], root));
    assert.equal(typeof dashboard.init, 'function');
}
