'use strict';

const $ = selector => document.querySelector(selector);
const viewer = $('#viewer');
const stage = $('#stage');
const confirmation = $('#confirm');
const filters = document.querySelectorAll('[data-kind]');
const clock = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
const calendar = new Intl.DateTimeFormat(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
const fullDate = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' });
const kind = item => item.kind === 'video' ? 'video' : 'photo';
const source = item => item.source === 'agent' ? 'Agent' : item.source === 'printer' ? 'Printer' : 'Phone';
const when = item => fullDate.format(new Date(item.received_at));
const endpoint = item => '/gallery/' + encodeURIComponent(item.id);
const preview = (item, size = 640) => endpoint(item) + '/preview?max_edge=' + size;
const original = item => endpoint(item) + '/file';

let items = [];
let shown = [];
let filter = 'all';
let reviewed = null;
let pendingDelete = null;
let request = null;
let clockOffset = 0;
let messageTimer;

function announce(text) {
  clearTimeout(messageTimer);
  $('#message').textContent = text;
  messageTimer = setTimeout(() => { $('#message').textContent = ''; }, 3500);
}

function day(date) {
  const today = new Date(Date.now() + clockOffset);
  if (date.toDateString() === today.toDateString()) return 'Today';
  today.setDate(today.getDate() - 1);
  if (date.toDateString() === today.toDateString()) return 'Yesterday';
  return calendar.format(date);
}

function fileSize(bytes) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let unit = 0;
  while (bytes >= 1000 && unit < units.length - 1) {
    bytes /= 1000;
    unit++;
  }
  return Number(bytes.toFixed(1)) + ' ' + units[unit];
}

function updateTimers() {
  const now = Date.now() + clockOffset;
  for (const label of document.querySelectorAll('[data-expires]')) {
    const minutes = Math.ceil((Number(label.dataset.expires) - now) / 60000);
    label.classList.toggle('soon', minutes <= 60);
    if (minutes <= 0) label.textContent = 'Expired';
    else if (minutes < 60) label.textContent = minutes + 'm left';
    else if (minutes <= 1440) label.textContent = Math.ceil(minutes / 60) + 'h left';
    else label.textContent = Math.ceil(minutes / 1440) + 'd left';
  }
}

function tile(item) {
  const card = $('#tile').content.firstElementChild.cloneNode(true);
  const thumb = card.querySelector('.thumbnail');
  const label = kind(item) + ' from ' + source(item) + ', received ' + when(item);
  thumb.setAttribute('aria-label', 'Review ' + label);
  thumb.addEventListener('click', () => review(item));
  const img = thumb.querySelector('img');
  img.onerror = () => {
    img.hidden = true;
    thumb.querySelector('.fallback').hidden = false;
  };
  img.src = preview(item);
  thumb.querySelector('.play').hidden = kind(item) !== 'video';
  thumb.querySelector('.agent').hidden = !['agent', 'printer'].includes(item.source);
  thumb.querySelector('.agent').textContent = source(item);
  const time = card.querySelector('time');
  time.dateTime = item.received_at;
  time.title = 'Received ' + when(item);
  time.textContent = clock.format(new Date(item.received_at));
  const expiry = card.querySelector('small');
  expiry.dataset.expires = Date.parse(item.expires_at);
  expiry.title = 'Expires ' + fullDate.format(new Date(item.expires_at));
  const save = card.querySelector('.save');
  save.href = original(item);
  save.setAttribute('aria-label', 'Download original ' + label);
  const remove = card.querySelector('.remove');
  remove.setAttribute('aria-label', 'Delete ' + label);
  remove.addEventListener('click', () => askDelete(item));
  return card;
}

