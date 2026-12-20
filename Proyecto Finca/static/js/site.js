import {$, $$, esc, money, addDays, longDate, api, initSession, S, toast, run, summaryHTML, peopleOptions, Calendar, reduceMotion} from './core.js';

const PHOTOS = [
  {n: '03', cat: 'exteriores', w: 1800, h: 912, alt: 'Piscina y espacio verde bajo la pérgola'},
  {n: '02', cat: 'quincho', w: 1800, h: 923, alt: 'Quincho con lámparas cálidas y mesas largas'},
  {n: '01', cat: 'quincho', w: 1800, h: 923, alt: 'Quincho cerrado con parrilla y cocina'},
  {n: '04', cat: 'habitaciones', w: 1800, h: 1221, alt: 'Dormitorio con cama matrimonial e individual'},
  {n: '06', cat: 'habitaciones', w: 1080, h: 798, alt: 'Dormitorio con cucheta e individual'},
  {n: '05', cat: 'habitaciones', w: 1800, h: 1223, alt: 'Dormitorio con cucheta, cama individual y aire acondicionado'},
  {n: '07', cat: 'banos', w: 1080, h: 1044, alt: 'Baño con ducha'},
  {n: '08', cat: 'banos', w: 1080, h: 1043, alt: 'Segundo baño'},
];
const SAVED = 'ayres:seleccion';
let visible = PHOTOS, shot = 0, busy = new Set(), cal, sel = {start: '', end: ''}, quoteSeq = 0, lastQuote = null;

/* ---------- Navegación ---------- */
function setupNav() {
  const nav = $('#nav'), hero = $('#inicio');
  new IntersectionObserver(([e]) => nav.classList.toggle('is-solid', !e.isIntersecting), {rootMargin: '-80px 0px 0px 0px'}).observe(hero);
  const btn = $('.menu-btn'), menu = $('#menu');
  const close = () => { menu.hidden = true; btn.setAttribute('aria-expanded', 'false'); btn.setAttribute('aria-label', 'Abrir menú'); document.body.classList.remove('menu-open'); };
  btn.addEventListener('click', () => {
    const open = menu.hidden;
    if (!open) return close();
    menu.hidden = false; btn.setAttribute('aria-expanded', 'true'); btn.setAttribute('aria-label', 'Cerrar menú');
    document.body.classList.add('menu-open'); menu.querySelector('a').focus();
  });
  menu.addEventListener('click', e => { if (e.target.closest('a')) close(); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !menu.hidden) { close(); btn.focus(); } });
  matchMedia('(min-width: 961px)').addEventListener('change', e => e.matches && close());
  // Sección activa en la navegación
  const links = $$('.nav-links a');
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    links.forEach(a => a.hash === '#' + e.target.id ? a.setAttribute('aria-current', 'true') : a.removeAttribute('aria-current'));
  }), {rootMargin: '-45% 0px -50% 0px'});
  $$('main > section[id]').forEach(s => io.observe(s));
}

function setupReveal() {
  if (reduceMotion.matches || !('IntersectionObserver' in window)) return;
  document.documentElement.classList.add('reveal-on');
  const io = new IntersectionObserver(es => es.forEach(e => {
    if (e.isIntersecting) { e.target.classList.add('is-in'); io.unobserve(e.target); }
  }), {rootMargin: '0px 0px -8% 0px', threshold: .08});
  $$('[data-reveal]').forEach(el => {
    const sibs = $$(':scope > [data-reveal]', el.parentElement);
    el.style.transitionDelay = Math.min(sibs.indexOf(el), 4) * 90 + 'ms';
    io.observe(el);
  });
}

