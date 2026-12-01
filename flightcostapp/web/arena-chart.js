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

function tickRange(values) {
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const rawStep = (high - low || 1) / 4;
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const step = ([1, 2, 2.5, 5, 10].find(size => size >= rawStep / magnitude) ?? 10) * magnitude;
  const first = Math.floor(low / step);
  const last = Math.ceil((high || (low === 0 ? 1 : 0)) / step);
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

export function drawTrend(container, { title, unit, years, series, formatTick, legendLabel, formatPeriod = String }) {
  const plotted = series.map(({ name, points }) => ({
    name,
    points: new Map(points.filter(point => Number.isFinite(point.value)).map(point => [point.year, point])),
  }));
  const values = plotted.flatMap(({ points }) => years.flatMap(year => points.has(year) ? [points.get(year).value] : []));
  if (values.length === 0) {
    container.replaceChildren();
    return;
  }

  const ticks = tickRange(values);
  const min = ticks[0];
  const max = ticks.at(-1);
  const left = 106;
  const right = 606;
  const top = unit ? 40 : 29;
  const bottom = 212;
  const x = index => years.length === 1 ? (left + right) / 2 : left + index * (right - left) / (years.length - 1);
  const y = value => bottom - (value - min) * (bottom - top) / (max - min);
  const svg = svgElement('svg', { class: 'arena-chart__plot', viewBox: '0 0 640 250', width: '100%', role: 'img' });
  const summary = plotted
    .map(({ name, points }) => [name, ...years.flatMap(year => points.has(year) ? [`${formatPeriod(year)} · ${points.get(year).label}`] : [])].join('. '))
    .join('. ');
  svg.append(svgElement('title', {}, title), svgElement('desc', {}, summary));
  if (unit) svg.append(svgElement('text', { class: 'arena-chart__label', x: left, y: 19, fill: 'var(--dim, currentColor)' }, unit));
  for (const value of ticks) {
    const position = y(value);
    svg.append(
      svgElement('line', {
        class: value === 0 ? 'arena-chart__axis' : 'arena-chart__grid',
        x1: left,
        y1: position,
        x2: right,
        y2: position,
        stroke: value === 0 ? 'var(--dim, currentColor)' : 'var(--line, currentColor)',
        'vector-effect': 'non-scaling-stroke',
      }),
      svgElement('text', {
        class: 'arena-chart__label', x: left - 10, y: position, 'text-anchor': 'end',
        'dominant-baseline': 'middle', fill: 'var(--dim, currentColor)',
      }, formatTick(value)),
    );
  }
  const step = Math.ceil(years.length / 7);
  years.forEach((year, index) => {
    if (index !== years.length - 1 && (index % step || (index > 0 && years.length - 1 - index < step))) return;
    svg.append(svgElement('text', {
      class: 'arena-chart__label', x: x(index), y: 240, 'text-anchor': 'middle', fill: 'var(--dim, currentColor)',
    }, formatPeriod(year)));
  });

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
        const dot = svgElement('circle', { cx, cy, r: 4, fill: color, stroke: 'var(--panel, transparent)', 'stroke-width': 1, 'vector-effect': 'non-scaling-stroke' });
        dot.append(svgElement('title', {}, `${name} · ${formatPeriod(year)} · ${point.label}`));
        markers.push(dot);
      }
      previous = point;
    });
    svg.append(svgElement('path', {
      d: line.join(' '), fill: 'none', stroke: color, 'stroke-width': 2, 'stroke-dasharray': dash || 'none',
      'vector-effect': 'non-scaling-stroke', 'stroke-linecap': 'round',
    }), ...markers);
  }
  container.replaceChildren(svg, addLegend(series, legendLabel));
}
