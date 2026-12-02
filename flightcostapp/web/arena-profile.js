const COPY = {
  ru: {
    financial: 'Финансовая динамика', computed: 'Расчёт по отчётности', noFinancial: 'Годовые финансовые ряды пока недоступны.',
    finance: 'Финансы', operations: 'Операционные показатели', fleet: 'Парк, заказы и поставки', other: 'Другие показатели',
    evidence: 'Источник и методика', older: 'Архив раскрытий', amount: 'Значение',
    contacts: 'Организация и источники', status: 'Что пока неизвестно', scopeChanged: 'Изменился охват или состав показателя.',
    changes: 'История показателя', fiscalYear: 'Год до', tableHint: 'Нажмите на значение, чтобы посмотреть источник.',
    annualSnapshot: 'На дату', publication: 'Опубликовано', planHorizon: 'Горизонт',
  },
  en: {
    financial: 'Financial trends', computed: 'Calculated from filings', noFinancial: 'Annual financial series are unavailable.',
    finance: 'Financials', operations: 'Operating metrics', fleet: 'Fleet, orders and deliveries', other: 'Other metrics',
    evidence: 'Source and methodology', older: 'Disclosure archive', amount: 'Value',
    contacts: 'Organization and sources', status: 'Data gaps', scopeChanged: 'The reporting scope or metric definition changed.',
    changes: 'Metric history', fiscalYear: 'Year ended', tableHint: 'Select a value to see its source.',
    annualSnapshot: 'As of', publication: 'Published', planHorizon: 'Target period',
  },
  de: {
    financial: 'Finanzentwicklung', computed: 'Aus Abschlussdaten berechnet', noFinancial: 'Jahresfinanzdaten sind derzeit nicht verfügbar.',
    finance: 'Finanzen', operations: 'Betriebskennzahlen', fleet: 'Flotte, Aufträge und Auslieferungen', other: 'Weitere Kennzahlen',
    evidence: 'Quelle und Methode', older: 'Berichtsarchiv', amount: 'Wert',
    contacts: 'Organisation und Quellen', status: 'Datenlücken', scopeChanged: 'Berichtsumfang oder Kennzahlendefinition haben sich geändert.',
    changes: 'Kennzahlenverlauf', fiscalYear: 'Geschäftsjahr bis', tableHint: 'Wählen Sie einen Wert, um seine Quelle zu sehen.',
    annualSnapshot: 'Stand', publication: 'Veröffentlicht', planHorizon: 'Zielzeitraum',
  },
};

const headlineMetrics = ['revenue', 'net_profit', 'ebitda'];

const groups = {
  finance: [
    'revenue', 'external_revenue', 'traffic_revenue', 'lease_revenue', 'aircraft_lease_revenue',
    'revenue_and_other_income', 'net_profit', 'pretax_profit', 'pretax_profit_excluding_insurance',
    'mro_service_revenue', 'mro_service_gross_profit', 'line_maintenance_revenue', 'base_maintenance_revenue',
    'component_manufacture_repair_revenue',
    'adjusted_net_profit',
    'ebitda', 'ebitda_margin', 'adjusted_ebitda', 'adjusted_ebitda_margin', 'operating_profit',
    'operating_income', 'operating_margin', 'adjusted_operating_income', 'adjusted_operating_margin',
    'associates_profit', 'joint_ventures_profit', 'operating_expense', 'operating_expense_before_other_income',
    'depreciation', 'fuel_expense', 'staff_expense', 'crew_expense', 'maintenance_expense', 'navigation_expense',
    'airport_handling_expense', 'aircraft_ownership_expense', 'rask', 'cask', 'cask_ex_fuel',
  ],
  operations: [
    'passengers', 'load_factor', 'capacity_ask', 'traffic_rpk', 'flights', 'block_hours', 'flight_hours',
    'employees', 'fuel_mass', 'fuel_energy', 'base_maintenance_checks', 'line_maintenance_events',
    'engine_shop_visits', 'engines_overhauled',
  ],
  fleet: [
    'deliveries', 'confirmed_deliveries', 'cumulative_deliveries', 'aircraft_deliveries', 'backlog', 'reported_orders',
    'fleet_size', 'active_fleet', 'fleet_average', 'owned_aircraft', 'managed_aircraft', 'average_age_years', 'remaining_lease_years',
    'aircraft_on_order', 'new_aircraft_commitments',
    'a320neo_fleet', 'a321neo_order_size', 'a330neo_fleet',
  ],
};

function node(tag, className = '', value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== undefined) element.textContent = value;
  return element;
}

