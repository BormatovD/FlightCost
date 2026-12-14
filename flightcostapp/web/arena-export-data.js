function sheet(name, columns, rows) {
  return {
    name,
    headers: columns.map(column => Array.isArray(column) ? column[0] : column),
    rows: rows.map(row => row.map(value => value ?? null)),
    date_columns: columns.flatMap((column, i) => Array.isArray(column) && column[1] === 'date' ? [i] : []),
    url_columns: columns.flatMap((column, i) => Array.isArray(column) && column[1] === 'url' ? [i] : []),
  };
}

export function industryExportSheets({
  lang, text, data, organizations, selected, reports, activeMetric, cadence, currency, reference,
  nameOf, metricName, historyTrend,
}) {
  const l = (ru, en, de) => ({ ru, en, de })[lang] || en;
  const h = {
    organization: l('Организация', 'Organisation', 'Organisation'),
    id: l('Код организации', 'Organisation ID', 'Organisations-ID'),
    metric: text.metricLabel,
    metricId: l('Код показателя', 'Metric ID', 'Kennzahl-ID'),
    value: l('Значение', 'Value', 'Wert'),
    unit: l('Единица', 'Unit', 'Einheit'),
    currency: l('Валюта', 'Currency', 'Währung'),
    start: [l('Начало периода', 'Period start', 'Zeitraumbeginn'), 'date'],
    end: [l('Конец периода', 'Period end', 'Zeitraumende'), 'date'],
    family: l('Семейство', 'Family', 'Familie'),
    scope: text.scope,
    series: l('Ряд отчётности', 'Reporting series', 'Berichtsreihe'),
    method: l('Код сопоставимости', 'Comparability key', 'Vergleichsschlüssel'),
    definition: l('Определение показателя', 'Metric definition', 'Kennzahlendefinition'),
    note: l('Примечание', 'Note', 'Anmerkung'),
    source: l('№ источника', 'Source no.', 'Quellennr.'),
    title: l('Источник', 'Source', 'Quelle'),
    locator: l('Раздел источника', 'Source locator', 'Fundstelle'),
    url: [l('Ссылка на источник', 'Source link', 'Quellenlink'), 'url'],
    rate: l('Валюты отчёта за EUR', 'Reporting currency per EUR', 'Berichtswährung je EUR'),
  };
  const category = organizations[0]?.category;
  const active = reports.find(report => report.metric === activeMetric) || reports[0];
  const activeTrend = active && historyTrend(selected, active.metric, active.quarterly ? 'quarter' : 'year', active.convert);
  const sourceRows = [];
  const sourceNumbers = new Map();
  const sourceNumber = source => {
    if (!source?.url) return null;
    const fields = [source.title, source.locator, source.url];
    const key = JSON.stringify(fields);
    if (!sourceNumbers.has(key)) {
      const number = sourceRows.length + 1;
      sourceRows.push([number, ...fields]);
      sourceNumbers.set(key, number);
    }
    return sourceNumbers.get(key);
  };
  const sourceRefs = sources => (sources || []).map(sourceNumber).filter(Boolean).join(', ') || null;
  const sourceLink = source => [sourceNumber(source), source?.url];
  const reportingRows = [];
  const reportingNumbers = new Map();
  const reportingNumber = row => {
    if (!row.scope && !row.series) return null;
    const key = JSON.stringify([row.scope, row.series]);
    if (!reportingNumbers.has(key)) {
      const number = reportingRows.length + 1;
      reportingRows.push([number, row.scope, row.series]);
      reportingNumbers.set(key, number);
    }
    return reportingNumbers.get(key);
  };
  const rowUnit = row => row && (row.unit === 'currency_per_ask' ? text.units.perAsk.replace(/^\//, '')
    : row.unit === 'currency' ? null : text.units[row.unit] || row.unit);
  const deltaUnit = row => row.unit === 'percent' ? text.units.percentagePoints
    : row.unit === 'currency_per_ask' ? `${row.currency}${text.units.perAsk}` : rowUnit(row) || row.currency;
  const periodLabel = (slot, quarterly) => quarterly
    ? text.quarterLabel.replace('{quarter}', slot % 4 + 1).replace('{year}', Math.floor(slot / 4)) : slot;
  const displayFields = row => [row?.value, rowUnit(row), row?.currency];
  const rateFields = row => [row?.fx?.perEur, sourceNumber(row?.fx?.source)];
  const reportedFields = row => [row?.reported?.value, row?.reported?.currency, ...rateFields(row)];
  const displayed = [h.value, h.unit, h.currency];
  const evidence = [h.source, h.url];
  const reported = [l('Значение в отчёте', 'Reported value', 'Berichtswert'), text.currencyReported,
    h.rate, l('№ источника курса', 'FX source no.', 'Wechselkurs-Quellennr.')];
  const pointPeriod = l('Период на графике', 'Chart period', 'Diagrammzeitraum');
  const reportingRef = l('№ границ отчётности', 'Reporting scope no.', 'Berichtsumfang-Nr.');

  function metricNote(metric) {
    if (category === 'manufacturers') {
      return ({ deliveries: text.oemDeliveryCaveat, backlog: text.backlogCaveat, ebitda: text.oemEbitdaCaveat })[metric]
        || text.oemFinanceCaveat;
    }
    if (metric === 'load_factor') return text.loadFactorDefinition;
    if (category === 'airlines' && metric === 'operating_margin') return text.operatingMarginDefinition;
    return null;
  }

  const settings = sheet(l('Параметры', 'Settings', 'Einstellungen'), [
    l('Параметр', 'Setting', 'Einstellung'), h.value, [l('Дата', 'Date', 'Datum'), 'date'],
  ], [
    [l('Категория', 'Category', 'Kategorie'), text.categories[category]],
    [l('Данные на дату', 'Data as of', 'Datenstand'), null, data.asOf],
    [text.cadence, cadence === 'quarter' ? text.quarterCadence : text.annualCadence],
    [text.selectCurrency, currency === 'eur' ? text.currencyEur : text.currencyReported],
    [text.referenceLabel, reference],
    [l('Выбранные организации', 'Selected organisations', 'Ausgewählte Organisationen'), selected.map(nameOf).join(', ') || null],
    [l('Показатель графика', 'Chart metric', 'Diagrammkennzahl'), active ? metricName(active.metric) : null],
    [l('Разрывы графика', 'Chart breaks', 'Diagrammunterbrechungen'), text.chartGaps],
    ...(activeTrend?.mode === 'index' ? [[text.chartIndexLabel, text.chartIndexNote]] : []),
    ...(activeTrend?.mode === 'reported' ? [[h.currency, text.exchangeTrendUnavailable]] : []),
    ...(activeTrend?.mixedDefinitions ? [[h.method, text.chartMixedDefinitions]] : []),
    ...(!reports.length ? [[h.note, selected.length ? text.noMetric : text.pickTwo]] : []),
  ].map(([label, value, date]) => [label, value, date]));

  const comparisonRows = [];
  for (const { metric, slot, comparison, quarterly, annualFallback, convert } of reports) {
    const reportNotes = [
      annualFallback && text.noQuarterData,
      !comparison.baseline && comparison.items.length >= 2 && (comparison.latestAvailable
        ? (quarterly ? text.noSharedQuarter : text.noSharedYear) : text.noDelta),
      metricNote(metric),
    ];
    for (const item of comparison.items) {
      const { org, row, display, delta, outsideWindow } = item;
      const gap = !row && !quarterly && org.missing?.find(entry => entry.metrics.includes(metric) && entry.years.includes(slot));
      const baseline = delta === null ? null : comparison.baseline;
      let note;
      if (!row) note = gap ? text.segmentMetricMissing : text.missing;
      else if (item.annualFallback) note = text.annualOnly;
      else if (delta === null && comparison.items.length >= 2) {
        note = outsideWindow && !comparison.latestAvailable ? (quarterly ? text.outsideQuarter : text.outsideYear)
          : text.notComparable;
      }
      const missingRate = convert && row?.currency && row.currency !== 'EUR' && !display?.fx;
      comparisonRows.push([
        metricName(metric), nameOf(org), org.id, periodLabel(slot, quarterly), text.periodKinds[row?.period] || row?.period,
        row?.start, row?.end, ...displayFields(display), delta,
        baseline ? deltaUnit(display) : null,
        baseline?.value, baseline?.count, ...reportedFields(display),
        [note, missingRate && text.exchangeUnavailable, ...reportNotes].filter(Boolean).join(' · ') || null,
        ...sourceLink(row?.source || gap?.sources?.[0]),
      ]);
    }
  }
  const comparison = sheet(l('Сравнение', 'Comparison', 'Vergleich'), [
    h.metric, h.organization, h.id, l('Период сравнения', 'Comparison period', 'Vergleichszeitraum'), text.cadence,
    h.start, h.end, ...displayed, l('Отклонение', 'Difference', 'Abweichung'),
    l('Единица отклонения', 'Difference unit', 'Einheit der Abweichung'),
    l('Значение бенчмарка', 'Benchmark value', 'Vergleichswert'),
    l('Сопоставимых участников', 'Comparable organisations', 'Vergleichbare Organisationen'),
    ...reported, h.note, ...evidence,
  ], comparisonRows);

  const trendRows = [];
  if (activeTrend) {
    const { metric, quarterly } = active;
    const axis = activeTrend.mode === 'index' ? text.chartIndexAxis : activeTrend.unit === 'currency_per_ask'
      ? `${activeTrend.currency}${text.units.perAsk}` : activeTrend.currency || rowUnit(activeTrend);
    for (const { org, base, points } of activeTrend.series) {
      for (const { year, row, value } of points) {
        trendRows.push([metricName(metric), nameOf(org), org.id, quarterly ? text.quarterCadence : text.annualCadence,
          periodLabel(year, quarterly), row.start, row.end, ...displayFields(row), row.bench, row.series,
          ...reportedFields(row), ...sourceLink(row.source), value, axis, base?.row.end, base?.row.value]);
      }
    }
  }
  const trend = sheet(l('Данные графика', 'Chart data', 'Diagrammdaten'), [
    h.metric, h.organization, h.id, text.cadence, pointPeriod, h.start, h.end, ...displayed,
    h.method, h.series, ...reported, ...evidence,
    l('Значение на графике', 'Plotted value', 'Diagrammwert'), l('Шкала графика', 'Chart axis', 'Diagrammachse'),
    [l('Конец базового периода', 'Base period end', 'Ende des Basiszeitraums'), 'date'],
    l('Отчётное значение базы', 'Reported base value', 'Berichteter Basiswert'),
  ], trendRows);

  const observations = sheet(l('История', 'Observations', 'Beobachtungen'), [
    h.organization, h.id, h.metric, h.metricId, text.cadence, h.start, h.end, ...displayed, h.family,
    reportingRef, h.method, h.definition, l('На конец года', 'Year-end snapshot', 'Jahresendbestand'), h.source,
    l('№ дополнительных источников', 'Additional source nos.', 'Weitere Quellennrn.'),
  ], organizations.flatMap(org => (org.observations || []).map(row => [
    nameOf(org), org.id, metricName(row.metric), row.metric, text.periodKinds[row.period] || row.period,
    row.start, row.end, ...displayFields(row), row.family, reportingNumber(row), row.bench, row.definition, row.annualSnapshot,
    sourceNumber(row.source), sourceRefs(row.relatedSources),
  ])));

  const catalogue = sheet(l('Организации', 'Organisations', 'Organisationen'), [
    h.organization, h.id, l('Регион', 'Region', 'Region'), l('Вид деятельности', 'Business model', 'Geschäftsmodell'),
    h.scope, l('Наблюдений', 'Observations', 'Beobachtungen'), l('№ источников', 'Source nos.', 'Quellennrn.'),
  ], organizations.map(org => [nameOf(org), org.id, text.regions[org.region] || org.region,
    text.models[org.model] || org.model, org.scope, org.observations?.length || 0, sourceRefs(org.sources)]));

  const planStatuses = {
    initial: l('Первоначальный', 'Initial', 'Ursprünglich'), revised: l('Пересмотрен', 'Revised', 'Überarbeitet'),
    reaffirmed: l('Подтверждён', 'Reaffirmed', 'Bestätigt'),
  };
  const planPrecision = plan => text.units[plan.target_precision] || plan.target_precision || (
    !plan.start && !plan.target_start && plan.end?.endsWith('-12-31') ? l('Год', 'Year', 'Jahr') : null);
  const plans = sheet(l('Планы', 'Plans', 'Planungen'), [
    h.organization, h.id, h.metric, h.family, [text.planIssue, 'date'],
    [l('Начало целевого периода', 'Target period start', 'Beginn des Zielzeitraums'), 'date'],
    [l('Конец целевого периода', 'Target period end', 'Ende des Zielzeitraums'), 'date'],
    l('Точность даты', 'Date precision', 'Datumsgenauigkeit'), h.value,
    l('Нижняя граница', 'Lower bound', 'Untergrenze'), l('Верхняя граница', 'Upper bound', 'Obergrenze'), h.unit,
    l('Приблизительно', 'Approximate', 'Ungefähr'), l('Статус', 'Status', 'Status'), h.scope, h.note, ...evidence,
  ], organizations.flatMap(org => (org.plans || []).map(plan => [
    nameOf(org), org.id, metricName(plan.metric), plan.family, plan.issued, plan.start || plan.target_start,
    plan.end, planPrecision(plan), plan.value, plan.low, plan.high,
    text.units[plan.unit?.replace('/', '_per_')] || plan.unit, plan.approximate,
    planStatuses[plan.status] || plan.status,
    plan.scope, plan.qualification, ...sourceLink(plan.source),
  ])));

  const gaps = sheet(l('Пробелы в данных', 'Data gaps', 'Datenlücken'), [
    h.organization, h.id, h.metric, l('Год', 'Year', 'Jahr'), h.note,
    l('№ источников', 'Source nos.', 'Quellennrn.'),
  ], organizations.flatMap(org => (org.missing || []).flatMap(gap => {
    const references = sourceRefs(gap.sources);
    return gap.metrics.flatMap(metric => gap.years.map(year => [nameOf(org), org.id, metricName(metric), year, gap.reason, references]));
  })));
  const currencies = new Set(organizations.flatMap(org => (org.observations || []).map(row => row.currency)));
  const rates = sheet(l('Курсы валют', 'Exchange rates', 'Wechselkurse'), [
    h.currency, h.start, h.end, h.rate, ...evidence,
  ], (data.exchangeRates || []).filter(rate => currencies.has(rate.currency)).map(rate => [
    rate.currency, rate.start, rate.end, rate.perEur, ...sourceLink(rate.source),
  ]));
  const sources = sheet(l('Источники', 'Sources', 'Quellen'), [h.source, h.title, h.locator, h.url], sourceRows);
  const reporting = sheet(l('Границы отчётности', 'Reporting scope', 'Berichtsumfang'),
    [reportingRef, h.scope, h.series], reportingRows);
  return [comparison, trend, settings, observations, catalogue, plans, gaps, rates, reporting, sources]
    .filter(result => result.rows.length || [comparison, trend, observations].includes(result));
}
