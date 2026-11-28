(() => {
  'use strict';

  const variants = [
    ['b752_base', '757-200', 'baseline'],
    ['b752_mod', '757-200', 'concept'],
    ['t214_base', 'Tu-214', 'baseline'],
    ['t214_mod', 'Tu-214', 'concept'],
    ['xlr_base', 'A321XLR', 'production'],
  ];
  const copy = {
    ru: {
      world: 'Мир',
      load: 'загрузка',
      overview: 'Выборка для сравнения',
      pairs: 'Пары городов',
      journeys: 'Местные поездки',
      schedules: 'Сегменты по расписаниям',
      million: 'млн',
      overviewNote: (from, to, min, max) =>
        `Прямые линии свыше ${from} и до ${to} км включительно. Для каждой пары берём расписание с наибольшим положительным вкладом среди проектов и A321XLR с ${min}–${max} доступными креслами. Его аэропорты и пассажирские сегменты используем в обоих сравнениях.`,
      range: 'Охват при полном салоне',
      economics: 'Охват при положительном годовом вкладе',
      rangeNote: total =>
        `Складываем сегменты линий в пределах расчётной дальности с полным салоном. Общий объём выбранных расписаний — ${total} сегментов в год.`,
      economicsNote: (min, max, lease) =>
        `На тех же линиях проверяем ${min}–${max} доступных кресел, достаточный спрос для выполнения расписания и покрытие прямых расходов и лизинга (${lease} в месяц). Долю считаем от того же общего объёма.`,
      ownNote: 'Под основным числом показаны сегменты по собственным креслам и частотам каждого варианта.',
      aircraft: 'Самолёт',
      pairColumn: 'Пар',
      segments: 'Сегменты, млн',
      share: 'Доля',
      own: 'свои',
      baseline: 'Исходный',
      concept: 'Проект 116 т',
      production: 'Серийный',
      tu: 'Ту-214',
    },
    en: {
      world: 'World',
      load: 'load',
      overview: 'Routes selected for comparison',
      pairs: 'City pairs',
      journeys: 'Local journeys',
      schedules: 'Segments on selected schedules',
      million: 'million',
      overviewNote: (from, to, min, max) =>
        `Nonstop routes over ${from} km and up to ${to} km. For each pair, we take the schedule with the highest positive contribution among the concepts and the A321XLR with ${min}–${max} available seats. Both comparisons use its airports and passenger segments.`,
      range: 'Coverage at full cabin',
      economics: 'Coverage with positive annual contribution',
      rangeNote: total =>
        `We add the segments on routes within the modelled full-cabin range. The selected schedules total ${total} segments a year.`,
      economicsNote: (min, max, lease) =>
        `On the same routes, we require ${min}–${max} available seats, enough demand for the schedule, and revenue above direct costs including lease (${lease} per month). The share uses the same traffic total.`,
      ownNote: 'The second figure shows segments at each variant’s own seat capacity and frequencies.',
      aircraft: 'Aircraft',
      pairColumn: 'Pairs',
      segments: 'Segments, m',
      share: 'Share',
      own: 'own',
      baseline: 'Baseline',
      concept: '116 t concept',
      production: 'Production',
      tu: 'Tu-214',
    },
    de: {
      world: 'Weltweit',
      load: 'Auslastung',
      overview: 'Strecken im Vergleich',
      pairs: 'Städtepaare',
      journeys: 'Lokale Reisen',
      schedules: 'Segmente nach Flugplan',
      million: 'Mio.',
      overviewNote: (from, to, min, max) =>
        `Direktstrecken über ${from} bis einschließlich ${to} km. Für jedes Paar wählen wir unter den Entwürfen und dem A321XLR mit ${min}–${max} verfügbaren Sitzen den Flugplan mit dem höchsten positiven Deckungsbeitrag. Beide Vergleiche verwenden dessen Flughäfen und Passagiersegmente.`,
      range: 'Abdeckung bei voller Kabine',
      economics: 'Abdeckung bei positivem jährlichem Deckungsbeitrag',
      rangeNote: total =>
        `Wir addieren die Segmente auf Strecken innerhalb der berechneten Reichweite bei voller Kabine. Die ausgewählten Flugpläne ergeben ${total} Segmente pro Jahr.`,
      economicsNote: (min, max, lease) =>
        `Auf denselben Strecken prüfen wir ${min}–${max} verfügbare Sitze, genügend Nachfrage für den Flugplan und Erlöse über den direkten Kosten einschließlich Leasing (${lease} pro Monat). Der Anteil bezieht sich auf dasselbe Gesamtaufkommen.`,
      ownNote: 'Die zweite Zahl zeigt die Segmente mit der Sitzplatzkapazität und den Frequenzen der jeweiligen Variante.',
      aircraft: 'Flugzeug',
      pairColumn: 'Paare',
      segments: 'Segmente, Mio.',
      share: 'Anteil',
      own: 'eigene',
      baseline: 'Ausgangsversion',
      concept: '116-t-Entwurf',
      production: 'Serienversion',
      tu: 'Tu-214',
    },
  };

  function format(lang) {
    const locale = Object.hasOwn(copy, lang) ? lang : 'ru';
    const count = new Intl.NumberFormat(locale);
    const decimal = new Intl.NumberFormat(locale, {minimumFractionDigits: 1, maximumFractionDigits: 1});
    const percent = new Intl.NumberFormat(locale, {style: 'percent', maximumFractionDigits: 1});
    const usd = new Intl.NumberFormat(locale, {
      style: 'currency', currency: 'USD', currencyDisplay: 'narrowSymbol', maximumFractionDigits: 0,
    });
    return {
      locale, t: copy[locale], count: count.format, million: value => decimal.format(value / 1000000),
      percent: percent.format, usd: usd.format,
    };
  }

  function overview(data, lang) {
    const {locale, t, count, million, percent} = format(lang);
    const stats = [
      [t.pairs, count(data.pairs)],
      [t.journeys, million(data.localJourneys), t.million],
      [t.schedules, million(data.referenceSegments), t.million],
    ];
    const context = [t.world, Number(data.year), percent(data.loadPercentage / 100) + ' ' + t.load];
    return `<section id="market-fixed-overview" class="mfc" lang="${locale}" translate="no" aria-labelledby="market-fixed-overview-title">
      <h3 id="market-fixed-overview-title">${t.overview}</h3>
      <p class="mfc-context">${context.join(' · ')}</p>
      <dl class="mfc-stats">
        ${stats.map(([label, value, unit]) => `<div><dt>${label}</dt><dd>${value}${unit ? ` <small>${unit}</small>` : ''}</dd></div>`).join('')}
      </dl>
      <p class="mfc-note">${t.overviewNote(count(data.minDistanceKm), count(data.maxDistanceKm), count(data.minSeats), count(data.maxSeats))}</p>
    </section>`;
  }

  function comparison(data, f, kind) {
    const {locale, t, count, million, percent, usd} = f;
    const id = 'market-fixed-' + kind;
    const economics = kind === 'economics';
    const note = economics
      ? t.economicsNote(count(data.minSeats), count(data.maxSeats), usd(data.monthlyLeaseUsd))
      : t.rangeNote(million(data.referenceSegments) + ' ' + t.million);
    const rows = variants.map(([key, aircraft, stage]) => {
      const row = data.variants[key][kind];
      const share = data.referenceSegments > 0 ? row.referenceSegments / data.referenceSegments : null;
      const width = Math.min(100, Math.max(0, (share ?? 0) * 100));
      return `<tr data-variant="${key}" class="mfc-${stage}">
        <th scope="row"><span>${aircraft === 'Tu-214' ? t.tu : aircraft}</span><small>${t[stage]}</small></th>
        <td>${count(row.pairs)}</td>
        <td>${million(row.referenceSegments)}${economics ? ` <small>${million(row.ownSegments)} ${t.own}</small>` : ''}</td>
        <td><span>${share === null ? '—' : percent(share)}</span><span class="mfc-track" aria-hidden="true"><i style="width:${width}%"></i></span></td>
      </tr>`;
    }).join('');
    return `<section id="${id}" class="mfc" lang="${locale}" translate="no" aria-labelledby="${id}-title">
      <h3 id="${id}-title">${t[kind]}</h3>
      <p class="mfc-note">${note}</p>
      <table aria-labelledby="${id}-title">
        <thead><tr><th scope="col">${t.aircraft}</th><th scope="col">${t.pairColumn}</th><th scope="col">${t.segments}</th>
          <th scope="col">${t.share}<span class="mfc-scale" aria-hidden="true"><span>${percent(0)}</span><span>${percent(1)}</span></span></th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table>
      ${economics ? `<p class="mfc-note">${t.ownNote}</p>` : ''}
    </section>`;
  }

  function comparisons(data, lang) {
    const f = format(lang);
    return comparison(data, f, 'range') + comparison(data, f, 'economics');
  }

  window.ForecastModernizationCoverage = {overview, comparisons};
})();
