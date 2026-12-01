const copy = {
  ru: {
    title: 'Сравнение ВС на маршруте',
    origin: 'Аэропорт вылета', destination: 'Аэропорт прилёта',
    airportHint: 'Выберите аэропорт из списка или введите код IATA либо ICAO.',
    pax: 'Пассажиров на рейс', hours: 'Блок-часов в год на одно ВС',
    types: 'Сравниваемые ВС', type: 'Тип ВС', choose: 'Выберите тип', price: 'Цена ВС, млн €',
    priceHint: 'Цены покупки в примере условные.',
    add: 'Добавить тип', remove: 'Убрать', removeType: 'Убрать тип {number}',
    settings: 'Параметры расчёта', month: 'Месяц вылета для сезонных тарифов', auto: 'По умолчанию',
    age: 'Возраст ВС для оценки ТОиР, лет',
    submit: 'Сравнить ВС', working: 'Считаем маршрут…', loading: 'Загружаем справочники…',
    export: 'Последний расчёт в XLSX', exportError: 'Не удалось скачать XLSX. Попробуйте ещё раз.',
    exportCompression: 'Для этой выгрузки нужна поддержка сжатия в браузере.',
    sheets: ['Сравнение', 'Сценарий', 'Статьи расходов'],
    unit: 'Единица', value: 'Значение', note: 'Примечание', code: 'Код', basis: 'Происхождение',
    asOf: 'Дата расчёта', greatCircle: 'Расстояние по ортодромии', constraints: 'Ограничения',
    loadUnit: '%', sourceNote: 'Примечание модели расхода', limitsNote: 'Комментарий модели по выполнимости',
    scenarioLink: 'Открыть сравнение со сценарием', costItem: 'Статья расходов', costItems: {},
    openRoute: 'Открыть расчёт маршрута',
    loadError: 'Не удалось загрузить справочники.', retry: 'Повторить',
    requestError: 'Не удалось рассчитать сравнение. Попробуйте ещё раз.',
    errors: {
      origin: 'Укажите действующий код аэропорта вылета.',
      destination: 'Укажите действующий код аэропорта прилёта, отличный от кода аэропорта вылета.',
      types: 'Выберите от двух до четырёх разных пассажирских типов ВС.',
      pax: 'Укажите целое число пассажиров больше нуля.',
      annual_hours: 'Укажите годовой налёт больше нуля и не более 8 784 блок-часов.',
      prices: 'Укажите цену больше нуля и не более 1 000 000 млн € либо оставьте поле пустым.',
      month: 'Выберите месяц из списка.', age: 'Укажите возраст от 0 до 40 лет.',
    },
    results: 'Результат сравнения', metric: 'Показатель', advantage: 'Преимущество по этому показателю',
    resultMeta: '{distance} км по ортодромии · {pax} пасс./рейс · {hours} блок-ч/год',
    annual: 'Годовые RPK на €1 млн капитала', annualUnit: 'пасс.-км/год на €1 млн',
    noPrice: 'Цена не указана', noResult: 'Выработка недоступна',
    status: 'Выполнимость', statuses: {
      ok: 'Выполним по модели', too_small: 'Недостаточно кресел',
      infeasible: 'Невыполним по модели', failed: 'Расчёт недоступен',
    },
    limit: {mtow: 'Взлётная масса', fuel_capacity: 'Вместимость баков', runway: 'Длина ВПП', no_model: 'Нет модели расхода топлива'},
    seats: 'Кресла', load: 'Заданная загрузка кресел', maxPax: 'Предел по массе, пасс.',
    priceResult: 'Цена покупки', block: 'Блок-время рейса', hour: 'ч', fuel: 'Топливо на рейс', kg: 'кг',
    flightCost: 'Себестоимость рейса', paxCost: 'Себестоимость на пассажира',
    cask: 'CASK', caskUnit: 'евроцентов/кресло-км',
    rpk: 'RPK за рейс', rpkUnit: 'пасс.-км', ask: 'ASK за рейс', askUnit: 'кресло-км',
    provenance: 'Основа расчёта', seatsSource: 'Источник числа кресел', fuelModel: 'Модель расхода',
    defaults: 'Доля расходов с параметрами по умолчанию',
    seatSources: {'компоновка по умолчанию': 'Компоновка по умолчанию', 'типовая из справочника': 'Типовая из справочника'},
    tiers: ['Параметрическая ставка', 'OpenAP', 'Данные эксплуатанта', 'Сертифицированный CO₂', 'Аналог с калибровкой'],
    millionEur: 'млн €',
    formula: 'Годовые RPK на €1 млн капитала = RPK за рейс × (годовой налёт ÷ блок-время рейса) ÷ цена одного ВС в млн €.',
    distance: 'RPK = пассажиры × расстояние. ASK = кресла × расстояние. CASK в евроцентах = себестоимость рейса в евро ÷ ASK × 100.',
    method: 'Годовая выработка предполагает одинаковые рейсы при заданном налёте и загрузке. Цена покупки учитывается в показателе выработки на капитал. Себестоимость и выполнимость оценивает маршрутная модель FlightCost со своими ставками владения и налёта.',
  },
  en: {
    title: 'Aircraft comparison on a route',
    origin: 'Departure airport', destination: 'Arrival airport',
    airportHint: 'Choose an airport from the list or enter its IATA or ICAO code.',
    pax: 'Passengers per flight', hours: 'Annual block hours per aircraft',
    types: 'Aircraft to compare', type: 'Aircraft type', choose: 'Select a type', price: 'Aircraft price, €m',
    priceHint: 'Example purchase prices are illustrative.',
    add: 'Add type', remove: 'Remove', removeType: 'Remove aircraft type {number}',
    settings: 'Calculation settings', month: 'Departure month for seasonal charges', auto: 'Default',
    age: 'Aircraft age for maintenance estimate, years',
    submit: 'Compare aircraft', working: 'Calculating the route…', loading: 'Loading airport and aircraft data…',
    export: 'Download latest result (XLSX)', exportError: 'Could not download the XLSX file. Try again.',
    exportCompression: 'This export requires compression support in the browser.',
    sheets: ['Comparison', 'Scenario', 'Cost breakdown'],
    unit: 'Unit', value: 'Value', note: 'Note', code: 'Code', basis: 'Provenance',
    asOf: 'Calculation date', greatCircle: 'Great-circle distance', constraints: 'Constraints',
    loadUnit: '%', sourceNote: 'Fuel model note', limitsNote: 'Model feasibility note',
    scenarioLink: 'Open comparison with this scenario', costItem: 'Cost item',
    costItems: {
      fuel: 'Fuel', enroute: 'En-route navigation', terminal: 'Terminal navigation', airport_charges: 'Airport charges',
      ownership: 'Aircraft ownership', maintenance: 'Maintenance', crew: 'Crew',
      ground_handling: 'Ground handling', distribution: 'Distribution and sales',
    },
    openRoute: 'Open route calculator',
    loadError: 'Could not load airport and aircraft data.', retry: 'Try again',
    requestError: 'Could not calculate the comparison. Try again.',
    errors: {
      origin: 'Enter a valid departure airport code.',
      destination: 'Enter a valid arrival airport code different from the departure airport.',
      types: 'Select two to four distinct passenger aircraft types.',
      pax: 'Enter a whole number of passengers greater than zero.',
      annual_hours: 'Enter annual utilisation above zero and up to 8,784 block hours.',
      prices: 'Enter a price above zero and up to €1,000,000m, or leave the field blank.',
      month: 'Select a month from the list.', age: 'Enter an aircraft age from 0 to 40 years.',
    },
    results: 'Comparison results', metric: 'Metric', advantage: 'Advantage on this metric',
    resultMeta: '{distance} km great-circle distance · {pax} passengers/flight · {hours} block hours/year',
    annual: 'Annual RPK per €1m of capital', annualUnit: 'passenger-km/year per €1m',
    noPrice: 'Price missing', noResult: 'Productivity unavailable',
    status: 'Feasibility', statuses: {
      ok: 'Feasible in the model', too_small: 'Insufficient seats',
      infeasible: 'Infeasible in the model', failed: 'Calculation unavailable',
    },
    limit: {mtow: 'Take-off weight', fuel_capacity: 'Fuel tank capacity', runway: 'Runway length', no_model: 'Fuel burn model unavailable'},
    seats: 'Seats', load: 'Scenario seat load factor', maxPax: 'Weight-limited passengers',
    priceResult: 'Purchase price', block: 'Block time per flight', hour: 'h', fuel: 'Fuel per flight', kg: 'kg',
    flightCost: 'Cost per flight', paxCost: 'Cost per passenger',
    cask: 'CASK', caskUnit: 'euro cents/seat-km',
    rpk: 'RPK per flight', rpkUnit: 'passenger-km', ask: 'ASK per flight', askUnit: 'seat-km',
    provenance: 'Model inputs', seatsSource: 'Seat count basis', fuelModel: 'Fuel burn model',
    defaults: 'Share of cost using default parameters',
    seatSources: {'компоновка по умолчанию': 'Default layout', 'типовая из справочника': 'Typical catalogue capacity'},
    tiers: ['Parametric rate', 'OpenAP', 'Operator data', 'Certified CO₂', 'Calibrated analogue'],
    millionEur: '€m',
    formula: 'Annual RPK per €1m of capital = RPK per flight × (annual block hours ÷ block time per flight) ÷ aircraft price in €m.',
    distance: 'RPK = passengers × distance. ASK = seats × distance. CASK in euro cents = flight cost in euros ÷ ASK × 100.',
    method: 'Annual output assumes identical flights at the stated utilisation and load. The purchase price feeds the capital productivity metric. FlightCost estimates cost and feasibility with its route model, which uses its own ownership and utilisation assumptions.',
  },
  de: {
    title: 'Flugzeugvergleich auf einer Strecke',
    origin: 'Abflughafen', destination: 'Zielflughafen',
    airportHint: 'Wählen Sie einen Flughafen aus der Liste oder geben Sie seinen IATA- oder ICAO-Code ein.',
    pax: 'Passagiere je Flug', hours: 'Blockstunden je Flugzeug und Jahr',
    types: 'Flugzeuge im Vergleich', type: 'Flugzeugtyp', choose: 'Typ auswählen', price: 'Kaufpreis, Mio. €',
    priceHint: 'Die Kaufpreise im Beispiel sind Annahmen.',
    add: 'Typ hinzufügen', remove: 'Entfernen', removeType: 'Flugzeugtyp {number} entfernen',
    settings: 'Berechnungseinstellungen', month: 'Abflugmonat für saisonale Gebühren', auto: 'Standard',
    age: 'Flugzeugalter für die Wartungsschätzung, Jahre',
    submit: 'Flugzeuge vergleichen', working: 'Strecke wird berechnet…', loading: 'Flughafen- und Flugzeugdaten werden geladen…',
    export: 'Letztes Ergebnis herunterladen (XLSX)', exportError: 'Die XLSX-Datei konnte nicht heruntergeladen werden. Versuchen Sie es erneut.',
    exportCompression: 'Für diesen Export muss der Browser Komprimierung unterstützen.',
    sheets: ['Vergleich', 'Szenario', 'Kostenaufstellung'],
    unit: 'Einheit', value: 'Wert', note: 'Hinweis', code: 'Code', basis: 'Herkunft',
    asOf: 'Berechnungsdatum', greatCircle: 'Großkreisdistanz', constraints: 'Einschränkungen',
    loadUnit: '%', sourceNote: 'Hinweis zum Verbrauchsmodell', limitsNote: 'Modellhinweis zur Durchführbarkeit',
    scenarioLink: 'Vergleich mit diesem Szenario öffnen', costItem: 'Kostenposition',
    costItems: {
      fuel: 'Treibstoff', enroute: 'Streckenflugsicherung', terminal: 'An- und Abfluggebühren', airport_charges: 'Flughafengebühren',
      ownership: 'Flugzeugbesitz', maintenance: 'Wartung', crew: 'Besatzung',
      ground_handling: 'Bodenabfertigung', distribution: 'Vertrieb und Verkauf',
    },
    openRoute: 'Streckenberechnung öffnen',
    loadError: 'Flughafen- und Flugzeugdaten konnten nicht geladen werden.', retry: 'Erneut versuchen',
    requestError: 'Der Vergleich konnte nicht berechnet werden. Versuchen Sie es erneut.',
    errors: {
      origin: 'Geben Sie einen gültigen Code für den Abflughafen ein.',
      destination: 'Geben Sie einen gültigen Code für einen anderen Zielflughafen ein.',
      types: 'Wählen Sie zwei bis vier verschiedene Passagierflugzeugtypen aus.',
      pax: 'Geben Sie eine ganze Passagierzahl größer als null ein.',
      annual_hours: 'Geben Sie eine Jahresnutzung über null und bis zu 8.784 Blockstunden ein.',
      prices: 'Geben Sie einen Preis über null und bis zu 1.000.000 Mio. € ein oder lassen Sie das Feld leer.',
      month: 'Wählen Sie einen Monat aus der Liste.', age: 'Geben Sie ein Flugzeugalter zwischen 0 und 40 Jahren ein.',
    },
    results: 'Vergleichsergebnis', metric: 'Kennzahl', advantage: 'Vorteil bei dieser Kennzahl',
    resultMeta: '{distance} km Großkreisdistanz · {pax} Passagiere/Flug · {hours} Blockstunden/Jahr',
    annual: 'Jährliche RPK je 1 Mio. € Kapital', annualUnit: 'Passagier-km/Jahr je 1 Mio. €',
    noPrice: 'Kaufpreis fehlt', noResult: 'Produktivität nicht verfügbar',
    status: 'Durchführbarkeit', statuses: {
      ok: 'Laut Modell durchführbar', too_small: 'Zu wenige Sitzplätze',
      infeasible: 'Laut Modell nicht durchführbar', failed: 'Berechnung nicht verfügbar',
    },
    limit: {mtow: 'Startmasse', fuel_capacity: 'Tankkapazität', runway: 'Pistenlänge', no_model: 'Kein Modell für den Treibstoffverbrauch'},
    seats: 'Sitzplätze', load: 'Sitzauslastung im Szenario', maxPax: 'Passagiergrenze nach Gewicht',
    priceResult: 'Kaufpreis', block: 'Blockzeit je Flug', hour: 'Std.', fuel: 'Treibstoff je Flug', kg: 'kg',
    flightCost: 'Kosten je Flug', paxCost: 'Kosten je Passagier',
    cask: 'CASK', caskUnit: 'Eurocent/Sitz-km',
    rpk: 'RPK je Flug', rpkUnit: 'Passagier-km', ask: 'ASK je Flug', askUnit: 'Sitz-km',
    provenance: 'Modellgrundlagen', seatsSource: 'Grundlage der Sitzplatzanzahl', fuelModel: 'Verbrauchsmodell',
    defaults: 'Kostenanteil mit Standardparametern',
    seatSources: {'компоновка по умолчанию': 'Standardbestuhlung', 'типовая из справочника': 'Typische Kapazität laut Katalog'},
    tiers: ['Pauschaler Verbrauchssatz', 'OpenAP', 'Betreiberdaten', 'Zertifizierte CO₂-Daten', 'Kalibriertes Vergleichsmuster'],
    millionEur: 'Mio. €',
    formula: 'Jährliche RPK je 1 Mio. € Kapital = RPK je Flug × (Blockstunden pro Jahr ÷ Blockzeit je Flug) ÷ Flugzeugpreis in Mio. €.',
    distance: 'RPK = Passagiere × Distanz. ASK = Sitzplätze × Distanz. CASK in Eurocent = Kosten je Flug in Euro ÷ ASK × 100.',
    method: 'Die Jahresleistung setzt identische Flüge bei der angegebenen Auslastung und Nutzung voraus. Der Kaufpreis fließt in die Kapitalproduktivität ein. FlightCost schätzt die Kosten und Durchführbarkeit mit seinem Streckenmodell, das eigene Annahmen zu Kapitalkosten und Nutzung verwendet.',
  },
};

