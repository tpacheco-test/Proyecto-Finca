import {$, $$, esc, money, dmy, addDays, api, initSession, S, toast, run, summaryHTML, peopleOptions, passwordToggle, Calendar, STATUS} from './core.js';

let data = {bookings: [], prices: {}, mail: {}}, sel = {}, editing = null, cal, timer;

const at = k => data.bookings.find(b => b.status !== 'cancelada' && b.start <= k && k < b.end);
const msg = (html, kind = 'bad') => { $('#login .msg').innerHTML = html ? `<div class="note ${kind}" role="alert"><p>${html}</p></div>` : ''; };

function dayState(k) {
  const b = at(k);
  let cls = b ? (b.kind === 'bloqueo' ? 'bloq' : b.status) : 'libre';
  let label = b ? (b.kind === 'bloqueo' ? 'bloqueado' : `${STATUS[b.status]}, ${b.name}`) : 'disponible';
  if (k < data.today) cls += ' pasada';
  if (sel.start && (k === sel.start || (sel.end && k > sel.start && k < sel.end))) cls += k === sel.start ? ' is-start' : ' in-range';
  return {cls, label, disabled: k < data.today && !b, note: b ? (b.kind === 'bloqueo' ? 'Bloqueo' : b.name.split(' ')[0]) : ''};
}

function pick(k) {
  if (sel.start && !sel.end && k > sel.start) {
    for (let d = sel.start; d < k; d = addDays(d, 1))
      if (at(d)) { sel = {}; cal.render(); return toast('Ese período incluye noches ocupadas.', true); }
    sel.end = k; openForm({...sel});
  } else {
    if (at(k)) return openForm(at(k));
    sel = {start: k}; toast('Ahora elegí la fecha de salida.');
  }
  cal.render();
}

function stats() {
  const live = data.bookings.filter(b => b.kind === 'reserva' && b.end >= data.today);
  const n = s => live.filter(b => b.status === s).length;
  const cancelled = data.bookings.filter(b => b.kind === 'reserva' && b.status === 'cancelada').length;
  const m = data.mail || {};
  const mailOk = m.configured && !m.failed;
  $('#stats').innerHTML = `
    <div class="stat pendiente"><b>${n('pendiente')}</b><span>Pendientes de confirmación</span></div>
    <div class="stat confirmada"><b>${n('confirmada')}</b><span>Confirmadas próximas o en curso</span></div>
    <div class="stat cancelada"><b>${cancelled}</b><span>Canceladas en total</span></div>
    <div class="stat mail ${mailOk ? 'ok' : 'bad'}"><b>${!m.configured ? 'Correo sin configurar' : m.failed ? `${m.failed} aviso${m.failed > 1 ? 's' : ''} sin enviar` : 'Avisos por correo activos'}</b><span>${esc(m.recipient || '')}</span></div>`;
  $('#mailbox').innerHTML = !m.configured
    ? `<div class="note warn"><p>Los avisos de reservas y las verificaciones de cuentas no se pueden enviar porque falta configurar el correo saliente (MAIL_SERVER, MAIL_USERNAME y MAIL_PASSWORD en el archivo .env).</p></div>`
    : m.failed ? `<div class="note bad"><p>${m.failed} aviso${m.failed > 1 ? 's' : ''} no se pudo enviar. ${esc(m.last_error || '')}</p><button type="button" class="btn btn-sm btn-ghost" id="retry">Reintentar envíos</button></div>` : '';
  $('#retry')?.addEventListener('click', run(async () => { const r = await api('/api/admin/notifications/retry', {}); toast(`Se reintentarán ${r.retried} avisos.`); setTimeout(refresh, 4000); }));
}

function list() {
  const item = b => `<button type="button" class="item ${b.kind === 'bloqueo' ? 'bloq' : b.status}" data-id="${b.id}">
    <strong>${esc(b.name)}</strong><span class="chip ${b.kind === 'bloqueo' ? 'bloqueo' : b.status}">${b.kind === 'bloqueo' ? 'Bloqueo' : STATUS[b.status]}</span>
    <span class="when">${dmy(b.start)} al ${dmy(b.end)}, ${b.nights} ${b.nights == 1 ? 'noche' : 'noches'}</span>
    ${b.kind === 'reserva' ? `<span class="what">${b.people} pers., ${money(b.total)}${b.origin === 'online' ? ', online' : ''}</span>` : ''}</button>`;
  const live = data.bookings.filter(b => b.status !== 'cancelada' && b.end >= data.today);
  const old = data.bookings.filter(b => !live.includes(b)).reverse();
  const open = $('#list details')?.open;
  $('#list').innerHTML = '<h2>Próximas</h2>' + (live.map(item).join('') || '<p class="empty-list">No hay reservas próximas. Cargá una con “Nueva reserva o bloqueo”.</p>') +
    `<details ${open ? 'open' : ''}><summary>Historial y canceladas (${old.length})</summary>${old.map(item).join('')}</details>`;
}

async function refresh() {
  data = await api('/api/admin/data');
  stats(); list(); cal.o.today = data.today; cal.render();
}

const formData = f => {
  const d = Object.fromEntries(new FormData(f));
  d.override_notice = f.override_notice.checked;
  return d;
};

