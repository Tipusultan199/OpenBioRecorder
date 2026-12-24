'use strict';
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const SLOTS = {eeg: 'EEG', emg: 'EMG', eye: 'Eye tracking'};
const DEVICES = {
  eeg: {lsl: 'EEG program with LSL output (NIC2, OpenBCI, BrainVision ...)', brainflow: 'Board through BrainFlow (experimental)', simulated: 'Simulated EEG'},
  emg: {lsl: 'EMG program with LSL output (OpenSignals ...)', plux: 'biosignalsplux directly (experimental)', brainflow: 'Board through BrainFlow (experimental)', simulated: 'Simulated EMG'},
  eye: {neon: 'Pupil Labs Neon glasses', lsl: 'Eye tracker with LSL output', simulated: 'Simulated eye tracker'},
};
const EXPORTS = {
  csv: 'One table per sensor (CSV)', merged: 'One table with all sensors (CSV)', trials: 'One table per trial (CSV)',
  xdf: 'XDF for EEGLAB, MNE and FieldTrip', mat: 'MATLAB file', imotions: 'Tables in the column layout of iMotions',
};
const STREAMS = {eeg: 'EEG', emg: 'EMG', gaze: 'Gaze', imu: 'Head motion'};
const ICONS = {good: '\u2713', warning: '!', problem: '\u2715', wait: '\u2026', off: ''};

let state = null, study = null, known = -1, offset = 0, found = {lsl: [], neon: []};
let view = {seconds: 10, filter: true, table: false, paused: false};

