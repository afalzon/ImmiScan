const $ = id => document.getElementById(id);
const profileId = document.body.dataset.profile;
const isAdmin = document.body.dataset.admin === 'true';
let tab = 'scans', selected = null, state = {scans: [], photos: []}, regions = [], regionIndex = -1;
let scanImage = null, dragStart = null, loading = false, settingsLoaded = false, lastMessage = '';
let photoCropping = false;
let initialNavigation = true, userNavigated = false;
let whiteAnalysisVersion = 0;

async function api(path, body) {
  const options = {headers: {'X-ImmiScan-Profile': profileId}};
  if (body !== undefined) {
    options.method = 'POST';
    options.headers['X-ImmiScan'] = '1';
    options.body = body instanceof FormData ? body : JSON.stringify(body);
  }
  if (body !== undefined && !(body instanceof FormData)) options.headers['Content-Type'] = 'application/json';
  const response = await fetch('/api' + path, options);
  if (response.status === 401) throw new Error('Session expired. Reload and sign in again.');
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status}).`);
  return result;
}
function imageUrl(kind, id) {
  return '/api/image/' + kind + '/' + id + '?profile=' + encodeURIComponent(profileId) + '&v=' + Date.now();
}

function notice(text) { $('notice').textContent = text; }
function settingsNotice(text) { $('settingsNotice').textContent = text; }
function clearWhiteAnalysis() {
  whiteAnalysisVersion++;
  $('regionWhiteInfo').hidden = true;
  $('photoWhiteInfo').hidden = true;
}
function showWhiteAnalysis(prefix, names, percentages, result) {
  const rows = $(prefix + 'WhiteRows'); rows.replaceChildren();
  percentages.forEach((value, index) => {
    const row = document.createElement('tr');
    for (const text of [names[index], value.toFixed(3) + '%', value >= result.threshold ? 'At or above' : 'Below']) {
      const cell = document.createElement('td'); cell.textContent = text; row.append(cell);
    }
    rows.append(row);
  });
  $(prefix + 'WhiteSummary').textContent = `Threshold: ${result.threshold}% (${result.enabled ? 'filter enabled' : 'filter off'}). Crops at or above the threshold are skipped when the filter is enabled. Values are rounded; comparisons use the exact percentage. Near-white means all RGB channels are at least 245.`;
  $(prefix + 'WhiteInfo').hidden = false;
}
async function action(callback, report = notice) {
  if (loading) return;
  loading = true;
  try { await callback(); }
  catch (error) { report(error.message); }
  finally { loading = false; }
}
function items() {
  if (tab === 'scans') return state.scans.filter(s => !['processed', 'expired'].includes(s.status) && !s.status.startsWith('ignored_'));
  return state.photos.filter(p => tab === 'imported' ? p.status === 'imported' : !['imported', 'returned', 'discarded', 'expired'].includes(p.status));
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
    status.textContent = item.status === 'recrop' ? 'returned for re-cropping' : item.status;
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
  $('refreshScans').hidden = tab !== 'scans';
  $('importAll').hidden = tab !== 'photos';
  $('importAll').disabled = photoCropping || !items().some(p => ['review', 'error'].includes(p.status));
  $('resetPhotos').hidden = tab !== 'photos';
  $('resetPhotos').disabled = photoCropping || !items().some(p => ['review', 'error'].includes(p.status) && !p.asset_id);
}
function lockReview() {
  const item = current();
  $('rotationGrid').hidden = !$('showRotationGrid').checked || tab !== 'photos' || !item || photoCropping || $('photo').hidden;
  const automaticRunning = state.mode === 'automatic';
  const locked = !item || item.status === 'importing' || !!item.asset_id || automaticRunning;
  const pendingRotation = !$('fineAngle').validity.valid || $('fineAngle').value === '' || Number($('fineAngle').value) !== 0;
  for (const id of ['date', 'tags', 'description', 'batchDescription', 'approximate', 'fineAngle', 'fineLeft', 'fineRight',
    'rotateLeft45', 'rotateLeft90', 'rotateRight45', 'rotateRight90']) $(id).disabled = locked;
  $('save').disabled = locked || pendingRotation;
  $('cropPhoto').disabled = locked || pendingRotation;
  $('applyPhotoCrop').disabled = locked || !photoCropping || !scanImage || regions.length !== 1;
  $('applyFine').disabled = locked || !$('fineAngle').validity.valid || $('fineAngle').value === '' || Number($('fineAngle').value) === 0;
  $('resetFine').disabled = locked || !pendingRotation;
  $('importOne').disabled = !item || item.status === 'importing' || automaticRunning || pendingRotation;
  $('returnPhoto').disabled = !item || !['review', 'error'].includes(item.status) || !!item.asset_id;
  $('removePhoto').disabled = !item || !['review', 'error'].includes(item.status) || !!item.asset_id;
  $('importOne').textContent = item?.asset_id ? 'Retry import / tags' : 'Save & import';
}
async function refresh() {
  state = await api('/state');
  if (initialNavigation) {
    initialNavigation = false;
    if (!userNavigated && state.mode === 'semi') switchTab('photos');
  }
  $('scanCount').textContent = state.scans.filter(s => !['processed', 'expired'].includes(s.status) && !s.status.startsWith('ignored_')).length;
  $('photoCount').textContent = state.photos.filter(p => !['imported', 'returned', 'discarded', 'expired'].includes(p.status)).length;
  $('importCount').textContent = state.photos.filter(p => p.status === 'imported').length;
  $('modeSelect').value = state.mode;
  $('activity').textContent = state.active ? 'Working — ' + state.active.split(':')[0] : 'Ready';
  if (state.message && state.message !== lastMessage) { notice(state.message); lastMessage = state.message; }
  if (['scans', 'photos', 'imported'].includes(tab)) {
    sidebar();
    if (selected && !current()) choose(null);
    lockReview();
  }
}
function choose(id) {
  clearWhiteAnalysis();
  selected = id; regions = []; regionIndex = -1; scanImage = null; dragStart = null; photoCropping = false;
  $('canvas').setAttribute('aria-label', 'Scan crop editor');
  $('fineAngle').value = '0'; $('photo').style.transform = '';
  $('rotationGrid').hidden = true;
  sidebar(); drawRegions(); updateCropPreview();
  const item = current();
  $('selectedName').textContent = item ? item.name : '';
  $('viewerEmpty').hidden = !!item;
  $('canvas').hidden = !item || tab !== 'scans';
  $('photo').hidden = !item || tab === 'scans';
  $('scanTools').hidden = !item || tab !== 'scans';
  $('recropHint').hidden = !item || tab !== 'scans' || item.status !== 'recrop';
  $('review').hidden = !item || tab !== 'photos';
  $('photoCropTools').hidden = true;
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
    image.src = imageUrl('scans', id);
  } else {
    $('photo').hidden = !item.file_available;
    if (item.file_available) $('photo').src = imageUrl('photos', id);
    const info = item.metadata;
    $('date').value = info.date;
    $('tags').value = info.tags.join(', ');
    $('description').value = info.description || '';
    $('approximate').checked = info.approximate;
    if (tab === 'imported') {
      $('importedInfo').textContent = `Imported to Immich.${item.file_available ? '' : ' Local image removed by data cleanup.'} Date: ${info.date || 'unknown'}${info.approximate ? ' (approximate)' : ''}. Tags: scanned, new${info.tags.length ? ', ' + info.tags.join(', ') : ''}.${info.description ? ' Saved description: ' + info.description + '.' : ''} Remove new in Immich after reviewing faces and details.`;
    }
  }
  lockReview();
}
function switchTab(next) {
  tab = next; selected = null; photoCropping = false; scanImage = null; dragStart = null;
  for (const element of document.querySelectorAll('[data-tab]')) {
    const active = element.dataset.tab === next;
    element.classList.toggle('selected', active);
    if (active) element.setAttribute('aria-current', 'page');
    else element.removeAttribute('aria-current');
  }
  $('settings').hidden = tab !== 'settings';
  $('profiles').hidden = tab !== 'profiles';
  $('account').hidden = tab !== 'account';
  $('workspace').hidden = ['settings', 'profiles', 'account'].includes(tab);
  if (tab === 'settings') action(loadSettings);
  else if (tab === 'profiles') action(loadProfiles, profilesNotice);
  else if (tab === 'account') $('accountNotice').textContent = '';
  else choose(null);
}
for (const element of document.querySelectorAll('[data-tab]')) element.addEventListener('click', () => {
  userNavigated = true;
  switchTab(element.dataset.tab);
});
function confirmModeChange(mode) {
  if (mode === state.mode) return true;
  if (mode === 'automatic') return confirm('Fully automatic mode will crop and import existing waiting items too. Continue?');
  if (mode === 'semi' && state.scans.some(scan => scan.status === 'recrop'))
    return confirm('Semi automatic mode will re-detect returned scans, potentially duplicating existing photos, including imported ones. Continue?');
  return true;
}
$('modeSelect').addEventListener('change', () => {
  if (loading) { $('modeSelect').value = state.mode; return; }
  action(async () => {
    const mode = $('modeSelect').value;
    if (!confirmModeChange(mode)) { $('modeSelect').value = state.mode; return; }
    $('modeSelect').disabled = true;
    notice('Changing mode after any current work finishes…');
    try {
      const result = await api('/mode', {mode});
      await refresh();
      if (settingsLoaded) $('settings').elements.mode.value = state.mode;
      notice(result.message);
    } catch (error) {
      $('modeSelect').value = state.mode;
      throw error;
    } finally { $('modeSelect').disabled = false; }
  });
});

function updateCropPreview() {
  const region = regions[regionIndex], panel = $('cropPreviewPanel');
  panel.hidden = tab !== 'scans' || !scanImage || !region;
  if (panel.hidden) return;
  const number = regionIndex + 1;
  $('cropPreviewTitle').textContent = `Photo ${number} preview`;
  const canvas = $('cropPreview'), ctx = canvas.getContext('2d');
  canvas.setAttribute('aria-label', `Photo ${number} crop preview`);
  const iw = scanImage.naturalWidth, ih = scanImage.naturalHeight;
  const factor = 1 + 2 * region.margin;
  const width = region.w * iw * factor, height = region.h * ih * factor;
  const scale = Math.min(1, 720 / Math.max(width, height));
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const angle = region.angle * Math.PI / 180, cx = region.x * iw, cy = region.y * ih;
  const extentX = (Math.abs(width * Math.cos(angle)) + Math.abs(height * Math.sin(angle))) / 2;
  const extentY = (Math.abs(width * Math.sin(angle)) + Math.abs(height * Math.cos(angle))) / 2;
  const left = Math.min(0, cx - extentX - 1), top = Math.min(0, cy - extentY - 1);
  const right = Math.max(iw, cx + extentX + 1), bottom = Math.max(ih, cy + extentY + 1);
  ctx.translate(canvas.width / 2, canvas.height / 2);
  ctx.scale(canvas.width / width, canvas.height / height);
  ctx.rotate(-angle);
  ctx.translate(-cx, -cy);
  ctx.drawImage(scanImage, 0, 0);
  // Match the cropper's replicated borders when the crop extends beyond the scan.
  if (left < 0) ctx.drawImage(scanImage, 0, 0, 1, ih, left, 0, -left, ih);
  if (right > iw) ctx.drawImage(scanImage, iw - 1, 0, 1, ih, iw, 0, right - iw, ih);
  if (top < 0) ctx.drawImage(scanImage, 0, 0, iw, 1, 0, top, iw, -top);
  if (bottom > ih) ctx.drawImage(scanImage, 0, ih - 1, iw, 1, 0, ih, iw, bottom - ih);
  if (left < 0 && top < 0) ctx.drawImage(scanImage, 0, 0, 1, 1, left, top, -left, -top);
  if (right > iw && top < 0) ctx.drawImage(scanImage, iw - 1, 0, 1, 1, iw, top, right - iw, -top);
  if (left < 0 && bottom > ih) ctx.drawImage(scanImage, 0, ih - 1, 1, 1, left, ih, -left, bottom - ih);
  if (right > iw && bottom > ih) ctx.drawImage(scanImage, iw - 1, ih - 1, 1, 1, iw, ih, right - iw, bottom - ih);
}

function paint(preview = null) {
  const canvas = $('canvas'), ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!preview) updateCropPreview();
  if (!scanImage) return;
  ctx.drawImage(scanImage, 0, 0);
  const pixel = canvas.width / (canvas.getBoundingClientRect().width || canvas.width);
  const toDraw = preview ? (photoCropping ? [preview] : [...regions, preview]) : regions;
  toDraw.forEach((region, index) => {
    ctx.save();
    ctx.translate(region.x * canvas.width, region.y * canvas.height);
    ctx.rotate(region.angle * Math.PI / 180);
    const colour = index === regionIndex ? '#ffdb75' : '#8be9f2';
    const w = region.w * canvas.width, h = region.h * canvas.height;
    function outline(width, height, dashed = false) {
      ctx.setLineDash(dashed ? [8 * pixel, 5 * pixel] : []);
      ctx.strokeStyle = '#080d13'; ctx.lineWidth = 6 * pixel;
      ctx.strokeRect(-width / 2, -height / 2, width, height);
      ctx.strokeStyle = colour; ctx.lineWidth = 3 * pixel;
      ctx.strokeRect(-width / 2, -height / 2, width, height);
    }
    outline(w, h);
    if (region.margin) {
      const factor = 1 + 2 * region.margin;
      outline(w * factor, h * factor, true);
    }
    ctx.setLineDash([]);
    ctx.font = `bold ${14 * pixel}px sans-serif`;
    const label = String(index + 1), badgeWidth = Math.max(24 * pixel, ctx.measureText(label).width + 12 * pixel);
    ctx.fillStyle = '#080d13';
    ctx.fillRect(-w / 2, -h / 2, badgeWidth + 4 * pixel, 26 * pixel);
    ctx.fillStyle = colour;
    ctx.fillRect(-w / 2 + 2 * pixel, -h / 2 + 2 * pixel, badgeWidth, 22 * pixel);
    ctx.fillStyle = '#080d13'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(label, -w / 2 + 2 * pixel + badgeWidth / 2, -h / 2 + 13 * pixel);
    ctx.restore();
  });
}
window.addEventListener('resize', () => { if (scanImage) paint(); });
function drawRegions() {
  const list = $('regions'); list.replaceChildren();
  regions.forEach((region, index) => {
    const element = button('Photo ' + (index + 1), () => {
      regionIndex = index; drawRegions(); paint();
    }, index === regionIndex ? 'selected' : '');
    element.setAttribute('aria-pressed', index === regionIndex ? 'true' : 'false');
    list.append(element);
  });
  $('regionEditor').hidden = regionIndex < 0;
  $('process').disabled = !regions.length;
  if (regionIndex >= 0) {
    const r = regions[regionIndex];
    for (const [field, key] of [['rx','x'], ['ry','y'], ['rw','w'], ['rh','h'], ['ra','angle']]) {
      $(field).value = (r[key] * (key === 'angle' ? 1 : 100)).toFixed(2);
    }
    if (!photoCropping) $('rm').value = (r.margin * 100).toFixed(3);
  }
  updateAnalyzeRegionsButton();
}
function updateAnalyzeRegionsButton() {
  $('analyzeRegions').disabled = !regions.length || regionIndex < 0 ||
    ['rx', 'ry', 'rw', 'rh', 'ra', 'rm'].some(id => !$(id).validity.valid || $(id).value === '');
}
function point(event) {
  const box = $('canvas').getBoundingClientRect();
  return {x: Math.max(0, Math.min(1, (event.clientX - box.left) / box.width)),
    y: Math.max(0, Math.min(1, (event.clientY - box.top) / box.height))};
}
function rectangle(a, b) {
  const region = {x: (a.x+b.x)/2, y: (a.y+b.y)/2, w: Math.abs(a.x-b.x), h: Math.abs(a.y-b.y), angle: 0};
  if (!photoCropping) region.margin = state.margin;
  return region;
}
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
  if (region.w >= .005 && region.h >= .005) {
    clearWhiteAnalysis();
    if (photoCropping) regions = [region];
    else regions.push(region);
    regionIndex = regions.length - 1;
  }
  drawRegions(); paint(); lockReview();
});
$('canvas').addEventListener('pointercancel', () => { dragStart = null; paint(); });
for (const [field, key] of [['rx','x'], ['ry','y'], ['rw','w'], ['rh','h'], ['ra','angle']]) {
  $(field).addEventListener('input', () => {
    clearWhiteAnalysis();
    updateAnalyzeRegionsButton();
    if (regionIndex < 0 || !$(field).validity.valid || !$(field).value) return;
    regions[regionIndex][key] = Number($(field).value) / (key === 'angle' ? 1 : 100);
    paint();
  });
}
$('rm').addEventListener('input', () => {
  clearWhiteAnalysis();
  updateAnalyzeRegionsButton();
  if (regionIndex < 0) return;
  $('process').disabled = !$('rm').validity.valid;
  if (!$('rm').validity.valid) return;
  regions[regionIndex].margin = Number($('rm').value) / 100;
  paint();
});
$('whole').addEventListener('click', () => { clearWhiteAnalysis(); regions = [{x:.5, y:.5, w:1, h:1, angle:0, margin:state.margin}]; regionIndex=0; drawRegions(); paint(); });
$('clear').addEventListener('click', () => { clearWhiteAnalysis(); regions=[]; regionIndex=-1; drawRegions(); paint(); });
$('removeRegion').addEventListener('click', () => { clearWhiteAnalysis(); regions.splice(regionIndex, 1); regionIndex=regions.length-1; drawRegions(); paint(); });
$('detect').addEventListener('click', () => action(async () => {
  const id = selected;
  const result = await api('/scans/' + id + '/detect', {});
  if (selected !== id) return;
  clearWhiteAnalysis();
  regions = result.regions.map(region => ({...region, margin:state.margin})); regionIndex=0; drawRegions(); paint(); notice(`Found ${regions.length} photo(s). Check the outlines, then create crops.`);
}));
$('analyzeRegions').addEventListener('click', () => action(async () => {
  if ($('analyzeRegions').disabled) return;
  const id = selected, version = whiteAnalysisVersion, proposed = JSON.stringify(regions);
  notice('Measuring near-white pixels in proposed crops…');
  const result = await api('/scans/' + id + '/whiteness', {regions});
  if (tab !== 'scans' || selected !== id || version !== whiteAnalysisVersion || proposed !== JSON.stringify(regions)) return;
  showWhiteAnalysis('region', result.percentages.map((_, index) => 'Photo ' + (index + 1)), result.percentages, result);
  notice('Near-white measurements ready.');
}));
$('analyzePhoto').addEventListener('click', () => action(async () => {
  const id = selected, version = whiteAnalysisVersion, name = current()?.name;
  if (!id || !name) return;
  notice('Measuring near-white pixels in the saved photo…');
  const result = await api('/photos/' + id + '/whiteness');
  if (tab !== 'photos' || selected !== id || version !== whiteAnalysisVersion) return;
  showWhiteAnalysis('photo', [name], [result.percentage], result);
  notice('Near-white measurement ready.');
}));
$('process').addEventListener('click', () => action(async () => {
  if (!selected || !regions.length || $('process').disabled) return;
  const result = await api('/scans/' + selected + '/process', {regions});
  notice(result.message); await refresh();
}));
$('ignoreScan').addEventListener('click', () => action(async () => {
  if (!selected || !confirm('Ignore this scan in Step 1? Its original and photos are kept. Refresh Step 1 to restore it if it is still in the watched folder.')) return;
  const result = await api('/scans/' + selected + '/ignore', {});
  await refresh(); notice(result.message);
}));
$('refreshScans').addEventListener('click', () => action(async () => {
  if (!confirm('Check the watched folder for scans? Successfully copied files will be removed from the scanner folder. Existing scans and photos will be kept.')) return;
  notice('Refreshing Step 1; checking scan contents…');
  const result = await api('/scans/refresh', {});
  await refresh(); notice(result.message);
}));
$('upload').addEventListener('change', () => action(async () => {
  for (const file of $('upload').files) {
    const form = new FormData(); form.append('scan', file);
    await api('/upload', form);
  }
  $('upload').value = ''; notice('Scans added.'); await refresh();
}));
function reviewData() { return {date:$('date').value.trim(), tags:$('tags').value, description:$('description').value, approximate:$('approximate').checked}; }
function nextPhoto() {
  const list = items(), index = list.findIndex(item => item.id === selected);
  choose(list[(index + 1) % list.length]?.id || null);
}
$('review').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    if ($('save').disabled) return;
    const result = await api('/photos/' + selected + '/save', reviewData());
    notice(result.message); await refresh(); nextPhoto(); $('date').focus();
  });
});
$('skip').addEventListener('click', nextPhoto);
$('batchDescription').addEventListener('click', () => action(async () => {
  if ($('batchDescription').disabled || !confirm('Replace the descriptions of all editable photos in Step 2 with this description? A blank description clears them. Imported, importing and partially uploaded photos are unchanged. Unsaved edits to other fields are not included.')) return;
  const result = await api('/photos/description', {description: $('description').value});
  await refresh();
  notice(result.message);
}));
$('returnPhoto').addEventListener('click', () => action(async () => {
  if (!current() || !confirm('Return this photo to Step 1 for re-cropping? Its review details will not transfer. Other photos remain unchanged. In semi automatic mode the whole scan will be detected again, which can create duplicates of other photos, including imported ones. Switch to Manual first to crop manually.')) return;
  const result = await api('/photos/' + selected + '/return', {});
  await refresh();
  if (state.mode === 'semi') {
    switchTab('photos');
    notice('Returned scan for automatic detection. Existing photos are kept; check for duplicates.');
  } else {
    switchTab('scans');
    choose(result.scan_id);
    notice(result.message);
  }
}));
$('removePhoto').addEventListener('click', () => action(async () => {
  if (!current() || !confirm('Permanently delete this cropped photo? The original scan and other photos are kept.')) return;
  const id = selected, index = items().findIndex(item => item.id === id);
  const result = await api('/photos/' + id + '/remove', {});
  const wasSelected = tab === 'photos' && selected === id;
  await refresh();
  if (wasSelected && tab === 'photos' && !selected) {
    const list = items();
    choose(list[Math.min(index, list.length - 1)]?.id || null);
  }
  notice(result.message);
}));
$('resetPhotos').addEventListener('click', () => action(async () => {
  if (!confirm('Return all unimported current photos to Step 1 for re-cropping? Their review details will not transfer. Originals and imported or partially uploaded photos are kept. In semi automatic mode entire scans will be detected again and may duplicate existing photos, including imported ones. Switch to Manual first to crop manually.')) return;
  const result = await api('/photos/reset', {});
  await refresh();
  if (result.returned && state.mode === 'semi') {
    switchTab('photos');
    notice(result.message + ' Scans will be detected automatically; check for duplicates.');
  } else {
    if (result.returned) switchTab('scans');
    notice(result.message);
  }
}));
$('cropPhoto').addEventListener('click', () => {
  if (loading || $('cropPhoto').disabled) return;
  const id = selected, image = new Image();
  photoCropping = true; scanImage = null; regions = []; regionIndex = -1;
  $('photo').hidden = true; $('canvas').hidden = false; $('review').hidden = true;
  $('photoCropTools').hidden = false; $('canvas').setAttribute('aria-label', 'Photo crop editor');
  paint(); sidebar(); lockReview();
  image.onload = () => {
    if (selected !== id || tab !== 'photos' || !photoCropping) return;
    scanImage = image;
    $('canvas').width = image.naturalWidth; $('canvas').height = image.naturalHeight;
    paint(); lockReview();
  };
  image.onerror = () => {
    if (selected === id && tab === 'photos' && photoCropping) notice('Cannot load the photo for cropping.');
  };
  image.src = imageUrl('photos', id);
});
function finishPhotoCrop() {
  photoCropping = false; scanImage = null; regions = []; regionIndex = -1; dragStart = null;
  $('canvas').hidden = true; $('photo').hidden = false; $('review').hidden = false;
  $('photoCropTools').hidden = true; $('canvas').setAttribute('aria-label', 'Scan crop editor');
  sidebar(); lockReview();
}
$('cancelPhotoCrop').addEventListener('click', finishPhotoCrop);
$('applyPhotoCrop').addEventListener('click', () => action(async () => {
  if ($('applyPhotoCrop').disabled) return;
  const id = selected;
  $('cancelPhotoCrop').disabled = true;
  let result;
  try { result = await api('/photos/' + id + '/crop', {region: regions[0]}); }
  finally { $('cancelPhotoCrop').disabled = false; }
  if (selected !== id || tab !== 'photos' || !photoCropping) return;
  clearWhiteAnalysis();
  finishPhotoCrop();
  $('photo').src = imageUrl('photos', id);
  notice(result.message);
}));
function previewFineRotation() {
  const input = $('fineAngle');
  const angle = input.value !== '' && input.validity.valid ? Number(input.value) : 0;
  $('photo').style.transform = angle ? `rotate(${angle}deg) scale(0.8)` : '';
  lockReview();
}
$('showRotationGrid').addEventListener('change', lockReview);
$('fineAngle').addEventListener('input', previewFineRotation);
for (const [id, delta] of [['rotateLeft90', -90], ['rotateLeft45', -45], ['fineLeft', -1],
  ['fineRight', 1], ['rotateRight45', 45], ['rotateRight90', 90]]) {
  $(id).addEventListener('click', () => {
    const angle = Number($('fineAngle').value) || 0;
    const tenths = Math.round((angle + delta) * 10);
    $('fineAngle').value = (((tenths + 1800) % 3600 + 3600) % 3600 - 1800) / 10;
    previewFineRotation();
  });
}
$('resetFine').addEventListener('click', () => {
  $('fineAngle').value = '0';
  previewFineRotation();
});
$('applyFine').addEventListener('click', () => action(async () => {
  const id = selected;
  const result = await api('/photos/' + id + '/rotate', {degrees: Number($('fineAngle').value)});
  if (selected !== id || tab !== 'photos') return;
  clearWhiteAnalysis();
  $('fineAngle').value = '0';
  previewFineRotation();
  $('photo').src = imageUrl('photos', id);
  notice(result.message);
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
    settingsNotice('');
    const data = {};
    for (const input of $('settings').elements) {
      if (!input.name) continue;
      data[input.name] = input.type === 'checkbox' ? input.checked : input.type === 'number' ? Number(input.value) : input.value;
    }
    data.margin /= 100; data.min_photo_area /= 100;
    if (!confirmModeChange(data.mode)) return;
    if (data.retention_mode === 'all' && !confirm('This can permanently delete unimported scans and photos after the selected number of days. Continue?')) return;
    await api('/settings', data); await loadSettings(); await refresh(); settingsNotice('Settings saved.');
  }, settingsNotice);
});
$('test').addEventListener('click', () => action(async () => {
  settingsNotice('');
  const result = await api('/test-connection', {});
  settingsNotice(result.message + ' Version: ' + result.version);
}, settingsNotice));

function profilesNotice(text) { $('profilesNotice').textContent = text; }
async function loadProfiles() {
  const result = await api('/profiles');
  const select = $('profileSelect');
  select.replaceChildren(new Option('Admin', 'admin'));
  for (const profile of result.profiles.filter(item => item.kind === 'open'))
    select.add(new Option(profile.name, profile.id));
  select.value = result.active;
  const list = $('profileList'); list.replaceChildren();
  for (const profile of result.profiles) {
    const card = document.createElement('div'); card.className = 'card';
    const title = document.createElement('strong');
    title.textContent = profile.name + (profile.kind === 'user' ? ' — user: ' + profile.username : ' — open profile');
    const folder = document.createElement('p'); folder.className = 'muted'; folder.textContent = 'Input folder: ' + profile.input_root;
    card.append(title, folder);
    if (profile.kind === 'user') {
      const form = document.createElement('form');
      const label = document.createElement('label'); label.textContent = 'New temporary password';
      const input = document.createElement('input'); input.type = 'password'; input.minLength = 10;
      input.maxLength = 256; input.required = true; input.autocomplete = 'new-password';
      label.append(input);
      const submit = document.createElement('button'); submit.type = 'submit'; submit.textContent = 'Reset password';
      form.append(label, submit);
      form.addEventListener('submit', event => {
        event.preventDefault();
        action(async () => {
          if (!confirm('Reset this user’s password and sign them out? They must change the temporary password at their next login.')) return;
          const response = await api('/profiles/' + profile.id + '/reset-password', {password: input.value});
          input.value = '';
          profilesNotice(response.message);
        }, profilesNotice);
      });
      card.append(form);
    }
    list.append(card);
  }
}
$('profileForm').elements.kind.addEventListener('change', () => {
  const isUser = $('profileForm').elements.kind.value === 'user';
  $('userFields').hidden = !isUser;
  for (const name of ['username', 'password']) $('profileForm').elements[name].required = isUser;
});
$('profileForm').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    const form = $('profileForm'), fields = form.elements;
    const data = {name: fields.name.value, kind: fields.kind.value, input_root: fields.input_root.value};
    if (data.kind === 'user') { data.username = fields.username.value; data.password = fields.password.value; }
    await api('/profiles', data);
    form.reset(); $('userFields').hidden = true; fields.username.required = false; fields.password.required = false;
    await loadProfiles(); profilesNotice('Profile created.');
  }, profilesNotice);
});
$('profileSelect').addEventListener('change', () => {
  if (loading) { $('profileSelect').value = profileId; return; }
  action(async () => {
  const next = $('profileSelect').value;
  if (next === profileId) return;
  if (!confirm('Switch profiles? Unsaved edits on this page will be lost.')) {
    $('profileSelect').value = profileId;
    return;
  }
  try { await api('/profiles/switch', {id: next}); location.reload(); }
  catch (error) { $('profileSelect').value = profileId; throw error; }
  });
});
$('account').addEventListener('submit', event => {
  event.preventDefault();
  action(async () => {
    const fields = $('account').elements;
    if (fields.new_password.value !== fields.confirm_password.value) throw new Error('New passwords do not match.');
    const result = await api('/change-password', {current_password: fields.current_password.value, new_password: fields.new_password.value});
    $('account').reset(); $('accountNotice').textContent = result.message;
  }, text => { $('accountNotice').textContent = text; });
});
$('logout').addEventListener('click', () => action(async () => { await api('/logout', {}); location.reload(); }));
if (isAdmin) loadProfiles().catch(error => notice(error.message));
refresh().catch(error => notice(error.message));
setInterval(() => { if (!loading) refresh().catch(error => notice(error.message)); }, 3000);