async function adminPreview() {
  const f = $('#bform'), d = formData(f), block = d.kind === 'bloqueo';
  $('.guestf').hidden = block;
  $('.override').hidden = block || d.status === 'cancelada';
  $('#cancelb').textContent = block ? 'Quitar bloqueo' : 'Cancelar reserva';
  $('#asum').innerHTML = '';
  if (block || !d.start || !d.end) return;
  try { $('#asum').innerHTML = summaryHTML(await api('/api/quote', {...d, people: +d.people, id: editing})); }
  catch (x) { $('#asum').innerHTML = `<div class="note bad"><p>${esc(x.message)}</p></div>`; }
}

function openForm(b = {}) {
  const f = $('#bform'); f.reset(); editing = b.id || null;
  const def = {kind: 'reserva', status: 'confirmada'};
  for (const k of ['kind', 'name', 'phone', 'start', 'end', 'people', 'status', 'notes'])
    f.elements[k].value = k === 'people' ? (b[k] || 2) : (b[k] ?? def[k] ?? '');
  f.override_notice.checked = false;
  $('#dlg-title').textContent = editing ? (b.kind === 'bloqueo' ? 'Bloqueo de fechas' : `Reserva n.º ${b.id}`) : 'Nueva reserva o bloqueo';
  $('#origin').textContent = editing ? `Registrada el ${dmy(b.created)}. ` + (b.origin === 'online' ? `Solicitud online de ${b.email}.` : 'Cargada por la administración.') + (b.notice_override ? ' Registrada con excepción de anticipación.' : '') : '';
  $('#cancelb').hidden = !editing || b.status === 'cancelada';
  $('#dlg').showModal();
  adminPreview();
}

async function saveForm(extra) {
  const d = {...formData($('#bform')), ...extra};
  d.people = +d.people;
  await api('/api/admin/booking' + (editing ? '/' + editing : ''), d, editing ? 'PUT' : 'POST');
  $('#dlg').close(); toast('Cambios guardados.'); await refresh();
}

function prices() {
  $('#prices').innerHTML = Object.entries(data.prices).map(([p, v]) =>
    `<label class="field"><span>${p} ${p == 1 ? 'persona' : 'personas'}</span><input type="number" inputmode="numeric" min="1" step="1" name="${p}" value="${v}" required></label>`).join('');
}

function selectTab(tab) {
  $$('.a-tabs [role=tab]').forEach(t => {
    const on = t.dataset.tab === tab;
    t.setAttribute('aria-selected', on); t.tabIndex = on ? 0 : -1;
  });
  $('#t-cal').hidden = tab !== 'cal'; $('#t-pr').hidden = tab !== 'pr';
  if (tab === 'pr') prices();
}

async function enter() {
  $('#login').hidden = true; $('#admin').hidden = false;
  peopleOptions($('#bform').elements.people);
  cal = new Calendar($('#acal'), {start: S.today, dayState, onPick: pick, today: S.today});
  data.today = S.today;
  await refresh();
  clearInterval(timer);
  timer = setInterval(() => { if (!document.hidden && !$('#dlg').open) refresh().catch(x => x.status === 401 && location.reload()); }, 15000);
}

$('#lform').addEventListener('submit', run(async e => {
  msg('');
  const d = Object.fromEntries(new FormData(e.target));
  if (!d.user || !d.password) throw new Error('Completá usuario y contraseña.');
  S.csrf = (await api('/api/login', d)).csrf;
  e.target.reset();
  await enter();
}, x => msg(esc(x.message))));
$('#logout').addEventListener('click', run(async () => { await api('/api/logout', {}); location.href = '/admin'; }));
$('.a-tabs').addEventListener('click', e => { const t = e.target.closest('[data-tab]'); if (t) selectTab(t.dataset.tab); });
$('.a-tabs').addEventListener('keydown', e => {
  if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
  const next = $('.a-tabs [aria-selected=false]'); selectTab(next.dataset.tab); next.focus();
});
$('#list').addEventListener('click', e => { const b = e.target.closest('[data-id]'); if (b) openForm(data.bookings.find(x => x.id == b.dataset.id)); });
$('#bform').addEventListener('input', adminPreview);
$('#bform').addEventListener('submit', run(() => saveForm()));
$('#cancelb').addEventListener('click', run(async () => {
  if (confirm('¿Cancelar esta reserva o quitar el bloqueo? Las fechas quedan libres.')) await saveForm({status: 'cancelada'});
}));
$('#close').addEventListener('click', () => $('#dlg').close());
$('#dlg').addEventListener('close', () => { sel = {}; cal?.render(); document.body.append($('#toast')); });
$('#new').addEventListener('click', () => openForm());
$('#prform').addEventListener('submit', run(async e => {
  await api('/api/admin/prices', Object.fromEntries(new FormData(e.target)), 'PUT');
  await refresh(); prices(); toast('Precios guardados. El sitio ya muestra los nuevos valores.');
}));

passwordToggle();
initSession().then(s => s.admin ? enter() : ($('#login').hidden = false, $('#lform').user.focus()))
  .catch(x => { $('#login').hidden = false; msg(esc(x.message)); });