function control(className, label, action) {
  const element = node('button', className, label);
  element.type = 'button';
  element.addEventListener('click', action);
  return element;
}

function sameSeries(a, b) {
  return a.row.series === b.row.series && a.row.currency === b.row.currency && a.row.unit === b.row.unit;
}

function sparkline(entries, label, format) {
  const plot = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  function mark(tag, attributes) {
    const element = document.createElementNS(plot.namespaceURI, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    plot.append(element);
  }

  plot.setAttribute('class', 'arena-profile-sparkline');
  plot.setAttribute('viewBox', '0 0 200 50');
  plot.setAttribute('preserveAspectRatio', 'none');
  plot.setAttribute('role', 'img');
  const present = entries.filter(entry => entry.row);
  plot.setAttribute('aria-label', [label, ...present.map(({ year, row }) => year + ': ' + format(row.value, row))].join(' · '));

  // If the reporting currency changed there is no shared scale for the values.
  const comparable = entries.map(entry => entry.row?.currency === present.at(-1).row.currency ? entry : { ...entry, row: null });
  const values = comparable.flatMap(entry => entry.row ? [entry.row.value] : []);
  const low = Math.min(0, ...values);
  const range = Math.max(0, ...values) - low || 1;
  const x = index => comparable.length === 1 ? 100 : 8 + index * 184 / (comparable.length - 1);
  const y = value => 44 - (value - low) / range * 37;

  mark('line', { class: 'arena-profile-spark-axis', x1: 8, x2: 192, y1: y(0), y2: y(0) });
  let prior;
  comparable.forEach((entry, index) => {
    if (entry.row && prior?.row && entry.year - prior.year === 1 && sameSeries(entry, prior)) {
      mark('line', { class: 'arena-profile-spark-line', x1: x(index - 1), x2: x(index),
        y1: y(prior.row.value), y2: y(entry.row.value) });
    }
    prior = entry;
  });
  comparable.forEach(({ row }, index) => {
    if (row) mark('circle', { class: 'arena-profile-spark-point', cx: x(index), cy: y(row.value), r: 3.2 });
  });
  return plot;
}

function trendCards(columns, opts, copy) {
  const metrics = headlineMetrics.map(metric => {
    const series = new Map(columns.flatMap(column => {
      const row = column.rows.find(item => item.metric === metric && !item.family && item.period === 'year');
      return row ? [[Number(column.end.slice(0, 4)), row]] : [];
    }));
    return { metric, series };
  });
  if (!metrics.some(({ series }) => series.size)) {
    return node('p', 'arena-profile-note', copy.noFinancial);
  }

  const section = node('section', 'arena-profile-section');
  const heading = node('h3', 'arena-profile-heading', copy.financial);
  const grid = node('div', 'arena-profile-kpis');
  const lastYear = Math.max(...metrics.flatMap(({ series }) => [...series.keys()]));
  const firstYear = Math.min(...metrics.flatMap(({ series }) => [...series.keys()]));
  const years = [lastYear - 2, lastYear - 1, lastYear].filter(year => year >= firstYear);

  for (const { metric, series } of metrics) {
    const name = opts.metricName(metric);
    const card = node('article', 'arena-profile-kpi');
    card.append(node('h4', 'arena-profile-kpi-label', name));
    const entries = years.map(year => ({ year, row: series.get(year) }));
    const present = entries.filter(entry => entry.row);
    const latest = present.at(-1)?.row;
    if (!latest) {
      card.classList.add('arena-profile-kpi-empty');
      card.append(node('p', 'arena-profile-kpi-missing fc-kpi-number', '—'), node('p', 'arena-profile-note', opts.text.missing));
      grid.append(card);
      continue;
    }

    card.append(
      node('p', 'arena-profile-kpi-number fc-kpi-number', opts.format(latest.value, latest)),
      node('p', 'arena-profile-note', copy.fiscalYear + ' ' + opts.date(latest.end)),
    );
    if (metric === 'ebitda' && /^(calculated ebitda|analytical calculation)/i.test(latest.definition?.trim() || '')) {
      card.append(node('p', 'arena-profile-note', copy.computed));
    }
    if (present.length > 1) card.append(sparkline(entries, name, opts.format));

    if (entries.length > 1) {
      const values = node('dl', 'arena-profile-kpi-values');
      values.setAttribute('aria-label', copy.changes);
      for (const { year, row } of entries) {
        const pair = node('div');
        const exactValue = row ? opts.format(row.value, row) : '—';
        const value = node('dd', row ? '' : 'arena-profile-value-missing', exactValue);
        if (!row) value.setAttribute('aria-label', opts.text.missing);
        pair.append(node('dt', '', String(year)), value);
        values.append(pair);
      }
      card.append(values);
    }
    if (present.some((entry, index) => index > 0 && !sameSeries(entry, present[index - 1]))) {
      card.append(node('p', 'arena-profile-note', copy.scopeChanged));
    }
    grid.append(card);
  }
  section.append(heading, grid);
  return section;
}

function shownPeriod(row, opts, copy) {
  if (!row.end) return '';
  return row.period === 'snapshot' || !row.start || row.start === row.end
    ? copy.annualSnapshot + ' ' + opts.date(row.end)
    : opts.period(row);
}

function evidenceBody(row, opts, copy, periodLabel = shownPeriod(row, opts, copy)) {
  const info = node('div', 'arena-profile-evidence');
  if (periodLabel) info.append(node('p', 'arena-profile-evidence-period', periodLabel));
  if (row.scope) info.append(node('p', '', row.scope));
  if (row.definition) info.append(node('p', '', row.definition));
  if (row.source?.url) {
    const citation = node('div', 'arena-profile-citation');
    citation.append(opts.source(row.source));
    if (row.source.locator) citation.append(node('span', '', row.source.locator));
    info.append(citation);
  }
  if (row.relatedSources?.length) info.append(sourceList(row.relatedSources, opts));
  return info;
}

function reportColumns(reports) {
  const columns = new Map();
  for (const report of reports) {
    const annualColumn = report.annual || report.kind === 'year';
    const key = annualColumn ? report.end : [report.kind, report.start, report.end].join('|');
    const column = columns.get(key);
    if (column) column.rows.push(...report.rows);
    else columns.set(key, { ...report, rows: [...report.rows] });
  }
  return [...columns.values()];
}

function metricRows(columns, opts) {
  const records = new Map();
  columns.forEach(({ rows }, index) => {
    for (const row of rows) {
      const key = JSON.stringify([row.metric, row.family || null]);
      if (!records.has(key)) {
        records.set(key, {
          metric: row.metric,
          family: row.family || '',
          title: opts.metricName(row.metric) + (row.family ? ' · ' + row.family : ''),
          values: columns.map(() => []),
        });
      }
      records.get(key).values[index].push(row);
    }
  });
  const output = {};
  for (const group of [...Object.keys(groups), 'other']) output[group] = [];
  for (const row of records.values()) {
    const group = Object.keys(groups).find(key => groups[key].includes(row.metric)) || 'other';
    output[group].push(row);
  }
  for (const [key, rows] of Object.entries(output)) {
    rows.sort((a, b) => {
      const ordered = groups[key];
      return (ordered ? ordered.indexOf(a.metric) - ordered.indexOf(b.metric) : 0)
        || a.title.localeCompare(b.title, opts.lang);
    });
  }
  return output;
}

function reportTable(columns, opts, copy, id, label, fiscal = false) {
  const table = node('table', 'arena-profile-table');
  const wrap = node('div', 'arena-profile-table-wrap');
  const headings = node('thead');
  const header = node('tr');
  wrap.tabIndex = 0;
  wrap.setAttribute('role', 'region');
  wrap.setAttribute('aria-label', label);
  const metric = node('th', 'arena-profile-metric', opts.text.metricLabel);
  metric.scope = 'col';
  header.append(metric);
  const monthDay = new Intl.DateTimeFormat(opts.lang, { month: 'short', day: 'numeric', timeZone: 'UTC' });

  for (const report of columns) {
    const scope = node('th', 'arena-profile-period');
    scope.scope = 'col';
    if (fiscal) {
      scope.append(
        node('span', '', report.end.slice(0, 4)),
        node('small', '', monthDay.format(new Date(report.end + 'T00:00:00Z'))),
      );
    } else scope.append(node('span', '', copy.amount));
    scope.title = report.start ? opts.period(report) : copy.annualSnapshot + ' ' + opts.date(report.end);
    header.append(scope);
  }
  headings.append(header);
  table.append(headings);

  let sequence = 0;
  for (const [group, rows] of Object.entries(metricRows(columns, opts))) {
    if (!rows.length) continue;
    const body = node('tbody');
    const labelRow = node('tr', 'arena-profile-table-group');
    const groupLabel = node('th', '', copy[group]);
    groupLabel.scope = 'rowgroup';
    groupLabel.colSpan = columns.length + 1;
    labelRow.append(groupLabel);
    body.append(labelRow);
    for (const entry of rows) {
      const row = node('tr');
      const heading = node('th', 'arena-profile-metric', entry.title);
      heading.scope = 'row';
      row.append(heading);
      const detailRow = node('tr', 'arena-profile-detail-row');
      detailRow.hidden = true;
      detailRow.id = id + '-source-' + ++sequence;
      const description = node('td');
      description.colSpan = columns.length + 1;
      detailRow.append(description);
      let active;

      function toggle(button, value) {
        const wasOpen = active === button;
        if (active) active.setAttribute('aria-expanded', 'false');
        detailRow.hidden = wasOpen;
        row.classList.toggle('arena-profile-row-active', !wasOpen);
        active = wasOpen ? undefined : button;
        if (wasOpen) return;
        active.setAttribute('aria-expanded', 'true');
        description.replaceChildren(evidenceBody(value, opts, copy));
      }

      let focused;
      for (const values of entry.values) {
        const cell = node('td', 'arena-profile-cell');
        if (!values.length) {
          const missing = node('span', 'arena-profile-value-missing', '—');
          missing.setAttribute('aria-label', opts.text.missing);
          cell.append(missing);
        }
        for (const value of values) {
          const amount = opts.format(value.value, value);
          const link = control('arena-profile-value-button', amount, () => toggle(link, value));
          link.setAttribute('aria-label', entry.title + ', ' + shownPeriod(value, opts, copy) + ', ' + amount + '. ' + copy.evidence);
          link.setAttribute('aria-controls', detailRow.id);
          link.setAttribute('aria-expanded', 'false');
          link.title = copy.evidence;
          if (opts.focusRow === value) focused = [link, value];
          cell.append(link);
        }
        row.append(cell);
      }
      if (focused) toggle(...focused);
      body.append(row, detailRow);
    }
    table.append(body);
  }
  wrap.append(table);
  return wrap;
}

function disclosure(report, opts, copy, index) {
  const section = node('details', 'arena-profile-disclosure');
  section.open = report.rows.includes(opts.focusRow);
  const period = report.kind === 'snapshot' || !report.start || report.start === report.end
    ? opts.date(report.end) : opts.period(report);
  const summary = node('summary', '', (opts.text.periodKinds[report.kind] || report.kind) + ' · ' + period);
  section.append(summary, reportTable([report], opts, copy, 'arena-profile-disclosure-' + index, period));
  return section;
}

function planAmount(plan, opts) {
  const notation = new Intl.NumberFormat(opts.lang, { maximumFractionDigits: 1 });
  const unit = opts.text.units[plan.unit?.replace('/', '_per_')] || plan.unit || '';
  const usable = value => typeof value === 'number' && Number.isFinite(value);
  let value;
  if (usable(plan.value)) value = notation.format(plan.value);
  else if (usable(plan.low) && usable(plan.high)) {
    value = plan.low === plan.high ? notation.format(plan.low) : notation.format(plan.low) + '–' + notation.format(plan.high);
  } else if (usable(plan.low)) value = '≥ ' + notation.format(plan.low);
  else if (usable(plan.high)) value = '≤ ' + notation.format(plan.high);
  else return opts.text.planEvent;
  return (plan.approximate ? '≈ ' : '') + [value, unit].filter(Boolean).join('\u00a0');
}

function plansTable(plans, opts, copy, expanded) {
  const section = node('details', 'arena-profile-disclosure');
  section.open = expanded;
  const month = new Intl.DateTimeFormat(opts.lang, { month: 'short', year: 'numeric', timeZone: 'UTC' });
  section.append(node('summary', '', opts.text.plans));
  const wrap = node('div', 'arena-profile-table-wrap');
  wrap.setAttribute('aria-label', opts.text.plans);
  wrap.setAttribute('role', 'region');
  wrap.tabIndex = 0;
  const table = node('table', 'arena-profile-table arena-profile-plans');
  const head = node('thead');
  const labels = node('tr');
  for (const label of [opts.text.metricLabel, copy.publication, copy.planHorizon, copy.amount]) {
    const column = node('th', '', label);
    column.scope = 'col';
    labels.append(column);
  }
  head.append(labels);
  table.append(head);
  const body = node('tbody');
  for (const [index, plan] of plans.entries()) {
    const row = node('tr');
    const metric = opts.metricName(plan.metric) + (plan.family && plan.family !== 'total' ? ' · ' + plan.family : '');
    const heading = node('th', '', metric);
    heading.scope = 'row';
    const start = plan.start || plan.target_start;
    const targetDate = iso => plan.target_precision === 'month' && iso ? month.format(new Date(iso + 'T00:00:00Z')) : opts.date(iso);
    const horizon = start && start !== plan.end
      ? targetDate(start) + ' — ' + targetDate(plan.end)
      : plan.end?.endsWith('-12-31') ? plan.end.slice(0, 4) : targetDate(plan.end);
    const expand = node('td', 'arena-profile-cell');
    const detail = node('tr', 'arena-profile-detail-row');
    detail.hidden = true;
    detail.id = 'arena-profile-plan-' + index;
    const value = planAmount(plan, opts);
    const button = control('arena-profile-value-button', value, () => {
      const open = detail.hidden;
      detail.hidden = !open;
      row.classList.toggle('arena-profile-row-active', open);
      button.setAttribute('aria-expanded', String(open));
    });
    button.setAttribute('aria-label', metric + ', ' + value + '. ' + copy.evidence);
    button.setAttribute('aria-expanded', 'false');
    button.setAttribute('aria-controls', detail.id);
    button.title = copy.evidence;
    expand.append(button);
    row.append(heading, node('td', '', opts.date(plan.issued) || '—'), node('td', '', horizon || '—'), expand);
    const support = node('td');
    support.colSpan = 4;
    support.append(evidenceBody({ ...plan, definition: plan.qualification }, opts, copy, ''));
    detail.append(support);
    body.append(row, detail);
  }
  table.append(body);
  wrap.append(table);
  section.append(wrap);
  return section;
}

function sourceList(items, opts) {
  const list = node('ul', 'arena-profile-source-list');
  for (const evidence of items) {
    if (!evidence.url) continue;
    const row = node('li', 'arena-profile-citation');
    row.append(opts.source(evidence));
    if (evidence.locator) row.append(node('span', '', evidence.locator));
    list.append(row);
  }
  return list;
}

export function renderProfile(content, org, opts) {
  const copy = COPY[opts.lang] || COPY.en;
  const top = node('header', 'arena-card-head arena-profile-head');
  const name = node('div');
  const title = node('h2', '', opts.title);
  title.id = 'arena-card-title';
  name.append(title);
  const metadata = [opts.text.regions?.[org.region], opts.text.models?.[org.model]].filter(Boolean).join(' · ');
  if (metadata) name.append(node('p', 'arena-profile-note', metadata));
  const close = control('arena-card-close', '×', opts.close);
  close.setAttribute('aria-label', opts.text.close);
  top.append(name, close);

  const { annual, interim, all } = opts.companyReports(org);
  const columns = reportColumns(annual);
  const main = node('div', 'arena-profile-body');
  if (all.length) {
    main.append(trendCards(columns, opts, copy));
  } else {
    main.append(node('p', 'arena-profile-note', opts.text.noReports));
  }
  if (columns.length) {
    const section = node('section', 'arena-profile-section');
    section.append(node('h3', 'arena-profile-heading', opts.text.annual),
      node('p', 'arena-profile-note arena-profile-table-hint', copy.tableHint),
      reportTable(columns, opts, copy, 'arena-profile-annual', opts.text.annual, true));
    main.append(section);
  }
  if (interim.length) {
    const section = node('section', 'arena-profile-section');
    section.append(node('h3', 'arena-profile-heading', opts.text.moreRecent));
    interim.forEach((report, index) => section.append(disclosure(report, opts, copy, index)));
    main.append(section);
  }
  const visible = new Set([...annual, ...interim]);
  const archived = all.filter(report => !visible.has(report));
  if (archived.length) {
    const archive = node('details', 'arena-profile-disclosure');
    archive.open = archived.some(report => report.rows.includes(opts.focusRow));
    archive.append(node('summary', '', copy.older));
    archived.forEach((report, index) => archive.append(disclosure(report, opts, copy, interim.length + index)));
    main.append(archive);
  }
  if (org.plans?.length) main.append(plansTable(org.plans, opts, copy, !columns.length));
  if (org.missing?.length) {
    const missing = node('details', 'arena-profile-disclosure');
    missing.append(node('summary', '', copy.status));
    for (const gap of org.missing) {
      const item = node('div', 'arena-profile-evidence');
      const labels = (gap.metrics || []).map(opts.metricName).join(' · ');
      if (labels) item.append(node('strong', '', labels));
      if (gap.reason) item.append(node('p', '', gap.reason));
      item.append(sourceList(gap.sources || [], opts));
      missing.append(item);
    }
    main.append(missing);
  }
  if (org.scope || org.sources?.length) {
    const sources = node('details', 'arena-profile-disclosure');
    sources.append(node('summary', '', org.scope ? copy.contacts : opts.text.sources));
    if (org.scope) sources.append(node('p', 'arena-profile-scope', org.scope));
    if (org.sources?.length) sources.append(sourceList(org.sources, opts));
    main.append(sources);
  }
  content.replaceChildren(top, main);
  return close;
}