/* ---------- Galería ---------- */
const src = (p, w) => `/static/img/finca-${p.n}-${w}.webp`;
function renderGallery(filter = 'todas') {
  visible = filter === 'todas' ? PHOTOS : PHOTOS.filter(p => p.cat === filter);
  const m = $('#mosaic');
  m.dataset.n = visible.length;
  m.innerHTML = visible.map((p, i) => `<li class="tile t-${p.n}"><button type="button" data-photo="${i}" aria-label="Ampliar foto: ${esc(p.alt)}">
    <picture><source type="image/webp" srcset="${src(p, 800)} 800w, ${src(p, 1600)} ${Math.min(1600, p.w)}w" sizes="(min-width: 720px) 50vw, 100vw">
    <img src="/static/img/finca-${p.n}.jpg" width="${p.w}" height="${p.h}" alt="${esc(p.alt)}" loading="lazy" decoding="async"></picture>
    <span class="cap" aria-hidden="true">${esc(p.alt)}</span></button></li>`).join('');
}
function setupGallery() {
  renderGallery();
  $('.filters').addEventListener('click', e => {
    const b = e.target.closest('[data-filter]'); if (!b) return;
    $$('.filters button').forEach(x => x.setAttribute('aria-pressed', x === b));
    renderGallery(b.dataset.filter);
  });
  const lb = $('#lightbox'), img = $('img', lb);
  const show = (i, dir) => {
    shot = (i + visible.length) % visible.length;
    const p = visible[shot];
    const apply = () => {
      img.src = src(p, 1600); img.alt = p.alt;
      $('.lb-cap', lb).textContent = p.alt;
      $('.lb-count', lb).textContent = `${shot + 1} de ${visible.length}`;
      img.classList.remove('swap');
    };
    if (dir && !reduceMotion.matches) { img.classList.add('swap'); setTimeout(apply, 180); } else apply();
    // Precarga la siguiente
    new Image().src = src(visible[(shot + 1) % visible.length], 1600);
  };
  let opener;
  $('#mosaic').addEventListener('click', e => {
    const b = e.target.closest('[data-photo]'); if (!b) return;
    opener = b; show(+b.dataset.photo); lb.showModal();
  });
  $('.lb-prev', lb).addEventListener('click', () => show(shot - 1, -1));
  $('.lb-next', lb).addEventListener('click', () => show(shot + 1, 1));
  $('.lb-close', lb).addEventListener('click', () => lb.close());
  lb.addEventListener('click', e => { if (e.target === lb || e.target.tagName === 'FIGURE') lb.close(); });
  lb.addEventListener('close', () => opener?.focus());
  lb.addEventListener('keydown', e => {
    if (e.key === 'ArrowRight') show(shot + 1, 1);
    if (e.key === 'ArrowLeft') show(shot - 1, -1);
  });
  let x0 = null;
  lb.addEventListener('touchstart', e => { x0 = e.touches[0].clientX; }, {passive: true});
  lb.addEventListener('touchend', e => {
    if (x0 === null) return;
    const dx = e.changedTouches[0].clientX - x0; x0 = null;
    if (Math.abs(dx) > 50) show(shot + (dx < 0 ? 1 : -1), dx < 0 ? 1 : -1);
  });
}

/* ---------- Tarifas ---------- */
function ratesSkeleton() {
  $('#rates-body').innerHTML = Array.from({length: 9}, (_, i) =>
    `<tr><th scope="row">${i + 1} ${i ? 'personas' : 'persona'}</th><td><span class="skeleton">&nbsp;</span></td></tr>`).join('');
}
async function loadRates() {
  try {
    const p = await api('/api/prices');
    $('#rates-body').innerHTML = Object.entries(p).map(([n, v]) =>
      `<tr><th scope="row">${n} ${n == 1 ? 'persona' : 'personas'}</th><td>${money(v)}</td></tr>`).join('');
  } catch { $('#rates-body').innerHTML = '<tr><td colspan="2">No pudimos cargar las tarifas. Recargá la página.</td></tr>'; }
}

/* ---------- Ubicación ---------- */
function setupDistances() {
  $$('.distances li').forEach(li => li.querySelector('.bar').style.setProperty('--m', li.dataset.min));
}

/* ---------- Disponibilidad y reserva ---------- */
// Última salida posible desde el ingreso elegido: el primer día ocupado puede ser el de salida.
function maxEnd() {
  for (let d = sel.start, i = 0; i < 90; d = addDays(d, 1), i++) if (busy.has(d)) return d;
  return addDays(sel.start, 90);
}

function dayState(k) {
  const inSel = sel.start && ((k === sel.start) || (sel.end && k > sel.start && k <= sel.end));
  const endCandidate = sel.start && !sel.end && k > sel.start && k <= maxEnd();
  let cls = 'libre', label = 'disponible', disabled = false;
  if (k < S.today) { cls = 'pasada'; label = 'fecha pasada'; disabled = true; }
  else if (endCandidate) { label = 'disponible como salida'; }
  else if (busy.has(k)) { cls = 'ocupada'; label = 'ocupado'; disabled = true; }
  else if (k < S.min_start) { cls = 'cerrada'; label = 'requiere 24 horas de anticipación'; disabled = true; }
  if (k === S.today) cls += ' hoy';
  if (inSel) {
    if (k === sel.start) { cls += ' is-start'; label = 'ingreso seleccionado'; }
    else if (k === sel.end) { cls += ' is-end'; label = 'salida seleccionada'; }
    else cls += ' in-range';
  }
  return {cls, label, disabled, pressed: k === sel.start || k === sel.end};
}

