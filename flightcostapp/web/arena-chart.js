const SVG_NS = 'http://www.w3.org/2000/svg';

const styles = [
  { color: 'var(--sky-t, currentColor)', dash: '' },
  { color: 'var(--green-t, currentColor)', dash: '7 4' },
  { color: 'var(--aqua-t, currentColor)', dash: '2 4' },
  { color: 'var(--blue-t, currentColor)', dash: '10 4 2 4' },
];

function svgElement(name, attributes = {}, content) {
  const element = document.createElementNS(SVG_NS, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (content !== undefined) element.textContent = content;
  return element;
}

function tickRange(values, baseline) {
  const low = Math.min(baseline, ...values);
  const high = Math.max(baseline, ...values);
  const rawStep = (high - low || 1) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const step = ([1, 2, 2.5, 5, 10].find(size => size >= rawStep / magnitude) ?? 10) * magnitude;
  const first = Math.floor(low / step);
  const last = Math.max(first + 1, Math.ceil(high / step));
  return Array.from({ length: last - first + 1 }, (_, index) => (first + index) * step);
}

function addLegend(series, label) {
  const list = document.createElement('ul');
  list.className = 'arena-chart__legend';
  list.setAttribute('aria-label', label);
  for (const [index, { name }] of series.entries()) {
    const { color, dash } = styles[index % styles.length];
    const item = document.createElement('li');
    item.className = 'arena-chart__legend-item';
    const key = svgElement('svg', {
      class: 'arena-chart__legend-key',
      viewBox: '0 0 32 12',
      width: 32,
      height: 12,
      'aria-hidden': 'true',
    });
    key.append(
      svgElement('line', { x1: 1, y1: 6, x2: 31, y2: 6, stroke: color, 'stroke-width': 2, 'stroke-dasharray': dash || 'none' }),
      svgElement('circle', { cx: 16, cy: 6, r: 3, fill: color }),
    );
    const nameText = document.createElement('span');
    nameText.textContent = name;
    item.append(key, nameText);
    list.append(item);
  }
  return list;
}

function axisLabels(years, x, formatPeriod, density, limit) {
  const group = svgElement('g', { class: 'arena-chart__ticks arena-chart__ticks--' + density });
  const intervals = Math.min(years.length - 1, limit - 1);
  for (let tick = 0; tick <= intervals; tick++) {
    const index = intervals ? Math.round(tick * (years.length - 1) / intervals) : 0;
    group.append(svgElement('text', {
      class: 'arena-chart__label', x: x(index) + '%', y: '100%', dy: 24, 'text-anchor': 'middle',
    }, formatPeriod(years[index])));
  }
  return group;
}

export function drawTrend(container, { title, unit, years, series, formatTick, legendLabel, formatPeriod = String, baseline = 0 }) {
  const plotted = series.map(({ name, points }) => ({
    name,
    points: new Map(points.filter(point => Number.isFinite(point.value)).map(point => [point.year, point])),
  }));
  const values = plotted.flatMap(({ points }) => years.flatMap(year => points.has(year) ? [points.get(year).value] : []));
  if (values.length === 0) {
    container.replaceChildren();
    return;
  }

  const ticks = tickRange(values, baseline);
  const min = ticks[0];
  const max = ticks.at(-1);
  const x = index => years.length === 1 ? 50 : index * 100 / (years.length - 1);
  const y = value => (max - value) * 100 / (max - min);
  const svg = svgElement('svg', { class: 'arena-chart__plot', role: 'img' });
  // Only the line paths use normalized coordinates. The labels and markers keep their CSS sizes.
  const paths = svgElement('svg', { width: '100%', height: '100%', viewBox: '0 0 100 100', preserveAspectRatio: 'none', overflow: 'visible' });
  const summary = plotted
    .map(({ name, points }) => [name, ...years.flatMap(year => points.has(year) ? [`${formatPeriod(year)} · ${points.get(year).label}`] : [])].join('. '))
    .join('. ');
  svg.append(svgElement('title', {}, title), svgElement('desc', {}, summary));
  if (unit) svg.append(svgElement('text', { class: 'arena-chart__label fc-value-unit', x: 0, y: -17 }, unit));
  for (const value of ticks) {
    const position = y(value) + '%';
    svg.append(
      svgElement('line', {
        class: value === baseline ? 'arena-chart__axis' : 'arena-chart__grid',
        x1: 0,
        y1: position,
        x2: '100%',
        y2: position,
        stroke: value === baseline ? 'var(--dim, currentColor)' : 'var(--line, currentColor)',
        'vector-effect': 'non-scaling-stroke',
      }),
      svgElement('text', {
        class: 'arena-chart__label', x: -10, y: position, 'text-anchor': 'end',
        'dominant-baseline': 'middle',
      }, formatTick(value)),
    );
  }
  svg.append(
    axisLabels(years, x, formatPeriod, 'narrow', 3),
    axisLabels(years, x, formatPeriod, 'medium', 5),
    axisLabels(years, x, formatPeriod, 'wide', 7),
    paths,
  );

  for (const [index, { name, points }] of plotted.entries()) {
    const { color, dash } = styles[index % styles.length];
    const markers = [];
    const line = [];
    let previous;
    years.forEach((year, position) => {
      const point = points.get(year);
      if (point) {
        const cx = x(position);
        const cy = y(point.value);
        const connected = previous && year === previous.year + 1 && point.series === previous.series;
        line.push(`${connected ? 'L' : 'M'} ${cx} ${cy}`);
        const dot = svgElement('circle', { cx: cx + '%', cy: cy + '%', r: 4, fill: color, stroke: 'var(--panel, transparent)', 'stroke-width': 1 });
        dot.append(svgElement('title', {}, `${name} · ${formatPeriod(year)} · ${point.label}`));
        markers.push(dot);
      }
      previous = point;
    });
    paths.append(svgElement('path', {
      d: line.join(' '), fill: 'none', stroke: color, 'stroke-width': 2, 'stroke-dasharray': dash || 'none',
      'vector-effect': 'non-scaling-stroke', 'stroke-linecap': 'round',
    }));
    svg.append(...markers);
  }
  const frame = document.createElement('div');
  frame.className = 'arena-chart__frame';
  frame.append(svg);
  container.replaceChildren(frame, addLegend(series, legendLabel));
}
