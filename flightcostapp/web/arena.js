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
  const dateFormat = new Intl.DateTimeFormat(lang, { dateStyle: 'medium', timeZone: 'UTC' });
  const abbreviated = new Intl.NumberFormat(lang, { notation: 'compact', maximumFractionDigits: 1 });
  const decimal = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 });
  const rateFormat = new Intl.NumberFormat(lang, { maximumFractionDigits: 6 });
  const convertToEur = euroConverter(data.exchangeRates || []);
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
  const fiscalPeriod = row => row.start
    ? interpolate(text.fiscalDates, { year: row.end.slice(0, 4), period: period(row) })
    : period(row);
  const quarterLabel = slot => interpolate(text.quarterLabel, { quarter: slot % 4 + 1, year: Math.floor(slot / 4) });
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
    const hasMetric = (org, metric) => annualRows(org, metric).length || quarterRows(org, metric).length;
    const metrics = defaults[section].metrics.filter(metric => categories.get(section).some(org => hasMetric(org, metric)));
    if (!orgList.some(org => hasMetric(org, view().metric))) {
      view().metric = metrics.find(metric => orgList.some(org => hasMetric(org, metric))) || view().metric;
    }
    if (!view().selected.has(view().reference)) view().reference = 'median';
    const measure = selectField(text.metricLabel, metrics.map(key => [key, metricName(key)]),
      view().metric, value => { view().metric = value; });
    const benchmark = selectField(text.referenceLabel, [
      ['median', text.medianLabel], ...orgList.map(org => [org.id, nameOf(org)]),
    ], view().reference, value => { view().reference = value; });
    benchmark.querySelector('select').disabled = orgList.length < 2;
    const currency = selectField(text.selectCurrency, [['eur', text.currencyEur], ['reported', text.currencyReported]],
      view().currency, value => { view().currency = value; });
    const cadence = selectField(text.cadence, [['year', text.annualCadence], ['quarter', text.quarterCadence]],
      view().cadence, value => { view().cadence = value; });
    currency.id = 'arena-currency';
    get('controls').replaceChildren(measure, cadence, benchmark, currency);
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
    const metric = view().metric;
    const wantsQuarters = view().cadence === 'quarter';
    const annualOnly = wantsQuarters ? orgList.filter(org => !quarterRows(org, metric).length) : [];
    const quarterly = wantsQuarters && annualOnly.length < orgList.length;
    const annualFallback = wantsQuarters && !quarterly;
    get('compare-title').textContent = quarterly ? text.quarterComparison : text.annualComparison;
    const currencyField = get('currency');
    const canConvert = (quarterly ? annualOnly : orgList)
      .some(org => annualRows(org, metric).some(row => convertToEur(row) !== row));
    currencyField.hidden = !canConvert;
    const useEuro = canConvert && view().currency === 'eur';
    const convert = useEuro ? convertToEur : undefined;
    if (!orgList.length) {
      panel.replaceChildren(node('p', 'arena-empty', text.pickTwo));
      get('trend').append(node('p', 'arena-empty', text.insufficientTrend));
      return;
    }
    const compare = quarterly ? quarterComparison : annualComparison;
    const comparison = compare(orgList, metric, view().reference, convert);
    const slot = quarterly ? comparison.quarter : comparison.year;
    if (!slot) {
      panel.replaceChildren(node('p', 'arena-empty', text.noMetric));
      get('trend').append(node('p', 'arena-empty', text.insufficientTrend));
      return;
    }
    if (!comparison.latestAvailable) {
      if (quarterly) {
        get('period').textContent = quarterLabel(slot)
          + (comparison.exactPeriod ? ` · ${period(comparison.exactPeriod)}` : '');
      } else {
        get('period').textContent = comparison.exactPeriod ? fiscalPeriod(comparison.exactPeriod)
          : interpolate(text.fiscalWindow, { year: slot });
      }
    }

    const grid = node('div', 'arena-comparison-grid');
    for (const { org, row, display, delta, outsideWindow, annualFallback: yearly } of comparison.items) {
      const card = node('article', 'arena-comparison-item');
      card.append(button('arena-org', nameOf(org), event => openCard(org, event.currentTarget, row)));
      if (row) {
        card.append(node('strong', 'arena-value fc-kpi-number', format(display.value, display)));
        if (yearly) card.append(node('span', 'arena-context', text.annualOnly));
        else if (delta !== null) card.append(node('span', 'arena-delta', format(delta, display, true)));
        else if (comparison.items.length >= 2) {
          const note = outsideWindow && !comparison.latestAvailable
            ? (quarterly ? text.outsideQuarter : text.outsideYear) : text.notComparable;
          card.append(node('span', 'arena-context', note));
        }
        if (yearly || !comparison.exactPeriod) card.append(node('span', 'arena-context', reportPeriod(row)));
        if (display.fx) {
          const exchangeSource = source({ ...display.fx.source, title: text.exchangeSource });
          exchangeSource.title = display.fx.source.title + ' · ' + display.fx.source.locator;
          const detail = node('span', 'arena-context', exchangeNote(display));
          detail.append(' · ', exchangeSource);
          card.append(detail);
        } else if (useEuro && row.currency && row.currency !== 'EUR') {
          card.append(node('span', 'arena-context', text.exchangeUnavailable));
        }
        card.append(source(row.source));
      } else {
        const gap = !quarterly && org.missing?.find(item => item.metrics.includes(metric) && item.years.includes(slot));
        const label = gap ? text.segmentMetricMissing : text.missing;
        card.append(node('span', 'arena-context', label));
        if (gap?.sources.length) card.append(source(gap.sources[0]));
      }
      grid.append(card);
    }
    panel.replaceChildren(grid);
    if (annualFallback) panel.append(node('p', 'arena-caption', text.noQuarterData));
    if (comparison.baseline) {
      const isMedian = view().reference === 'median';
      const name = isMedian ? '' : nameOf(orgs.get(view().reference));
      const row = comparison.items.find(item => item.delta !== null).display;
      const values = { name, count: comparison.baseline.count, value: format(comparison.baseline.value, row) };
      panel.append(node('p', 'arena-caption', interpolate(isMedian ? text.medianBasis : text.basis, values)));
    } else if (orgList.length >= 2) {
      const noShared = quarterly ? text.noSharedQuarter : text.noSharedYear;
      panel.append(node('p', 'arena-caption', comparison.latestAvailable ? noShared : text.noDelta));
    }
    const caveat = metricCaveat(metric);
    if (caveat) panel.append(node('p', 'arena-caption', caveat));
    renderHistory(metric, orgList, quarterly, annualOnly, convert);
  }

  function renderHistory(metric, orgList, quarterly, annualOnly, convert) {
    const chart = get('trend');
    const main = historyTrend(orgList, metric, quarterly ? 'quarter' : 'year', convert);
    const formatPeriod = quarterly ? quarterLabel : String;
    if (main.years.length) {
      get('years').textContent = interpolate(quarterly ? text.quarterChartWindow : text.chartWindow,
        { start: formatPeriod(main.years[0]), end: formatPeriod(main.years.at(-1)) });
    }
    renderTrend(chart, metric, main, convert, formatPeriod);
    if (quarterly && annualOnly.length) {
      const annual = historyTrend(annualOnly, metric, 'year', convert);
      if (annual.groups.length) {
        chart.append(node('h3', 'arena-fallback-title', text.annualOnly));
        renderTrend(chart, metric, annual, convert, String);
      }
    }
    chart.append(node('p', 'arena-trend-caption', text.chartGaps));
  }

  function renderTrend(chart, metric, { years, groups }, convert, formatPeriod) {
    const allSeries = groups.flatMap(group => group.series);
    if (!allSeries.some(series => series.points.length >= 2)) {
      chart.append(node('p', 'arena-empty', text.insufficientTrend));
    }
    for (const group of groups) {
      const plot = node('div', 'arena-chart-panel');
      const series = group.series.map(({ org, points }) => ({
        name: nameOf(org),
        points: points.map(({ year: pointYear, row }) => ({
          year: pointYear, value: row.value,
          label: [format(row.value, row), reportPeriod(row), row.fx && exchangeNote(row)].filter(Boolean).join(' · '),
          series: row.series,
        })),
      }));
      drawTrend(plot, {
        title: metricName(metric), unit: unitOf(group),
        years, series, formatTick: value => Math.abs(value) >= 1e6 ? abbreviated.format(value) : decimal.format(value),
        legendLabel: text.trendLegend, formatPeriod,
      });
      chart.append(plot);
    }
    if (convert && groups.some(group => group.currency && group.currency !== 'EUR')) {
      chart.append(node('p', 'arena-trend-caption', text.exchangeTrendUnavailable));
    }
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
