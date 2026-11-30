const probe = new URL(location.href).searchParams.getAll('probe').includes('dev') ? '?probe=dev' : '';
const base = document.querySelector('#arena');
const lang = document.documentElement.lang;
const status = document.querySelector('#arena-status');
const layout = document.querySelector('#arena-layout');

try {
  const [{ default: copy }, model, { drawTrend }, response] = await Promise.all([
    import('./arena-copy.js' + probe), import('./arena-model.js' + probe), import('./arena-chart.js' + probe),
    fetch('/arena-data.json' + probe),
  ]);
  if (!response.ok) throw new Error('Arena data request failed: ' + response.status);
  const data = await response.json();
  if (data.schema !== 1) throw new Error('Unsupported Arena data schema');
  initialize(copy[lang], model, drawTrend, data);
} catch (error) {
  console.error(error);
  status.textContent = {
    ru: 'Не удалось загрузить данные. Обновите страницу.',
    en: 'Could not load the data. Reload the page.',
    de: 'Daten konnten nicht geladen werden. Laden Sie die Seite neu.',
  }[lang];
}

function initialize(text, { defaults, annualComparison, annualRows, companyReports, trendGroups }, drawTrend, data) {
  const get = id => base.querySelector('#arena-' + id);
  const orgs = new Map(data.organizations.map(org => [org.id, org]));
  const nameOf = org => org.names?.[lang] || org.name;
  const categoryKeys = Object.keys(defaults);
  const categories = new Map(categoryKeys.map(key => [key,
    data.organizations.filter(org => org.category === key).sort((a, b) => nameOf(a).localeCompare(nameOf(b), lang)),
  ]));
  const views = Object.fromEntries(categoryKeys.map(key => [key, {
    selected: new Set(defaults[key].ids.filter(id => orgs.has(id))),
    search: '', metric: defaults[key].metrics[0], reference: 'median',
  }]));
  const params = new URL(location.href).searchParams;
  const requested = orgs.get(params.get('org'));
  let section = requested?.category || (categories.has(params.get('tab')) ? params.get('tab') : 'airlines');
  const view = () => views[section];
  const selection = () => [...view().selected].map(id => orgs.get(id));
  const dialog = get('card');
  const dateFormat = new Intl.DateTimeFormat(lang, { dateStyle: 'medium', timeZone: 'UTC' });
  const abbreviated = new Intl.NumberFormat(lang, { notation: 'compact', maximumFractionDigits: 1 });
  const decimal = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 });
  const date = iso => iso ? dateFormat.format(new Date(iso + 'T00:00:00Z')) : '';
  const interpolate = (template, values) => template.replace(/\{(\w+)\}/g, (match, key) => values[key] ?? match);
  const metricName = key => section === 'manufacturers' && key === 'ebitda'
    ? text.calculatedEbitda : text.metrics[key] || key;
  const unitOf = row => row.unit === 'currency_per_ask'
    ? row.currency + text.units.perAsk : row.currency || text.units[row.unit] || '';
  const format = (value, row, delta = false) => {
    const result = Math.abs(value) >= 1e6 ? abbreviated.format(value) : decimal.format(value);
    const sign = delta && value > 0 ? '+' : '';
    const unit = delta && row.unit === 'percent' ? text.units.percentagePoints : unitOf(row);
    return [sign + result, unit].filter(Boolean).join('\u00a0');
  };
  const period = row => row.start && row.start !== row.end
    ? interpolate(text.periodRange, { start: date(row.start), end: date(row.end) })
    : interpolate(text.yearEnd, { date: date(row.end) });
  const metadata = org => [text.regions[org.region], text.models?.[org.model]].filter(Boolean).join(' · ');

  function node(tag, className, value) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (value !== undefined) element.textContent = value;
    return element;
  }

  function button(className, value, action) {
    const control = node('button', className, value);
    control.type = 'button';
    control.addEventListener('click', action);
    return control;
  }

  function source(evidence) {
    const link = node('a', 'arena-source', evidence.title);
    const url = new URL(evidence.url);
    if (url.protocol === 'https:') link.href = url.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    return link;
  }

  function setUrl(organization) {
    const url = new URL(location.href);
    if (section === 'airlines' && !organization) url.searchParams.delete('tab');
    else url.searchParams.set('tab', section);
    if (organization) url.searchParams.set('org', organization.id);
    else url.searchParams.delete('org');
    history.replaceState(null, '', url);
  }

  function changeSection(key) {
    section = key;
    setUrl();
    renderTabs();
    buildSearch();
    renderRoster();
    renderControls();
    renderComparison();
  }

  function renderTabs() {
    for (const control of get('tabs').querySelectorAll('button')) {
      control.setAttribute('aria-pressed', String(control.dataset.category === section));
    }
  }

  function makeTabs() {
    for (const key of categoryKeys) {
      const tab = button('', text.categories[key], () => changeSection(key));
      tab.dataset.category = key;
      get('tabs').append(tab);
    }
    renderTabs();
  }

  function buildSearch() {
    const input = node('input', 'arena-search');
    input.type = 'search';
    input.placeholder = text.search;
    input.setAttribute('aria-label', text.search);
    input.value = view().search;
    input.addEventListener('input', () => {
      view().search = input.value;
      renderRoster();
    });
    get('search').replaceChildren(input);
  }

  function updatePicks() {
    get('picked').textContent = interpolate(text.picked, { count: view().selected.size });
    for (const control of get('roster').querySelectorAll('input')) {
      control.disabled = !control.checked && view().selected.size >= 4;
      control.title = control.disabled ? text.maxFour : '';
    }
  }

  function renderRoster() {
    const all = categories.get(section);
    const query = view().search.normalize('NFKD').toLocaleLowerCase(lang).trim();
    const visible = all.filter(org => [nameOf(org), org.name, org.id, metadata(org), ...(org.aliases || [])].some(value =>
      value.normalize('NFKD').toLocaleLowerCase(lang).includes(query)));
    get('count').textContent = query
      ? interpolate(text.shown, { count: visible.length, total: all.length }) : all.length;
    if (!visible.length) {
      updatePicks();
      get('roster').replaceChildren(node('p', 'arena-empty', text.noResults));
      return;
    }
    const list = node('ul', 'arena-roster-list');
    for (const org of [...visible].sort((a, b) => Number(view().selected.has(b.id)) - Number(view().selected.has(a.id)))) {
      const row = node('li', 'arena-roster-row');
      const info = node('div');
      info.append(button('arena-org', nameOf(org), event => openCard(org, event.currentTarget)));
      if (metadata(org)) info.append(node('span', 'arena-org-meta', metadata(org)));
      const pick = node('label', 'arena-pick');
      const control = node('input');
      control.type = 'checkbox';
      control.checked = view().selected.has(org.id);
      control.setAttribute('aria-label', interpolate(text.comparePick, { name: nameOf(org) }));
      control.addEventListener('change', () => {
        if (control.checked && view().selected.size < 4) view().selected.add(org.id);
        if (!control.checked) view().selected.delete(org.id);
        updatePicks();
        renderControls();
        renderComparison();
      });
      pick.append(control);
      row.append(info, pick);
      list.append(row);
    }
    get('roster').replaceChildren(list);
    updatePicks();
  }

  function selectField(label, options, chosen, change) {
    const field = node('label', 'arena-field');
    const select = node('select');
    for (const [key, name] of options) {
      const option = node('option', '', name);
      option.value = key;
      option.selected = key === chosen;
      select.append(option);
    }
    select.addEventListener('change', () => {
      change(select.value);
      renderComparison();
    });
    field.append(node('span', '', label), select);
    return field;
  }

  function renderControls() {
    const orgList = selection();
    const metrics = defaults[section].metrics.filter(metric =>
      categories.get(section).some(org => annualRows(org, metric).length));
    if (!orgList.some(org => annualRows(org, view().metric).length)) {
      view().metric = metrics.find(metric => orgList.some(org => annualRows(org, metric).length)) || view().metric;
    }
    if (!view().selected.has(view().reference)) view().reference = 'median';
    const measure = selectField(text.metricLabel, metrics.map(key => [key, metricName(key)]),
      view().metric, value => { view().metric = value; });
    const benchmark = selectField(text.referenceLabel, [
      ['median', text.medianLabel], ...orgList.map(org => [org.id, nameOf(org)]),
    ], view().reference, value => { view().reference = value; });
    benchmark.querySelector('select').disabled = orgList.length < 2;
    get('controls').replaceChildren(measure, benchmark);
  }

  function metricCaveat(metric) {
    if (section === 'manufacturers') {
      if (metric === 'deliveries') return text.oemDeliveryCaveat;
      if (metric === 'backlog') return text.backlogCaveat;
      return metric === 'ebitda' ? text.oemEbitdaCaveat : text.oemFinanceCaveat;
    }
    if (metric === 'load_factor') return text.loadFactorDefinition;
    if (metric === 'operating_margin' && section === 'airlines') return text.operatingMarginDefinition;
    return '';
  }

  function renderComparison() {
    const orgList = selection();
    const panel = get('comparison');
    get('period').textContent = '';
    get('years').textContent = '';
    get('trend').replaceChildren();
    if (!orgList.length) {
      panel.replaceChildren(node('p', 'arena-empty', text.pickTwo));
      get('trend').append(node('p', 'arena-empty', text.insufficientTrend));
      return;
    }
    const metric = view().metric;
    const comparison = annualComparison(orgList, metric, view().reference);
    if (!comparison.year) {
      panel.replaceChildren(node('p', 'arena-empty', text.noMetric));
      get('trend').append(node('p', 'arena-empty', text.insufficientTrend));
      return;
    }
    if (!comparison.latestAvailable) {
      get('period').textContent = comparison.exactPeriod ? period(comparison.exactPeriod) : String(comparison.year);
    }

    const grid = node('div', 'arena-comparison-grid');
    for (const { org, row, delta, outsideWindow } of comparison.items) {
      const card = node('article', 'arena-comparison-item');
      card.append(button('arena-org', nameOf(org), event => openCard(org, event.currentTarget, row)));
      if (row) {
        card.append(node('strong', 'arena-value fc-kpi-number', format(row.value, row)));
        if (delta !== null) card.append(node('span', 'arena-delta', format(delta, row, true)));
        else if (comparison.items.length >= 2) {
          const note = outsideWindow && !comparison.latestAvailable ? text.outsideYear : text.notComparable;
          card.append(node('span', 'arena-context', note));
        }
        if (!comparison.exactPeriod) card.append(node('span', 'arena-context', period(row)));
        card.append(source(row.source));
      } else {
        const gap = org.missing?.find(item => item.metrics.includes(metric) && item.years.includes(comparison.year));
        const label = gap ? text.segmentMetricMissing : text.missing;
        card.append(node('span', 'arena-context', label));
        if (gap?.sources.length) card.append(source(gap.sources[0]));
      }
      grid.append(card);
    }
    panel.replaceChildren(grid);
    if (comparison.baseline) {
      const isMedian = view().reference === 'median';
      const name = isMedian ? '' : nameOf(orgs.get(view().reference));
      const row = comparison.items.find(item => item.delta !== null).row;
      const values = { name, count: comparison.baseline.count, value: format(comparison.baseline.value, row) };
      panel.append(node('p', 'arena-caption', interpolate(isMedian ? text.medianBasis : text.basis, values)));
    } else if (orgList.length >= 2) {
      panel.append(node('p', 'arena-caption', comparison.latestAvailable ? text.noSharedYear : text.noDelta));
    }
    const caveat = metricCaveat(metric);
    if (caveat) panel.append(node('p', 'arena-caption', caveat));
    renderTrend(comparison.year, metric, orgList);
  }

  function renderTrend(year, metric, orgList) {
    const { years, groups } = trendGroups(orgList, metric, year);
    get('years').textContent = interpolate(text.chartWindow, { start: years[0], end: years.at(-1) });
    const allSeries = groups.flatMap(group => group.series);
    const chart = get('trend');
    if (!allSeries.some(series => series.points.length >= 2)) {
      chart.append(node('p', 'arena-empty', text.insufficientTrend));
    }
    for (const group of groups) {
      const plot = node('div', 'arena-chart-panel');
      const series = group.series.map(({ org, points }) => ({
        name: nameOf(org),
        points: points.map(({ year: pointYear, row }) => ({
          year: pointYear, value: row.value, label: format(row.value, row) + ' · ' + period(row),
          series: row.series,
        })),
      }));
      drawTrend(plot, {
        title: metricName(metric), unit: unitOf(group),
        years, series, formatTick: value => Math.abs(value) >= 1e6 ? abbreviated.format(value) : decimal.format(value),
        legendLabel: text.trendLegend,
      });
      chart.append(plot);
    }
    chart.append(node('p', 'arena-trend-caption', text.chartGaps));
  }

  function reportSection(parent, heading, reports, focusRow, expandFirst = false) {
    if (!reports.length) return;
    if (heading) parent.append(node('h3', '', heading));
    for (const report of reports) {
      const details = node('details', 'arena-report');
      details.open = report.rows.includes(focusRow) || (expandFirst && report === reports[0] && !focusRow);
      details.append(node('summary', '', text.periodKinds[report.kind] + ' · ' + period(report)));
      const list = node('ul', 'arena-report-list');
      for (const row of [...report.rows].sort((a, b) => metricName(a.metric).localeCompare(metricName(b.metric), lang))) {
        const item = node('li');
        const fact = node('div');
        const name = metricName(row.metric) + (row.family ? ' · ' + row.family : '');
        fact.append(node('strong', '', name), node('span', 'arena-value', format(row.value, row)));
        item.append(fact);
        item.append(node('p', 'arena-context', row.scope));
        if (row.definition) item.append(node('p', 'arena-context', row.definition));
        item.append(source(row.source));
        if (row.source.locator) item.append(node('span', 'arena-context', row.source.locator));
        list.append(item);
      }
      details.append(list);
      parent.append(details);
    }
  }

  function planValue(plan) {
    if (plan.value === null && plan.low == null && plan.high == null) return text.planEvent;
    const unit = text.units[plan.unit.replace('/', '_per_')] || plan.unit;
    if (plan.value !== null) return (plan.approximate ? '≈ ' : '') + decimal.format(plan.value) + ' ' + unit;
    if (plan.low == null) return '≤ ' + decimal.format(plan.high) + ' ' + unit;
    if (plan.high == null) return '≥ ' + decimal.format(plan.low) + ' ' + unit;
    const range = plan.low === plan.high ? decimal.format(plan.low)
      : decimal.format(plan.low) + '–' + decimal.format(plan.high);
    return (plan.approximate ? '≈ ' : '') + range + ' ' + unit;
  }

  function openCard(org, trigger, focusRow) {
    const content = get('card-content');
    const top = node('div', 'arena-card-head');
    const heading = node('h2', '', nameOf(org));
    heading.id = 'arena-card-title';
    const close = button('arena-card-close', '×', () => dialog.close());
    close.setAttribute('aria-label', text.close);
    top.append(heading, close);
    content.replaceChildren(top);
    if (metadata(org)) content.append(node('p', 'arena-org-meta', metadata(org)));
    if (org.scope) content.append(node('p', 'arena-context', org.scope));
    const { annual, interim, all } = companyReports(org);
    const displayed = new Set([...annual, ...interim]);
    reportSection(content, text.annual, annual, focusRow, true);
    reportSection(content, text.moreRecent, interim, focusRow, !annual.length || org.category === 'manufacturers');
    const otherReports = all.filter(report => !displayed.has(report));
    if (otherReports.length) {
      const archive = node('details', 'arena-report');
      archive.open = otherReports.some(report => report.rows.includes(focusRow));
      archive.append(node('summary', '', text.records));
      for (const report of otherReports) {
        // The enclosing summary already supplies the archive heading.
        reportSection(archive, '', [report], focusRow);
      }
      content.append(archive);
    }
    if (!all.length) content.append(node('p', 'arena-empty', text.noReports));
    if (org.plans.length) {
      const plans = node('details', 'arena-report');
      plans.append(node('summary', '', text.plans));
      const list = node('ul', 'arena-report-list');
      for (const plan of org.plans) {
        const item = node('li');
        const family = plan.family === 'total' ? '' : ' · ' + plan.family;
        const fact = node('div');
        fact.append(node('strong', '', metricName(plan.metric) + family), node('span', 'arena-value', planValue(plan)));
        item.append(fact);
        const issued = text.planIssue + ' ' + date(plan.issued);
        // A December boundary is the encoded horizon when an issuer names only a year.
        const target = plan.end ? ' · ' + text.planTarget + ' ' + (
          plan.end.endsWith('-12-31') ? plan.end.slice(0, 4) : date(plan.end)
        ) : '';
        item.append(node('p', 'arena-context', issued + target));
        if (plan.qualification) item.append(node('p', 'arena-context', plan.qualification));
        item.append(source(plan.source));
        if (plan.source.locator) item.append(node('span', 'arena-context', plan.source.locator));
        list.append(item);
      }
      plans.append(list);
      content.append(plans);
    }
    for (const gap of org.missing || []) {
      const note = node('details', 'arena-report');
      note.append(node('summary', '', text.segmentMetricMissing), node('p', 'arena-context', gap.reason));
      const links = node('ul', 'arena-report-list');
      for (const evidence of gap.sources) {
        const item = node('li');
        item.append(source(evidence), node('span', 'arena-context', evidence.locator));
        links.append(item);
      }
      note.append(links);
      content.append(note);
    }
    if (org.sources.length) {
      content.append(node('h3', '', text.sources));
      const sources = node('ul', 'arena-report-list');
      for (const evidence of org.sources) {
        const row = node('li');
        row.append(source(evidence));
        sources.append(row);
      }
      content.append(sources);
    }
    setUrl(org);
    dialog.showModal();
    close.focus();
    dialog.addEventListener('close', () => {
      setUrl();
      if (trigger?.isConnected) trigger.focus();
    }, { once: true });
  }

  get('as-of').textContent = interpolate(text.dataAsOf, { date: date(data.asOf) });
  makeTabs();
  buildSearch();
  renderRoster();
  renderControls();
  renderComparison();
  layout.hidden = false;
  status.hidden = true;
  if (requested) openCard(requested);
}
