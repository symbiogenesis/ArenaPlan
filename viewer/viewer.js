// SPDX-License-Identifier: Apache-2.0
'use strict';

const byId = id => document.getElementById(id);
const scenarios = JSON.parse(byId('data').textContent);
const names = ['Baseline', 'Selected'];
const colors = ['#69d4ba', '#f8c767', '#92b9ff', '#ddaff9', '#fa9a83', '#a8da85'];
const bytes = value => BigInt(value).toLocaleString('en-US') + ' B';
const range = pair => '[' + pair.join(', ') + ')';
const ranges = pairs => pairs.map(range).join(', ') || 'No timed intervals';
const root = buffer => buffer.alias_of ?? buffer.id;
const indexed = rows => new Map(rows.map(row => [row.id, row]));
let scenario, buffers, positions, boundaries, focusId;
const charts = [];

function add(parent, tag, text = '') {
  const child = document.createElement(tag);
  child.textContent = text;
  parent.append(child);
  return child;
}

function svg(parent, tag, attrs, text = '') {
  const child = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) child.setAttribute(key, value);
  child.textContent = text;
  parent.append(child);
  return child;
}

function summarize() {
  const {instance, layouts} = scenario;
  byId('name').textContent = instance.name;
  byId('counts').textContent = instance.pools.length + (instance.pools.length === 1 ? ' pool' : ' pools')
    + ' · ' + buffers.size + (buffers.size === 1 ? ' buffer' : ' buffers');
  byId('baseline').textContent = bytes(layouts[0].total);
  byId('selected').textContent = bytes(layouts[1].total);
  const difference = BigInt(layouts[0].total) - BigInt(layouts[1].total);
  const failed = layouts.some(layout => layout.findings.length);
  const change = byId('change');
  change.classList.toggle('bad', failed || difference < 0n);
  change.textContent = failed ? 'Invalid layout' : difference < 0n ? bytes(-difference) + ' more'
    : difference === 0n ? 'Same extent' : bytes(difference) + ' saved';

  const checks = byId('checks');
  checks.classList.toggle('bad', failed);
  checks.replaceChildren();
  if (!failed) {
    add(checks, 'strong', 'Both layouts pass placement checks. ');
    add(checks, 'span', scenarios.length > 1
      ? 'At tick 2, encode can reuse the first two bytes of decode.'
      : 'Select a buffer to compare its addresses.');
  }
  layouts.forEach(({overlaps, findings}, i) => {
    if (!findings.length) return;
    add(checks, 'strong', names[i] + ' layout failed placement checks.');
    for (const hit of overlaps) {
      add(checks, 'p', hit.ids.join(' and ') + ' overlap in ' + hit.pool + ' at bytes ' + range(hit.bytes)
        + (hit.ticks.length ? ' during ticks ' + ranges(hit.ticks) : ' across an explicit conflict') + '.');
    }
    for (const finding of findings) {
      if (!finding.startsWith('overlap:')) add(checks, 'p', finding);
    }
  });
  byId('assumptions').hidden = !instance.assumptions.length;
  const list = byId('assumptions').querySelector('ul');
  list.replaceChildren();
  for (const text of instance.assumptions) add(list, 'li', text);
}