function render() {
  shown = items.filter(item => filter === 'all' || kind(item) === filter);
  $('#count').textContent = String(shown.length);
  $('#empty').hidden = items.length !== 0;
  $('#noMatches').hidden = items.length === 0 || shown.length !== 0;
  $('#noMatches').textContent = 'No ' + filter + 's in the gallery.';
  const sections = document.createDocumentFragment();
  let currentDay, grid;
  for (const item of shown) {
    const date = new Date(item.received_at);
    if (currentDay !== date.toDateString()) {
      currentDay = date.toDateString();
      const title = document.createElement('h2');
      title.className = 'day';
      title.textContent = day(date);
      grid = document.createElement('div');
      grid.className = 'grid';
      sections.append(title, grid);
    }
    grid.append(tile(item));
  }
  $('#gallery').replaceChildren(sections);
  updateTimers();
  // Refreshes never silently substitute another item in an open delete prompt or viewer.
  if (pendingDelete && !items.some(item => item.id === pendingDelete.id)) {
    confirmation.close();
    pendingDelete = null;
  }
  if (reviewed) {
    const index = shown.findIndex(item => item.id === reviewed.id);
    if (index < 0) {
      viewer.close();
      announce('That capture is no longer available.');
    } else navigation(index);
  }
}

function navigation(index) {
  $('#position').textContent = (index + 1) + ' / ' + shown.length;
  $('#previous').disabled = index <= 0;
  $('#next').disabled = index >= shown.length - 1;
}

function clearStage() {
  const video = stage.querySelector('video');
  if (video) {
    video.pause();
    video.removeAttribute('src');
    video.load();
  }
  stage.replaceChildren();
  stage.classList.remove('zoom');
}

function review(item) {
  clearStage();
  reviewed = item;
  navigation(shown.findIndex(entry => entry.id === item.id));
  const video = kind(item) === 'video';
  $('#reviewTitle').textContent = (video ? 'Video' : 'Photo') + ' · ' + source(item);
  $('#reviewWhen').textContent = 'Received ' + when(item);
  const format = item.mime_type.split('/').pop().toUpperCase();
  $('#details').textContent = format + ' · ' + fileSize(item.bytes);
  $('#expiry').textContent = 'Expires ' + fullDate.format(new Date(item.expires_at));
  $('#viewer .save').href = original(item);
  const media = document.createElement(video ? 'video' : 'img');
  media.onerror = () => {
    if (media.parentElement !== stage) return;
    const note = document.createElement('p');
    note.textContent = 'Preview unavailable. Try downloading the original.';
    stage.replaceChildren(note);
  };
  if (video) {
    media.controls = true;
    media.playsInline = true;
    media.poster = preview(item, 1600);
    media.src = original(item);
  } else {
    media.alt = 'Photo received ' + when(item);
    media.src = preview(item, 1600);
    media.title = 'Click to zoom';
    media.addEventListener('click', event => {
      const bounds = media.getBoundingClientRect();
      const scale = Math.min(bounds.width / media.naturalWidth, bounds.height / media.naturalHeight);
      const x = (event.clientX - bounds.left - bounds.width / 2) / scale / media.naturalWidth + .5;
      const y = (event.clientY - bounds.top - bounds.height / 2) / scale / media.naturalHeight + .5;
      const zoomed = stage.classList.toggle('zoom');
      media.title = zoomed ? 'Click to fit' : 'Click to zoom';
      if (!zoomed) return;
      media.onload = () => {
        if (!stage.classList.contains('zoom')) return;
        stage.scrollLeft = x * media.width - stage.clientWidth / 2;
        stage.scrollTop = y * media.height - stage.clientHeight / 2;
      };
      media.src = preview(item, 4096);
    });
  }
  stage.append(media);
  if (!viewer.open) viewer.showModal();
}

function step(direction) {
  const index = shown.findIndex(entry => entry.id === reviewed.id);
  if (shown[index + direction]) review(shown[index + direction]);
}

function askDelete(item) {
  if (stage.querySelector('video')) stage.querySelector('video').pause();
  pendingDelete = item;
  $('#confirmTitle').textContent = 'Delete this ' + kind(item) + '?';
  $('#confirmWhen').textContent = source(item) + ' · ' + when(item);
  $('#confirmPreview').hidden = false;
  $('#confirmPreview').src = preview(item);
  $('#deleteError').hidden = true;
  confirmation.showModal();
}

