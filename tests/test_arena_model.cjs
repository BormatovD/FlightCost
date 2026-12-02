const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');

const web = join(__dirname, '../flightcostapp/web');
const model = import('data:text/javascript;base64,' + readFileSync(join(web, 'arena-model.js')).toString('base64'));
const { organizations, exchangeRates } = JSON.parse(readFileSync(join(web, 'arena-data.json')));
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
  assert.equal(comparison.items[2].row.end, '2025-12-31');
  assert.equal(comparison.items[2].outsideWindow, true);
});

test('distinct reporting currencies share an indexed plot and have no shared benchmark', async () => {
  const { annualComparison, historyTrend } = await model;
  const peers = find('ryanair', 'singapore-airlines');
  assert.equal(annualComparison(peers, 'revenue', 'median').baseline, null);
  const trend = historyTrend(peers, 'revenue', 'year');
  assert.deepEqual(trend.years, [2021, 2022, 2023, 2024, 2025, 2026]);
  assert.equal(trend.mode, 'index');
  assert.deepEqual([...new Set(trend.series.map(trace => trace.points[0].row.currency))].sort(), ['EUR', 'SGD']);
  assert.equal(trend.commonBase, undefined);
  assert.ok(trend.series.every(trace => trace.points.find(point => point.year === trace.base.year).value === 100));
});

test('annual profit in EUR uses the exact period mean and keeps the original disclosure', async () => {
  const { annualComparison, euroConverter, historyTrend } = await model;
  const convert = euroConverter(exchangeRates);
  const peers = find('ryanair', 'wizz-air', 'aeroflot-group');
  const comparison = annualComparison(peers, 'net_profit', 'median', convert);
  const [ryanair, wizz, aeroflot] = comparison.items;
  assert.equal(ryanair.row.start, '2025-04-01');
  assert.equal(wizz.row.end, '2026-03-31');
  assert.equal(aeroflot.row.value, 105505000000);
  assert.equal(aeroflot.row.currency, 'RUB');
  assert.equal(aeroflot.display.value, 105505000000 / 94.31);
  assert.equal(aeroflot.display.currency, 'EUR');
  assert.match(aeroflot.display.fx.source.locator, /average for 2025/);
  assert.equal(aeroflot.delta, null);
  assert.equal(comparison.baseline, null);
  const trend = historyTrend(peers, 'net_profit', 'year', convert);
  assert.equal(trend.mode, 'absolute');
  assert.equal(trend.currency, 'EUR');
  const points = trend.series[2].points;
  assert.deepEqual(points.map(point => point.year), [2023, 2024, 2025]);
  assert.equal(points[1].row.value, 55020000000 / 100.22);
  assert.equal(points[0].row.value, -14021000000 / 92.24);
  for (const unsupported of [{ ...aeroflot.row, start: '2024-04-01' }, { ...aeroflot.row, period: 'snapshot' }]) {
    assert.equal(convert(unsupported), unsupported);
  }
});

