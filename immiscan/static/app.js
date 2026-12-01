const $ = id => document.getElementById(id);
let tab = 'scans', selected = null, state = {scans: [], photos: []}, regions = [], regionIndex = -1;
let scanImage = null, dragStart = null, loading = false, settingsLoaded = false, lastMessage = '';
const modeNames = {manual: 'Manual', semi: 'Semi automatic', automatic: 'Fully automatic'};

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'X-ImmiScan': '1'}, body: body instanceof FormData ? body : JSON.stringify(body)
  };
  if (body !== undefined && !(body instanceof FormData)) options.headers['Content-Type'] = 'application/json';
  const response = await fetch('/api' + path, options);
  if (response.status === 401) throw new Error('Session authentication failed. Reload and sign in again.');
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
  return result;
}

function notice(text) { $('notice').textContent = text; }
async function action(callback) {
  if (loading) return;
  loading = true;
  try { await callback(); }
  catch (error) { notice(error.message); }
  finally { loading = false; }
}
function items() {
  if (tab === 'scans') return state.scans.filter(s => s.status !== 'processed');
  return state.photos.filter(p => tab === 'imported' ? p.status === 'imported' : p.status !== 'imported');
}
function current() { return items().find(item => item.id === selected); }
function button(text, callback, className = '') {
  const element = document.createElement('button');
  element.type = 'button'; element.textContent = text; element.className = className;
  element.addEventListener('click', callback);
  return element;
}
function sidebar() {
  const list = $('items'); list.replaceChildren();
  for (const item of items()) {
    const element = button(item.name, () => choose(item.id), 'item' + (item.id === selected ? ' selected' : ''));
    const status = document.createElement('small');
    status.textContent = item.status;
    element.append(status);
    if (item.error) {
      const error = document.createElement('small'); error.className = 'error'; error.textContent = item.error;
      element.append(error);
    }
    list.append(element);
  }
  $('empty').hidden = !!items().length;
  $('empty').textContent = tab === 'scans' ? 'Upload scans or add them to the watched folder.' : 'No photos here yet.';
  $('uploadLabel').hidden = tab !== 'scans';
  $('importAll').hidden = tab !== 'photos';
  $('importAll').disabled = !items().some(p => ['review', 'error'].includes(p.status));
}
function lockReview() {
  const item = current();
  const locked = !item || item.status === 'importing' || !!item.asset_id || state.mode === 'automatic';
  for (const id of ['date', 'tags', 'approximate', 'save', 'rotate']) $(id).disabled = locked;
  $('importOne').disabled = !item || item.status === 'importing' || state.mode === 'automatic';
  $('importOne').textContent = item?.asset_id ? 'Retry import / tags' : 'Save & import';
}
async function refresh() {
  state = await api('/state');
  $('scanCount').textContent = state.scans.filter(s => s.status !== 'processed').length;
  $('photoCount').textContent = state.photos.filter(p => p.status !== 'imported').length;
  $('importCount').textContent = state.photos.filter(p => p.status === 'imported').length;
  $('modeBadge').textContent = modeNames[state.mode];
  $('activity').textContent = state.active ? 'Working — ' + state.active.split(':')[0] : 'Ready';
  if (state.message && state.message !== lastMessage) { notice(state.message); lastMessage = state.message; }
  if (tab !== 'settings') {
    sidebar();
    if (selected && !current()) choose(null);
    lockReview();
  }
}
function choose(id) {
  selected = id; regions = []; regionIndex = -1; scanImage = null;
  sidebar(); drawRegions();
  const item = current();
  $('selectedName').textContent = item ? item.name : '';
  $('viewerEmpty').hidden = !!item;
  $('canvas').hidden = !item || tab !== 'scans';
  $('photo').hidden = !item || tab === 'scans';
  $('scanTools').hidden = !item || tab !== 'scans';
  $('review').hidden = !item || tab !== 'photos';
  $('importedInfo').hidden = !item || tab !== 'imported';
  if (!item) return;
  if (tab === 'scans') {
    const image = new Image();
    const requested = id;
    image.onload = () => {
      if (selected !== requested || tab !== 'scans') return;
      scanImage = image;
      $('canvas').width = image.naturalWidth;
      $('canvas').height = image.naturalHeight;
      paint();
    };
    image.onerror = () => notice('Cannot preview this scan. Check its error message or upload a readable copy.');
    image.src = '/api/image/scans/' + id;
  } else {
    $('photo').src = '/api/image/photos/' + id + '?v=' + Date.now();
    const info = item.metadata;
    $('date').value = info.date;
    $('tags').value = info.tags.join(', ');
    $('approximate').checked = info.approximate;
    if (tab === 'imported') {
      $('importedInfo').textContent = `Imported to Immich. Date: ${info.date || 'unknown'}${info.approximate ? ' (approximate)' : ''}. Tags: scanned, new${info.tags.length ? ', ' + info.tags.join(', ') : ''}. Remove new in Immich after reviewing faces and details.`;
    }
  }
  lockReview();
}
function switchTab(next) {
  tab = next; selected = null;
  for (const element of document.querySelectorAll('nav button')) element.classList.toggle('selected', element.dataset.tab === next);
  $('settings').hidden = tab !== 'settings';
  $('workspace').hidden = tab === 'settings';
  if (tab === 'settings') action(loadSettings);
  else choose(null);
}
for (const element of document.querySelectorAll('nav button')) element.addEventListener('click', () => switchTab(element.dataset.tab));