function displayDetails() {
  const panel = byId('detail');
  panel.replaceChildren();
  const buffer = buffers.get(focusId);
  if (!buffer) return;
  add(panel, 'h3', 'Buffer details');
  add(panel, 'h2', buffer.id);
  const list = add(panel, 'dl');
  function field(key, value) {
    add(list, 'dt', key);
    return add(list, 'dd', value);
  }
  function links(label, ids) {
    const cell = field(label, ids.length ? '' : 'None');
    ids.forEach((id, i) => {
      if (i) cell.append(', ');
      add(cell, 'button', id).onclick = () => select(id);
    });
  }
  field('Size', bytes(buffer.size));
  field('Lifetimes', ranges(buffer.intervals));
  field('Alignment', bytes(buffer.alignment));
  field('Pools', buffer.allowed_pools.join(', '));
  if (buffer.fixed_pool != null) field('Fixed pool', buffer.fixed_pool);
  if (buffer.fixed_offset != null) field('Fixed offset', bytes(buffer.fixed_offset));
  if (buffer.alias_of) field('View of', buffer.alias_of + ' + ' + bytes(buffer.alias_offset));
  positions.forEach((map, i) => {
    const row = map.get(buffer.id);
    const cell = field(names[i], row.pool + ' ' + range([row.offset, row.end]));
    if (row.padding != null) {
      const gap = BigInt(row.offset) - BigInt(row.floor);
      add(cell, 'div', bytes(gap) + ' gap · ' + bytes(row.padding) + ' for alignment');
    }
  });
  const incident = scenario.edges.filter(edge => edge.ids.includes(focusId));
  const peers = edges => edges.map(edge => edge.ids.find(id => id !== focusId));
  links('Live conflicts', peers(incident.filter(edge => edge.ticks.length)));
  links('Explicit', peers(incident.filter(edge => edge.explicit)));
  links('Aliases', [...buffers.values()].filter(other =>
    other.id !== focusId && root(other) === root(buffer)).map(other => other.id));
}

function select(id) {
  focusId = id;
  for (const el of byId('buffers').querySelectorAll('button')) el.setAttribute('aria-pressed', el.dataset.id === id);
  displayDetails();
  drawCharts();
}

function listBuffers() {
  const query = byId('filter').value.toLowerCase();
  const list = byId('buffers');
  list.replaceChildren();
  for (const buffer of buffers.values()) {
    if (!buffer.id.toLowerCase().includes(query)) continue;
    const button = add(list, 'button');
    button.className = 'buffer';
    button.dataset.id = buffer.id;
    button.onclick = () => select(buffer.id);
    button.setAttribute('aria-pressed', buffer.id === focusId);
    add(button, 'b').style.background = buffer.color;
    add(button, 'span', buffer.id);
    add(button, 'small', bytes(buffer.size));
  }
  if (!list.children.length) add(list, 'p', 'No buffers');
  updateTime();
}

function updateTime() {
  const tick = boundaries[byId('scrub').value];
  if (tick == null) return;
  byId('tick').textContent = 'Tick ' + tick;
  byId('scrub').setAttribute('aria-valuetext', 'Tick ' + tick);
  const live = new Set([...buffers.values()].filter(buffer =>
    buffer.intervals.some(([a, b]) => BigInt(a) <= tick && tick < BigInt(b))).map(b => b.id));
  byId('live').textContent = '● ' + live.size + ' live';
  for (const button of byId('buffers').querySelectorAll('button')) {
    const active = live.has(button.dataset.id);
    button.classList.toggle('live', active);
    button.title = active ? 'Live at tick ' + tick : 'No lifetime at tick ' + tick;
  }
  for (const {element} of charts) {
    const cursor = element.querySelector('.cursor');
    if (cursor) cursor.setAttribute('transform', 'translate(' + element.toX(tick) + ' 0)');
  }
}

function scaleTicks(start, end, divisions) {
  const span = end - start;
  const count = span > BigInt(divisions) ? BigInt(divisions) : span;
  const values = [];
  for (let i = 0n; i <= count; i++) values.push(start + span * i / count);
  return values;
}

function hatch(defs, id, color, bg, angle) {
  const pattern = svg(defs, 'pattern', {id, width: 7, height: 7, patternUnits: 'userSpaceOnUse',
    patternTransform: 'rotate(' + angle + ')'});
  svg(pattern, 'rect', {width: 7, height: 7, fill: bg});
  svg(pattern, 'rect', {width: 2, height: 7, fill: color});
  return 'url(#' + id + ')';
}

// Keep labels out of the hatched regions.
function labelSpan(id, pair, overlaps, x) {
  let a = x(pair[0]), b = x(pair[1]);
  for (const hit of overlaps) {
    if (!hit.ids.includes(id)) continue;
    if (!hit.ticks.length) return [0, 0];
    for (const [start, end] of hit.ticks) {
      if (x(start) >= b || x(end) <= a) continue;
      if (x(start) - a > b - x(end)) b = x(start);
      else a = x(end);
    }
  }
  return [(a + b) / 2, b - a];
}

