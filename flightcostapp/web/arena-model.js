export const defaults = {
  airlines: { ids: ['ryanair', 'wizz-air'], metrics: [
    'operating_margin', 'passengers', 'load_factor', 'revenue', 'operating_profit',
    'fleet_size', 'capacity_ask', 'traffic_rpk', 'net_profit', 'rask', 'cask', 'cask_ex_fuel',
    'flights', 'block_hours', 'ebitda', 'operating_expense',
  ] },
  manufacturers: { ids: ['airbus', 'boeing', 'embraer'], metrics: [
    'deliveries', 'backlog', 'revenue', 'external_revenue', 'operating_margin', 'operating_income',
    'ebitda', 'adjusted_operating_margin', 'adjusted_operating_income',
  ] },
  lessors: { ids: ['aercap', 'boc-aviation'], metrics: ['owned_aircraft', 'managed_aircraft', 'aircraft_on_order', 'new_aircraft_commitments'] },
  mro: { ids: ['lufthansa-technik', 'afi-klm-em'], metrics: [
    'revenue', 'external_revenue', 'operating_margin', 'operating_income',
    'adjusted_operating_margin', 'adjusted_operating_income', 'base_maintenance_checks', 'line_maintenance_events',
  ] },
};

function isAnnual(row) {
  return (row.period === 'year' && Boolean(row.start)) || row.annualSnapshot;
}

export function annualRows(org, metric) {
  return (org?.observations || []).filter(row => row.metric === metric && isAnnual(row) && !row.family);
}

function byYear(rows, year) {
  return rows.find(row => Number(row.end.slice(0, 4)) === year);
}

export function euroConverter(periodRates) {
  const rates = new Map(periodRates.map(rate => [[rate.currency, rate.start, rate.end].join('|'), rate]));
  return row => {
    if (row.period !== 'year' || !row.currency || row.currency === 'EUR') return row;
    const fx = rates.get([row.currency, row.start, row.end].join('|'));
    if (!fx || !Number.isFinite(fx.perEur) || fx.perEur <= 0) return row;
    return { ...row, value: row.value / fx.perEur, currency: 'EUR', fx, reported: row };
  };
}

export function comparableKey(row) {
  if (!row?.bench) return null;
  return [row.start, row.end, row.unit, row.currency, row.bench].join('|');
}

function matchedGroup(rows) {
  const groups = new Map();
  for (const row of rows) {
    const key = comparableKey(row);
    if (!key) continue;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return [...groups.values()].sort((a, b) => b.length - a.length)[0] || [];
}

export function annualComparison(organizations, metric, reference, convert = row => row) {
  const series = organizations.map(org => annualRows(org, metric));
  const years = [...new Set(series.flat().map(row => Number(row.end.slice(0, 4))))].sort((a, b) => b - a);
  const windows = years.map(year => {
    const rows = series.map(records => byYear(records, year));
    const displayed = rows.map(row => row && convert(row));
    return { year, rows, displayed, group: matchedGroup(displayed) };
  });
  // Prefer shared exact dates (and definitions) at the newest feasible year.
  // If no eligible benchmark exists, show the most recent year with at least
  // two observations for context, keeping their own dates and currency visible.
  const window = windows.find(({ group }) => group.length >= 2)
    || windows.find(({ rows }) => rows.filter(Boolean).length >= 2)
    || windows[0];
  if (!window) return { year: null, items: [], baseline: null, exactPeriod: null, latestAvailable: false };
  const { year, rows, displayed, group } = window;
  const latestAvailable = organizations.length >= 2 && rows.filter(Boolean).length < 2;
  const picked = displayed[organizations.findIndex(org => org.id === reference)];
  let baseline = null;
  if (reference === 'median' && group.length >= 2) {
    const values = group.map(row => row.value).sort((a, b) => a - b);
    const middle = Math.floor(values.length / 2);
    const value = values.length % 2 ? values[middle] : (values[middle - 1] + values[middle]) / 2;
    baseline = { key: comparableKey(group[0]), value, count: group.length };
  } else if (reference !== 'median' && comparableKey(picked)) {
    const key = comparableKey(picked);
    const count = displayed.filter(row => comparableKey(row) === key).length;
    if (count >= 2) baseline = { key, value: picked.value, count };
  }
  const exactPeriod = rows.every(row => row && row.start === rows[0].start && row.end === rows[0].end)
    ? { start: rows[0].start, end: rows[0].end } : null;
  const items = organizations.map((org, index) => {
    const reported = rows[index];
    const row = reported || series[index][0];
    const display = reported ? displayed[index] : row && convert(row);
    const outsideWindow = Boolean(row && !reported);
    const delta = baseline && reported && comparableKey(display) === baseline.key
      ? display.value - baseline.value : null;
    return { org, row, display, delta, outsideWindow };
  });
  return { year, items, baseline, exactPeriod, latestAvailable };
}

export function trendGroups(organizations, metric, year, convert = row => row) {
  if (!year) return { years: [], groups: [] };
  const years = [year - 2, year - 1, year];
  const groups = new Map();
  for (const org of organizations) {
    for (const reported of annualRows(org, metric)) {
      const pointYear = Number(reported.end.slice(0, 4));
      if (!years.includes(pointYear)) continue;
      const row = convert(reported);
      // Financial amounts and ratios with different metric definitions get
      // separate axes. Published totals without a common method (OEM backlog,
      // for example) still have like units and can show their own trajectories.
      const definition = ['load_factor', 'operating_margin'].includes(metric) ? row.bench : null;
      const key = [row.unit, row.currency, definition].join('|');
      if (!groups.has(key)) groups.set(key, { unit: row.unit, currency: row.currency, definition, series: new Map() });
      const series = groups.get(key).series;
      if (!series.has(org.id)) series.set(org.id, { org, points: [] });
      series.get(org.id).points.push({ year: pointYear, row });
    }
  }
  return { years, groups: [...groups.values()].map(group => ({ ...group, series: [...group.series.values()] })) };
}

export function companyReports(org) {
  const periods = new Map();
  for (const row of org.observations) {
    const key = [row.period, row.start, row.end].join('|');
    if (!periods.has(key)) periods.set(key, { kind: row.period, start: row.start, end: row.end, rows: [], annual: false });
    if (isAnnual(row)) periods.get(key).annual = true;
    periods.get(key).rows.push(row);
  }
  const ordered = [...periods.values()].sort((a, b) => b.end.localeCompare(a.end));
  const annualEnds = [...new Set(ordered.filter(period => period.annual).map(period => period.end))].slice(0, 3);
  const annual = ordered.filter(period => period.annual && annualEnds.includes(period.end));
  const latestAnnual = annual[0]?.end || '';
  const modernKinds = new Set();
  const interim = ordered.filter(period => {
    if (period.annual || period.end < latestAnnual || modernKinds.has(period.kind)) return false;
    modernKinds.add(period.kind);
    return true;
  });
  return { annual, interim, all: ordered };
}