/* ------------------------------------------------------------------------------------------------------- helpers */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== 'list') node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter(c => c !== null && c !== undefined));
  return node;
}
async function get(path) {
  const answer = await (await fetch(path)).json();
  if (!answer.ok) throw new Error(answer.error);
  return answer;
}
async function post(path, body = {}) {
  const answer = await (await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)})).json();
  if (!answer.ok) throw new Error(answer.error);
  return answer;
}
let alertTimer = 0;
function say(text, keep = false) {
  const box = $('#alert');
  box.textContent = text;
  box.hidden = !text;
  clearTimeout(alertTimer);
  if (text && !keep) alertTimer = setTimeout(() => { box.hidden = true; }, 9000);
}
const attempt = action => async event => {
  if (event && event.preventDefault) event.preventDefault();
  try { await action(event); } catch (problem) { say(problem.message); }
};
function clockText(s) {
  s = Math.floor(s);
  const two = x => String(x).padStart(2, '0');
  return (s >= 3600 ? Math.floor(s / 3600) + ':' : '') + two(Math.floor(s / 60) % 60) + ':' + two(s % 60);
}
function lengthText(s) {
  s = Math.round(s);
  return s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s / 60) % 60} min` : s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
}
const status = (level, text) => el('p', {class: 'state'}, el('span', {class: 'dot ' + level, 'aria-hidden': 'true'}, ICONS[level] || ''), el('span', {}, text));
const rateText = s => `${Math.round(Math.abs(s.rate_now - s.rate) < 0.01 * s.rate ? s.rate : s.rate_now)} samples/s`;
const colour = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const copy = x => JSON.parse(JSON.stringify(x));

/* --------------------------------------------------------------------------------------------------------- pages */
function page() { return (location.hash.slice(1) || (state && state.rig.recording ? 'record' : 'sensors')); }
function showPage() {
  const now = ['sensors', 'study', 'record', 'recordings'].includes(page()) ? page() : 'sensors';
  $$('main > section').forEach(s => { s.hidden = s.id !== 'page-' + now; });
  $$('nav a').forEach(a => { a.hash === '#' + now ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); });
  if (now === 'recordings') loadSessions();
}
window.addEventListener('hashchange', showPage);

/* ------------------------------------------------------------------------------------------------------- sensors */
async function change(edit) {
  const next = copy(study);
  edit(next);
  const answer = await post('/api/study', {study: next});
  takeStudy(answer);
}
function takeStudy(answer) {
  study = answer.study;
  known = answer.changes;
  $('#study-name').textContent = study.name;
  drawCards();
  fillStudyForm();
  drawMarkers();
}
function drawCards() {
  const box = $('#cards');
  const open = $$('details', box).map(d => d.open);
  box.replaceChildren(...Object.keys(SLOTS).map((slot, k) => sensorCard(slot, open[k])));
  drawSensorStates();
}
function sensorCard(slot, open) {
  const s = study[slot];
  const set = (key, value) => attempt(() => change(next => { next[slot][key] = value; }))();
  const field = (label, control, hint) => el('label', {class: 'field'}, label, control, hint ? el('small', {}, hint) : null);
  const text = (key, props = {}) => el('input', {value: Array.isArray(s[key]) ? s[key].join(', ') : s[key],
    onchange: e => set(key, Array.isArray(s[key]) ? e.target.value.split(',').map(x => x.trim()).filter(Boolean) :
      typeof s[key] === 'number' ? Number(e.target.value) || 0 : e.target.value.trim()), ...props});
  const choice = (key, options) => el('select', {onchange: e => set(key, e.target.value)},
    ...Object.entries(options).map(([value, label]) => el('option', {value, selected: value === s[key]}, label)));
  const fields = [field('Device', choice('device', DEVICES[slot]))];
  if (s.device === 'lsl') {
    const fitting = found.lsl.filter(d => d.fits.includes(slot)), other = found.lsl.filter(d => !d.fits.includes(slot));
    const names = [...new Set([...fitting, ...other].map(d => d.name))];
    if (s.stream && !names.includes(s.stream)) names.unshift(s.stream);
    const info = name => { const d = found.lsl.find(x => x.name === name); return d ? `${name} (${d.type}, ${d.channels} channels)` : name; };
    fields.push(el('div', {class: 'with-btn'}, field('LSL stream', el('select', {onchange: e => set('stream', e.target.value)},
      el('option', {value: ''}, {eeg: 'The first EEG stream', emg: 'The first EMG stream', eye: 'The first gaze stream'}[slot]),
      ...names.map(n => el('option', {value: n, selected: n === s.stream}, info(n))))), searchButton('lsl')));
  } else if (s.device === 'neon') {
    fields.push(el('div', {class: 'with-btn'}, field('IP address of the phone', text('address', {placeholder: 'empty: search the network', inputMode: 'decimal'})),
      searchButton('neon', slot)),
      el('label', {class: 'check'}, el('input', {type: 'checkbox', checked: s.record_on_phone,
        onchange: e => set('record_on_phone', e.target.checked)}), 'Also record on the phone, with the scene video'));
  } else if (s.device === 'plux') {
    fields.push(field('Bluetooth address', text('address', {placeholder: 'empty: search'}), 'Printed on the back of the hub, for example BTH00:07:80:12:34:56.'));
  } else if (s.device === 'brainflow') {
    fields.push(field('Board', text('board', {placeholder: 'for example CYTON_BOARD'})),
      field('Port or address', text('address', {placeholder: 'for example COM3'}),
        'Serial port, IP address with port, Bluetooth address or device name. Empty: the board is searched.'));
  }
  if (slot !== 'eye') fields.push(field('Channel names, separated by commas', text('channels', {placeholder: 'empty: names from the device'})));
  const more = [];
  if (slot === 'emg') more.push(field('Unit', choice('convert', {auto: 'Automatic', none: 'Keep the numbers of the device', 'plux-emg': 'biosignalsplux counts to mV'})));
  if (['plux', 'simulated'].includes(s.device) && slot !== 'eye') more.push(field('Samples per second', text('rate', {type: 'number', min: 0, step: 'any'}), '0: the usual rate'));
  more.push(field('Delay (ms)', text('latency_ms', {type: 'number', step: 'any'}), 'Measured by the sync test.'),
    field('Time stamps', choice('timing', {auto: 'Automatic', stamps: 'Keep the time stamps', follow: 'Device clock, remove the drift', grid: 'Made on arrival, even them out'})));
  fields.push(el('details', {open: !!open}, el('summary', {}, 'More settings'), ...more));
  const card = el('div', {class: 'card sensor', id: 'card-' + slot, style: `--c:var(--${slot})`},
    el('div', {class: 'row between'}, el('h2', {}, SLOTS[slot]),
      el('label', {class: 'switch'}, el('input', {type: 'checkbox', role: 'switch', checked: s.use, 'aria-label': 'Use ' + SLOTS[slot],
        onchange: e => set('use', e.target.checked)}), el('span', {'aria-hidden': 'true'}))),
    el('div', {class: 'fields'}, ...(s.use ? fields : [])), el('div', {class: 'states', role: 'status'}));
  return card;
}
function searchButton(what, slot) {
  const button = el('button', {class: 'btn', type: 'button', onclick: attempt(async () => {
    button.disabled = true;
    button.textContent = 'Searching ...';
    try {
      const answer = await get('/api/find?what=' + what);
      found[what] = answer.devices;
      if (what === 'neon') {
        if (answer.devices.length) await change(next => { next[slot].address = answer.devices[0].address; });
        else say('No phone was found. Read the IP address in the Neon Companion app (Streaming page) and type it in.');
      } else if (!answer.devices.length) say('No LSL stream is on the network. Start the program of the device and turn on its LSL output.');
    } finally { drawCards(); }
  })}, 'Search');
  return button;
}
function drawSensorStates() {
  if (!state) return;
  for (const slot of Object.keys(SLOTS)) {
    const box = $(`#card-${slot} .states`), sensor = state.rig.sensors[slot];
    if (!box) continue;
    const lines = [];
    if (sensor.state !== 'off') {
      const level = {on: sensor.sending ? 'good' : 'wait', connecting: 'wait', problem: 'problem'}[sensor.state];
      lines.push(status(level, sensor.message));
      if (sensor.warning) lines.push(status('warning', sensor.warning));
      for (const stream of sensor.streams) {
        if (stream.modality === 'EYE_EVENTS') continue;
        const checks = stream.checks.filter(c => c.level !== 'good' && c.level !== 'note');
        const name = STREAMS[stream.modality.toLowerCase()] || stream.name;
        if (sensor.sending) lines.push(status(checks.length ? checks[0].level : 'good',
          `${name}: ${stream.channels.length} channels, ${rateText(stream)}` + (stream.missed ? `, ${stream.missed} lost` : '')));
        checks.forEach(c => lines.push(status(c.level, c.text)));
      }
    }
    $(`#card-${slot} .switch input`).disabled = state.rig.recording;
    $$(`#card-${slot} .fields input, #card-${slot} .fields select, #card-${slot} .fields button`).forEach(x => { x.disabled = state.rig.recording; });
    update(box, lines);
  }
  $('#sync-card').hidden = !(Object.values(state.rig.sensors).filter(s => s.sending).length >= 2 || state.sync.state !== 'idle');
}
function update(box, nodes) {                       // redraw only what changed, so that screen readers stay calm
  const next = el('div', {}, ...nodes);
  if (box.innerHTML !== next.innerHTML) box.replaceChildren(...next.childNodes);
}
function drawSync() {
  const s = state.sync, out = [];
  $('#sync-start').disabled = s.state === 'running' || state.rig.recording;
  if (s.state === 'running') out.push(el('b', {}, s.left_s > 0 ? `Tap now. ${Math.ceil(s.left_s)} s left` : 'Measuring ...'));
  if (s.text) out.push(el('p', {}, s.text));
  if (s.state === 'done') out.push(el('div', {class: 'row'}, el('button', {class: 'btn primary', type: 'button', id: 'sync-save'}, 'Use these delays')));
  if (s.state === 'saved') out.push(status('good', 'The delays are saved and are removed from now on.'));
  const box = $('#sync-out');
  update(box, out);
  const save = $('#sync-save');
  if (save) save.onclick = attempt(async () => { await post('/api/synctest', {action: 'save'}); takeStudy(await get('/api/study')); });
}
$('#sync-start').onclick = attempt(() => post('/api/synctest', {action: 'start'}));