const EXAMPLE_SCENARIO = {
  origin: 'FRA', destination: 'BCN', pax: '140', annual_hours: '3000',
  types: 'A320,A21N', prices: 'A320:50000000,A21N:65000000', month: '6', age: '8',
};

const ADVANTAGE_ORDER = new Map([
  ['annual_rpk_per_million_eur', -1],
  ['block_h', 1], ['fuel_kg', 1], ['cost_total', 1], ['cost_per_pax', 1], ['cask', 1],
]);

function node(tag, className, value) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (value !== undefined) element.textContent = value;
  return element;
}

function controlButton(text, action) {
  const button = node('button', 'arena-aircraft-action', text);
  button.type = 'button';
  button.addEventListener('click', action);
  return button;
}

function field(label, control) {
  const wrapper = node('label', 'arena-aircraft-field');
  wrapper.append(node('span', '', label), control);
  return wrapper;
}

function numberInput(name, options = {}) {
  const input = node('input');
  Object.assign(input, {name, type: 'number', min: '0', step: 'any'}, options);
  return input;
}

function option(value, label) {
  const item = node('option', '', label);
  item.value = value;
  return item;
}

function fill(template, values) {
  return template.replace(/\{(\w+)\}/g, (_, key) => values[key]);
}

function statusLabel(row, t) {
  return t.statuses[row.status] || t.statuses.failed;
}