function pick(k) {
  $('#b-gate .b-done')?.remove();
  const choosingEnd = sel.start && !sel.end;
  if (choosingEnd && k === sel.start) {
    sel = {start: '', end: ''};
  } else if (choosingEnd && k > sel.start && k <= maxEnd()) {
    sel.end = k;
  } else {
    if (busy.has(k)) return toast('Esa noche ya está ocupada.', true);
    if (k < S.min_start) return toast(S.notice, true);
    sel = {start: k, end: ''};
    toast('Ahora elegí la fecha de salida.');
  }
  syncInputs(); cal.render(); preview();
}

function syncInputs() {
  $('#b-start').value = sel.start; $('#b-end').value = sel.end;
  $('#b-end').min = sel.start ? addDays(sel.start, 1) : addDays(S.min_start, 1);
}

async function preview() {
  const box = $('#b-summary'), seq = ++quoteSeq;
  lastQuote = null; renderGate();
  if (!sel.start || !sel.end) {
    box.innerHTML = `<p class="muted small">${sel.start ? `Ingreso el ${esc(longDate(sel.start))}. Elegí la fecha de salida.` : 'Elegí las fechas en el calendario para ver el precio total, la seña y el saldo.'}</p>`;
    return;
  }
  box.innerHTML = '<p class="muted small">Calculando…</p>';
  try {
    const q = await api('/api/quote', {start: sel.start, end: sel.end, people: +$('#b-people').value});
    if (seq !== quoteSeq) return;
    lastQuote = q;
    box.innerHTML = `<h3>Tu estadía</h3><p class="small muted">Del ${esc(longDate(q.start))} a las 13:00 al ${esc(longDate(q.end))} a las 10:00.</p>` + summaryHTML(q);
  } catch (x) {
    if (seq !== quoteSeq) return;
    box.innerHTML = `<div class="note ${x.code === 'notice' ? 'warn' : 'bad'}" role="alert"><p>${esc(x.message)}</p></div>`;
  }
  renderGate();
}

function saveSelection() {
  sessionStorage.setItem(SAVED, JSON.stringify({...sel, people: $('#b-people').value}));
}

function renderGate() {
  const g = $('#b-gate');
  if (g.querySelector('.b-done')) return;
  if (!S.user) {
    g.innerHTML = `<div class="gate"><h3>Reservá con tu cuenta</h3>
      <p>Para realizar una reserva online, primero necesitas crear una cuenta gratuita y verificar tu correo electrónico.</p>
      <a class="btn" href="/registro?volver=reservar" data-save>Crear cuenta gratis</a>
      <a class="btn btn-ghost" href="/ingresar?volver=reservar" data-save>Ya tengo una cuenta</a></div>`;
    $$('[data-save]', g).forEach(a => a.addEventListener('click', saveSelection));
    return;
  }
  if (!g.querySelector('#b-form')) {
    g.innerHTML = `<form id="b-form" class="b-form" novalidate>
      <p class="who">Reservás como <strong>${esc(S.user.first_name)} ${esc(S.user.last_name)}</strong> (${esc(S.user.email)}).</p>
      <label class="field"><span>Nombre y apellido</span><input name="name" autocomplete="name" required minlength="3" maxlength="100" value="${esc(S.user.first_name + ' ' + S.user.last_name)}"></label>
      <label class="field"><span>Teléfono</span><input name="phone" type="tel" autocomplete="tel" inputmode="tel" required maxlength="30" placeholder="Ej.: 385 412 3456" value="${esc(S.user.phone || '')}"></label>
      <label class="check"><input type="checkbox" name="accept" required><span>Leí y acepto las <a href="#normas">normas y condiciones</a>.</span></label>
      <button class="btn btn-block" type="submit">Solicitar reserva</button>
      <p class="small muted" id="b-form-hint"></p></form>`;
    $('#b-form').addEventListener('submit', run(submitRequest, x => {
      if (x.code === 'auth') { S.user = null; renderGate(); }
      toast(x.message, true);
    }));
  }
  $('#b-form-hint').textContent = lastQuote ? '' : 'Elegí fechas válidas para enviar la solicitud.';
  $('#b-form [type=submit]').disabled = !lastQuote;
}