/* --------------------------------------------------------------------------------------------------------- study */
const form = $('#study-form');
$('#exports').append(...Object.entries(EXPORTS).map(([key, label]) => el('label', {class: 'check'}, el('input', {type: 'checkbox', name: 'exports', value: key}), label)));
function fillStudyForm() {
  if (form.dataset.dirty) return;
  for (const input of form.elements) {
    if (!input.name || input.name === 'exports') continue;
    const value = input.name.split('.').reduce((o, k) => o[k], study);
    if (input.type === 'checkbox') input.checked = value;
    else input.value = Array.isArray(value) ? value.join('\n') : value;
  }
  $$('input[name=exports]', form).forEach(x => { x.checked = study.recording.exports.includes(x.value); });
  sumTrials();
}
function readStudyForm() {
  const next = copy(study), lines = t => t.split('\n').map(x => x.trim()).filter(Boolean);
  for (const input of form.elements) {
    if (!input.name || input.name === 'exports') continue;
    const path = input.name.split('.'), last = path.pop(), target = path.reduce((o, k) => o[k], next);
    target[last] = input.type === 'checkbox' ? input.checked : Array.isArray(target[last]) ? lines(input.value) :
      typeof target[last] === 'number' ? Number(input.value) : input.value.trim();
  }
  next.recording.exports = $$('input[name=exports]:checked', form).map(x => x.value);
  return next;
}
function sumTrials() {
  const t = readStudyForm().trials, n = t.tasks.length * t.repeats;
  const time = t.first_rest_s + n * (t.rest_s + t.rest_extra_s / 2 + t.cue_s);
  $('#trial-sum').textContent = !t.use ? 'The trial runner is off.' : `${t.tasks.length} tasks x ${t.repeats} repeats = ${n} trials` +
    (t.start === 'automatic' ? `, about ${lengthText(time)}` + (t.break_every ? ' plus breaks.' : '.') : '.');
}
form.addEventListener('input', () => { form.dataset.dirty = '1'; $('#study-state').textContent = 'Not saved yet'; sumTrials(); });
form.addEventListener('submit', attempt(async () => {
  const answer = await post('/api/study', {study: readStudyForm()});
  delete form.dataset.dirty;
  takeStudy(answer);
  $('#study-state').textContent = 'Saved';
}));
$('#study-file').onchange = attempt(async event => {
  const file = event.target.files[0];
  if (!file) return;
  const answer = await post('/api/study', {toml: await file.text()});
  event.target.value = '';
  delete form.dataset.dirty;
  takeStudy(answer);
  $('#study-state').textContent = `Opened ${file.name}`;
});