function routeLimits(row, t) {
  return [...new Set((row.limits || []).map(key => (key ? t.limit[key] || key : '')).filter(Boolean))];
}

function loadFactor(row, data) {
  return row.lf ?? (row.seats > 0 ? data.pax / row.seats : null);
}

function fuelModel(row, t) {
  return row.tier === 1 && row.tier_note?.startsWith('Aircraft Designer')
    ? 'Aircraft Designer' : t.tiers[row.tier];
}

function flightMetrics(t) {
  return [
    ['block_h', t.block, t.hour], ['fuel_kg', t.fuel, t.kg], ['cost_total', t.flightCost, '€'],
    ['cost_per_pax', t.paxCost, '€'], ['cask', t.cask, t.caskUnit], ['rpk', t.rpk, t.rpkUnit], ['ask', t.ask, t.askUnit],
  ];
}

function routeLink(data, row, lang, scenario, probe) {
  if (!Number.isFinite(row.seats) || data.pax > row.seats) return null;
  const query = new URLSearchParams({
    o: data.route.origin_icao, d: data.route.destination_icao, ac: row.icao, arena_pax: data.pax,
  });
  if (data.month != null) query.set('month', data.month);
  if (data.age != null) query.set('age', data.age);
  if (probe) query.set('probe', 'dev');
  return `/${lang}/calc?${query}#${new URLSearchParams({arena: scenario.toString()})}`;
}