function draw({element, pool, index, serial}) {
  element.replaceChildren();
  const layout = scenario.layouts[index];
  const defs = svg(element, 'defs', {});
  const reserved = hatch(defs, 'r' + serial, '#8197a4', '#dce4e9', -45);
  const collision = hatch(defs, 'c' + serial, '#b71b39', '#ffe3e8', 45);
  const cap = BigInt(pool.capacity);
  const extent = scenario.layouts.reduce((n, l) => {
    const h = BigInt(l.heights[pool.id]);
    return h > n ? h : n;
  }, byId('capacity').checked ? cap : 0n) || cap || 1n;
  const start = boundaries.at(0) ?? 0n;
  const end = boundaries.at(-1) ?? 1n;
  const relative = start > 99999n;
  const wideTime = end - (relative ? start : 0n) > 99999n;
  const left = extent > 99999n ? 73 : 46;
  const right = element.clientWidth - (wideTime ? 38 : 18);
  const bottom = element.clientHeight - 43, top = 18;
  // Subtract exact endpoints first so short intervals near 2^63 remain visible.
  const x = n => left + Number(BigInt(n) - start) / Number(end - start) * (right - left);
  const y = n => bottom - Number(n) / Number(extent) * (bottom - top);
  element.toX = x;

  function axisLabel(n, attrs, origin = 0n) {
    const label = n - origin > 99999n ? Number(n - origin).toExponential(2) : String(n - origin);
    svg(svg(element, 'text', attrs, label), 'title', {}, n);
  }
  const grid = {stroke: '#dbe4e7', 'stroke-width': 1};
  if (boundaries.length) {
    const divisions = Math.max(1, Math.min(8, Math.floor((right - left) / (wideTime ? 84 : 45))));
    for (const n of scaleTicks(start, end, divisions)) {
      svg(element, 'line', {x1: x(n), x2: x(n), y1: top, y2: bottom, ...grid});
      axisLabel(n, {x: x(n), y: bottom + 16, 'text-anchor': 'middle'}, relative ? start : 0n);
    }
  }
  for (const n of scaleTicks(0n, extent, Math.floor((bottom - top) / 24))) {
    svg(element, 'line', {x1: left, x2: right, y1: y(n), y2: y(n), ...grid});
    axisLabel(n, {x: left - 6, y: y(n) + 4, 'text-anchor': 'end'});
  }
  svg(element, 'text', {x: left, y: 11}, 'Byte offset');
  svg(element, 'text', {x: (left + right) / 2, y: bottom + 36, 'text-anchor': 'middle'},
    relative ? 'Ticks since ' + start : boundaries.length ? 'Time (ticks)' : 'No timed intervals');

  function region(parent, [a, b], [lo, hi], attrs) {
    return svg(parent, 'rect', {x: x(a), y: y(hi), width: Math.max(.75, x(b) - x(a)),
      height: Math.max(.75, y(lo) - y(hi)), ...attrs});
  }
  for (const pair of pool.reserved) {
    svg(region(element, [start, end], pair, {fill: reserved}), 'title', {}, 'Reserved ' + range(pair));
  }
  const rows = positions[index];
  const focus = rows.get(focusId);
  if (focus?.pool === pool.id && BigInt(focus.padding ?? 0) > 0n) {
    const gap = [focus.floor, BigInt(focus.floor) + BigInt(focus.padding)];
    for (const ticks of buffers.get(focusId).intervals) {
      svg(region(element, ticks, gap, {fill: '#ffe7a8', stroke: '#cc8704'}),
        'title', {}, 'Alignment gap ' + range(gap));
    }
  }
  if (boundaries.length) {
    const cursor = svg(element, 'g', {class: 'cursor'});
    svg(cursor, 'line', {y1: top, y2: bottom, stroke: '#152f38', 'stroke-dasharray': '4 4'});
    svg(cursor, 'path', {d: 'M-5 12h10l-5 7z', fill: '#152f38'});
  }
  for (const buffer of buffers.values()) {
    const row = rows.get(buffer.id);
    if (row.pool !== pool.id || buffer.size === '0') continue;
    for (const pair of buffer.intervals) {
      const group = svg(element, 'g', {class: buffer.id === focusId ? 'block active' : 'block'});
      group.onclick = () => select(buffer.id);
      svg(group, 'title', {}, buffer.id + ' · bytes ' + range([row.offset, row.end]) + ' · ticks ' + range(pair));
      region(group, pair, [row.offset, row.end], {fill: buffer.color,
        'stroke-dasharray': buffer.alias_of ? '5 3' : 'none'});
      const [center, width] = labelSpan(buffer.id, pair, layout.overlaps, x);
      const height = y(row.offset) - y(row.end);
      const line = (text, dy) => svg(group, 'text', {x: center, y: y(row.end) + height / 2 + dy,
        'text-anchor': 'middle'}, text);
      if (width > buffer.id.length * 8 + 12 && height > 21) {
        const showSize = height > 44 && width > bytes(buffer.size).length * 8 + 14;
        line(buffer.id, showSize ? -4 : 4);
        if (showSize) line(bytes(buffer.size), 13);
      }
    }
  }
  for (const hit of layout.overlaps) {
    if (hit.pool !== pool.id) continue;
    const ticks = hit.ticks.length ? hit.ticks : hit.ids.flatMap(id => buffers.get(id).intervals);
    for (const pair of ticks) {
      region(element, pair, hit.bytes, {class: 'overlay', fill: collision, stroke: '#b71b39', 'stroke-width': 2});
    }
  }
  if (cap < extent) {
    svg(element, 'line', {x1: left, x2: right, y1: y(cap), y2: y(cap), stroke: '#b71b39', 'stroke-width': 2});
  }
}