async function removeItem() {
  if (!pendingDelete || $('#delete').disabled) return;
  const id = pendingDelete.id;
  if (request) request.abort();
  $('#delete').disabled = $('#cancel').disabled = true;
  $('#delete').textContent = 'Deleting…';
  try {
    const result = await fetch(endpoint(pendingDelete), {
      method: 'DELETE',
      headers: { 'X-Starlens-Action': 'delete' },
      redirect: 'error',
      signal: AbortSignal.timeout(20000)
    });
    if (result.status !== 204 && result.status !== 404) throw new Error();
    pendingDelete = null;
    confirmation.close();
    if (viewer.open) viewer.close();
    reviewed = null;
    items = items.filter(item => item.id !== id);
    render();
    announce(result.status === 404 ? 'Capture already removed.' : 'Capture deleted.');
  } catch {
    $('#deleteError').hidden = false;
  } finally {
    $('#delete').disabled = $('#cancel').disabled = false;
    $('#delete').textContent = 'Delete';
  }
}

async function refresh(manual = false) {
  if (document.hidden || request || $('#delete').disabled) return;
  request = new AbortController();
  const timer = setTimeout(() => request.abort(), 20000);
  $('#refresh').setAttribute('aria-busy', 'true');
  try {
    const response = await fetch('/gallery', {
      cache: 'no-store', redirect: 'manual', signal: request.signal
    });
    if (response.type === 'opaqueredirect' || [401, 403].includes(response.status)
        || response.headers.get('Content-Type')?.includes('text/html')) {
      items = [];
      render();
      $('#empty').hidden = true;
      throw new Error();
    }
    if (!response.ok) throw new Error();
    const result = await response.json();
    if (result.checked_at) clockOffset = Date.parse(result.checked_at) - Date.now();
    const changed = result.items.length !== items.length ||
      result.items.some((item, index) => item.id !== items[index].id);
    items = result.items;
    if (manual || changed || !$('#error').hidden || !$('#loading').hidden) render();
    else updateTimers();
    $('#error').hidden = true;
    $('#connection').textContent = 'Live';
    $('#connection').title = 'Updated ' + clock.format(new Date(Date.now() + clockOffset));
    $('#connection').classList.add('live');
  } catch {
    if (!request.signal.aborted || !$('#delete').disabled) {
      $('#connection').textContent = 'Offline';
      $('#connection').classList.remove('live');
      $('#error').hidden = false;
    }
  } finally {
    clearTimeout(timer);
    request = null;
    $('#refresh').setAttribute('aria-busy', 'false');
    $('#loading').hidden = true;
  }
}

for (const button of filters) {
  button.addEventListener('click', () => {
    filter = button.dataset.kind;
    filters.forEach(b => b.setAttribute('aria-pressed', String(b === button)));
    render();
  });
}
$('#refresh').addEventListener('click', () => refresh(true));
$('#previous').addEventListener('click', () => step(-1));
$('#next').addEventListener('click', () => step(1));
$('#dismiss').addEventListener('click', () => viewer.close());
$('#viewer .remove').addEventListener('click', () => askDelete(reviewed));
viewer.addEventListener('close', () => { clearStage(); reviewed = null; });
viewer.addEventListener('keydown', event => {
  if (event.target.tagName === 'VIDEO' || stage.classList.contains('zoom')) return;
  if (event.key === 'ArrowLeft') step(-1);
  if (event.key === 'ArrowRight') step(1);
});
$('#confirmPreview').onerror = () => { $('#confirmPreview').hidden = true; };
$('#cancel').addEventListener('click', () => confirmation.close());
confirmation.addEventListener('cancel', event => {
  if ($('#delete').disabled) event.preventDefault();
});
confirmation.addEventListener('close', () => { pendingDelete = null; });
$('#delete').addEventListener('click', removeItem);
document.addEventListener('visibilitychange', () => refresh());
window.addEventListener('pageshow', () => refresh());
setInterval(refresh, 10000);