function aircraftSheets(data, lang, t, scenario, probe) {
  const numeric = value => Number.isFinite(value) ? value : null;
  const scaled = (value, factor) => Number.isFinite(value) ? value * factor : null;
  const rowFor = (label, unit, valueFor) => [label, unit, ...data.rows.map(valueFor)];
  const compare = {
    name: t.sheets[0],
    headers: [t.metric, t.unit, ...data.rows.map(row => row.name && row.name !== row.icao ?
      `${row.name} (${row.icao})` : row.icao)],
    rows: [
      rowFor(t.annual, t.annualUnit, row => numeric(row.annual_rpk_per_million_eur)),
      rowFor(t.status, null, row => statusLabel(row, t)),
      rowFor(t.constraints, null, row => routeLimits(row, t).join(' · ') || null),
      rowFor(t.limitsNote, null, row => row.why || null),
      rowFor(t.seats, null, row => numeric(row.seats)),
      rowFor(t.load, t.loadUnit, row => scaled(loadFactor(row, data), 100)),
      rowFor(t.maxPax, null, row => numeric(row.max_pax)),
      rowFor(t.priceResult, t.millionEur, row => Number.isFinite(row.price_eur) ? row.price_eur / 1e6 : null),
      ...flightMetrics(t).map(([key, label, unit]) => rowFor(label, unit, row => numeric(row[key]))),
      rowFor(t.seatsSource, null, row => t.seatSources[row.seats_source] || row.seats_source || null),
      rowFor(t.fuelModel, null, row => fuelModel(row, t) || null),
      rowFor(t.sourceNote, null, row => row.tier_note || null),
      rowFor(t.defaults, t.loadUnit, row => scaled(row.default_share, 100)),
    ],
  };
  const scenarioUrl = new URL(location.href);
  scenarioUrl.searchParams.set('tab', 'aircraft');
  scenarioUrl.searchParams.delete('org');
  scenarioUrl.hash = new URLSearchParams({aircraft: scenario.toString()});
  const inputs = {
    name: t.sheets[1],
    headers: [t.metric, t.value, t.unit, t.note],
    url_columns: [3],
    rows: [
      [t.asOf, data.as_of, null, null],
      [t.origin, data.route.origin_icao, null, data.route.origin],
      [t.destination, data.route.destination_icao, null, data.route.destination],
      [t.greatCircle, data.route.distance_km, 'km', null],
      [t.pax, data.pax, null, null],
      [t.hours, data.annual_hours, null, null],
      [t.month, data.month ?? t.auto, null, null],
      [t.age, data.age ?? t.auto, null, null],
      ...data.rows.map(row => [`${t.priceResult} (${row.icao})`, numeric(row.price_eur), '€',
        Number.isFinite(row.price_eur) ? null : t.noPrice]),
      [t.scenarioLink, null, null, scenarioUrl.href],
      ...data.rows.flatMap(row => {
        const href = routeLink(data, row, lang, scenario, probe);
        return href ? [[`${t.openRoute} (${row.icao})`, null, null, new URL(href, location.origin).href]] : [];
      }),
      [t.annual, t.formula, null, null],
      ['RPK / ASK / CASK', t.distance, null, null],
      [t.provenance, t.method, null, null],
    ],
  };
  const costs = {
    name: t.sheets[2],
    headers: [t.type, t.code, t.costItem, t.flightCost + ' (€)', t.basis],
    rows: data.rows.flatMap(row => (row.cost_items || []).map(item =>
      [row.icao, item.item, t.costItems[item.item] || item.label, numeric(item.eur), item.prov])),
  };
  return costs.rows.length ? [compare, inputs, costs] : [compare, inputs];
}