test('EUR enables a benchmark only for matching dates and definitions', async () => {
  const { annualComparison, euroConverter } = await model;
  const period = { metric: 'revenue', unit: 'currency', period: 'year', start: '2025-01-01', end: '2025-12-31', bench: 'airline-group' };
  const euro = { id: 'eur', observations: [{ ...period, value: 10, currency: 'EUR' }] };
  const ruble = { id: 'rub', observations: [{ ...period, value: 20 * 94.31, currency: 'RUB' }] };
  const convert = euroConverter(exchangeRates);
  assert.equal(annualComparison([euro, ruble], 'revenue', 'median').baseline, null);
  const comparison = annualComparison([euro, ruble], 'revenue', 'median', convert);
  assert.equal(comparison.baseline.value, 15);
  assert.deepEqual(comparison.items.map(item => item.delta), [-5, 5]);
  ruble.observations[0].bench = 'standalone';
  assert.equal(annualComparison([euro, ruble], 'revenue', 'median', convert).baseline, null);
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
  const { annualComparison, historyTrend } = await model;
  const peers = find('lufthansa-technik', 'afi-klm-em');
  const revenue = annualComparison(peers, 'revenue', 'median');
  assert.ok(revenue.baseline);
  assert.equal(revenue.year, 2025);
  assert.equal(annualComparison(peers, 'operating_margin', 'median').baseline, null);
  const margin = historyTrend(peers, 'operating_margin', 'year');
  assert.equal(margin.mode, 'absolute');
  assert.equal(margin.unit, 'percent');
  assert.equal(margin.series.length, 2);
  assert.equal(margin.mixedDefinitions, true);
  const points = historyTrend(peers, 'revenue', 'year').series[0].points;
  const scope = year => points.find(point => point.year === year).row.series;
  assert.equal(scope(2024), scope(2025));
  assert.notEqual(scope(2023), scope(2024));
  assert.equal(margin.series[0].points[1].continuity, margin.series[0].points[2].continuity);
  assert.notEqual(margin.series[0].points[0].continuity, margin.series[0].points[1].continuity);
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

test('quarterly view excludes cumulative values and keeps annual-only reporters separate', async () => {
  const { quarterComparison, quarterIndex, historyTrend } = await model;
  const quarter = { metric: 'revenue', period: 'quarter', start: '2022-07-01', end: '2022-09-30',
    unit: 'currency', currency: 'EUR', value: 10, bench: 'airline-group' };
  const cumulative = { ...quarter, start: '2022-01-01', value: 40 };
  const annual = { ...quarter, start: '2022-01-01', end: '2022-12-31', period: 'year', value: 50 };
  const peers = [
    { id: 'one', observations: [{ ...cumulative, period: 'ytd' }, cumulative, quarter] },
    { id: 'two', observations: [{ ...quarter, value: 20 }] },
    { id: 'three', observations: [annual] },
  ];
  const comparison = quarterComparison(peers, 'revenue', 'median');
  assert.equal(comparison.quarter, quarterIndex(quarter.end));
  assert.equal(comparison.baseline.value, 15);
  assert.equal(comparison.items[2].annualFallback, true);
  assert.equal(comparison.items[2].delta, null);
  const trend = historyTrend(peers, 'revenue', 'quarter');
  assert.deepEqual(trend.years, [quarterIndex(quarter.end)]);
  assert.deepEqual(trend.series.map(series => series.points.map(point => point.row.value)), [[10], [20]]);
  assert.equal(quarterComparison([peers[2]], 'revenue', 'median').quarter, null);
});

test('already sourced quarter history is visible in 2022 with gaps left on the timeline', async () => {
  const { quarterRows, quarterIndex, historyTrend } = await model;
  const peers = find('delta-air-lines');
  const points = quarterRows(peers[0], 'revenue');
  assert.ok(points.some(row => row.start === '2022-01-01' && row.end === '2022-03-31'));
  const trend = historyTrend(peers, 'revenue', 'quarter');
  assert.equal(trend.years[0], quarterIndex('2022-03-31'));
  assert.ok(trend.years.includes(quarterIndex('2022-12-31')));
  assert.ok(!trend.series[0].points.some(point => point.year === quarterIndex('2022-12-31')));
  const [wizz] = find('wizz-air');
  assert.deepEqual(quarterRows(wizz, 'revenue').filter(row => row.end.startsWith('2021'))
    .map(row => row.value), [408400000, 681300000, 199000000]);
});

test('latest consolidated Ryanair and Wizz Air quarter supports a revenue benchmark', async () => {
  const { quarterComparison, quarterIndex } = await model;
  const comparison = quarterComparison(find('ryanair', 'wizz-air'), 'revenue', 'median');
  assert.equal(comparison.quarter, quarterIndex('2026-09-30'));
  assert.deepEqual(comparison.exactPeriod, { start: '2026-07-01', end: '2026-09-30' });
  assert.equal(comparison.baseline.count, 2);
  assert.equal(comparison.baseline.value, (5697900000 + 2294400000) / 2);
  assert.equal(quarterComparison(find('ryanair', 'wizz-air'), 'net_profit', 'median').baseline, null);
});

test('existing FlightCost carrier data preserve group and standalone operator scopes', async () => {
  const { annualComparison, annualRows } = await model;
  const [group, operator, rossiya, pobeda, s7, airbaltic, norwegian, norse] = find(
    'aeroflot-group', 'aeroflot', 'rossiya-airlines', 'pobeda', 's7-airlines',
    'airbaltic', 'norwegian', 'norse-atlantic',
  );
  assert.ok(group.aliases.includes('SU') && group.aliases.includes('SUG'));
  assert.ok(s7.aliases.includes('S7') && airbaltic.aliases.includes('BTX'));
  assert.ok(norwegian.aliases.includes('NO'));
  assert.ok(!norse.aliases?.includes('NO'));
  assert.equal(annualRows(group, 'revenue').length, 3);
  assert.equal(annualRows(group, 'revenue')[0].value, 902261000000);
  assert.equal(annualRows(operator, 'revenue').length, 0);
  assert.notEqual(annualRows(group, 'ebitda')[0].series, annualRows(group, 'ebitda')[1].series);
  const comparison = annualComparison([operator, rossiya, pobeda], 'passengers', 'median');
  assert.equal(comparison.year, 2025);
  assert.equal(comparison.items[0].row.value, 29547310);
  assert.equal(comparison.baseline.count, 3);
});

test('commercial manufacturer segment finance keeps currency and EBITDA scope visible', async () => {
  const { annualComparison, annualRows, euroConverter, historyTrend } = await model;
  const peers = find('airbus', 'boeing', 'embraer');
  assert.deepEqual(peers.map(org => annualRows(org, 'revenue').length), [3, 3, 3]);
  const margin = annualComparison(peers, 'operating_margin', 'median');
  assert.equal(margin.year, 2025);
  assert.deepEqual(margin.items.map(({ row }) => Math.round(row.value * 100)), [866, -1706, 265]);
  assert.equal(margin.baseline, null);
  const ebitda = annualComparison(peers, 'ebitda', 'median');
  assert.deepEqual(ebitda.items.map(({ row }) => row?.value), [6998000000, -6263000000, undefined]);
  assert.equal(ebitda.baseline, null);
  const trend = historyTrend(peers, 'revenue', 'year', euroConverter(exchangeRates));
  assert.equal(trend.mode, 'absolute');
  assert.equal(trend.currency, 'EUR');
  assert.deepEqual(trend.series.map(trace => trace.points.length), [3, 3, 3]);
  assert.equal(trend.series[1].points[0].row.value, 33901000000 / 1.081268627451);
  assert.equal(trend.series[2].points[1].row.value, 2208600000 / 1.08238046875);
  assert.deepEqual(trend.series[1].points.map(point => point.row.reported.currency), ['USD', 'USD', 'USD']);
  assert.ok(peers[2].missing[0].metrics.includes('ebitda'));
});

test('a chart in one reporting currency avoids artificial changes from incomplete conversion', async () => {
  const { annualRows, euroConverter, historyTrend } = await model;
  const peers = find('boeing', 'embraer');
  const rates = exchangeRates.filter(rate => rate.start >= '2025-01-01');
  const trend = historyTrend(peers, 'revenue', 'year', euroConverter(rates));
  assert.equal(trend.mode, 'reported');
  assert.equal(trend.currency, 'USD');
  assert.deepEqual(trend.series[0].points.map(point => point.row), annualRows(peers[0], 'revenue').slice().reverse());
});

test('an index retains direction for loss recovery and flags series without a nonzero base', async () => {
  const { historyTrend } = await model;
  const row = (year, currency, value) => ({ metric: 'net_profit', period: 'year', unit: 'currency', currency, value,
    start: `${year}-01-01`, end: `${year}-12-31` });
  const trend = historyTrend([
    { id: 'eur', observations: [row(2023, 'EUR', -10), row(2024, 'EUR', 5)] },
    { id: 'usd', observations: [row(2023, 'USD', 10), row(2024, 'USD', 20)] },
    { id: 'rub', observations: [row(2023, 'RUB', 0), row(2024, 'RUB', 0)] },
  ], 'net_profit', 'year');
  assert.equal(trend.mode, 'index');
  assert.equal(trend.commonBase, 2023);
  assert.equal(trend.missingBases, true);
  assert.deepEqual(trend.series.map(trace => trace.points.map(point => point.value)), [[100, 250], [100, 200]]);
});

test('accepted drafts and new manufacturers keep period, scope and program facts', async () => {
  const { annualRows } = await model;
  const [atr, avolon, sia, comac, uac] = find('atr', 'avolon', 'sia-engineering', 'comac', 'uac');
  assert.deepEqual(annualRows(atr, 'deliveries').map(row => row.value), [32, 35, 36]);
  assert.deepEqual(annualRows(atr, 'backlog').map(row => row.value), [134, 95, 111]);
  assert.equal(atr.plans[0].unit, 'percent');
  assert.equal(annualRows(avolon, 'owned_aircraft')[0].value, 596);
  assert.equal(annualRows(avolon, 'managed_aircraft')[0].value, 36);
  assert.equal(annualRows(avolon, 'new_aircraft_commitments')[0].value, 500);
  assert.equal(annualRows(avolon, 'aircraft_on_order').length, 0);
  assert.equal(annualRows(sia, 'revenue')[0].value, 1422850000);
  assert.equal(annualRows(sia, 'revenue')[0].end, '2026-03-31');
  assert.deepEqual(annualRows(comac, 'deliveries').map(row => row.value), [47, 25]);
  const c919 = comac.observations.find(row => row.family === 'C919' && row.metric === 'confirmed_deliveries' && row.end === '2025-12-31');
  assert.equal(c919.value, 15);
  assert.equal(c919.relatedSources.length, 2);
  assert.equal(annualRows(uac, 'deliveries').length, 0);
  assert.equal(uac.plans.filter(plan => plan.target_precision === 'month').reduce((n, plan) => n + plan.value, 0), 11);
});

test('profile headline financials include comparable-length series and calculation evidence', async () => {
  const { annualRows } = await model;
  const [ryanair, wizz] = find('ryanair', 'wizz-air');
  assert.deepEqual(annualRows(ryanair, 'ebitda').map(row => row.value), [3747600000, 2772400000, 3120200000, 379800000, -268400000]);
  assert.match(annualRows(ryanair, 'ebitda')[0].definition, /^Calculated EBITDA/);
  assert.equal(annualRows(ryanair, 'net_profit')[0].value, 2173700000);
  assert.equal(annualRows(wizz, 'ebitda')[0].value, 1318300000);
  assert.doesNotMatch(annualRows(wizz, 'ebitda')[0].definition, /^Calculated EBITDA/);
});