/* -------------------------------------------------------------------------------------------------------- record */
$('#start').onclick = attempt(async () => {
  await post('/api/start', {participant: $('#participant').value, note: $('#note').value});
  await poll();
});
$('#stop').onclick = attempt(async () => {
  const t = state.trials;
  if (t && !['ready', 'finished', 'stopped'].includes(t.state) && !confirm('The trials are still running. Stop the recording?')) return;
  await post('/api/stop');
  await poll();
});
function drawMarkers() {
  $('#marker-buttons').replaceChildren(...study.markers.map((label, k) => el('button', {class: 'btn', type: 'button',
    onclick: attempt(() => mark(label))}, label, el('kbd', {}, String(k + 1)))));
}
async function mark(label) {
  await post('/api/marker', {label});
  await poll();
}
function drawFeed() {
  const r = state.rig, names = r.marker_programs;
  update($('#feed'), [...r.marks].reverse().map(m => el('li', {}, el('time', {}, m.time_s === null ? 'not rec.' : clockText(m.time_s)),
    m.label, m.kind === 'lsl' ? el('small', {}, 'LSL') : null)));
  $('#marker-programs').textContent = names.length ? `Also receiving the LSL markers of: ${names.join(', ')}` : '';
}
$('#marker-form').onsubmit = attempt(async () => {
  const input = $('#marker-text');
  if (input.value.trim()) await mark(input.value.trim());
  input.value = '';
});
const trialAction = action => attempt(async () => { await post('/api/trials', {action}); await poll(); });
function drawTrials() {
  const t = state.trials, on = study && study.trials.use, running = t && !['ready', 'finished', 'stopped'].includes(t.state);
  $('#trials-card').hidden = !on && !running;
  if (!on && !running) return;
  const now = [], buttons = [];
  const button = (label, action, kind = '', key = '') => el('button', {class: 'btn ' + kind, type: 'button', 'data-action': action}, label, key ? el('kbd', {style: 'margin-left:8px'}, key) : null);
  if (!running) {
    now.push(el('p', {class: 'soft'}, t && t.state === 'finished' ? `All ${t.total} trials are done.` : t && t.state === 'stopped' ? 'The trials were stopped.' :
      `${study.trials.tasks.length * study.trials.repeats} trials are ready.`));
    buttons.push(button('Start the trials', 'start', 'primary'));
  } else {
    const words = {cue: t.task, rest: 'Rest', waiting: 'Ready', break: 'Break', paused: 'Paused'};
    now.push(el('div', {class: 'task'}, words[t.state] || t.state),
      el('div', {class: 'meter', role: 'progressbar', 'aria-valuenow': t.trial, 'aria-valuemax': t.total, 'aria-label': 'Trials done'}, el('i', {style: `width:${100 * t.trial / t.total}%`})),
      el('div', {class: 'soft'}, `Trial ${t.trial} of ${t.total}` + (t.next ? `. Next: ${t.next}` : '') + (t.bad.length ? `. Marked as bad: ${t.bad.length}` : '')));
    if (['waiting', 'break', 'paused'].includes(t.state)) buttons.push(button(t.state === 'waiting' ? 'Next trial' : 'Go on', 'go', 'primary', 'Space'));
    else buttons.push(button(t.pausing ? 'Pausing ...' : 'Pause', 'pause'));
    buttons.push(button('Repeat this trial', 'repeat', '', 'R'), button('Stop', 'stop', 'quiet'));
  }
  update($('#trial-now'), now);
  update($('#trial-buttons'), buttons);
  $$('#trial-buttons button').forEach(b => {
    b.disabled = !state.rig.recording || (b.dataset.action === 'repeat' && !t.trial);
    b.onclick = trialAction(b.dataset.action);
  });
}
document.addEventListener('keydown', event => {
  if (page() !== 'record' || !state || !study || event.ctrlKey || event.altKey || event.metaKey || event.repeat) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(event.target.tagName)) return;
  const t = state.trials;
  if (/^[1-9]$/.test(event.key) && study.markers[event.key - 1]) attempt(() => mark(study.markers[event.key - 1]))();
  else if (event.key === ' ' && t && ['waiting', 'break', 'paused'].includes(t.state)) { event.preventDefault(); trialAction('go')(); }
  else if (event.key.toLowerCase() === 'r' && t && ['cue', 'rest'].includes(t.state) && t.trial) trialAction('repeat')();
});
function drawRecord() {
  const r = state.rig, on = r.recording, sending = Object.keys(SLOTS).filter(s => r.sensors[s].sending);
  $('#start').hidden = on;
  $('#stop').hidden = !on;
  $('#participant').disabled = $('#note').disabled = on;
  if (on) { $('#participant').value = r.participant; $('#note').value = r.note; }
  $('#start').disabled = !sending.length;
  const waiting = study ? Object.keys(SLOTS).filter(s => study[s].use && !r.sensors[s].sending) : [];
  const names = list => list.map(s => SLOTS[s]).join(', ');
  const job = Object.values(state.jobs).pop();
  $('#rec-info').textContent = on ? `${r.megabytes.toFixed(1)} MB written, ${r.free_gb} GB free` :
    !sending.length ? 'Connect a sensor first.' : waiting.length ? `No data yet from: ${names(waiting)}.` :
    job && job.state !== 'done' ? job.text : `Ready: ${names(sending)}.` + (r.free_gb < 5 ? ` Only ${r.free_gb} GB are free on the disk.` : '');
}