async function submitRequest(e) {
  const f = e.target, fd = Object.fromEntries(new FormData(f));
  if (!lastQuote) throw new Error('Elegí las fechas de ingreso y salida.');
  if (fd.name.trim().length < 3) { f.name.focus(); throw new Error('Escribí nombre y apellido.'); }
  if (fd.phone.replace(/\D/g, '').length < 6) { f.phone.focus(); throw new Error('Escribí un teléfono válido.'); }
  if (!f.accept.checked) { f.accept.focus(); throw new Error('Tenés que aceptar las normas y condiciones.'); }
  const r = await api('/api/request', {start: sel.start, end: sel.end, people: +$('#b-people').value, name: fd.name, phone: fd.phone, accept: true});
  S.user.phone = fd.phone;
  sessionStorage.removeItem(SAVED);
  const wa = S.whatsapp ? `<a class="btn btn-sm" href="https://wa.me/${S.whatsapp}?text=${encodeURIComponent(`Hola, envié la solicitud de reserva n.º ${r.ref} (${r.start.split('-').reverse().join('/')} al ${r.end.split('-').reverse().join('/')}).`)}" target="_blank" rel="noopener">Enviar comprobante por WhatsApp</a>` : '';
  $('#b-gate').innerHTML = `<div class="b-done" role="status" tabindex="-1"><h3>Solicitud enviada</h3>
    <p>Tu solicitud n.º ${r.ref} quedó <strong>pendiente de confirmación</strong> y las fechas quedan apartadas.</p>
    <p>Para concretar la reserva, transferí la seña de <strong>${money(r.deposit)}</strong> y enviá el comprobante. El saldo de ${money(r.balance)} se abona el día del ingreso.</p>
    <div class="actions">${wa}<a class="btn btn-sm btn-ghost" href="/mi-cuenta">Ver mis reservas</a></div></div>`;
  $('#b-gate .b-done').focus();
  sel = {start: '', end: ''}; syncInputs(); lastQuote = null;
  $('#b-summary').innerHTML = '';
  await refreshAvailability();
  toast('Solicitud enviada.');
}

async function refreshAvailability() {
  const [days, s] = await Promise.all([api('/api/availability'), api('/api/session')]);
  busy = new Set(days);
  Object.assign(S, {today: s.today, min_start: s.min_start, user: s.user, csrf: s.csrf});
  $('#b-start').min = S.min_start;
  cal.o.min = S.today;
  cal.render();
}

function setupBooking() {
  peopleOptions($('#b-people'), 2);
  const saved = JSON.parse(sessionStorage.getItem(SAVED) || 'null');
  if (saved) { sel = {start: saved.start || '', end: saved.end || ''}; $('#b-people').value = saved.people || 2; }
  if (sel.start && sel.start < S.min_start) sel = {start: '', end: ''};
  cal = new Calendar($('#cal'), {start: sel.start || S.min_start, min: S.today, months: matchMedia('(min-width: 1180px)').matches ? 2 : 1, dayState, onPick: pick});
  matchMedia('(min-width: 1180px)').addEventListener('change', e => cal.setMonths(e.matches ? 2 : 1));
  $('#b-start').min = S.min_start;
  syncInputs();
  $('#quote-form').addEventListener('input', e => {
    $('#b-gate .b-done')?.remove();
    if (e.target.name === 'start' || e.target.name === 'end') {
      const s = $('#b-start').value, en = $('#b-end').value;
      if (s && s < S.min_start) { toast(S.notice, true); }
      sel = {start: s, end: en && s && en > s ? en : ''};
      if (sel.start) cal.show(sel.start);
    }
    cal.render(); preview();
  });
  $('#quote-form').addEventListener('submit', e => e.preventDefault());
  refreshAvailability().then(() => preview()).catch(x => { $('#cal').innerHTML = `<p class="note bad">${esc(x.message)}</p>`; });
  setInterval(() => { if (!document.hidden) refreshAvailability().catch(() => {}); }, 60000);
  if (saved && S.user) setTimeout(() => $('#reservar').scrollIntoView({behavior: reduceMotion.matches ? 'auto' : 'smooth'}), 400);
}

/* ---------- Cuenta y contacto ---------- */
function setupAccountLinks() {
  $$('[data-account]').forEach(a => {
    if (S.user) { a.href = '/mi-cuenta'; a.textContent = 'Mi cuenta'; }
    else if (S.admin) { a.href = '/admin'; a.textContent = 'Administración'; }
  });
  $$('[data-guest]').forEach(a => { a.hidden = !!S.user; });
  if (S.whatsapp) $$('.wa-link').forEach(a => {
    a.href = `https://wa.me/${S.whatsapp}?text=${encodeURIComponent('Hola, quería consultar por Ayres de Mis Viejos.')}`;
    a.hidden = false;
  });
  $('#year').textContent = new Date(S.today + 'T12:00').getFullYear();
}

setupNav();
setupReveal();
setupGallery();
setupDistances();
ratesSkeleton();
loadRates();
initSession().then(() => { setupAccountLinks(); setupBooking(); })
  .catch(x => { $('#cal').innerHTML = `<p class="note bad">${esc(x.message)}</p>`; });