function paint(preview = null) {
  const canvas = $('canvas'), ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!scanImage) return;
  ctx.drawImage(scanImage, 0, 0);
  const toDraw = preview ? [...regions, preview] : regions;
  toDraw.forEach((region, index) => {
    ctx.save();
    ctx.translate(region.x * canvas.width, region.y * canvas.height);
    ctx.rotate(region.angle * Math.PI / 180);
    ctx.lineWidth = Math.max(canvas.width / 450, 2);
    ctx.strokeStyle = index === regionIndex ? '#ffdb75' : '#9de2b1';
    const w = region.w * canvas.width, h = region.h * canvas.height;
    ctx.strokeRect(-w / 2, -h / 2, w, h);
    ctx.font = `${Math.max(canvas.width / 50, 18)}px sans-serif`;
    ctx.fillStyle = '#ffdb75';
    ctx.fillText(String(index + 1), -w / 2 + 8, -h / 2 + 28);
    ctx.restore();
  });
}
function drawRegions() {
  const list = $('regions'); list.replaceChildren();
  regions.forEach((region, index) => list.append(button('Photo ' + (index + 1), () => {
    regionIndex = index; drawRegions(); paint();
  }, index === regionIndex ? 'selected' : '')));
  $('regionEditor').hidden = regionIndex < 0;
  $('process').disabled = !regions.length;
  if (regionIndex >= 0) {
    const r = regions[regionIndex];
    for (const [field, key] of [['rx','x'], ['ry','y'], ['rw','w'], ['rh','h'], ['ra','angle']]) {
      $(field).value = (r[key] * (key === 'angle' ? 1 : 100)).toFixed(2);
    }
  }
}
function point(event) {
  const box = $('canvas').getBoundingClientRect();
  return {x: Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)),
    y: Math.max(0, Math.min(1, (event.clientY - box.top) / box.height))};
}
function rectangle(a, b) { return {x: (a.x+b.x)/2, y: (a.y+b.y)/2, w: Math.abs(a.x-b.x), h: Math.abs(a.y-b.y), angle: 0}; }
$('canvas').addEventListener('pointerdown', event => {
  if (!scanImage) return;
  dragStart = point(event); $('canvas').setPointerCapture(event.pointerId);
});
$('canvas').addEventListener('pointermove', event => {
  if (dragStart) paint(rectangle(dragStart, point(event)));
});
$('canvas').addEventListener('pointerup', event => {
  if (!dragStart) return;
  const region = rectangle(dragStart, point(event)); dragStart = null;
  if (region.w >= .005 && region.h >= .005) { regions.push(region); regionIndex = regions.length - 1; }
  drawRegions(); paint();
});
$('canvas').addEventListener('pointercancel', () => { dragStart = null; paint(); });
for (const [field, key] of [['rx','x'], ['ry','y'], ['rw','w'], ['rh','h'], ['ra','angle']]) {
  $(field).addEventListener('input', () => {
    if (regionIndex < 0 || !$(field).validity.valid || !$(field).value) return;
    regions[regionIndex][key] = Number($(field).value) / (key === 'angle' ? 1 : 100);
    paint();
  });
}
$('whole').addEventListener('click', () => { regions = [{x:.5, y:.5, w:1, h:1, angle:0}]; regionIndex=0; drawRegions(); paint(); });
$('clear').addEventListener('click', () => { regions=[]; regionIndex=-1; drawRegions(); paint(); });
$('removeRegion').addEventListener('click', () => { regions.splice(regionIndex, 1); regionIndex=regions.length-1; drawRegions(); paint(); });
$('detect').addEventListener('click', () => action(async () => {
  const id = selected;
  const result = await api('/scans/' + id + '/detect', {});
  if (selected !== id) return;
  regions = result.regions; regionIndex=0; drawRegions(); paint(); notice(`Found ${regions.length} photo(s). Check the outlines, then create crops.`);
}));
$('process').addEventListener('click', () => action(async () => {
  if (!selected || !regions.length) return;
  const result = await api('/scans/' + selected + '/process', {regions});
  notice(result.message); await refresh();
}));
$('upload').addEventListener('change', () => action(async () => {
  for (const file of $('upload').files) {
    const form = new FormData(); form.append('scan', file);
    await api('/upload', form);
  }
  $('upload').value = ''; notice('Scans added.'); await refresh();
}));
function reviewData() { return {date:$('date').value.trim(), tags:$('tags').value, approximate:$('approximate').checked}; }
function nextPhoto() {
  const list = items(), index = list.findIndex(item => item.id === selected);
  choose(list[(index + 1) % list.length]?.id || null);
}
$('review').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    const result = await api('/photos/' + selected + '/save', reviewData());
    notice(result.message); await refresh(); nextPhoto(); $('date').focus();
  });
});
$('skip').addEventListener('click', nextPhoto);
$('rotate').addEventListener('click', () => action(async () => {
  const id = selected, data = reviewData();
  await api('/photos/' + id + '/rotate', {});
  $('photo').src = '/api/image/photos/' + id + '?v=' + Date.now();
  $('date').value=data.date; $('tags').value=data.tags; $('approximate').checked=data.approximate;
}));
$('importOne').addEventListener('click', () => action(async () => {
  if (!current().asset_id) await api('/photos/' + selected + '/save', reviewData());
  const result = await api('/photos/' + selected + '/import', {});
  notice(result.message); await refresh();
}));
$('importAll').addEventListener('click', () => action(async () => {
  if (!confirm('Import all queued photos with their saved review details? Unsaved edits are not included.')) return;
  const result = await api('/import', {}); notice(result.message);
}));