/* ---------------------------------------------------------------------------------------------------- recordings */
let sessionList = [];
async function loadSessions() {
  try {
    const answer = await get('/api/sessions');
    sessionList = answer.sessions;
    $('#base').textContent = answer.base;
    drawSessions();
  } catch (problem) { say(problem.message); }
}
function drawSessions() {
  const body = $('#sessions tbody');
  if (!sessionList.length) return body.replaceChildren(el('tr', {}, el('td', {colSpan: 7, class: 'soft'}, 'There are no recordings yet.')));
  body.replaceChildren(...sessionList.map(s => el('tr', {},
    el('td', {}, s.started), el('td', {}, s.participant || '\u2013', s.note ? el('small', {}, s.note) : null), el('td', {}, s.study),
    el('td', {}, s.running ? 'running' : s.closed ? s.length : 'not closed'),
    el('td', {}, ...s.streams.map(x => el('span', {class: 'chip'}, STREAMS[x] || x))),
    el('td', {class: 'soft'}, s.job ? s.job.text : s.report ? 'Report' : ''),
    el('td', {class: 'act'}, ...(s.running ? [] : [
      s.report ? el('a', {class: 'btn small', href: '/report?folder=' + encodeURIComponent(s.folder), target: '_blank'}, 'Report') : null, ' ',
      el('button', {class: 'btn small', type: 'button', onclick: () => askExport(s)}, 'Make files'), ' ',
      el('button', {class: 'btn small', type: 'button', onclick: attempt(() => post('/api/open', {folder: s.folder}))}, 'Folder')].filter(Boolean))))));
}
$('#open-base').onclick = attempt(() => post('/api/open'));
$('#export-kinds').append(...Object.entries(EXPORTS).map(([key, label]) => el('label', {class: 'check'}, el('input', {type: 'checkbox', value: key}), label)));
function askExport(s) {
  const dialog = $('#export-dialog');
  $('#export-who').textContent = `${s.participant || 'No participant name'}, ${s.started}`;
  $$('input', dialog).forEach(x => { x.checked = study.recording.exports.includes(x.value); });
  dialog.onclose = attempt(async () => {
    if (dialog.returnValue !== 'ok') return;
    await post('/api/export', {folder: s.folder, kinds: $$('input:checked', dialog).map(x => x.value)});
    await loadSessions();
  });
  dialog.returnValue = '';
  dialog.showModal();
}