function formatResult(data, lang, t, scenario, probe) {
  const number = new Intl.NumberFormat(lang, {maximumFractionDigits: 1});
  const percent = new Intl.NumberFormat(lang, {style: 'percent', maximumFractionDigits: 1});
  const decimal = value => Number.isFinite(value) ? number.format(value) : '—';
  const ratio = value => Number.isFinite(value) ? percent.format(value) : '—';
  const result = document.createDocumentFragment();
  const heading = node('h2', '', t.results);
  heading.id = 'arena-aircraft-results-title';
  const codes = node('span', 'arena-aircraft-code', data.route.origin + ' → ' + data.route.destination);
  const route = node('p', 'arena-aircraft-route');
  route.append(codes, document.createTextNode(' · ' + fill(t.resultMeta, {
    distance: decimal(data.route.distance_km), pax: decimal(data.pax), hours: decimal(data.annual_hours),
  })));
  const scroll = node('div', 'arena-aircraft-table-scroll');
  scroll.tabIndex = 0;
  scroll.setAttribute('role', 'region');
  scroll.setAttribute('aria-labelledby', heading.id);
  const table = node('table', 'arena-aircraft-table');
  table.style.setProperty('--aircraft-count', data.rows.length);
  const columns = node('colgroup');
  columns.append(node('col', 'arena-aircraft-label-column'));
  const head = node('thead');
  const header = node('tr');
  const metric = node('th', '', t.metric);
  metric.scope = 'col';
  header.append(metric);
  head.append(header);
  scroll.append(table);
  result.append(heading, route, scroll);

  for (const row of data.rows) {
    columns.append(node('col'));
    const type = node('th', 'arena-aircraft-type-heading');
    type.scope = 'col';
    type.append(node('span', 'arena-aircraft-type-name', row.name || row.icao));
    if (row.name && row.name !== row.icao) type.append(node('small', 'arena-aircraft-code', row.icao));
    const href = routeLink(data, row, lang, scenario, probe);
    if (href) {
      const link = node('a', 'arena-aircraft-route-link', t.openRoute);
      link.setAttribute('aria-label', `${t.openRoute} · ${row.icao}`);
      link.href = href;
      type.append(link);
    }
    header.append(type);
  }

  function metricRow(key, label, valueFor, units, modifier) {
    let winner;
    const order = ADVANTAGE_ORDER.get(key);
    if (order) {
      const candidates = data.rows.filter(aircraft => aircraft.status === 'ok' && Number.isFinite(aircraft[key]));
      if (candidates.length > 1) {
        const [best, next] = candidates.sort((a, b) => order * (a[key] - b[key]));
        if (decimal(best[key]) !== decimal(next[key])) winner = best;
      }
    }

    const row = node('tr', modifier);
    row.dataset.metric = key;
    const labelCell = node('th', '', label);
    labelCell.scope = 'row';
    if (units) labelCell.append(' ', node('small', 'fc-value-unit arena-aircraft-unit', units));
    row.append(labelCell);
    for (const aircraft of data.rows) {
      const cell = node('td');
      cell.append(valueFor(aircraft));
      if (aircraft === winner) {
        cell.classList.add('arena-aircraft-advantage');
        cell.title = t.advantage;
        cell.append(node('span', 'arena-aircraft-advantage-label', ' ' + t.advantage));
      }
      row.append(cell);
    }
    return row;
  }

  const metrics = node('tbody');
  metrics.append(metricRow('annual_rpk_per_million_eur', t.annual, row => {
    if (Number.isFinite(row.annual_rpk_per_million_eur)) {
      return node('span', 'fc-kpi-number arena-aircraft-primary-value', decimal(row.annual_rpk_per_million_eur));
    }
    return node('span', 'arena-aircraft-quiet', row.status === 'ok' ? t.noPrice : t.noResult);
  }, t.annualUnit, 'arena-aircraft-primary'));

  metrics.append(metricRow('status', t.status, row => {
    const status = node('span', row.status === 'ok' ? '' : 'arena-aircraft-warning', statusLabel(row, t));
    const limits = routeLimits(row, t);
    if (limits.length) status.append(node('small', 'arena-aircraft-quiet', limits.join(' · ')));
    return status;
  }, null, 'arena-aircraft-feasibility'));

  metrics.append(
    metricRow('seats', t.seats, row => decimal(row.seats)),
    metricRow('lf', t.load, row => ratio(loadFactor(row, data))),
    metricRow('max_pax', t.maxPax, row => decimal(row.max_pax)),
    metricRow('price_eur', t.priceResult, row => Number.isFinite(row.price_eur) ? decimal(row.price_eur / 1e6) : '—', t.millionEur),
  );
  for (const [key, label, units] of flightMetrics(t)) {
    metrics.append(metricRow(key, label, row => decimal(row[key]), units));
  }
  const provenance = node('tbody', 'arena-aircraft-provenance');
  provenance.setAttribute('aria-label', t.provenance);
  provenance.append(
    metricRow('seats_source', t.seatsSource, row => t.seatSources[row.seats_source] || '—'),
    metricRow('fuel_model', t.fuelModel, row => fuelModel(row, t) || '—'),
    metricRow('default_share', t.defaults, row => ratio(row.default_share)),
  );
  table.append(columns, head, metrics, provenance);
  if (table.querySelector('.arena-aircraft-advantage')) {
    scroll.before(node('p', 'arena-aircraft-quiet arena-aircraft-advantage-key', t.advantage));
  }

  const method = node('div', 'arena-aircraft-method');
  method.append(node('p', 'arena-aircraft-formula', t.formula),
    node('p', '', t.distance), node('p', '', t.method));
  result.append(method);
  return result;
}

