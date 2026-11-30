const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');

const web = join(__dirname, '../flightcostapp/web');
const model = import('data:text/javascript;base64,' + readFileSync(join(web, 'arena-model.js')).toString('base64'));
const { organizations } = JSON.parse(readFileSync(join(web, 'arena-data.json')));
const find = (...ids) => ids.map(id => organizations.find(org => org.id === id));

test('latest common financial year, exact dates and participant benchmark', async () => {
  const { annualComparison } = await model;
  const comparison = annualComparison(find('ryanair', 'wizz-air', 'delta-air-lines'), 'operating_margin', 'ryanair');
  assert.equal(comparison.year, 2026);
  assert.equal(comparison.baseline.count, 2);
  assert.equal(comparison.exactPeriod, null);
  assert.equal(comparison.items[0].delta, 0);
  assert.ok(comparison.items[1].delta < 0);
  assert.equal(comparison.items[2].delta, null);
  assert.equal(comparison.items[2].row, undefined);
});

test('distinct reporting currencies get separate plots and no shared benchmark', async () => {
  const { annualComparison, trendGroups } = await model;
  const peers = find('ryanair', 'singapore-airlines');
  assert.equal(annualComparison(peers, 'revenue', 'median').baseline, null);
  const trend = trendGroups(peers, 'revenue', 2026);
  assert.deepEqual(trend.years, [2024, 2025, 2026]);
  assert.deepEqual(trend.groups.map(group => group.currency).sort(), ['EUR', 'SGD']);
});

test('manufacturer annual facts exclude interim figures, family rows and plans', async () => {
  const { annualComparison, companyReports } = await model;
  const peers = find('airbus', 'boeing', 'embraer');
  const comparison = annualComparison(peers, 'deliveries', 'median');
  assert.equal(comparison.year, 2025);
  assert.deepEqual(comparison.items.map(({ row }) => row.value), [793, 600, 78]);
  assert.equal(comparison.baseline.value, 600);
  const backlog = annualComparison(peers, 'backlog', 'median');
  assert.deepEqual(backlog.items.map(({ row }) => row.value), [8754, 6130, 459]);
  assert.equal(backlog.baseline, null);
  const reports = companyReports(peers[0]);
  assert.ok(reports.interim.some(report => report.end === '2026-10-31'));
  assert.ok(peers[0].plans.some(plan => plan.metric === 'production_rate'));
});

test('MRO has common latest revenue and flags the restated segment boundary', async () => {
  const { annualComparison, trendGroups } = await model;
  const peers = find('lufthansa-technik', 'afi-klm-em');
  const revenue = annualComparison(peers, 'revenue', 'median');
  assert.ok(revenue.baseline);
  assert.equal(revenue.year, 2025);
  assert.equal(annualComparison(peers, 'operating_margin', 'median').baseline, null);
  const points = trendGroups(peers, 'revenue', 2025).groups[0].series[0].points;
  const scope = year => points.find(point => point.year === year).row.series;
  assert.equal(scope(2024), scope(2025));
  assert.notEqual(scope(2023), scope(2024));
});

test('without a shared annual year, show each available disclosure without a delta', async () => {
  const { annualComparison } = await model;
  const item = (end, value) => ({ metric: 'passengers', period: 'year', start: end.slice(0, 4) + '-01-01',
    end, value, unit: 'passengers', bench: 'passenger-bookings' });
  const peers = [
    { id: 'a', observations: [item('2026-12-31', 10)] },
    { id: 'b', observations: [item('2025-12-31', 0)] },
  ];
  const compare = annualComparison(peers, 'passengers', 'median');
  assert.equal(compare.latestAvailable, true);
  assert.equal(compare.baseline, null);
  assert.deepEqual(compare.items.map(({ row, delta }) => [row.value, delta]), [[10, null], [0, null]]);
});