/* ------------------------------------------------------------------------------------------------------- signals */
const COLOURS = {EEG: '--eeg', EMG: '--emg', GAZE: '--eye', IMU: '--eye', OTHER: '--soft'};
const NAMES = {pupil_diameter_left: 'pupil left', pupil_diameter_right: 'pupil right', eyelid_aperture_left: 'eyelid left'};
const LEFT = 104;
let last = null;
for (const box of $$('.signals')) {
  const redraw = change => { change(); drawSignals(); };
  box.append(
    el('div', {class: 'tools'}, el('h2', {}, 'Live signals'),
      el('label', {}, 'Show', el('select', {class: 'v-seconds', onchange: e => redraw(() => { view.seconds = Number(e.target.value); })},
        ...[5, 10, 20].map(s => el('option', {value: s, selected: s === 10}, s + ' s')))),
      el('label', {}, el('input', {type: 'checkbox', class: 'v-filter', checked: true, onchange: e => redraw(() => { view.filter = e.target.checked; })}), 'Filter on screen'),
      el('label', {}, el('input', {type: 'checkbox', class: 'v-table', onchange: e => redraw(() => { view.table = e.target.checked; })}), 'Table'),
      el('label', {}, el('input', {type: 'checkbox', class: 'v-paused', onchange: e => redraw(() => { view.paused = e.target.checked; })}), 'Freeze')),
    el('div', {class: 'plots'}));
}
const show = (value, size) => { const digits = size >= 100 ? 0 : size >= 10 ? 1 : size >= 1 ? 2 : 3; return value.toFixed(digits); };
function drawSignals() {
  const box = $('main > section:not([hidden]) .plots');
  if (!box) return;
  const tools = box.previousSibling;
  $('.v-seconds', tools).value = view.seconds; $('.v-filter', tools).checked = view.filter;
  $('.v-table', tools).checked = view.table; $('.v-paused', tools).checked = view.paused;
  if (!last || !last.streams.length) {
    if (!$('.empty', box)) box.replaceChildren(el('div', {class: 'empty'}, 'The signals appear here as soon as a sensor sends data.'));
    return;
  }
  const ids = last.streams.map(s => s.id + s.channels.length + view.table).join();
  if (box.dataset.ids !== ids) {
    box.dataset.ids = ids;
    box.replaceChildren(...last.streams.map(s => {
      const plot = el('div', {class: 'plot', 'data-id': s.id}, el('header', {}, el('b', {}, s.name), el('span', {class: 'soft'})));
      plot.append(view.table ? el('div', {class: 'scroll'}) : el('canvas', {role: 'img', 'aria-label': `${s.name}, last seconds. Turn on Table to read the values.`}), el('div', {class: 'tip', hidden: true}));
      plot.addEventListener('pointermove', e => { plot.pointer = e; tip(plot); });
      plot.addEventListener('pointerleave', () => { plot.pointer = null; tip(plot); });
      return plot;
    }));
  }
  for (const s of last.streams) {
    const plot = $(`.plot[data-id="${CSS.escape(s.id)}"]`, box);
    if (!plot) continue;
    const text = `${s.channels.length} channels` + (s.hidden ? ` shown, ${s.hidden} more are recorded` : '');
    $('header .soft', plot).textContent = text;
    if (view.table) drawTable(plot, s); else { drawPlot(plot, s); tip(plot); }
  }
}
function drawTable(plot, s) {
  const cell = (tag, text, num) => el(tag, {class: num ? 'num' : ''}, text);
  $('.scroll', plot).replaceChildren(el('table', {}, el('thead', {}, el('tr', {}, cell('th', 'Channel'), cell('th', 'Now', 1), cell('th', 'Size (RMS)', 1), cell('th', 'Unit'))),
    el('tbody', {}, ...s.channels.map(c => el('tr', {}, cell('td', c.name), cell('td', show(c.last, c.size), 1), cell('td', show(c.rms, c.rms), 1), cell('td', c.unit || '\u2013'))))));
}
function drawPlot(plot, s) {
  const canvas = $('canvas', plot), rows = s.channels.length, row = rows > 16 ? 20 : rows > 8 ? 28 : 38;
  const top = s === last.streams[0] ? 14 : 0;                  // a line for the labels of the markers
  const width = canvas.clientWidth, height = top + rows * row + 20, ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(width * ratio) || canvas.height !== Math.round(height * ratio)) {
    canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio); canvas.style.height = height + 'px';
  }
  const g = canvas.getContext('2d');
  g.setTransform(ratio, 0, 0, ratio, 0, 0);
  g.clearRect(0, 0, width, height);
  const X = f => LEFT + (width - LEFT - 4) * f;
  g.lineWidth = 1; g.strokeStyle = colour('--grid'); g.fillStyle = colour('--soft');
  g.font = '11px system-ui, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'alphabetic';
  const step = last.seconds <= 5 ? 1 : last.seconds <= 10 ? 2 : 5;
  for (let t = 0; t <= last.seconds; t += step) {
    const x = Math.round(X(1 - t / last.seconds)) + .5;
    g.beginPath(); g.moveTo(x, 0); g.lineTo(x, height - 18); g.stroke();
    g.textAlign = t ? 'center' : 'right';
    g.fillText(t ? `\u2212${t} s` : 'now', x, height - 5);
  }
  g.save(); g.setLineDash([3, 3]); g.strokeStyle = colour('--soft'); g.textAlign = 'left';
  let free = -1e9;
  for (const m of last.marks) {
    const x = X(m.x);
    g.beginPath(); g.moveTo(x, 0); g.lineTo(x, height - 18); g.stroke();
    if (s !== last.streams[0]) continue;
    const label = m.label.slice(0, 24), long = g.measureText(label).width, left = x + long + 8 > width ? x - long - 4 : x + 4;
    if (left > free) { g.fillText(label, left, 9); free = Math.max(x, left + long) + 6; }
  }
  g.restore();
  s.channels.forEach((c, k) => {
    const middle = top + row * (k + .5), size = row * .46;
    g.textAlign = 'left'; g.fillStyle = colour('--ink'); g.font = '12.5px system-ui, sans-serif';
    g.fillText((NAMES[c.name] || c.name).slice(0, 15), 0, middle + (row >= 28 ? 0 : 4));
    if (row >= 28 && (k === 0 || s.modality === 'GAZE' || c.size !== s.channels[k - 1].size)) {
      g.fillStyle = colour('--soft'); g.font = '11px system-ui, sans-serif';
      g.fillText(s.modality === 'GAZE' ? `${show(c.middle - c.size, c.size)}\u2013${show(c.middle + c.size, c.size)} ${c.unit}` : `\u00b1${show(c.size, c.size)} ${c.unit}`, 0, middle + 13);
    }
    g.strokeStyle = colour(COLOURS[s.modality] || '--soft'); g.lineWidth = s.modality === 'EMG' ? 1.25 : 1.75; g.lineJoin = 'round';
    g.beginPath();
    let before = -9;
    s.cells.forEach((cell, i) => {
      const x = X((cell + .5) / s.bins), a = middle - s.low[k][i] / 1000 * size, b = middle - s.high[k][i] / 1000 * size;
      if (cell - before > 4) g.moveTo(x, a); else g.lineTo(x, a);
      g.lineTo(x, b);
      before = cell;
    });
    g.stroke();
  });
  plot.data = s;
  plot.top = top;
}
function tip(plot) {
  const box = $('.tip', plot), canvas = $('canvas', plot), e = plot.pointer, s = plot.data;
  if (!e || !canvas || !s) { box.hidden = true; return; }
  const area = canvas.getBoundingClientRect(), width = area.width - LEFT - 4, f = (e.clientX - area.left - LEFT) / width;
  const k = Math.floor((e.clientY - area.top - plot.top) / ((area.height - 20 - plot.top) / s.channels.length));
  if (f < 0 || f > 1 || k < 0 || k >= s.channels.length) { box.hidden = true; return; }
  const cell = f * s.bins, i = s.cells.reduce((best, c, j) => Math.abs(c - cell) < Math.abs(s.cells[best] - cell) ? j : best, 0), c = s.channels[k];
  const at = v => show(c.middle + v / 1000 * c.size, c.size);
  box.textContent = `${NAMES[c.name] || c.name}, ${((1 - f) * last.seconds).toFixed(1)} s ago: ` + (Math.abs(s.cells[i] - cell) > 4 ? 'no data' : `${at(s.low[k][i])} to ${at(s.high[k][i])} ${c.unit}`);
  box.hidden = false;
  const base = plot.getBoundingClientRect(), x = e.clientX - base.left + 14;
  box.style.left = Math.min(x, base.width - box.offsetWidth - 8) + 'px';
  box.style.top = (e.clientY - base.top + 16) + 'px';
  const g = canvas.getContext('2d');
  g.strokeStyle = colour('--soft'); g.lineWidth = 1; g.beginPath();
  g.moveTo(e.clientX - area.left, 0); g.lineTo(e.clientX - area.left, area.height - 18); g.stroke();
}

