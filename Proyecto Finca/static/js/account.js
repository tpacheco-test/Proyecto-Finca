import {$, $$, esc, money, parse, api, initSession, S, toast, run, passwordToggle, STATUS} from './core.js';

const params = new URLSearchParams(location.search);
const toBooking = params.get('volver') === 'reservar';
const back = toBooking ? '/#reservar' : '/mi-cuenta';
const VIEWS = {'/ingresar': 'login', '/registro': 'register', '/verificar': 'verify', '/recuperar': 'forgot', '/restablecer': 'reset'};
const TITLES = {login: 'Ingresar', register: 'Crear cuenta gratis', sent: 'Revisá tu correo', verify: 'Activá tu cuenta', forgot: 'Recuperar contraseña', reset: 'Nueva contraseña'};
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[a-z]{2,}$/i;
let token = '', lastEmail = '';

const show = name => {
  $('#auth').hidden = false; $('#panel').hidden = true;
  $$('.view').forEach(v => { v.hidden = v.id !== 'v-' + name; });
  document.title = `${TITLES[name]} | Ayres de Mis Viejos`;
};
const msg = (view, html, kind = 'bad') => {
  $(`#v-${view} .msg`).innerHTML = html ? `<div class="note ${kind}" role="${kind === 'bad' ? 'alert' : 'status'}"><div>${html}</div></div>` : '';
};
const invalid = (input, text) => { input.setAttribute('aria-invalid', 'true'); input.focus(); throw new Error(text); };
const clearInvalid = form => $$('[aria-invalid]', form).forEach(i => i.removeAttribute('aria-invalid'));
const readToken = () => {
  const m = location.hash.match(/(?:^#|&)t=([A-Za-z0-9_-]{20,100})/);
  if (m) { token = m[1]; history.replaceState(null, '', location.pathname); }  // el token no queda en el historial
};
const pwRules = (p, p2) => ({len: p.length >= 8, mix: /\p{L}/u.test(p) && /\d/.test(p), same: !!p && p === p2});

function checkPassword(f) {
  const r = pwRules(f.password.value, f.password2.value);
  if (!r.len) invalid(f.password, 'La contraseña debe tener al menos 8 caracteres.');
  if (!r.mix) invalid(f.password, 'La contraseña debe combinar letras y números.');
  if (!r.same) invalid(f.password2, 'Las contraseñas no coinciden.');
}

function cooldown(btn, secs = 60) {
  const label = btn.textContent;
  btn.disabled = true;
  const tick = () => {
    if (secs <= 0) { btn.disabled = false; btn.textContent = label; return; }
    btn.textContent = `Podés reenviarlo en ${secs--} s`;
    setTimeout(tick, 1000);
  };
  tick();
}

async function resend(email, btn, view) {
  btn.disabled = true;
  try {
    const r = await api('/api/verify/resend', {email});
    msg(view, esc(r.message), 'ok');
    cooldown(btn);
  } catch (x) { msg(view, esc(x.message)); btn.disabled = false; }
}

/* ---------- Ingresar ---------- */
$('#f-login').addEventListener('submit', run(async e => {
  const f = e.target; msg('login', ''); clearInvalid(f);
  const email = f.email.value.trim();
  if (!EMAIL_RE.test(email)) invalid(f.email, 'Escribí un correo electrónico válido.');
  if (!f.password.value) invalid(f.password, 'Escribí tu contraseña.');
  try {
    const r = await api('/api/client/login', {email, password: f.password.value});
    S.csrf = r.csrf;
    location.href = back;
  } catch (x) {
    if (x.code !== 'unverified') throw x;
    msg('login', `<p>${esc(x.message)}</p><p><button type="button" class="link" id="b-login-resend">Reenviar correo de verificación</button></p>`, 'warn');
    $('#b-login-resend').addEventListener('click', ev => resend(email, ev.currentTarget, 'login'));
  }
}, x => msg('login', esc(x.message))));

/* ---------- Registro ---------- */
const reg = $('#f-register');
reg.addEventListener('input', () => {
  const r = pwRules(reg.password.value, reg.password2.value);
  $$('#pw-rules li').forEach(li => li.classList.toggle('ok', r[li.dataset.rule]));
});
reg.addEventListener('submit', run(async e => {
  const f = e.target; msg('register', ''); clearInvalid(f);
  if (f.first_name.value.trim().length < 2) invalid(f.first_name, 'Escribí tu nombre.');
  if (f.last_name.value.trim().length < 2) invalid(f.last_name, 'Escribí tu apellido.');
  if (!EMAIL_RE.test(f.email.value.trim())) invalid(f.email, 'Escribí un correo electrónico válido.');
  checkPassword(f);
  const d = Object.fromEntries(new FormData(f));
  const r = await api('/api/register', {...d, email: d.email.trim()});
  lastEmail = r.email;
  show('sent');
  $('#v-sent .sent-text').innerHTML = r.sent
    ? `Te enviamos un enlace a <strong>${esc(r.email)}</strong>. Abrilo para activar tu cuenta y empezar a reservar.`
    : `Tu correo es <strong>${esc(r.email)}</strong>.`;
  msg('sent', r.sent ? '' : esc(r.message), 'warn');
  if (r.sent) cooldown($('#b-resend'));
  $('#t-sent').focus();
  f.reset();
}, x => msg('register', esc(x.message))));
$('#b-resend').addEventListener('click', e => resend(lastEmail, e.currentTarget, 'sent'));

/* ---------- Verificación ---------- */
function verifyProblem(x) {
  $('#f-verify').hidden = true;
  if (x.code === 'used') {
    msg('verify', `<p>${esc(x.message)}</p><p><a class="link" href="/ingresar">Ingresar</a></p>`, 'warn');
  } else {
    msg('verify', `<p>${esc(x.message)}</p>`);
    $('#f-resend').hidden = false;
    if (lastEmail) $('#f-resend').email.value = lastEmail;
  }
}
async function startVerify() {
  show('verify'); readToken();
  if (!token) return verifyProblem({code: 'invalid', message: 'El enlace no es válido. Abrilo desde el correo que te enviamos o pedí uno nuevo.'});
  try {
    const r = await api('/api/verify/check', {token});
    lastEmail = r.email;
    msg('verify', '');
    $('.verify-email').innerHTML = `Vas a activar la cuenta de <strong>${esc(r.email)}</strong>.`;
    $('#f-verify').hidden = false;
    $('#f-verify').password.focus();
  } catch (x) { verifyProblem(x); }
}
$('#f-verify').addEventListener('submit', run(async e => {
  const f = e.target; clearInvalid(f);
  if (!f.password.value) invalid(f.password, 'Escribí tu contraseña.');
  try {
    const r = await api('/api/verify', {token, password: f.password.value});
    S.csrf = r.csrf; S.user = r.user;
    f.hidden = true;
    $('#t-verify').textContent = 'Tu correo está verificado';
    msg('verify', `<p>Tu cuenta está activa, ${esc(r.user.first_name)}. Ya podés solicitar reservas online.</p>`, 'ok');
    $('#v-verify .done-actions').hidden = false;
    $('#t-verify').focus();
    document.title = 'Cuenta activada | Ayres de Mis Viejos';
  } catch (x) {
    if (x.code === 'password' || x.status === 429) { f.password.setAttribute('aria-invalid', 'true'); throw x; }
    verifyProblem(x);
  }
}, x => msg('verify', esc(x.message))));
$('#f-resend').addEventListener('submit', e => {
  e.preventDefault();
  const email = e.target.email.value.trim();
  if (!EMAIL_RE.test(email)) return msg('verify', 'Escribí un correo electrónico válido.');
  resend(email, e.target.querySelector('button'), 'verify');
});

/* ---------- Recuperar contraseña ---------- */
$('#f-forgot').addEventListener('submit', run(async e => {
  const f = e.target; msg('forgot', ''); clearInvalid(f);
  if (!EMAIL_RE.test(f.email.value.trim())) invalid(f.email, 'Escribí un correo electrónico válido.');
  const r = await api('/api/password/forgot', {email: f.email.value.trim()});
  msg('forgot', esc(r.message), 'ok');
}, x => msg('forgot', esc(x.message))));

$('#f-reset').addEventListener('submit', run(async e => {
  const f = e.target; msg('reset', ''); clearInvalid(f);
  checkPassword(f);
  try {
    const r = await api('/api/password/reset', {token, password: f.password.value, password2: f.password2.value});
    S.csrf = r.csrf; S.user = r.user;
    f.hidden = true;
    msg('reset', `<p>Listo, ${esc(r.user.first_name)}. Guardamos tu nueva contraseña y ya iniciaste sesión.</p>`, 'ok');
    $('#v-reset .done-actions').hidden = false;
  } catch (x) {
    if (['used', 'expired', 'invalid'].includes(x.code)) {
      f.hidden = true;
      msg('reset', `<p>${esc(x.message)}</p><p><a class="link" href="/recuperar">Pedir un enlace nuevo</a></p>`);
      return;
    }
    throw x;
  }
}, x => msg('reset', esc(x.message))));

/* ---------- Panel del cliente ---------- */
const shortDate = s => parse(s).toLocaleDateString('es-AR', {weekday: 'short', day: 'numeric', month: 'short'});
function bookingCard(b) {
  const year = b.end.slice(0, 4);
  return `<article class="bk is-${b.status}">
    <div><p class="bk-dates">${esc(shortDate(b.start))} al ${esc(shortDate(b.end))} ${year}</p>
    <p class="bk-meta">${b.nights} ${b.nights == 1 ? 'noche' : 'noches'}, ${b.people} ${b.people == 1 ? 'persona' : 'personas'}. Solicitud n.º ${b.ref}.</p></div>
    <dl class="bk-money"><dt>Total</dt><dd class="t">${money(b.total)}</dd><dt>Seña 30 %</dt><dd>${money(b.deposit)}</dd><dt>Saldo 70 %</dt><dd>${money(b.balance)}</dd></dl>
    <span class="chip ${b.status}">${STATUS[b.status] || esc(b.status)}</span></article>`;
}
async function loadPanel() {
  $('#auth').hidden = true; $('#panel').hidden = false;
  $('.skip').href = '#contenido-panel';
  document.title = 'Mi cuenta | Ayres de Mis Viejos';
  if (S.whatsapp) $$('.wa-link').forEach(a => { a.href = `https://wa.me/${S.whatsapp}`; a.hidden = false; });
  try {
    const r = await api('/api/me');
    $('#p-title').textContent = `Hola, ${r.user.first_name}`;
    $('#p-email').textContent = `Sesión iniciada como ${r.user.email}`;
    $('#p-bookings').innerHTML = r.bookings.length ? r.bookings.map(bookingCard).join('') :
      `<div class="empty"><h3>Todavía no tenés reservas</h3><p>Elegí tus fechas en el calendario de disponibilidad para enviar tu primera solicitud.</p><a class="btn" href="/#reservar">Elegir fechas</a></div>`;
  } catch (x) {
    if (x.status === 401) return location.replace('/ingresar');
    $('#p-bookings').innerHTML = `<div class="note bad"><p>${esc(x.message)}</p></div>`;
  }
}
$('#b-logout').addEventListener('click', run(async () => {
  await api('/api/logout', {});
  location.href = '/';
}));

/* ---------- Inicio ---------- */
passwordToggle();
if (toBooking) $$('[data-keep]').forEach(a => { a.href += '?volver=reservar'; });
initSession().then(() => {
  const path = location.pathname;
  if (path === '/mi-cuenta') return S.user ? loadPanel() : location.replace('/ingresar');
  if ((path === '/ingresar' || path === '/registro') && S.user) return location.replace(back);
  const view = VIEWS[path] || 'login';
  if (view === 'verify') return startVerify();
  if (view === 'reset') {
    show('reset'); readToken();
    if (!token) { $('#f-reset').hidden = true; msg('reset', '<p>El enlace no es válido.</p><p><a class="link" href="/recuperar">Pedir un enlace nuevo</a></p>'); }
    return;
  }
  show(view);
}).catch(x => { show('login'); msg('login', esc(x.message)); });
