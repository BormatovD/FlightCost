const probe = new URL(location.href).searchParams.getAll('probe').includes('dev') ? '?probe=dev' : '';
const base = document.querySelector('#arena');
const lang = document.documentElement.lang;
const status = document.querySelector('#arena-status');
const layout = document.querySelector('#arena-layout');

try {
  const [{ default: copy }, model, { drawTrend }, { renderProfile }, response] = await Promise.all([
    import('./arena-copy.js' + probe), import('./arena-model.js' + probe), import('./arena-chart.js' + probe),
    import('./arena-profile.js' + probe), fetch('/arena-data.json' + probe),
  ]);
  if (!response.ok) throw new Error('Arena data request failed: ' + response.status);
  const data = await response.json();
  if (data.schema !== 1) throw new Error('Unsupported Arena data schema');
  initialize(copy[lang], model, drawTrend, renderProfile, data);
} catch (error) {
  console.error(error);
  status.textContent = {
    ru: 'Не удалось загрузить данные. Обновите страницу.',
    en: 'Could not load the data. Reload the page.',
    de: 'Daten konnten nicht geladen werden. Laden Sie die Seite neu.',
  }[lang];
}

function initialize(text, { defaults, annualComparison, annualRows, companyReports, euroConverter, historyTrend,
  quarterComparison, quarterIndex, quarterRows }, drawTrend, renderProfile, data) {
  const get = id => base.querySelector('#arena-' + id);
  const orgs = new Map(data.organizations.map(org => [org.id, org]));
  const nameOf = org => org.names?.[lang] || org.name;
  const categoryKeys = Object.keys(defaults);
  const tabs = [...categoryKeys, 'aircraft'];
  const categories = new Map(categoryKeys.map(key => [key,
    data.organizations.filter(org => org.category === key).sort((a, b) => nameOf(a).localeCompare(nameOf(b), lang)),
  ]));
  const views = Object.fromEntries(categoryKeys.map(key => [key, {
    selected: new Set(defaults[key].ids.filter(id => orgs.has(id))),
    search: '', metric: defaults[key].metrics[0], reference: 'median', currency: 'eur', cadence: 'year',
  }]));
  const params = new URL(location.href).searchParams;
  const requested = orgs.get(params.get('org'));
  let section = requested?.category || (tabs.includes(params.get('tab')) ? params.get('tab') : 'airlines');
  let aircraftMount;
  const view = () => views[section];
  const selection = () => [...view().selected].map(id => orgs.get(id));
  const dialog = get('card');
  const trendTitle = get('trend-title').textContent;
  const dateFormat = new Intl.DateTimeFormat(lang, { dateStyle: 'medium', timeZone: 'UTC' });
  const abbreviated = new Intl.NumberFormat(lang, { notation: 'compact', maximumFractionDigits: 1 });
  const decimal = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 });
  const rateFormat = new Intl.NumberFormat(lang, { maximumFractionDigits: 6 });
  const convertToEur = euroConverter(data.exchangeRates || []);
  const date = iso => iso ? dateFormat.format(new Date(iso + 'T00:00:00Z')) : '';
  const interpolate = (template, values) => template.replace(/\{(\w+)\}/g, (match, key) => values[key] ?? match);
  const metricName = (key, category = section) => category === 'manufacturers' && key === 'ebitda'
    ? text.calculatedEbitda : text.metrics[key] || key;
  const unitOf = row => row.unit === 'currency_per_ask'
    ? row.currency + text.units.perAsk : row.currency || text.units[row.unit] || '';
  const format = (value, row, delta = false, separator = '\u00a0') => {
    const result = Math.abs(value) >= 1e6 ? abbreviated.format(value) : decimal.format(value);
    const sign = delta && value > 0 ? '+' : '';
    const unit = delta && row.unit === 'percent' ? text.units.percentagePoints : unitOf(row);
    return [sign + result, unit].filter(Boolean).join(separator);
  };
  const period = row => row.start && row.start !== row.end
    ? interpolate(text.periodRange, { start: date(row.start), end: date(row.end) })
    : interpolate(text.yearEnd, { date: date(row.end) });
  const fiscalPeriod = row => row.start
    ? interpolate(text.fiscalDates, { year: row.end.slice(0, 4), period: period(row) })
    : period(row);
  const quarterLabel = slot => interpolate(text.quarterLabel, { quarter: slot % 4 + 1, year: Math.floor(slot / 4) });
  const shortPeriod = row => row.period === 'quarter' ? quarterLabel(quarterIndex(row.end))
    : interpolate(text.fiscalLabel, { year: row.end.slice(0, 4) });
  const reportPeriod = row => row.period === 'quarter'
    ? `${quarterLabel(quarterIndex(row.end))} · ${period(row)}` : fiscalPeriod(row);
  const exchangeNote = row => interpolate(text.exchangeNote, {
    amount: format(row.reported.value, row.reported), rate: rateFormat.format(row.fx.perEur), currency: row.reported.currency,
  });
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
    renderSection();
  }

  function renderSection() {
    const aircraft = get('aircraft');
    const showAircraft = section === 'aircraft';
    layout.hidden = showAircraft;
    aircraft.hidden = !showAircraft;
    get('as-of').hidden = showAircraft;
    if (showAircraft) {
      aircraftMount ||= import('./arena-aircraft.js' + probe)
        .then(({ mountAircraftArena }) => mountAircraftArena(aircraft, { lang, probe }))
        .catch(error => {
          console.error(error);
          aircraft.replaceChildren(node('p', 'arena-empty', text.dataError));
          aircraftMount = null;
        });
      return;
    }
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
    for (const key of tabs) {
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
    if (!view().selected.has(view().reference)) view().reference = 'median';
    const benchmark = selectField(text.referenceLabel, [
      ['median', text.medianLabel], ...orgList.map(org => [org.id, nameOf(org)]),
    ], view().reference, value => { view().reference = value; });
    benchmark.querySelector('select').disabled = orgList.length < 2;
    const currency = selectField(text.selectCurrency, [['eur', text.currencyEur], ['reported', text.currencyReported]],
      view().currency, value => { view().currency = value; });
    const cadence = selectField(text.cadence, [['year', text.annualCadence], ['quarter', text.quarterCadence]],
      view().cadence, value => { view().cadence = value; });
    currency.id = 'arena-currency';
    get('controls').replaceChildren(cadence, benchmark, currency);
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

  function renderDownload(orgList, reports) {
    const category = section;
    const currentView = view();
    const status = node('span', 'arena-context');
    status.setAttribute('role', 'status');
    const download = button('arena-download', text.downloadXlsx, async () => {
      const { metric, cadence, currency, reference } = currentView;
      download.disabled = true;
      status.textContent = text.exportWorking;
      try {
        const [{ industryExportSheets }, { downloadArenaXlsx }] = await Promise.all([
          import('./arena-export-data.js' + probe), import('./arena-export.js' + probe),
        ]);
        const sheets = industryExportSheets({
          lang, text, data, organizations: categories.get(category), selected: orgList, reports,
          activeMetric: metric, cadence, currency,
          reference: reference === 'median' ? text.medianLabel : nameOf(orgs.get(reference)),
          nameOf, metricName: key => metricName(key, category), historyTrend,
        });
        await downloadArenaXlsx(category, sheets, probe);
        status.textContent = '';
      } catch (error) {
        console.error(error);
        status.textContent = error.code === 'compression_unavailable' ? text.exportCompression : text.exportFailed;
      } finally {
        download.disabled = false;
      }
    });
    get('export').replaceChildren(download, status);
  }

  function renderComparison() {
    const orgList = selection();
    const panel = get('comparison');
    const currentView = view();
    const wantsQuarters = currentView.cadence === 'quarter';
    const reports = defaults[section].metrics.map(metric => {
      const annualOnly = wantsQuarters ? orgList.filter(org => !quarterRows(org, metric).length) : [];
      const quarterly = wantsQuarters && annualOnly.length < orgList.length;
      const canConvert = (quarterly ? annualOnly : orgList)
        .some(org => annualRows(org, metric).some(row => convertToEur(row) !== row));
      const convert = canConvert && currentView.currency === 'eur' ? convertToEur : undefined;
      const compare = quarterly ? quarterComparison : annualComparison;
      const comparison = compare(orgList, metric, currentView.reference, convert);
      const slot = quarterly ? comparison.quarter : comparison.year;
      return { metric, slot, comparison, quarterly, annualOnly, canConvert, convert, annualFallback: wantsQuarters && !quarterly };
    }).filter(report => report.slot);
    get('currency').hidden = !reports.some(report => report.canConvert);
    renderDownload(orgList, reports);
    if (!reports.length) {
      panel.replaceChildren(node('p', 'arena-empty', orgList.length ? text.noMetric : text.pickTwo));
      get('trend-title').textContent = trendTitle;
      get('years').textContent = '';
      get('trend').replaceChildren(node('p', 'arena-empty', text.insufficientTrend));
      return;
    }

    const frame = node('div', 'arena-industry-comparison');
    const table = node('table', 'arena-industry-table');
    table.setAttribute('aria-labelledby', 'arena-compare-title');
    table.setAttribute('role', 'table');
    const columns = node('colgroup');
    columns.append(node('col', 'arena-industry-label-column'), ...orgList.map(() => node('col')));
    const head = node('thead');
    head.setAttribute('role', 'rowgroup');
    const header = node('tr');
    header.setAttribute('role', 'row');
    const corner = node('th', '', text.metricLabel);
    corner.scope = 'col';
    corner.setAttribute('role', 'columnheader');
    header.append(corner);
    for (const org of orgList) {
      const heading = node('th');
      heading.scope = 'col';
      heading.setAttribute('role', 'columnheader');
      heading.append(button('arena-org', nameOf(org), event => {
        const row = active.comparison.items.find(item => item.org === org)?.row;
        openCard(org, event.currentTarget, row);
      }));
      header.append(heading);
    }
    head.append(header);

    const body = node('tbody');
    body.setAttribute('role', 'rowgroup');
    const rows = new Map();
    const context = node('div', 'arena-industry-context');
    const notes = node('details', 'arena-industry-sources');
    const sources = node('ul');
    notes.open = panel.querySelector('.arena-industry-sources')?.open || false;
    notes.append(node('summary', '', text.comparisonSources), sources);
    let active = reports.find(report => report.metric === currentView.metric) || reports[0];
    for (const report of reports) {
      const { metric, comparison } = report;
      const row = node('tr');
      row.setAttribute('role', 'row');
      row.dataset.metric = metric;
      const heading = node('th');
      heading.scope = 'row';
      heading.setAttribute('role', 'rowheader');
      const metricButton = button('arena-industry-metric', metricName(metric), () => choose(report));
      metricButton.setAttribute('aria-controls', 'arena-trend');
      if (comparison.exactPeriod) {
        const example = comparison.items.find(item => item.row).row;
        metricButton.append(node('span', 'arena-context arena-industry-period', shortPeriod(example)));
      }
      heading.append(metricButton);
      row.append(heading);
      for (const { org, row: observed, display, delta, annualFallback } of comparison.items) {
        const cell = node('td');
        cell.setAttribute('role', 'cell');
        const organization = node('span', 'arena-industry-mobile-org', nameOf(org));
        organization.setAttribute('aria-hidden', 'true');
        cell.append(organization);
        if (observed) {
          cell.append(node('strong', 'arena-industry-value', format(display.value, display, false, ' ')));
          if (annualFallback || !comparison.exactPeriod) {
            cell.append(node('span', 'arena-context arena-industry-period', shortPeriod(observed)));
          }
          if (delta !== null) cell.append(node('span', 'arena-delta arena-industry-delta', format(delta, display, true, ' ')));
          cell.title = reportPeriod(observed);
        } else {
          const gap = node('span', 'arena-context', '—');
          gap.setAttribute('aria-label', text.missing);
          cell.append(gap);
        }
        row.append(cell);
      }
      row.addEventListener('click', event => {
        if (!event.target.closest('button')) choose(report);
      });
      body.append(row);
      rows.set(metric, { row, metricButton });
    }
    table.append(columns, head, body);
    frame.append(table);
    panel.replaceChildren(frame, context, notes);
    choose(active);

    function choose(report) {
      active = report;
      currentView.metric = report.metric;
      for (const [metric, { row, metricButton }] of rows) {
        const selected = metric === report.metric;
        row.classList.toggle('is-selected', selected);
        metricButton.setAttribute('aria-pressed', String(selected));
      }
      renderComparisonContext(context, sources, report);
      get('trend-title').textContent = `${trendTitle} · ${metricName(report.metric)}`;
      get('years').textContent = '';
      get('trend').replaceChildren();
      renderHistory(report.metric, orgList, report.quarterly, report.annualOnly, report.convert);
    }
  }

  function renderComparisonContext(context, sources, { metric, slot, comparison, quarterly, convert, annualFallback }) {
    context.replaceChildren();
    sources.replaceChildren();
    if (annualFallback) context.append(node('p', 'arena-caption', text.noQuarterData));
    if (comparison.baseline) {
      const isMedian = view().reference === 'median';
      const name = isMedian ? '' : nameOf(orgs.get(view().reference));
      const row = comparison.items.find(item => item.delta !== null).display;
      const values = { name, count: comparison.baseline.count, value: format(comparison.baseline.value, row) };
      context.append(node('p', 'arena-caption', interpolate(isMedian ? text.medianBasis : text.basis, values)));
    } else if (comparison.items.length >= 2) {
      const noShared = quarterly ? text.noSharedQuarter : text.noSharedYear;
      context.append(node('p', 'arena-caption', comparison.latestAvailable ? noShared : text.noDelta));
    }
    const caveat = metricCaveat(metric);
    if (caveat) context.append(node('p', 'arena-caption', caveat));

    for (const { org, row, display, delta, outsideWindow, annualFallback: yearly } of comparison.items) {
      const item = node('li');
      item.append(node('strong', '', nameOf(org)));
      if (row) {
        item.append(node('span', 'arena-context', reportPeriod(row)));
        if (yearly) item.append(node('span', 'arena-context', text.annualOnly));
        else if (delta === null && comparison.items.length >= 2) {
          const note = outsideWindow && !comparison.latestAvailable
            ? (quarterly ? text.outsideQuarter : text.outsideYear) : text.notComparable;
          item.append(node('span', 'arena-context', note));
        }
        if (display.fx) {
          const exchangeSource = source({ ...display.fx.source, title: text.exchangeSource });
          exchangeSource.title = display.fx.source.title + ' · ' + display.fx.source.locator;
          const detail = node('span', 'arena-context', exchangeNote(display));
          detail.append(' · ', exchangeSource);
          item.append(detail);
        } else if (convert && row.currency && row.currency !== 'EUR') {
          item.append(node('span', 'arena-context', text.exchangeUnavailable));
        }
        item.append(source(row.source));
      } else {
        const gap = !quarterly && org.missing?.find(entry => entry.metrics.includes(metric) && entry.years.includes(slot));
        item.append(node('span', 'arena-context', gap ? text.segmentMetricMissing : text.missing));
        if (gap?.sources.length) item.append(source(gap.sources[0]));
      }
      sources.append(item);
    }
  }

  function renderHistory(metric, orgList, quarterly, annualOnly, convert) {
    const chart = get('trend');
    const trend = historyTrend(orgList, metric, quarterly ? 'quarter' : 'year', convert);
    const formatPeriod = quarterly ? quarterLabel : String;
    if (trend.years.length) {
      get('years').textContent = interpolate(quarterly ? text.quarterChartWindow : text.chartWindow,
        { start: formatPeriod(trend.years[0]), end: formatPeriod(trend.years.at(-1)) });
    }
    renderTrend(chart, metric, trend, formatPeriod);
    const annualNames = annualOnly.filter(org => annualRows(org, metric).length).map(nameOf);
    if (quarterly && annualNames.length) chart.append(node('p', 'arena-trend-caption',
      interpolate(text.chartAnnualOnly, { names: annualNames.join(', ') })));
    if (trend.series.length) chart.append(node('p', 'arena-trend-caption', text.chartGaps));
  }

  function renderTrend(chart, metric, trend, formatPeriod) {
    const { years, series, mode, mixedDefinitions, missingBases, commonBase } = trend;
    const indexed = mode === 'index';
    if (series.length) {
      const plot = node('div', 'arena-chart-panel');
      const traces = series.map(({ org, points, base }) => ({
        name: base && commonBase === undefined
          ? interpolate(text.chartSeriesBase, { name: nameOf(org), period: formatPeriod(base.year) }) : nameOf(org),
        points: points.map(({ year, value, row, continuity }) => ({
          year, value, series: continuity,
          label: [indexed && `${text.chartIndexLabel} ${decimal.format(value)}`, format(row.value, row),
            reportPeriod(row), row.fx && exchangeNote(row), mixedDefinitions && row.definition, mixedDefinitions && row.scope]
            .filter(Boolean).join(' · '),
        })),
      }));
      drawTrend(plot, {
        title: metricName(metric), unit: indexed ? text.chartIndexAxis : unitOf(trend), baseline: indexed ? 100 : 0,
        years, series: traces, formatTick: value => Math.abs(value) >= 1e6 ? abbreviated.format(value) : decimal.format(value),
        legendLabel: text.trendLegend, formatPeriod,
      });
      chart.append(plot);
    }
    if (!series.some(({ points }) => points.length >= 2)) {
      chart.append(node('p', 'arena-empty', text.insufficientTrend));
    }
    if (indexed) {
      const detail = commonBase === undefined ? text.chartIndexSeparateBases
        : interpolate(text.chartIndexCommonBase, { period: formatPeriod(commonBase) });
      chart.append(node('p', 'arena-trend-caption', `${text.chartIndexNote} ${detail}`));
    }
    if (mode === 'reported') {
      chart.append(node('p', 'arena-trend-caption', text.exchangeTrendUnavailable));
    }
    if (mixedDefinitions) chart.append(node('p', 'arena-trend-caption', text.chartMixedDefinitions));
    if (missingBases) chart.append(node('p', 'arena-trend-caption', text.chartIndexMissingBase));
  }

  function openCard(org, trigger, focusRow) {
    const close = renderProfile(get('card-content'), org, {
      title: nameOf(org), close: () => dialog.close(), text, lang, metricName, format,
      period, date, companyReports, source, focusRow,
    });
    setUrl(org);
    dialog.showModal();
    dialog.scrollTop = 0;
    close.focus();
    dialog.addEventListener('close', () => {
      setUrl();
      if (trigger?.isConnected) trigger.focus();
    }, { once: true });
  }

  get('as-of').textContent = interpolate(text.dataAsOf, { date: date(data.asOf) });
  makeTabs();
  renderSection();
  status.hidden = true;
  if (requested) openCard(requested);
}