/* -------------------------------------------------------------------------------------------------------- polling */
let lost = false, seen = '';
async function poll() {
  try {
    state = await get('/api/state');
    offset = state.now - performance.now() / 1000;
    if (lost) { lost = false; say(''); }
    if (state.changes !== known) takeStudy(await get('/api/study'));
    const r = state.rig;
    $('#rec').hidden = !r.recording;
    document.title = (r.recording ? '\u25cf ' : '') + 'OpenBioRecorder';
    drawSensorStates(); drawSync(); drawTrials(); drawFeed(); drawRecord();
    const trouble = r.disk_error || state.problem;
    if (trouble) say(trouble, true);
    const jobs = JSON.stringify(state.jobs) + r.recording;
    if (jobs !== seen) { seen = jobs; if (page() === 'recordings') loadSessions(); }
  } catch (problem) {
    if (problem instanceof TypeError || !state) { lost = true; say('The program does not answer. If you closed it, start OpenBioRecorder again.', true); }
    else say(problem.message);
  }
}
async function pollState() { await poll(); setTimeout(pollState, 400); }
async function pollSignals() {
  if (document.visibilityState === 'visible' && ['sensors', 'record'].includes(page()) && !view.paused && !lost) {
    try {
      last = await get(`/api/signals?seconds=${view.seconds}&bins=${Math.min(1000, Math.round(window.innerWidth / 2))}&filter=${view.filter ? 1 : 0}`);
      drawSignals();
    } catch (problem) { /* the state poll reports it */ }
  }
  setTimeout(pollSignals, 90);
}
setInterval(() => {
  if (state && state.rig.recording) $('#rec-time').textContent = clockText(state.rig.seconds + performance.now() / 1000 + offset - state.now);
}, 200);
$('#quit').onclick = attempt(async () => {
  if (!confirm(state && state.rig.recording ? 'A recording is running. Stop it and close the program?' : 'Close OpenBioRecorder?')) return;
  await post('/api/quit');
  document.body.replaceChildren(el('main', {}, el('h1', {}, 'OpenBioRecorder is closed.'), el('p', {class: 'soft'}, 'You can close this page.')));
  lost = true;
});
window.addEventListener('resize', drawSignals);
showPage();
pollState().then(showPage);
pollSignals();
