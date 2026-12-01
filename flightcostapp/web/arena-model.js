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

export function quarterRows(org, metric) {
  return (org?.observations || []).filter(row => {
    if (row.metric !== metric || row.period !== 'quarter' || row.family || !row.start) return false;
    const days = (Date.parse(row.end) - Date.parse(row.start)) / 86400000 + 1;
    return days >= 77 && days <= 108;
  });
}

const endYear = end => Number(end.slice(0, 4));
export const quarterIndex = end => endYear(end) * 4 + Math.floor((Number(end.slice(5, 7)) - 1) / 3);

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

function comparePeriods(organizations, series, periodIndex, reference, convert) {
  const slots = [...new Set(series.flat().map(row => periodIndex(row.end)))].sort((a, b) => b - a);
  const windows = slots.map(slot => {
    const rows = series.map(records => records.find(row => periodIndex(row.end) === slot));
    const displayed = rows.map(row => row && convert(row));
    return { slot, rows, displayed, group: matchedGroup(displayed) };
  });
  // Prefer shared exact dates (and definitions) at the newest feasible year.
  // If no eligible benchmark exists, show the most recent year with at least
  // two observations for context, keeping their own dates and currency visible.
  const window = windows.find(({ group }) => group.length >= 2)
    || windows.find(({ rows }) => rows.filter(Boolean).length >= 2)
    || windows[0];
  if (!window) return { slot: null, items: [], baseline: null, exactPeriod: null, latestAvailable: false };
  const { slot, rows, displayed, group } = window;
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
  return { slot, items, baseline, exactPeriod, latestAvailable };
}

export function annualComparison(organizations, metric, reference, convert = row => row) {
  const series = organizations.map(org => annualRows(org, metric));
  const { slot, ...comparison } = comparePeriods(organizations, series, endYear, reference, convert);
  return { year: slot, ...comparison };
}

export function quarterComparison(organizations, metric, reference, convert = row => row) {
  const series = organizations.map(org => quarterRows(org, metric));
  const { slot, ...comparison } = comparePeriods(organizations, series, quarterIndex, reference, convert);
  if (!slot) return { quarter: null, ...comparison };
  const items = comparison.items.map(item => {
    if (item.row) return item;
    const row = annualRows(item.org, metric)[0];
    return row ? { ...item, row, display: convert(row), annualFallback: true } : item;
  });
  return { ...comparison, quarter: slot, items };
}

function groupTrend(organizations, metric, periods, rowsFor, periodIndex, convert) {
  const groups = new Map();
  const timeline = new Set(periods);
  for (const org of organizations) {
    const plotted = new Set();
    for (const reported of rowsFor(org, metric)) {
      const period = periodIndex(reported.end);
      if (!timeline.has(period) || plotted.has(period)) continue;
      plotted.add(period);
      const row = convert(reported);
      // Financial amounts and ratios with different metric definitions get
      // separate axes. Published totals without a common method (OEM backlog,
      // for example) still have like units and can show their own trajectories.
      const definition = ['load_factor', 'operating_margin'].includes(metric) ? row.bench : null;
      const key = [row.unit, row.currency, definition].join('|');
      if (!groups.has(key)) groups.set(key, { unit: row.unit, currency: row.currency, definition, series: new Map() });
      const series = groups.get(key).series;
      if (!series.has(org.id)) series.set(org.id, { org, points: [] });
      series.get(org.id).points.push({ year: period, row });
    }
  }
  return { years: periods, groups: [...groups.values()].map(group => ({ ...group, series: [...group.series.values()] })) };
}

export function historyTrend(organizations, metric, cadence, convert = row => row) {
  const quarterly = cadence === 'quarter';
  const rowsFor = quarterly ? quarterRows : annualRows;
  const periodIndex = quarterly ? quarterIndex : endYear;
  const start = periodIndex('2021-01-01');
  const slots = organizations.flatMap(org => rowsFor(org, metric).map(row => periodIndex(row.end)))
    .filter(slot => slot >= start);
  if (!slots.length) return { years: [], groups: [] };
  const first = Math.min(...slots);
  const periods = Array.from({ length: Math.max(...slots) - first + 1 }, (_, index) => first + index);
  return groupTrend(organizations, metric, periods, rowsFor, periodIndex, convert);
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