function drawCharts() {
  charts.forEach(draw);
  updateTime();
}

function load() {
  scenario = scenarios[Number(byId('delay').checked)] ?? scenarios[0];
  const {instance, layouts} = scenario;
  buffers = indexed(instance.buffers);
  instance.buffers.forEach((buffer, i) => { buffer.color = colors[i % colors.length]; });
  positions = layouts.map(layout => indexed(layout.positions));
  boundaries = [...new Set(instance.buffers.flatMap(b => b.intervals.flat()).map(BigInt))]
    .sort((a, b) => a < b ? -1 : 1);
  byId('time').hidden = !boundaries.length;
  byId('scrub').max = Math.max(0, boundaries.length - 1);
  byId('scrub').value = scenarios.length > 1 ? boundaries.indexOf(2n) : 0;
  byId('demo').hidden = scenarios.length === 1;
  summarize();

  const pools = byId('pools');
  pools.replaceChildren();
  charts.length = 0;
  for (const pool of instance.pools) {
    const card = add(pools, 'section');
    card.className = 'card';
    const heading = add(card, 'div');
    heading.className = 'pool';
    add(heading, 'h2', pool.id);
    add(heading, 'p', bytes(pool.capacity) + ' capacity'
      + (pool.reserved.length ? ' · reserved ' + ranges(pool.reserved) : ''));
    const pair = add(card, 'div');
    pair.className = 'charts';
    layouts.forEach((layout, index) => {
      const figure = add(pair, 'figure');
      const caption = add(figure, 'figcaption', names[index]);
      add(caption, 'span', bytes(layout.heights[pool.id]) + ' extent');
      const element = svg(figure, 'svg', {class: 'chart', role: 'img',
        'aria-label': names[index] + ' for ' + pool.id + '. Use the buffer list for details.'});
      charts.push({element, pool, index, serial: charts.length});
    });
  }
  byId('filter').disabled = !buffers.size;
  listBuffers();
  select(focusId ?? (scenarios.length > 1 ? 'encode' : instance.buffers[0]?.id));
}

byId('filter').oninput = listBuffers;
byId('scrub').oninput = updateTime;
byId('delay').onchange = load;
byId('capacity').onchange = drawCharts;
load();
new ResizeObserver(drawCharts).observe(byId('pools'));