async function loadSettings() {
  const config = await api('/settings'), form = $('settings');
  for (const [key, value] of Object.entries(config)) {
    const input = form.elements.namedItem(key);
    if (!input) continue;
    if (input.type === 'checkbox') input.checked = value;
    else input.value = ['margin', 'min_photo_area'].includes(key) ? Number((value * 100).toFixed(3)) : value;
  }
  form.elements.api_key.value = ''; form.elements.clear_api_key.checked = false;
  $('keyStatus').textContent = config.api_key_set ? 'An API key is saved. Its value is never returned to the browser.' : 'No API key saved.';
  settingsLoaded = true;
}
$('settings').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    if (!settingsLoaded) return;
    const data = {};
    for (const input of $('settings').elements) {
      if (!input.name) continue;
      data[input.name] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value;
    }
    data.margin /= 100; data.min_photo_area /= 100;
    if (data.mode === 'automatic' && !confirm('Fully automatic mode will crop and import existing waiting items too. Continue?')) return;
    await api('/settings', data); await loadSettings(); await refresh(); notice('Settings saved.');
  });
});
$('test').addEventListener('click', () => action(async () => { const result = await api('/test-connection', {}); notice(result.message + ' Version: ' + result.version); }));
refresh().catch(error => notice(error.message));
setInterval(() => { if (!loading) refresh().catch(error => notice(error.message)); }, 3000);