export function mountAircraftArena(container, {lang, probe}) {
  const t = copy[lang] || copy.en;
  const fragment = location.hash.length <= 1500 ? new URLSearchParams(location.hash.slice(1)).get('aircraft') : '';
  const initial = new URLSearchParams(fragment || EXAMPLE_SCENARIO);
  const tag = new Intl.DateTimeFormat(lang, {month: 'long', timeZone: 'UTC'});
  const request = async (path, params = new URLSearchParams()) => {
    if (probe) params.set('probe', 'dev');
    const query = params.toString();
    const response = await fetch(path + (query ? '?' + query : ''));
    const data = await response.json();
    if (!response.ok) throw new Error(t.errors[data.field] || t.requestError);
    return data;
  };

  const form = node('form', 'arena-panel arena-aircraft-form');
  const h2 = node('h2', '', t.title);
  const fields = node('fieldset', 'arena-aircraft-fields');
  const airportList = node('datalist');
  airportList.id = 'arena-aircraft-airports';
  const airportHint = node('span', '', t.airportHint);
  airportHint.id = 'arena-aircraft-airport-hint';
  airportHint.hidden = true;
  const priceHint = node('p', 'arena-aircraft-quiet', t.priceHint);
  priceHint.id = 'arena-aircraft-price-hint';
  const route = node('div', 'arena-aircraft-fields-grid arena-aircraft-route-fields');
  const airportField = (name, label) => {
    const input = node('input');
    Object.assign(input, {name, type: 'text', required: true, autocomplete: 'off', spellcheck: false, placeholder: 'IATA / ICAO'});
    input.setAttribute('list', airportList.id);
    input.setAttribute('aria-describedby', airportHint.id);
    route.append(field(label, input));
    return input;
  };
  const origin = airportField('origin', t.origin);
  const destination = airportField('destination', t.destination);
  const pax = numberInput('pax', {required: true, min: '1', step: '1'});
  const hours = numberInput('annual_hours', {required: true, max: '8784'});
  route.append(field(t.pax, pax), field(t.hours, hours));
  const compare = node('div', 'arena-aircraft-compare-fields');
  const types = node('fieldset', 'arena-aircraft-types');
  types.setAttribute('aria-label', t.types);
  const entries = node('div', 'arena-aircraft-entries');
  const actions = node('div', 'arena-aircraft-actions');
  const options = node('div', 'arena-aircraft-options');
  const advanced = node('details', 'arena-aircraft-details');
  const advancedInputs = node('div', 'arena-aircraft-fields-grid');
  const month = node('select');
  month.name = 'month';
  month.append(option('', t.auto));
  for (let i = 0; i < 12; i++) month.append(option(String(i + 1), tag.format(new Date(Date.UTC(2024, i, 1)))));
  const age = numberInput('age', {max: '40', placeholder: t.auto});
  advancedInputs.append(field(t.month, month), field(t.age, age));
  advanced.append(node('summary', '', t.settings), advancedInputs);
  const submit = node('button', 'arena-aircraft-action arena-aircraft-submit', t.submit);
  submit.type = 'submit';
  const live = node('p', 'arena-aircraft-live');
  live.setAttribute('role', 'status');
  const error = node('p', 'arena-aircraft-warning');
  error.setAttribute('role', 'alert');
  const exportActions = node('div', 'arena-aircraft-actions arena-aircraft-export');
  exportActions.hidden = true;
  const exportStatus = node('span', 'arena-aircraft-warning');
  exportStatus.setAttribute('role', 'status');
  const download = controlButton(t.export, async () => {
    download.disabled = true;
    exportStatus.textContent = '';
    const snapshot = lastCalculation;
    try {
      const {downloadArenaXlsx} = await import('./arena-export.js' + probe);
      await downloadArenaXlsx('aircraft', aircraftSheets(snapshot.data, lang, t, snapshot.scenario, probe), probe);
    } catch (failure) {
      console.error(failure);
      exportStatus.textContent = failure.code === 'compression_unavailable' ? t.exportCompression : t.exportError;
    } finally {
      download.disabled = false;
    }
  });
  exportActions.append(download, exportStatus);
  const results = node('section', 'arena-panel arena-aircraft-results');
  results.setAttribute('aria-labelledby', 'arena-aircraft-results-title');
  results.tabIndex = -1;
  results.hidden = true;

  let aircraft = [];
  let airports = new Map();
  let ready = false;
  let busy = false;
  let lastCalculation;
  const rows = [];
  const add = controlButton(t.add, () => addRow(true));
  const retry = controlButton(t.retry, load);
  retry.hidden = true;
  types.append(entries);
  actions.append(add, submit);
  compare.append(types, actions);
  options.append(advanced, priceHint);
  fields.append(route, airportList, airportHint, compare, options);
  form.append(h2, fields, live, error, retry, exportActions);
  fields.disabled = true;
  container.classList.add('arena-aircraft');
  container.replaceChildren(form, results);

  function syncRows() {
    const selected = rows.map(row => row.select.value).filter(Boolean);
    rows.forEach((row, index) => {
      const number = index + 1;
      row.select.setAttribute('aria-label', t.type + ' ' + number);
      row.price.setAttribute('aria-label', t.price + ' · ' + (row.select.value || number));
      row.remove.setAttribute('aria-label', fill(t.removeType, {number}));
      row.remove.hidden = rows.length <= 2;
      for (const item of row.select.options) {
        item.disabled = item.value !== row.select.value && selected.includes(item.value);
      }
    });
    add.hidden = rows.length >= Math.min(4, aircraft.length);
  }

  function addRow(focus = false, code = '', priceEur = '') {
    const element = node('div', 'arena-aircraft-entry');
    const select = node('select');
    select.name = 'type';
    select.required = true;
    select.append(option('', t.choose), ...aircraft.map(item =>
      option(item.icao, [item.icao, item.name !== item.icao ? item.name : ''].filter(Boolean).join(' · '))));
    select.value = code;
    const price = numberInput('price', {
      min: '0.00000001', max: '1000000', disabled: !code, value: priceEur ? String(priceEur / 1e6) : '',
    });
    price.setAttribute('aria-describedby', priceHint.id);
    const remove = controlButton(t.remove, () => {
      const index = rows.findIndex(row => row.element === element);
      rows.splice(index, 1);
      element.remove();
      clearResult();
      syncRows();
      (rows[index] || rows.at(-1)).select.focus();
    });
    select.addEventListener('change', () => {
      price.value = '';
      price.disabled = !select.value;
      syncRows();
    });
    element.append(field(t.type, select), field(t.price, price), remove);
    rows.push({element, select, price, remove});
    entries.append(element);
    syncRows();
    if (focus) {
      clearResult();
      select.focus();
    }
  }

  async function load() {
    fields.disabled = true;
    retry.hidden = true;
    error.textContent = '';
    live.textContent = t.loading;
    try {
      const [types, airportsData] = await Promise.all([request('/api/aircraft'), request('/api/airports')]);
      aircraft = types.filter(item =>
        item.usable && (item.layout_default?.seats || item.seats_typical || item.seats_max || 0) > 0);
      if (aircraft.length < 2) throw new Error(t.loadError);
      const available = airportsData.filter(item => Number.isFinite(item.lat) && Number.isFinite(item.lon));
      airports = new Map(available.flatMap(item => [[item.icao, item.icao], [item.key, item.icao]]));
      airportList.replaceChildren(...available.map(item => {
        const name = item.tr?.[lang] || item.name;
        const code = item.key || item.icao;
        const entry = option(code, [code !== item.icao ? item.icao : '', name].filter(Boolean).join(' · '));
        entry.label = entry.textContent;
        return entry;
      }));
      const supported = new Set(aircraft.map(item => item.icao));
      const selected = [...new Set((initial.get('types') || EXAMPLE_SCENARIO.types).split(','))]
        .filter(code => supported.has(code)).slice(0, 4);
      for (const code of [...EXAMPLE_SCENARIO.types.split(','), ...supported]) {
        if (selected.length >= 2) break;
        if (supported.has(code) && !selected.includes(code)) selected.push(code);
      }
      const prices = new Map((initial.get('prices') ?? EXAMPLE_SCENARIO.prices).split(',')
        .map(pair => pair.split(':', 2)));
      for (const code of selected) addRow(false, code, prices.get(code));
      origin.value = initial.get('origin') || EXAMPLE_SCENARIO.origin;
      destination.value = initial.get('destination') || EXAMPLE_SCENARIO.destination;
      pax.value = initial.get('pax') || EXAMPLE_SCENARIO.pax;
      hours.value = initial.get('annual_hours') || EXAMPLE_SCENARIO.annual_hours;
      month.value = initial.get('month') || '';
      age.value = initial.get('age') || '';
      ready = true;
      fields.disabled = false;
      if (form.checkValidity()) void calculate(false);
    } catch {
      error.textContent = t.loadError;
      retry.hidden = false;
    } finally {
      if (!busy) live.textContent = '';
    }
  }

  function clearResult() {
    results.hidden = true;
    results.replaceChildren();
    error.textContent = '';
    if (ready && !busy) live.textContent = '';
  }
  form.addEventListener('input', clearResult);

  form.addEventListener('submit', event => {
    event.preventDefault();
    void calculate(true);
  });

  async function calculate(focus) {
    if (!ready || busy) return;
    clearResult();
    const codes = [origin, destination].map(input => input.value.trim().toUpperCase());
    const [from, to] = codes.map(code => airports.get(code) || code);
    const types = rows.map(row => row.select.value);
    const prices = rows.filter(row => row.price.value)
      .map(row => [row.select.value, row.price.valueAsNumber * 1e6]);
    const airportCode = /^[A-Z0-9][A-Z0-9-]{1,9}$/;
    const invalid = [
      [!airportCode.test(from), origin],
      [!airportCode.test(to) || from === to, destination],
      [!Number.isSafeInteger(pax.valueAsNumber), pax],
      [hours.valueAsNumber <= 0, hours],
    ].find(([invalid]) => invalid);
    if (invalid) {
      const [, control] = invalid;
      error.textContent = t.errors[control.name];
      if (focus) control.focus();
      return;
    }

    const params = new URLSearchParams({
      origin: from, destination: to, types: types.join(','), pax: pax.valueAsNumber, annual_hours: hours.value,
    });
    if (prices.length) params.set('prices', prices.map(([code, price]) => code + ':' + price).join(','));
    if (month.value) params.set('month', month.value);
    if (age.value) params.set('age', age.value);
    const scenario = new URLSearchParams(params);
    scenario.set('prices', params.get('prices') || '');
    scenario.set('origin', codes[0]);
    scenario.set('destination', codes[1]);

    busy = true;
    fields.disabled = true;
    live.textContent = t.working;
    try {
      const data = await request('/api/arena-aircraft', params);
      results.replaceChildren(formatResult(data, lang, t, scenario, probe));
      lastCalculation = {data, scenario};
      exportActions.hidden = false;
      exportStatus.textContent = '';
      results.hidden = false;
      live.textContent = '';
      if (focus) {
        const url = new URL(location.href);
        url.hash = new URLSearchParams({aircraft: scenario.toString()});
        history.replaceState(null, '', url);
        if (!container.hidden) results.focus();
      }
    } catch (failure) {
      live.textContent = '';
      error.textContent = Object.values(t.errors).includes(failure.message) ? failure.message : t.requestError;
    } finally {
      busy = false;
      fields.disabled = false;
    }
  }

  load();
}
